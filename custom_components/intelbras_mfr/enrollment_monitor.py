"""Local enrollment preparation and observation stop.

The physical transaction, timers and RX handling are native.
Never publish MQTT from this module.
"""
from __future__ import annotations

import asyncio
from datetime import datetime
from uuid import uuid4
import logging

_LOGGER = logging.getLogger(__name__)
from homeassistant.exceptions import HomeAssistantError
from .selection import NativeSelectionEvents

DOMAIN = 'intelbras_mfr'
OPERATIONS = ('prepare_enrollment_monitor', 'stop_enrollment_monitor')
PENDING = 'enrollment_credential_pending'




class EnrollmentMonitor:
    def __init__(self, hass, ctx):
        self.hass, self.ctx = hass, ctx
        self.selection = ctx['selection_events']
        self.lock = asyncio.Lock()
        self._prepared = None
        self._grant = None
        self._grant_issued = False
        self.listeners = set()

    def snapshot(self):
        if not self.active() or self._prepared is None:
            return {'monitoring': False, 'user_id': 0, 'method': '', 'prepared_at': 0, 'generation': -1, 'token': ''}
        return {'monitoring': True, **self._prepared}

    def _set_preparation(self, value):
        self._prepared = value
        self._grant = None
        self._grant_issued = False
        for listener in tuple(self.listeners):
            try:
                listener()
            except Exception:
                _LOGGER.exception('MFR: preparation listener failed')

    async def authorize(self, context):
        if context is None or not self.active():
            raise HomeAssistantError('Integração indisponível.')
        if context.user_id is not None:
            user = await self.hass.auth.async_get_user(context.user_id)
            if user is None or not user.is_active or not user.is_admin:
                raise HomeAssistantError('A ação exige administrador ativo.')
        if not self.active():
            raise HomeAssistantError('Integração indisponível.')

    async def record(self, observation, data, key, token, terminal, *, expected=None):
        # Serialize RX observation against preparation/reset. The token is local
        # to the monitoring session; never use it as physical confirmation.
        async with self.lock:
            def guard():
                snap = self.snapshot()
                return (self.active() and (expected is None or snap == expected)
                        and (key is None or (snap['monitoring'] and snap['token'] == token)))
            updated = await observation.update(data, dedup_key=key, guard=guard)
            if updated and key is not None and terminal and guard():
                self._set_preparation(None)
            return updated

    def active(self):
        return self.hass.data.get(DOMAIN) is self.ctx and self.hass.is_running

    def state(self, entity):
        if entity in ('input_boolean.mfr_v43_remocao_pendente', 'input_boolean.mfr_v43_remocao_tentada'):
            removal = self.ctx.get('credential_removal')
            user_removal = self.ctx.get('user_removal')
            policy_edit = self.ctx.get('policy_edit')
            return 'off' if (removal is not None and removal.interlock()
                             and (user_removal is None or user_removal.interlock())
                             and (policy_edit is None or policy_edit.interlock())) else 'on'
        if entity == PENDING:
            from .enrollment_transaction import runtime_flag
            return runtime_flag(self.hass, self.ctx, 'pending')
        return None

    def require_idle(self):
        if not self.active() or self.state(PENDING) != 'off':
            raise HomeAssistantError('Cadastro pendente ou estado indisponível. Não altere o acompanhamento.')

    def _fresh(self, snap):
        return snap['monitoring'] and 0 <= datetime.now().timestamp() - snap['prepared_at'] <= 180

    def _matches_target(self, snap, target):
        return (target is not None and self._fresh(snap)
                and (snap['user_id'], snap['generation'], snap['method']) ==
                (target[0], target[1], 'bio' if target[3] == 'Digital' else 'pin'))

    async def grant(self, context, preparation_token, confirmation):
        await self.authorize(context)
        async with self.lock:
            self.require_idle()
            snap = self.snapshot()
            if (confirmation != 'CADASTRAR' or not preparation_token
                    or preparation_token != snap['token'] or self._grant_issued):
                raise HomeAssistantError('Autorização presencial recusada; prepare novamente.')
            target = await self.target()
            self.require_idle()
            if self.snapshot() != snap or not self._matches_target(snap, target):
                raise HomeAssistantError('Preparação expirada ou alvo alterado.')
            token = uuid4().hex
            self._grant = (token, preparation_token, context.user_id, target)
            self._grant_issued = True
            return {'authorization_token': token}

    async def consume(self, context, authorization_token, preparation_token):
        await self.authorize(context)
        async with self.lock:
            grant = self._grant
            if (not authorization_token or grant is None or grant[0] != authorization_token
                    or grant[2] != context.user_id):
                return {'authorized': False}
            # Burn the one-shot grant even if the target is stale. Never restore it.
            self._grant = None
            snap = self.snapshot()
            if self.state(PENDING) != 'off' or grant[1] != preparation_token or snap['token'] != preparation_token:
                return {'authorized': False}
            target = await self.target()
            return {'authorized': bool(self.active() and self.state(PENDING) == 'off'
                                       and self.snapshot() == snap and target == grant[3]
                                       and self._matches_target(snap, target))}

    async def revoke(self, context, authorization_token):
        await self.authorize(context)
        async with self.lock:
            if self._grant and self._grant[0] == authorization_token and self._grant[2] == context.user_id:
                self._grant = None

    async def observe(self, **changes):
        self.require_idle()
        updated = await self.ctx['enrollment_observation_storage'].update(
            changes, guard=lambda: self.active() and self.state(PENDING) == 'off')
        if not updated:
            raise HomeAssistantError('O contexto do acompanhamento mudou.')
        self.require_idle()

    async def set_mode(self, mode, context, *, expected=None):
        await self.authorize(context)
        async with self.lock:
            self.require_idle()
            storage = self.ctx['enrollment_mode_storage']
            if mode not in ('Digital', 'PIN') or storage.mode is None:
                raise HomeAssistantError('Modalidade inválida ou indisponível.')
            if expected is not None and storage.mode != expected:
                raise HomeAssistantError('Modalidade alterada. Recarregue antes de escolher novamente.')
            if storage.mode != mode:
                # Revoke preparation/grant before a potentially yielding write.
                self._set_preparation(None)
                await storage.set_mode(mode)
            self.require_idle()

    async def target(self):
        selection = await self.selection.read_selection()
        snap = self.selection.p.snapshot()
        owner = NativeSelectionEvents._owner(snap[0], selection.get('user'), snap[1]) if snap else None
        mode = self.ctx['enrollment_mode_storage'].mode
        if (owner is None or owner.get('status') != 'confirmed' or type(owner.get('id')) is not int
                or not 1 <= owner['id'] <= 65535 or mode not in ('Digital', 'PIN')):
            return None
        return (owner['id'], snap[1], selection['user'], mode)

    async def run(self, operation, context):
        await self.authorize(context)
        if not self.active() or operation not in OPERATIONS or self.lock.locked():
            raise HomeAssistantError('Acompanhamento indisponível ou em andamento.')
        async with self.lock:
            self.require_idle()
            if operation == 'stop_enrollment_monitor':
                self._set_preparation(None)
                await self.observe(status='Acompanhamento local encerrado; nenhum comando de cancelamento enviado à fechadura.')
                return
            self._set_preparation(None)
            # Publish the monitor flag only after every preparation field is ready.
            target = await self.target()
            if target is None:
                await self.observe(diagnostic='Selecione usuário confirmado e modalidade válida. Nenhuma ação física foi solicitada.')
                return
            uid, generation, option, mode = target
            await self.observe(progress=0, last_key=' ',
                               status=f'Preparado para observar {mode} do usuário #{uid}. Nenhum comando enviado à fechadura.',
                               diagnostic='Aguardando o início do cadastro.')
            if await self.target() != target:
                raise HomeAssistantError('A pessoa, modalidade ou autorização mudou durante a preparação.')
            self.require_idle()
            self._set_preparation({'user_id': uid, 'method': 'bio' if mode == 'Digital' else 'pin',
                                   'generation': generation, 'prepared_at': int(datetime.now().timestamp()),
                                   'token': uuid4().hex})
