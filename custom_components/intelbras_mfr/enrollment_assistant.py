"""Native single-run enrollment orchestration and one-shot transmission."""
from __future__ import annotations

import asyncio
import logging
import json
import time

from homeassistant.exceptions import HomeAssistantError
from .internal_actions import async_call_action
from .const import DOMAIN
from .enrollment_confirmation import committed_registry
from .enrollment_pending import pending, latch, REVIEW, CANCEL
from .enrollment_references import projection, ready, exact_operation
from .enrollment_operation import ACTIVE, FIELD, valid_binding

_LOGGER = logging.getLogger(__name__)
SERVICE = 'start_enrollment_assistant'


class EnrollmentAssistant:
    def __init__(self, hass, ctx):
        self.hass, self.ctx = hass, ctx
        self.monitor = ctx['enrollment_monitor']
        self.lock = asyncio.Lock()
        self.closed = False

    @property
    def active(self):
        return not self.closed and self.monitor.active()

    def allowed(self, target, expected):
        if not self.active or target is None:
            return False
        uid, generation, option, mode = target
        data = committed_registry(self.ctx['registry'], self.ctx['persistence'])
        if (data is None or not ready(data) or data['generation'] != generation or not 1 <= uid <= 65535
                or any(op.get('state') in ACTIVE for op in data['operations'])
                or mode not in ('Digital', 'PIN')
                or any(pending(data, kind) is not False for kind in ('profile', 'credential'))
                or latch(data, REVIEW) is not False or latch(data, CANCEL) is not False
                or any(self.ctx['enrollment_deadlines'].state(k) != 'idle' for k in ('profile', 'credential'))
                or not self.ctx.get('allow_transmit')):
            return False
        owner = data['users'].get(str(uid), {})
        if (owner.get('state') != 'confirmed' or owner.get('generation') != generation
                or option != f'#{uid} · {owner.get("name")}'):
            return False
        if any(self.monitor.state(entity) != 'off' for entity in (
                'input_boolean.mfr_v43_remocao_pendente', 'input_boolean.mfr_v43_remocao_tentada')):
            return False
        router = self.ctx['router']
        return (router.ready and (not expected.get('expected_selection') or option == expected['expected_selection'])
                and (expected.get('expected_generation') is None or generation == expected['expected_generation'])
                and (expected.get('expected_profile_id') is None or owner.get('profile_id') == expected['expected_profile_id'])
                and (not expected.get('expected_modality') or mode == expected['expected_modality'])
                and (not expected.get('expected_ieee') or router.ieee == expected['expected_ieee'])
                and (not expected.get('expected_profile_operation') or
                     projection(data).get('profile', {}).get('operation_id') == expected['expected_profile_operation']))

    async def result(self, message, context):
        try:
            await async_call_action(self.hass, self.ctx, DOMAIN, 'set_administrative_result', {
                'key': 'enrollment_physical_result', 'value': message}, blocking=True, context=context)
        except Exception:
            _LOGGER.exception('MFR: resultado do assistente indisponível')

    async def run(self, context, expected):
        await self.monitor.authorize(context)
        if not self.active or self.lock.locked():
            raise HomeAssistantError('Assistente indisponível ou em andamento.')
        async with self.lock:
            target = await self.monitor.target()
            if not self.allowed(target, expected):
                await self.result('Cadastro não iniciado: escolha um usuário confirmado e uma modalidade, e aguarde a conclusão de qualquer solicitação anterior.', context)
                return False
            uid, generation, option, mode = target
            method = 'bio' if mode == 'Digital' else 'pin'
            from .capacity import limit_message
            data = committed_registry(self.ctx['registry'], self.ctx['persistence'])
            if data is None:
                raise HomeAssistantError('Cadastro indisponível.')
            capacity_error = limit_message(data, method)
            if capacity_error:
                raise HomeAssistantError(capacity_error)
            await self.monitor.run('prepare_enrollment_monitor', context)
            preparation = self.monitor.snapshot()
            if (not preparation['monitoring'] or preparation['user_id'] != uid
                    or preparation['generation'] != generation or preparation['method'] != method
                    or not self.allowed(target, expected) or await self.monitor.target() != target):
                await self.result('Cadastro não iniciado: preparação não confirmada. Nenhum comando solicitado.', context)
                return False
            grant = await self.monitor.grant(context, preparation['token'], 'CADASTRAR')
            token = grant['authorization_token']
            try:
                if (await self.monitor.target() != target or not self.allowed(target, expected)
                        or self.monitor.snapshot() != preparation):
                    await self.result('Cadastro não iniciado: alvo ou preparação alterados. Nenhum comando solicitado.', context)
                    return False
                return await self.transmit(context, target, expected, preparation, token)
            finally:
                await self.monitor.revoke(context, token)

    async def service(self, name, data, context, *, response=False):
        kwargs = {'blocking': True, 'context': context}
        if response:
            kwargs['return_response'] = True
        return await async_call_action(self.hass, self.ctx, DOMAIN, name, data, **kwargs)

    async def presentation(self, name, data, context):
        # Presentation failure must not bypass authorization or change RF state.
        try:
            await self.service(name, data, context)
        except Exception:
            _LOGGER.exception('MFR: apresentação de cadastro indisponível')

    async def arm_delay(self):
        await asyncio.sleep(1)

    def check_published(self, target, ticket, nonce):
        """Check the actual persisted operation immediately before each send."""
        uid, generation, option, mode = target
        method = 'bio' if mode == 'Digital' else 'pin'
        data = committed_registry(self.ctx['registry'], self.ctx['persistence'])
        if (not self.active or not self.ctx.get('allow_transmit') or data is None
                or data['generation'] != generation or pending(data, 'credential') is not True
                or pending(data, 'profile') is not False or latch(data, REVIEW) is not False
                or latch(data, CANCEL) is not False):
            raise HomeAssistantError('Cadastro alterado ou bloqueado; não repetir a solicitação.')
        op = exact_operation(data, 'credential', nonce)
        owner = data['users'].get(str(uid), {})
        deadlines = self.ctx['enrollment_deadlines']
        if (op is None or not valid_binding(op) or op['state'] != 'published'
                or projection(data).get('credential', {}).get('operation_id') != nonce
                or op['user_id'] != uid or op['generation'] != generation
                or op[FIELD]['method'] != method or op[FIELD]['ieee'] != ticket['ieee']
                or not op[FIELD]['started_at'] <= time.time() <= op[FIELD]['deadline']
                or owner.get('state') != 'confirmed' or owner.get('generation') != generation
                or option != f'#{uid} · {owner.get("name")}'
                or deadlines.state('credential') != 'active'
                or not deadlines.matches_or_idle('credential', nonce)
                or deadlines.state('profile') != 'idle'
                or any(self.monitor.state(entity) != 'off' for entity in (
                    'input_boolean.mfr_v43_remocao_pendente', 'input_boolean.mfr_v43_remocao_tentada'))):
            raise HomeAssistantError('Identidade ou prazo do cadastro alterado; nenhum novo envio.')
        try:
            self.ctx['router'].verify_ticket(ticket)
        except ValueError as ex:
            raise HomeAssistantError(str(ex)) from ex

    async def transmit(self, context, target, expected, preparation, token):
        # This is a private continuation of run(), under its single-run lock.
        # No independently callable service accepts an arbitrary user or payload.
        ticket = await self.service('transmission_check_v5026', {'for_transmission': True}, context, response=True)
        auth = await self.monitor.consume(context, token, preparation['token'])
        if (not auth['authorized'] or not self.allowed(target, expected)
                or self.monitor.snapshot() != preparation or not self.monitor._fresh(preparation)
                or await self.monitor.target() != target
                or (expected.get('expected_ieee') and ticket['ieee'] != expected['expected_ieee'])):
            await self.result('BLOQUEADO: preparação ou autorização de cadastro alterada. Nenhuma transmissão.', context)
            return False
        uid, generation, option, mode = target
        method = 'bio' if mode == 'Digital' else 'pin'
        await self.presentation('reset_enrollment_feedback', {}, context)
        await self.presentation('set_administrative_result', {'key': 'enrollment_registry_result', 'value': ' '}, context)
        # Recheck after the yielding presentation calls, before reserving.
        if (await self.monitor.target() != target or self.monitor.snapshot() != preparation
                or not self.monitor._fresh(preparation) or not self.allowed(target, expected)):
            await self.result('BLOQUEADO: alvo de cadastro alterado. Nenhuma transmissão.', context)
            return False
        try:
            self.ctx['router'].verify_ticket(ticket)
        except ValueError as ex:
            raise HomeAssistantError(str(ex)) from ex
        result = await self.service('operation_begin_v461', {'user_id': uid, 'operation': 'enroll_' + method}, context, response=True)
        nonce = result['operation_id']
        if (await self.monitor.target() != target or self.monitor.snapshot() != preparation
                or not self.monitor._fresh(preparation) or not self.active):
            raise HomeAssistantError('Alvo alterado após reserva; nenhuma transmissão. Revise a operação reservada.')
        # Persist the reservation and interlocks before allowing either MQTT send.
        await self.service('operation_publish_v461', {'operation_id': nonce, 'enrollment_method': method,
                           'enrollment_ieee': ticket['ieee']}, context)
        await self.service('start_enrollment_deadline', {'kind': 'credential', 'operation_id': nonce}, context)
        await self.result(f'Solicitação {method} para usuário #{uid} iniciada. Aguardando a confirmação da fechadura; ainda NÃO há comprovação de cadastro.', context)
        route = await self.service('transmission_check_v5026', {'expected': ticket, 'for_transmission': True}, context, response=True)
        self.check_published(target, ticket, nonce)
        await self.hass.services.async_call('mqtt', 'publish', {'topic': route['topic'], 'payload': '{"mfr_arm":1}',
                                            'retain': False}, blocking=True, context=context)
        await self.arm_delay()
        await self.service('transmission_check_v5026', {'expected': route, 'for_transmission': True}, context, response=True)
        self.check_published(target, ticket, nonce)
        command = {'operation': 'enrollBio' if method == 'bio' else 'enrollPin', 'user_id': uid, 'operation_id': nonce}
        await self.hass.services.async_call('mqtt', 'publish', {'topic': route['topic'],
            'payload': json.dumps({'mfr_txn_command': json.dumps(command)}), 'retain': False}, blocking=True, context=context)
        # MQTT acceptance is not physical success. RX36 and Registry own completion.
        return True

    async def close(self):
        self.closed = True
        async with self.lock:
            pass
