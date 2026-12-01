"""Credential removal, confirmation, deadlines and recovery.

Only validated live messages can confirm a new request. Never retry on restart."""
from __future__ import annotations

import asyncio
import logging
import json
import time
import re
from datetime import datetime

from homeassistant.exceptions import HomeAssistantError
from .internal_actions import async_call_action
from .const import DOMAIN
from .removal_storage import IDLE, FLAGS, valid_snapshot
from .enrollment_confirmation import committed_registry
from .enrollment_pending import pending, latch, REVIEW, CANCEL, KINDS
from .enrollment_operation import ACTIVE, ACTIONS

_LOGGER = logging.getLogger(__name__)
SERVICE = 'finalize_credential_removal'
REQUEST_SERVICE = 'request_credential_removal'
TIMER = 'native_removal_deadline'
PHRASE = 'input_text.mfr_v43_confirmacao'
NUMBER_FIELDS = {'alvo_usuario': 'user_id', 'alvo_credencial': 'credential_id',
                 'alvo_geracao': 'generation', 'inicio_epoch': 'started_at'}
TEXT_FIELDS = {'record_id': 'record_id', 'tipo': 'kind', 'pessoa': 'name'}
PENDING = 'input_boolean.mfr_v43_remocao_pendente'
ATTEMPTED = 'input_boolean.mfr_v43_remocao_tentada'
CONFIRMED = 'input_boolean.mfr_v43_remocao_confirmada'
AUDIT = 'credential_removal_rx37_legacy_latch_committed'




