"""Native one-shot FE cancellation and explicit physical review; no RF on review."""
from __future__ import annotations

import asyncio
import json
import logging
import time

from homeassistant.exceptions import HomeAssistantError
from .internal_actions import async_call_action
from .const import DOMAIN
from .enrollment_confirmation import committed_registry
from .enrollment_operation import FIELD
from .enrollment_pending import (pending, latch, REVIEW, CANCEL, valid_marker, acknowledge)
from .enrollment_references import ready, projection, exact_operation

_LOGGER = logging.getLogger(__name__)
CANCEL_SERVICE = 'cancel_enrollment'
REVIEW_SERVICE = 'review_enrollment'


class EnrollmentControls:
    def __init__(self, hass, ctx, persist):
        self.hass, self.ctx, self.persist = hass, ctx, persist
        self.monitor = ctx['enrollment_monitor']
        self.lock = asyncio.Lock()
        self.closed = False
        self._draft = ''
        self._draft_key = None
        self._draft_user = None
        self.listeners = set()

    @property
    def active(self):
        return not self.closed and self.monitor.active()

    def data(self):
        return committed_registry(self.ctx['registry'], self.ctx['persistence']) if self.active else None

    async def authorize(self, context, *, identified=False):
        await self.monitor.authorize(context)
        if identified and context.user_id is None:
            raise HomeAssistantError('A revisão exige administrador identificado.')
        if not self.active:
            raise HomeAssistantError('Controle de cadastro indisponível.')

    async def service(self, name, data, context, *, response=False):
        kwargs = {'blocking': True, 'context': context}
        if response:
            kwargs['return_response'] = True
        return await async_call_action(self.hass, self.ctx, DOMAIN, name, data, **kwargs)

    async def result(self, value, context):
        try:
            await self.service('set_administrative_result', {'key': 'enrollment_physical_result', 'value': value}, context)
        except Exception:
            _LOGGER.exception('MFR: resultado do controle de cadastro indisponível')

    def cancel_target(self, ticket, attempted):
        data = self.data()
        if (not ready(data) or not self.ctx.get('allow_transmit')
                or pending(data, 'credential') is not True or pending(data, 'profile') is not False
                or latch(data, REVIEW) is not False or latch(data, CANCEL) is not attempted):
            return None
        nonce = projection(data).get('credential', {}).get('operation_id')
        op = exact_operation(data, 'credential', nonce)
        deadlines = self.ctx['enrollment_deadlines']
        if (op is None or not valid_marker(op) or op['generation'] != data['generation']
                or op['state'] != 'published' or op.get('enrollment_outcome') is not None
                or op[CANCEL] is not attempted or deadlines.state('credential') != 'active'
                or not deadlines.matches_or_idle('credential', nonce) or deadlines.state('profile') != 'idle'):
            return None
        tx = op[FIELD]
        if tx['ieee'] != ticket['ieee'] or not 1 <= time.time() - tx['started_at'] <= 115:
            return None
        return dict(tx)

    def check_cancel(self, ticket, target):
        try:
            self.ctx['router'].verify_ticket(ticket)
        except ValueError as ex:
            raise HomeAssistantError(str(ex)) from ex
        if self.cancel_target(ticket, True) != target:
            raise HomeAssistantError('Coleta alterada ou prazo encerrado. Nenhum novo envio; não repita.')

    async def delay(self):
        await asyncio.sleep(0.350)

    async def cancel(self, context, *, expected_operation_id=None):
        await self.authorize(context)
        if self.lock.locked() or self.ctx['enrollment_assistant'].lock.locked():
            raise HomeAssistantError('Controle ou início de cadastro em andamento.')
        async with self.lock:
            ticket = await self.service('transmission_check_v5026', {'for_transmission': True}, context, response=True)
            if self.ctx['enrollment_assistant'].lock.locked():
                raise HomeAssistantError('Início de cadastro em andamento.')
            target = self.cancel_target(ticket, False)
            if target is None or (expected_operation_id is not None and target["operation_id"] != expected_operation_id):
                await self.result('Cancelamento não enviado: não há coleta local ativa recente, ou o pedido já foi feito. Não contorne os bloqueios.', context)
                return False
            try:
                self.ctx['router'].verify_ticket(ticket)
            except ValueError as ex:
                raise HomeAssistantError(str(ex)) from ex
            # Durable latch is reserved before arming, never reset on uncertainty.
            await self.service('mark_enrollment_cancel', {'operation_id': target['operation_id']}, context)
            await self.result(f"Solicitado encerramento da coleta (#{target['user_id']}, {target['method']}). Aguarde a confirmação de encerramento; não repita. Uma resposta tardia ainda pode confirmar o cadastro.", context)
            await self.service('transmission_check_v5026', {'for_transmission': True, 'expected': ticket}, context, response=True)
            self.check_cancel(ticket, target)
            await self.hass.services.async_call('mqtt', 'publish', {'topic': ticket['topic'], 'payload': '{"mfr_arm":1}', 'retain': False}, blocking=True, context=context)
            await self.delay()
            await self.service('transmission_check_v5026', {'for_transmission': True, 'expected': ticket}, context, response=True)
            self.check_cancel(ticket, target)
            payload = {'mfr_enroll_cancel': json.dumps({'user_id': target['user_id'], 'kind': target['method']})}
            await self.hass.services.async_call('mqtt', 'publish', {'topic': ticket['topic'], 'payload': json.dumps(payload), 'retain': False}, blocking=True, context=context)
            return True

    def review_key(self):
        data = self.data()
        if (not ready(data) or latch(data, REVIEW) is not True
                or any(pending(data, k) is not False for k in ('profile', 'credential'))
                or any(self.ctx['enrollment_deadlines'].state(k) != 'idle' for k in ('profile', 'credential'))):
            return None
        refs = projection(data)
        marked = [op for op in data['operations'] if op.get(REVIEW) or op.get(CANCEL)]
        if not marked or any(not valid_marker(op) or refs.get(op[FIELD]['kind'], {}).get('operation_id') != op['id'] for op in marked):
            return None
        return json.dumps([data['generation'], refs, marked], sort_keys=True)

    @property
    def draft(self):
        return self._draft if self._draft_key is not None and self._draft_key == self.review_key() else ''

    def notify(self):
        for listener in tuple(self.listeners):
            try:
                listener()
            except Exception:
                _LOGGER.exception('MFR: atualização do campo de revisão falhou')

    def clear(self):
        self._draft, self._draft_key, self._draft_user = '', None, None
        self.notify()

    def invalidate_draft(self):
        if self._draft_key is not None and self._draft_key != self.review_key():
            self.clear()

    async def set_draft(self, value, context, *, expected_target=None):
        await self.authorize(context, identified=True)
        key = self.review_key()
        if self.lock.locked() or key is None or (expected_target is not None and key != expected_target) or not isinstance(value, str) or len(value) > 32:
            raise HomeAssistantError('Não há revisão disponível ou confirmação inválida.')
        self._draft, self._draft_key, self._draft_user = value, key, context.user_id
        self.notify()

    async def review(self, context):
        await self.authorize(context, identified=True)
        if self.lock.locked():
            raise HomeAssistantError('Controle de cadastro em andamento.')
        async with self.lock:
            key = self.review_key()
            if key is None or self._draft_key != key or self._draft_user != context.user_id or self._draft.strip() != 'REVISEI':
                await self.result('Liberação bloqueada: verifique fisicamente a credencial, aguarde fim da coleta e digite REVISEI. Não reenvie automaticamente.', context)
                return False
            refs = projection(self.data())
            self.clear()
            # Existing atomic Registry service validates exact references again.
            await acknowledge(self.hass, self.ctx, DOMAIN, {'confirmation': 'REVISEI', 'references': refs},
                              self.persist, guard=lambda: self.review_key() == key)
            await self.result('Revisão presencial registrada. Nova coleta liberada; nenhum Zigbee enviado.', context)
            return True

    async def close(self):
        self.closed = True
        self.clear()
        async with self.lock:
            pass
