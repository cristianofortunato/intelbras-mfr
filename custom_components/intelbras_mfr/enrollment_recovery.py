"""Native timeout/restart recovery. No MQTT calls or automatic retransmission."""
from __future__ import annotations

import asyncio
import logging
import time

from .const import DOMAIN
from .enrollment_confirmation import committed_registry
from .enrollment_pending import KEY, REVIEW, KINDS, pending, _current, _verified
from .enrollment_references import projection
from .enrollment_outcome import KEY as OUTCOME, profile_failure

_LOGGER = logging.getLogger(__name__)
RECOVERY_DELAY = {'credential': 8, 'profile': 10}
MESSAGES = {
    ('profile', 'timeout'): ('profile_result', 'Sem confirmação da criação pela fechadura. O perfil continua somente como rascunho local. Não repita o cadastro antes de verificar se o perfil chegou a ser criado fisicamente. Nenhuma coleta foi iniciada.'),
    ('profile', 'restart'): ('profile_result', 'REINICIO durante criação de pessoa. Nao repetir; o perfil pode existir fisicamente. Rascunho local preservado; revisar antes de liberar.'),
    ('credential', 'timeout'): ('enrollment_physical_result', 'TEMPO ESGOTADO: sem confirmação da fechadura. Novo cadastro bloqueado. Verifique na fechadura se surgiu credencial antes de liberar manualmente.'),
    ('credential', 'restart'): ('enrollment_physical_result', 'REINICIO durante coleta: resultado fisico desconhecido. Novo cadastro bloqueado ate verificacao presencial e liberacao manual.'),
}


class EnrollmentRecovery:
    def __init__(self, hass, ctx, persist, schedule, spawn):
        self.hass = hass
        self.ctx = ctx
        self.persist = persist
        self.schedule = schedule
        self.spawn = spawn
        self.closed = False
        self.jobs = []
        self.tasks = set()

    @property
    def available(self):
        return not self.closed and self.hass.data.get(DOMAIN) is self.ctx

    def _launch(self, fn, *args):
        if not self.available:
            return
        task = self.spawn(fn(*args))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    def expired(self, kind, nonce):
        # Called only by the token-checked native scheduler, not a bus listener.
        self._launch(self.recover, kind, nonce, 'timeout')

    def startup(self):
        self._launch(self._schedule_restart)

    async def _schedule_restart(self):
        async with self.ctx['lock']:
            if not self.available or not self.hass.is_running:
                return
            data = committed_registry(self.ctx['registry'], self.ctx['persistence'])
            for kind in KINDS:
                if pending(data, kind) is not True:
                    continue
                nonce = projection(data)[kind]['operation_id']
                def callback(_now, kind=kind, nonce=nonce):
                    self._launch(self.recover, kind, nonce, 'restart')
                self.jobs.append(self.schedule(RECOVERY_DELAY[kind], callback))

    async def recover(self, kind, nonce, reason):
        if (kind, reason) not in MESSAGES:
            return False
        try:
            async with self.ctx['lock']:
                if not self.available or not self.hass.is_running:
                    return False
                data = _verified(self.hass, self.ctx, DOMAIN)
                if (pending(data, kind) is not True
                        or projection(data).get(kind, {}).get('operation_id') != nonce
                        or self.ctx['enrollment_deadlines'].state(kind) != 'idle'):
                    return False
                op = _current(data, kind, nonce)
                # Preserve the other operation and cancel latch. A review and
                # clearing pending are indivisible in the verified Registry.
                live = self.ctx['registry'].operation_for_id(nonce)
                live[REVIEW] = True
                if kind == 'credential':
                    live[OUTCOME] = reason
                live[KEY] = False
                await self.persist()
                committed = _verified(self.hass, self.ctx, DOMAIN)
                checked = _current(committed, kind, nonce)
                if checked[KEY] or not checked[REVIEW] or (kind == 'credential' and checked.get(OUTCOME) != reason):
                    raise RuntimeError('Recuperação não verificada em disco')
                # Presentation remains best effort, never affects the interlock.
                try:
                    results = self.ctx.get('administrative_results')
                    feedback = self.ctx.get('enrollment_feedback')
                    if self.available and results is not None:
                        key, message = MESSAGES[kind, reason]
                        if kind == 'credential' and reason == 'timeout':
                            warning = profile_failure(committed, self.ctx['router'].snapshot().get('ieee_address'), reason, time.time())
                            if warning and await results.set_result('profile_result', warning):
                                if feedback is not None and feedback.available:
                                    feedback.start('profile')
                        await results.set_result(key, message)
                        if reason == 'timeout' and feedback is not None and feedback.available:
                            feedback.start(kind)
                except Exception:
                    _LOGGER.exception('MFR: feedback de recuperação indisponível')
                return True
        except Exception:
            _LOGGER.exception('MFR: recuperação de cadastro não verificada; não repita a operação')
            return False

    async def close(self):
        self.closed = True
        for remove in self.jobs:
            remove()
        self.jobs.clear()
        # Do not cancel a disk commit in flight. Drain before context removal.
        if self.tasks:
            await asyncio.gather(*tuple(self.tasks), return_exceptions=True)
