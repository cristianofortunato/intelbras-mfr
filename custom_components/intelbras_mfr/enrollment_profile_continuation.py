"""Continue a newly committed CD profile once, via the existing assistant.

The callback claims the pending operation under the Registry lock. Service
calls run outside that lock and are never replayed after a restart.
"""
from __future__ import annotations

import asyncio
import logging
import time

from .const import DOMAIN
from .internal_actions import INTERNAL_ACTIONS, async_call_action
from .enrollment_confirmation import normalize, registry_proof, committed_registry
from .enrollment_pending import KEY, REVIEW, CANCEL, pending, latch, _current, _verified, profile_confirmed
from .enrollment_references import projection, metadata

_LOGGER = logging.getLogger(__name__)
from .enrollment_assistant import SERVICE as SCRIPT


class ProfileContinuation:
    def __init__(self, hass, ctx, persist, spawn):
        self.hass, self.ctx, self.persist, self.spawn = hass, ctx, persist, spawn
        self.closed = False
        self.tasks = set()

    @property
    def available(self):
        return (not self.closed and self.hass.data.get(DOMAIN) is self.ctx
                and self.hass.is_running)

    async def claim(self, event, *, now=None):
        """Only called inside the real newly-applied, verified MQTT commit lock."""
        if not self.available or event.get('event') != 'user_created':
            return None
        data = _verified(self.hass, self.ctx, DOMAIN)
        if pending(data, 'profile') is not True:
            return None
        pair = normalize(self.hass.states, self.ctx['registry'], self.ctx['router'], event)
        if pair is None:
            return None
        tx, response = pair
        nonce = tx['operation_id']
        refs = projection(data)
        if refs.get('profile', {}).get('operation_id') != nonce:
            return None
        op = _current(data, 'profile', nonce)
        deadlines = self.ctx['enrollment_deadlines']
        # An expired or restored pending profile must never start a new RF command.
        if deadlines.state('profile') != 'active' or not deadlines.matches_or_idle('profile', nonce):
            return None
        now = time.time() if now is None else now
        start, at = tx['started_at'], response['observed_at']
        if not (0 <= now - start <= 60 and at >= start - 5 and -5 <= now - at <= 20):
            return None
        name = metadata(data, tx['ieee']).get('profile', {}).get('name')
        owner = data['users'].get(str(tx['user_id']), {})
        if (not name or owner.get('name') != name
                or not profile_confirmed(data, op)
                or not registry_proof(self.ctx['registry'], self.ctx['persistence'], tx, response)):
            # Leave the timer/pending in place for the existing recovery path.
            return None
        # Claim at most once by durably clearing the exact pending marker.
        # If saving fails, do not cancel the timer or launch the assistant.
        live = self.ctx['registry'].operation_for_id(nonce)
        live[KEY] = False
        await self.persist()
        saved = _verified(self.hass, self.ctx, DOMAIN)
        if pending(saved, 'profile') is not False:
            raise RuntimeError('Conclusão de perfil não verificada')
        deadlines.cancel('profile', nonce)
        return {**tx, 'name': name, 'credential_reference': refs.get('credential')}

    def launch(self, ticket):
        if ticket is None or not self.available:
            return
        task = self.spawn(self.run(ticket))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    def eligible(self, ticket):
        """Check the live verified operation and interlocks before each handoff."""
        if not self.available or not self.ctx.get('allow_transmit'):
            return False
        data = committed_registry(self.ctx['registry'], self.ctx['persistence'])
        if (data is None or data['generation'] != ticket['generation']
                or any(pending(data, kind) is not False for kind in ('profile', 'credential'))
                or latch(data, REVIEW) is not False or latch(data, CANCEL) is not False
                or any(self.ctx['enrollment_deadlines'].state(k) != 'idle' for k in ('profile', 'credential'))
                or not self.ctx['router'].ready or self.ctx['router'].ieee != ticket['ieee']
                or not 0 <= time.time() - ticket['started_at'] <= 60):
            return False
        refs = projection(data)
        if (refs.get('profile', {}).get('operation_id') != ticket['operation_id']
                or refs.get('credential') != ticket['credential_reference']):
            return False
        op = _current(data, 'profile', ticket['operation_id'])
        owner = data['users'].get(str(ticket['user_id']), {})
        return profile_confirmed(data, op) and owner.get('name') == ticket['name']

    async def call(self, name, data=None, response=False, domain=DOMAIN):
        if not self.available:
            raise RuntimeError('Integração em encerramento')
        if domain == DOMAIN and name in INTERNAL_ACTIONS:
            from homeassistant.core import Context
            return await async_call_action(self.hass, self.ctx, domain, name, data or {},
                blocking=True, context=Context(), return_response=response)
        return await self.hass.services.async_call(domain, name, data or {},
            blocking=True, return_response=response)

    async def run(self, ticket):
        name, uid = ticket['name'], ticket['user_id']
        mode = 'Digital' if ticket['method'] == 'bio' else 'PIN'
        option = f'#{uid} · {name}'
        invoked = False
        try:
            if not self.eligible(ticket):
                return False
            await self.call('refresh_users')
            selection = await self.call('select_administrative_user', {'option': option}, True)
            if not selection.get('selected') or not self.eligible(ticket):
                return False
            await self.call('set_enrollment_mode', {'option': mode})
            actual_mode = await self.call('read_enrollment_mode', response=True)
            actual_selection = await self.call('read_administrative_selection', response=True)
            if (actual_mode.get('mode') != mode or actual_selection.get('user') != option
                    or not self.eligible(ticket)):
                return False
            # Bind continuation to the expected route and profile.
            # Present the confirmed profile before the assistant can create a
            # new credential reference; never overwrite a fast commit later.
            async with self.ctx['lock']:
                if not self.eligible(ticket):
                    return False
                try:
                    results = self.ctx.get('administrative_results')
                    feedback = self.ctx.get('enrollment_feedback')
                    if results is not None:
                        await results.set_result('profile_result',
                            f'Perfil {name} confirmado pela fechadura. Iniciando assistente de {mode}.')
                    if feedback is not None and feedback.available:
                        feedback.start('profile')
                except Exception:
                    _LOGGER.exception('MFR: feedback de perfil indisponível')
            if not self.eligible(ticket):
                return False
            invoked = True
            await self.call(SCRIPT, {'expected_selection': option, 'expected_modality': mode,
                'expected_profile_operation': ticket['operation_id'], 'expected_ieee': ticket['ieee']})
            await self.call('clear_new_profile_draft', {'expected_name': name})
            return True
        except Exception:
            _LOGGER.exception('MFR: continuação de perfil interrompida; não retransmitir automaticamente')
            return False
        finally:
            # A fast credential commit may already have delivered final feedback.
            # Do not overwrite it. Never claim a successful physical enrollment.
            try:
                async with self.ctx['lock']:
                    if self.available:
                        data = committed_registry(self.ctx['registry'], self.ctx['persistence'])
                        refs = projection(data) if data is not None else {}
                        if (refs.get('profile', {}).get('operation_id') == ticket['operation_id']
                                and refs.get('credential') == ticket['credential_reference']):
                            results = self.ctx.get('administrative_results')
                            feedback = self.ctx.get('enrollment_feedback')
                            if results is not None:
                                message = (f'Perfil {name} confirmado. Assistente de {mode} chamado; consulte o resultado do cadastro.' if invoked else
                                    f'Perfil {name} confirmado. Coleta não iniciada; confira a seleção e inicie somente a credencial, sem recriar o perfil.')
                                await results.set_result('profile_result', message)
                            if feedback is not None and feedback.available:
                                feedback.start('profile')
            except Exception:
                _LOGGER.exception('MFR: feedback da continuação indisponível')

    async def close(self):
        self.closed = True
        if self.tasks:
            await asyncio.gather(*tuple(self.tasks), return_exceptions=True)
