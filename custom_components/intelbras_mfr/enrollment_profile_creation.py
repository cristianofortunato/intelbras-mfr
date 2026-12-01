"""Native CD reservation and one-shot transmission; confirmation remains in RX."""
from __future__ import annotations

import asyncio
import json
import logging
import time

from homeassistant.exceptions import HomeAssistantError
from .internal_actions import async_call_action
from .const import DOMAIN
from .enrollment_confirmation import committed_registry
from .enrollment_operation import ACTIVE, FIELD, valid_binding
from .enrollment_pending import pending, latch, REVIEW, CANCEL
from .enrollment_references import ready, exact_operation, projection, KEY, KINDS

_LOGGER = logging.getLogger(__name__)


class ProfileCreation:
    def __init__(self, hass, ctx, persist):
        self.hass, self.ctx, self.persist = hass, ctx, persist
        self.monitor = ctx['enrollment_monitor']
        self.lock = asyncio.Lock()
        self.closed = False

    @property
    def active(self):
        return not self.closed and self.monitor.active()

    def data(self):
        return committed_registry(self.ctx['registry'], self.ctx['persistence'])

    def removal_idle(self):
        return all(self.monitor.state(e) == 'off' for e in (
            'input_boolean.mfr_v43_remocao_pendente', 'input_boolean.mfr_v43_remocao_tentada'))

    def idle(self, data):
        return (self.active and self.ctx.get('allow_transmit') and ready(data)
                and self.removal_idle()
                and not self.ctx['enrollment_assistant'].lock.locked()
                and not any(op.get('state') in ACTIVE for op in data['operations'])
                and all(pending(data, k) is False for k in KINDS)
                and all(latch(data, k) is False for k in (REVIEW, CANCEL))
                and all(self.ctx['enrollment_deadlines'].state(k) == 'idle' for k in KINDS))

    def block_reason(self, data, draft):
        name, mode, policy = draft
        if not self.active or not self.ctx.get('allow_transmit') or not ready(data):
            return 'Cadastro indisponível. Confira a conexão com a fechadura.'
        if not self.removal_idle():
            return 'Há uma exclusão ou alteração pendente. Confira Pessoas e resolva a operação antes de cadastrar.'
        if any(latch(data, k) is not False for k in (REVIEW, CANCEL)):
            return 'Há um cadastro anterior que precisa ser revisado. Abra Pessoas e revise o cadastro pendente.'
        if not self.idle(data):
            return 'Há outra operação em andamento ou ainda não concluída. Aguarde ou confira o resultado.'
        if not name or name in ('Informe o nome', 'unknown', 'unavailable', 'none') or len(name) > 80:
            return 'Informe um nome válido.'
        if any(u['state'] != 'retired' and u['name'].strip().casefold() == name.casefold() for u in data['users'].values()):
            return 'Já existe um cadastro com esse nome. Escolha outro nome.'
        if mode not in ('Digital', 'PIN') or policy['mode'] not in ('Permanente', 'Por período'):
            return 'Escolha um tipo de acesso e uma permissão válidos.'
        from .capacity import limit_message
        capacity_error = limit_message(data, {'Digital': 'bio', 'PIN': 'pin'}[mode])
        if capacity_error:
            return capacity_error
        return 'Não foi possível iniciar o cadastro. Confira os dados e tente novamente somente se não houver operação pendente.'

    def draft(self):
        # Native form fields; no sensor projection or locally displayed ID hint.
        name = self.ctx['selection_events'].new_profile_view()
        mode = self.ctx['enrollment_mode_storage'].mode
        policy = self.ctx['new_profile_policy'].snapshot()
        return (name.strip() if isinstance(name, str) else '', mode, policy)

    def verify_route(self, ticket):
        try:
            self.ctx['router'].verify_ticket(ticket)
        except ValueError as ex:
            raise HomeAssistantError(str(ex)) from ex

    async def call(self, service, data, context, response=False):
        kw = {'blocking': True, 'context': context}
        if response:
            kw['return_response'] = True
        return await async_call_action(self.hass, self.ctx, DOMAIN, service, data, **kw)

    async def feedback(self, message, context):
        for service, data in (
            ('set_administrative_result', {'key': 'profile_result', 'value': message}),
            ('start_enrollment_feedback', {'kind': 'profile'}),
        ):
            try:
                await self.call(service, data, context)
            except Exception:
                _LOGGER.exception('MFR: feedback do perfil indisponível')

    def check(self, uid, generation, name, method, profile, nonce, ticket):
        data = self.data()
        if (not self.active or not self.ctx.get('allow_transmit') or data is None
                or data['generation'] != generation or not self.removal_idle()
                or pending(data, 'profile') is not True or pending(data, 'credential') is not False
                or any(latch(data, k) is not False for k in (REVIEW, CANCEL))):
            raise HomeAssistantError('Criação de perfil alterada ou bloqueada; não repita.')
        op = exact_operation(data, 'profile', nonce)
        owner = data['users'].get(str(uid), {})
        deadlines = self.ctx['enrollment_deadlines']
        if (op is None or not valid_binding(op) or op['state'] != 'published'
                or projection(data).get('profile', {}).get('operation_id') != nonce
                or op['user_id'] != uid or op['generation'] != generation
                or op.get('profile') != profile or op.get('enrollment_profile_name') != name
                or op[FIELD]['method'] != method or op[FIELD]['ieee'] != ticket['ieee']
                or not op[FIELD]['started_at'] <= time.time() <= op[FIELD]['deadline']
                or owner.get('state') != 'planned' or owner.get('generation') != generation
                or owner.get('name') != name or deadlines.state('profile') != 'active'
                or not deadlines.matches_or_idle('profile', nonce) or deadlines.state('credential') != 'idle'):
            raise HomeAssistantError('Identidade ou prazo do perfil alterado; nenhum novo envio.')
        self.verify_route(ticket)

    async def arm_delay(self):
        await asyncio.sleep(1)

    async def run(self, context, expected_binding=None, account_id="", return_operation_id=False):
        await self.monitor.authorize(context)
        # Require an identified administrator before reserving a profile.
        if context.user_id is None:
            raise HomeAssistantError('A criação de perfil exige administrador identificado.')
        if not self.active or self.lock.locked():
            raise HomeAssistantError('Criação de perfil indisponível ou em andamento.')
        async with self.lock:
            draft = self.draft()
            from .policy_draft import action_binding
            if expected_binding is not None and action_binding(draft, self.data(), account_id) != expected_binding:
                raise HomeAssistantError("Rascunho ou pessoa alterados. Revise novamente.")
            ticket = await self.call('transmission_check_v5026', {'for_transmission': True}, context, True)
            name, mode, policy = draft
            method = {'Digital': 'bio', 'PIN': 'pin'}.get(mode)
            # Selection of the first free local ID and reservation are atomic.
            # Never use or expose this ID as proof of physical availability.
            reserved = None
            async with self.ctx['lock']:
                data = self.data()
                if (self.idle(data) and draft == self.draft() and method
                        and (expected_binding is None or action_binding(draft, data, account_id) == expected_binding)
                        and 0 < len(name) <= 80 and name not in ('Informe o nome', 'unknown', 'unavailable', 'none')
                        and policy['mode'] in ('Permanente', 'Por período')
                        and not any(u['state'] != 'retired' and u['name'].strip().casefold() == name.casefold() for u in data['users'].values())):
                    self.verify_route(ticket)
                    from .user_id_lifecycle import allocate, purge_confirmed
                    if all(self.ctx[k].interlock() for k in ('user_removal','credential_removal','policy_edit')):
                        if purge_confirmed(self.ctx['registry'].data):
                            await self.persist()
                            data = self.data()
                            if data is None or not self.idle(data):
                                raise HomeAssistantError('Cadastros indisponíveis. Tente novamente.')
                    # Validate the local association before reserving or transmitting.
                    if account_id:
                        from .account_link import eligible
                        if not eligible(await self.hass.auth.async_get_user(account_id)):
                            raise HomeAssistantError('Conta do Home Assistant indisponível. Nenhum cadastro solicitado.')
                        if not self.idle(self.data()) or draft != self.draft() or self.data() != data:
                            raise HomeAssistantError('Rascunho ou cadastro alterado; revise novamente.')
                    from .capacity import limit_message
                    uid = None if limit_message(data, method) else allocate(data)
                    if uid is not None:
                        repo = self.ctx['registry']
                        generation = data['generation']
                        policy_zone = self.hass.config.time_zone
                        try:
                            op = repo.prepare_user_create(uid, name,
                                'period' if policy['mode'] == 'Por período' else 'permanent',
                                **{k: policy[k] for k in ('start_date','end_date','start_time','end_time','days_mask')},
                                time_zone=policy_zone)
                        except ValueError as ex:
                            raise HomeAssistantError(str(ex)) from ex
                        if account_id:
                            from datetime import datetime, timezone
                            owner = repo.data['users'][str(uid)]
                            owner['ha_account_link'] = {
                                'account_id': account_id, 'profile_id': owner['profile_id'],
                                'generation': generation, 'since': datetime.now(timezone.utc).isoformat(),
                            }
                        repo.data.setdefault(KEY, {k: None for k in KINDS})
                        nonce, profile = op['id'], dict(op['profile'])
                        await self.persist()
                        reserved = uid, generation, name, method, profile, nonce, ticket
            if reserved is None:
                await self.feedback(self.block_reason(self.data(), draft), context)
                return False
            # Verify the actual persisted reservation, not eventual sensor state.
            data = self.data()
            op = exact_operation(data, 'profile', nonce) if data is not None else None
            if (not self.active or not self.ctx.get('allow_transmit') or data is None
                    or draft != self.draft() or not self.removal_idle() or data['generation'] != generation
                    or op is None or op['state'] != 'queued' or op['user_id'] != uid
                    or op['generation'] != generation or op.get('profile') != profile
                    or data['users'].get(str(uid), {}).get('name') != name
                    or data['users'].get(str(uid), {}).get('state') != 'planned'
                    or (data['users'].get(str(uid), {}).get('ha_account_link') or {}).get('account_id', '') != account_id):
                raise HomeAssistantError('Reserva alterada ou indisponível. Nenhum cadastro solicitado; confira o Registry.')
            if profile['mode'] == 'period' and self.hass.config.time_zone != policy_zone:
                raise HomeAssistantError('Fuso horário alterado; revise a reserva. Nenhum cadastro solicitado.')
            self.verify_route(ticket)
            await self.call('operation_publish_v461', {'operation_id': nonce, 'enrollment_method': method,
                'enrollment_ieee': ticket['ieee']}, context)
            await self.call('start_enrollment_deadline', {'kind': 'profile', 'operation_id': nonce}, context)
            await self.feedback(f'Criando perfil de {name} na fechadura. Aguardando confirmação da fechadura.', context)
            route = await self.call('transmission_check_v5026', {'expected': ticket, 'for_transmission': True}, context, True)
            self.check(*reserved)
            if profile['mode'] == 'period' and self.hass.config.time_zone != policy_zone:
                raise HomeAssistantError('Fuso horário alterado; revise a reserva. Nenhum cadastro solicitado.')
            await self.hass.services.async_call('mqtt', 'publish', {'topic': route['topic'],
                'payload': '{"mfr_arm":1}', 'retain': False}, blocking=True, context=context)
            await self.arm_delay()
            await self.call('transmission_check_v5026', {'expected': route, 'for_transmission': True}, context, True)
            self.check(*reserved)
            if profile['mode'] == 'period' and self.hass.config.time_zone != policy_zone:
                raise HomeAssistantError('Fuso horário alterado; revise a reserva. Nenhum cadastro solicitado.')
            command = {'operation': 'createUser', 'user_id': uid, 'operation_id': nonce, 'profile': profile}
            await self.hass.services.async_call('mqtt', 'publish', {'topic': route['topic'],
                'payload': json.dumps({'mfr_txn_command': json.dumps(command)}), 'retain': False}, blocking=True, context=context)
            return nonce if return_operation_id else True

    async def close(self):
        self.closed = True
        async with self.lock:
            pass