class CredentialRemoval:
    def __init__(self, hass, ctx, persist, storage):
        self.hass, self.ctx, self.persist = hass, ctx, persist
        self.storage = storage
        self.listeners = storage.listeners
        self.draft = ""
        self.draft_user = None
        self.draft_target = None
        self.lock = asyncio.Lock()
        self.send_lock = asyncio.Lock()
        self.closed = False
        self.rx_lock = asyncio.Lock()
        self.ready = False
        self.deadline_handle = None
        self.deadline_at = None
        self.deadline_token = None
        self.sent = None
        self.last_nonfinal = None
        self.startup_handle = None
        self.tasks = set()

    def active(self):
        return not self.closed and self.ctx['enrollment_monitor'].active()

    def legacy_present(self):
        # HA keeps registry entries for removed YAML entities as unavailable,
        # restored placeholders. Only this exact pair is non-operational.
        # All other existing states (including unknown/unavailable without the
        # marker) are fail-closed; native storage/recovery checks remain separate.
        for entity in self.legacy_entities():
            state = self.hass.states.get(entity)
            if state is None:
                continue
            if (state.state == 'unavailable'
                    and getattr(state, 'attributes', {}).get('restored') is True):
                continue
            return True
        return False

    @staticmethod
    def legacy_entities():
        return (PENDING, ATTEMPTED, CONFIRMED, PHRASE, *('input_number.mfr_v43_' + k for k in NUMBER_FIELDS), *('input_text.mfr_v43_' + k for k in TEXT_FIELDS))

    def state(self, entity):
        if entity == TIMER:
            return "active" if self.deadline_at is not None and time.monotonic() < self.deadline_at else "idle"
        if entity in (PENDING, ATTEMPTED, CONFIRMED):
            return self.storage.flags()[dict(zip((PENDING, ATTEMPTED, CONFIRMED), FLAGS))[entity]]
        s = self.hass.states.get(entity)
        return s.state if s is not None else None

    def interlock(self):
        return (self.ready and self.active() and not self.storage.fault and not self.legacy_present()
                and self.storage.values == IDLE and not self.send_lock.locked() and not self.rx_lock.locked() and not self.lock.locked())

    def target(self, flags=('off', 'on', 'on')):
        if not self.active() or tuple(self.state(e) for e in (PENDING, ATTEMPTED, CONFIRMED)) != flags:
            return None
        v = self.storage.values
        return dict(v['target']) if v is not None and v['target'] is not None and valid_snapshot(v) else None

    async def transition(self, expected, new):
        await self.storage.replace(expected, new)

    async def set_draft(self, value, context, *, expected_target=None):
        await self.ctx['enrollment_monitor'].authorize(context)
        if not context.user_id or not isinstance(value, str) or len(value) > 40 or not self.interlock():
            raise HomeAssistantError('Confirmação indisponível.')
        target = await self.selection()
        if not self.interlock() or target is None or (expected_target is not None and target != expected_target):
            raise HomeAssistantError('Selecione uma credencial válida.')
        self.draft, self.draft_user, self.draft_target = value, context.user_id, target
        self.storage.notify()

    def clear_draft(self):
        self.draft, self.draft_user, self.draft_target = '', None, None
        self.storage.notify()

    def validated_row(self, target):
        data = committed_registry(self.ctx['registry'], self.ctx['persistence'])
        if target is None or data is None or data['generation'] != target['generation']:
            return None
        uid, gen = target['user_id'], target['generation']
        owners = [u for u in data['users'].values() if u.get('user_id') == uid]
        if len(owners) != 1 or data['users'].get(str(uid)) != owners[0]:
            return None
        owner = owners[0]
        if owner.get('state') != 'confirmed' or owner.get('generation') != gen or owner.get('name') != target['name']:
            return None
        rows = [r for r in data['credentials'] if r.get('record_id') == target['record_id']]
        if len(rows) != 1:
            return None
        row = rows[0]
        fields = ('user_id', 'credential_id', 'generation', 'kind', 'record_id')
        if any(row.get(k) != target[k] for k in fields):
            return None
        if row.get('state') == 'confirmed':
            # Refuse ambiguous currently active identities, even with a record ID.
            if sum(r.get('state') == 'confirmed' and all(r.get(k) == target[k] for k in fields[:-1]) for r in data['credentials']) != 1:
                return None
            return 'confirmed'
        if row.get('state') == 'retired' and not any(
            r.get('state') == 'confirmed' and all(r.get(k) == target[k] for k in fields[:-1])
            for r in data['credentials']
        ) and any(
            event.get('action') == AUDIT and all(event.get(k) == v for k, v in target.items())
            for event in data['history']
        ):
            # Resume only our own verified commit; never infer physical success
            # from a generic local retirement. A replacement is not this record.
            return 'retired'
        return None

    async def call(self, domain, name, data, context):
        return await async_call_action(self.hass, self.ctx, domain, name, data, blocking=True, context=context)

    async def result(self, value, context):
        try:
            await self.call(DOMAIN, 'set_administrative_result',
                            {'key': 'credential_removal_result', 'value': value[:255]}, context)
        except Exception:
            _LOGGER.exception('MFR: resultado da baixa de credencial indisponível')

    def enrollment_idle(self):
        data = committed_registry(self.ctx['registry'], self.ctx['persistence'])
        return (data is not None and all(pending(data, k) is False for k in KINDS)
                and all(latch(data, k) is False for k in (REVIEW, CANCEL))
                and not any(op.get('action') in ACTIONS and op.get('state') in ACTIVE
                            for op in data['operations'])
                and all(self.ctx['enrollment_deadlines'].state(k) == 'idle' for k in KINDS)
                and all(not self.ctx[k].lock.locked() for k in ('enrollment_assistant', 'profile_creation')
                        if k in self.ctx))

    def allowed(self):
        edit = self.ctx.get('policy_edit')
        if edit is not None and not edit.interlock():
            return False
        user_removal = self.ctx.get('user_removal')
        return (self.active() and (user_removal is None or user_removal.interlock())
                and not self.storage.fault and not self.legacy_present() and self.ctx.get('allow_transmit') is True
                and self.enrollment_idle())

    def idle(self):
        return (self.ready and self.allowed() and not self.lock.locked() and not self.rx_lock.locked()
                and all(self.state(e) == 'off' for e in (PENDING, ATTEMPTED, CONFIRMED))
                and self.state(TIMER) == 'idle')

    def candidate(self, selection, identity):
        # Resolve display labels only against the verified snapshot. Also bind
        # the selection's native record identity, not just a reused numeric ID.
        data = committed_registry(self.ctx['registry'], self.ctx['persistence'])
        if data is None or not isinstance(selection, dict) or not isinstance(identity, tuple) or len(identity) != 4:
            return None
        kind, cid, gen, record = identity
        if (kind not in ('bio', 'pin') or type(cid) is not int or not 1 <= cid <= 65535
                or type(gen) is not int or not 0 <= gen <= 65535 or gen != data['generation']
                or not isinstance(record, str) or not re.fullmatch(r'[0-9a-f]{32}', record)):
            return None
        owners = [u for u in data['users'].values() if u.get('state') == 'confirmed'
                  and u.get('generation') == gen and selection.get('user') == f"#{u.get('user_id')} · {u.get('name')}"]
        if len(owners) != 1:
            return None
        owner = owners[0]
        uid, name = owner.get('user_id'), owner.get('name')
        if (type(uid) is not int or not 1 <= uid <= 65535 or not isinstance(name, str)
                or not 0 < len(name) <= 80 or selection.get('credential') != f"{'Digital' if kind == 'bio' else 'PIN'} #{cid}"):
            return None
        target = dict(user_id=uid, credential_id=cid, generation=gen, kind=kind, record_id=record, name=name)
        return target if self.can_remove(target) else None

    def can_remove(self, target):
        if self.validated_row(target) != 'confirmed':
            return False
        data = committed_registry(self.ctx['registry'], self.ctx['persistence'])
        if data is None:
            return False
        # A duplicate row is not an additional access. Preserve at least one
        # distinct confirmed fingerprint or PIN in the current generation.
        return any(r.get('state') == 'confirmed' and r.get('user_id') == target['user_id']
                   and r.get('generation') == target['generation'] and r.get('kind') in ('bio', 'pin')
                   and type(r.get('credential_id')) is int and 1 <= r['credential_id'] <= 65535
                   and (r['kind'], r['credential_id']) != (target['kind'], target['credential_id'])
                   for r in data['credentials'])

    def phrase_valid(self, context, target):
        return (context is not None and context.user_id is not None and context.user_id == self.draft_user
                and self.draft.strip() == 'REMOVER' and target == self.draft_target)

    async def selection(self):
        events = self.ctx['selection_events']
        chosen = await events.read_selection()
        return self.candidate(chosen, events.credential_identity)

    async def preflight(self, context, expected=None):
        data = {'for_transmission': True}
        if expected is not None:
            data['expected'] = expected
        return await async_call_action(self.hass, self.ctx, DOMAIN, 'transmission_check_v5026', data,
            blocking=True, context=context, return_response=True)

    def verify_route(self, ticket):
        try:
            self.ctx['router'].verify_ticket(ticket)
        except ValueError as ex:
            raise HomeAssistantError(str(ex)) from ex

    async def arm_delay(self):
        await asyncio.sleep(0.350)

    def require_target(self, target, ticket, flags, timer_state):
        if (not self.allowed() or self.target(flags) != target or not self.can_remove(target)
                or self.state(TIMER) != timer_state or not 0 <= time.time() - target['started_at'] < 45):
            raise HomeAssistantError('Remoção alterada ou prazo indisponível. Verifique o alvo; não repita a solicitação.')
        self.verify_route(ticket)

    async def request(self, context, expected_binding=None):
        try:
            return await self._request(context, expected_binding)
        finally:
            self.storage.notify()

    async def _request(self, context, expected_binding=None):
        await self.ctx['enrollment_monitor'].authorize(context)
        if not self.active() or self.send_lock.locked():
            raise HomeAssistantError('Remoção indisponível ou em andamento.')
        async with self.send_lock:
            self.storage.notify()
            selected = await self.selection()
            if expected_binding is not None:
                import hmac
                form = self.ctx.get('confirmation_form')
                binding = form.binding('credential', context, selected) if form and selected else None
                if binding is None or not hmac.compare_digest(binding, expected_binding):
                    raise HomeAssistantError('O alvo da exclusão mudou. Confira novamente.')
            ticket = await self.preflight(context)
            if (selected is None or not self.phrase_valid(context, selected) or selected != await self.selection()
                    or not self.idle()):
                await self.result('Bloqueado: selecione uma credencial confirmada, mantenha outro acesso ativo e digite REMOVER. Não repita uma remoção inconclusiva.', context)
                return False
            self.verify_route(ticket)
            target = {**selected, 'started_at': int(time.time())}
            # One verified snapshot: target and attempted latch are atomic.
            await self.transition(IDLE, dict(pending=False, attempted=True, confirmed=False, target=target))
            if selected != await self.selection() or not self.phrase_valid(context, selected):
                raise HomeAssistantError('Seleção ou confirmação alterada; trava mantida, nenhum a solicitação de exclusão.')
            self.require_target(target, ticket, ('off', 'on', 'off'), 'idle')
            self.clear_draft()
            await self.result('Remoção solicitada; aguardando confirmação da fechadura. Em timeout, não envie novamente antes de verificar a credencial.', context)
            self.require_target(target, ticket, ('off', 'on', 'off'), 'idle')
            await self.transition(dict(pending=False, attempted=True, confirmed=False, target=target),
                                  dict(pending=True, attempted=True, confirmed=False, target=target))
            self.start_deadline(target, context)
            await self.preflight(context, ticket)
            if selected != await self.selection():
                raise HomeAssistantError('Seleção alterada; não repita a solicitação.')
            self.require_target(target, ticket, ('on', 'on', 'off'), 'active')
            await self.call('mqtt', 'publish', {'topic': ticket['topic'], 'payload': '{"mfr_arm":1}', 'qos': 1, 'retain': False}, context)
            await self.arm_delay()
            await self.preflight(context, ticket)
            if selected != await self.selection():
                raise HomeAssistantError('Seleção alterada; não repita a solicitação.')
            self.require_target(target, ticket, ('on', 'on', 'off'), 'active')
            command = {k: target[k] for k in ('user_id', 'credential_id', 'kind')}
            self.sent = (dict(target), dict(ticket), time.time())
            await self.call('mqtt', 'publish', {'topic': ticket['topic'],
                'payload': json.dumps({'mfr_credential_delete': json.dumps(command)}), 'qos': 1, 'retain': False}, context)
            return True

    async def finalize(self, context):
        try:
            return await self._finalize(context)
        finally:
            self.storage.notify()

    async def _finalize(self, context):
        await self.ctx['enrollment_monitor'].authorize(context)
        if not self.active() or self.storage.fault or self.legacy_present() or self.lock.locked():
            raise HomeAssistantError('Baixa de credencial indisponível ou em andamento.')
        async with self.lock:
            self.storage.notify()
            async with self.ctx['lock']:
                target = self.target()
                status = self.validated_row(target)
                if status == 'confirmed':
                    repo = self.ctx['registry']
                    repo.retire_credential(target['record_id'])
                    repo.event(AUDIT, **target)
                    await self.persist()
            if status is None:
                await self.result('Baixa não realizada: confirmação confirmação de exclusão pela fechadura, identidade ou persistência divergente. Verifique o Registry. Não repita a solicitação.', context)
                return False
            if self.target() != target or self.validated_row(target) != 'retired':
                raise HomeAssistantError('Baixa persistida, mas controle alterado. Não repita a solicitação de exclusão.')
            await self.call(DOMAIN, 'refresh_credentials', {}, context)
            if self.target() != target or self.validated_row(target) != 'retired':
                raise HomeAssistantError('Controle alterado após baixa. Não repita a solicitação de exclusão.')
            # Never release the attempted latch before the verified local commit.
            await self.transition(dict(pending=False, attempted=True, confirmed=True, target=target), IDLE)
            if any(self.state(e) != 'off' for e in (PENDING, ATTEMPTED, CONFIRMED)):
                raise HomeAssistantError('Baixa persistida, mas controle não liberado. Verifique; não repita a solicitação.')
            label = 'Digital' if target['kind'] == 'bio' else 'PIN'
            await self.result(f"Confirmado: {label} #{target['credential_id']} de {target['name']} removido fisicamente e aposentado no Registry. Pessoa e demais credenciais preservadas.", context)
            return True

    def spawn(self, coroutine):
        if self.closed:
            coroutine.close()
            return
        task = asyncio.create_task(coroutine)
        self.tasks.add(task)
        def done(finished):
            self.tasks.discard(finished)
            if not finished.cancelled() and finished.exception() is not None:
                _LOGGER.error('MFR: controle RX37 falhou; mantenha a trava e verifique', exc_info=(type(finished.exception()), finished.exception(), finished.exception().__traceback__))
        task.add_done_callback(done)

    def stop_deadline(self):
        if self.deadline_handle is not None:
            self.deadline_handle.cancel()
        self.deadline_handle = self.deadline_at = self.deadline_token = None
        self.sent = None

    def start_deadline(self, target, context):
        if self.closed or self.deadline_token is not None:
            raise HomeAssistantError('Prazo de exclusão indisponível; não repita a solicitação.')
        token = object()
        self.deadline_token = token
        self.last_nonfinal = None
        delay = max(0, 45 - (time.time() - target['started_at']))
        self.deadline_at = time.monotonic() + delay
        self.deadline_handle = asyncio.get_running_loop().call_later(delay,
            lambda: self.spawn(self.timeout(token, context)))

    def matches_rx(self, channel, event, now):
        if (not self.ready or not self.active() or self.legacy_present() or self.storage.fault or self.sent is None
                or self.state(TIMER) != 'active' or not isinstance(event, dict)):
            return None
        target, ticket, sent_at = self.sent
        if self.target(('on', 'on', 'off')) != target or self.validated_row(target) != 'confirmed':
            return None
        try:
            self.verify_route(ticket)
            stamp = datetime.fromisoformat(event['observed_at'].replace('Z', '+00:00'))
            if stamp.tzinfo is None:
                return None
            at = stamp.timestamp()
        except (HomeAssistantError, KeyError, TypeError, ValueError, AttributeError, OverflowError, OSError):
            return None
        if (not isinstance(event.get('ieee_addr'), str) or event['ieee_addr'].lower() != ticket['ieee']
                or any(type(event.get(k)) is not int or event[k] != target[k] for k in ('user_id', 'credential_id'))
                or event.get('kind') != target['kind']
                or not 0 <= now - at <= 45 or at < sent_at - 2
                or not 0 <= now - target['started_at'] < 45):
            return None
        if (channel == 'credential_delete_confirmed' and event.get('event') == 'credential_deleted'
                and event.get('application_confirmed') is True):
            return 'confirmed'
        if (channel == 'credential_delete_non_success' and event.get('event') == 'credential_delete_non_success'
                and event.get('application_confirmed') is False and isinstance(event.get('state'), str)
                and re.fullmatch(r'[0-9A-Fa-f]{2}', event['state']) and event['state'].upper() != 'FF'):
            return 'nonfinal'
        return None

    async def receive(self, channel, event, context):
        try:
            return await self._receive(channel, event, context)
        finally:
            self.storage.notify()

    async def _receive(self, channel, event, context):
        # Called only from validated live MQTT, not the public HA event bus.
        async with self.rx_lock:
            self.storage.notify()
            verdict = self.matches_rx(channel, event, time.time())
            if verdict is None:
                return False
            if verdict == 'nonfinal':
                self.last_nonfinal = event['state'].upper()
                await self.result(f"Resposta intermediária da fechadura: sem confirmação final; aguardando resultado final. Sem baixa local.", context)
                return True
            target = self.target(('on', 'on', 'off'))
            await self.transition(dict(pending=True, attempted=True, confirmed=False, target=target),
                                  dict(pending=False, attempted=True, confirmed=True, target=target))
            self.stop_deadline()
            await self.result('Exclusão confirmada pela fechadura. Atualizando o registro local.', context)
            return await self.finalize(context)

    async def timeout(self, token, context):
        try:
            return await self._timeout(token, context)
        finally:
            self.storage.notify()

    async def _timeout(self, token, context):
        async with self.rx_lock:
            self.storage.notify()
            if self.closed or token is not self.deadline_token:
                return False
            self.stop_deadline()
            if self.state(PENDING) != 'on' or self.state(CONFIRMED) != 'off':
                return False
            target = self.target(('on', 'on', 'off'))
            await self.transition(dict(pending=True, attempted=True, confirmed=False, target=target),
                                  dict(pending=False, attempted=True, confirmed=False, target=target))
            prefix = f'Resposta intermediária recebida. ' if self.last_nonfinal else ''
            await self.result(prefix + 'Sem confirmação final de exclusão. Resultado físico inconclusivo. Verifique antes de tentar outra vez; bloqueio mantido.', context)
            return True

    def startup(self, context):
        if not self.closed and self.startup_handle is None:
            self.startup_handle = asyncio.get_running_loop().call_later(5,
                lambda: self.spawn(self.recover(context)))

    async def recover(self, context):
        try:
            return await self._recover(context)
        finally:
            self.storage.notify()

    async def _recover(self, context):
        async with self.rx_lock:
            self.storage.notify()
            if not self.active() or self.ready:
                return False
            if self.storage.fault or self.storage.values is None or self.legacy_present():
                self.storage.notify()
                return False
            values = self.storage.values
            if values['confirmed']:
                if not await self.finalize(context):
                    return False
            elif values['pending']:
                await self.transition(values, {**values, 'pending': False})
                await self.result('HA reiniciou durante exclusão individual; resultado desconhecido. Nova transmissão bloqueada até verificação manual.', context)
            self.ready = True
            self.storage.notify()
            return True

    def status(self):
        flags = self.storage.flags()
        return {'source': 'native_storage', 'recovery_ready': self.ready and self.active(),
                **flags, 'timer': self.state(TIMER), 'live_request': self.sent is not None,
                'invalid_state_fields': [k for k, value in flags.items() if value not in ('on', 'off')],
                'legacy_present': self.legacy_present(), 'storage_fault': self.storage.fault,
                'cutover_prepared': self.storage.values == IDLE and not self.storage.fault,
                'diagnostic_only': True}

    async def close(self):
        self.closed = True
        self.ready = False
        self.clear_draft()
        if self.startup_handle is not None:
            self.startup_handle.cancel()
        self.stop_deadline()
        async with self.rx_lock:
            pass
        if self.tasks:
            await asyncio.gather(*tuple(self.tasks), return_exceptions=True)
        async with self.send_lock:
            pass
        async with self.lock:
            pass
