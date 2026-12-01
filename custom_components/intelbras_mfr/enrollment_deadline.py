"""Native, non-restored operational response deadlines.

Persistent pending/review flags remain authoritative; expiry only emits an
operation-correlated local event. No physical transmission or automatic retry.
"""
from __future__ import annotations

import re
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError

from .enrollment_transaction_engine import DURATIONS

EVENT = 'intelbras_mfr_enrollment_deadline'
RELOAD_EVENT = 'intelbras_mfr_enrollment_runtime_reloaded'


class EnrollmentDeadlines:
    def __init__(self, schedule, emit, active, on_expire=None):
        self._schedule = schedule
        self._emit = emit
        self._active = active
        self._on_expire = on_expire
        self._jobs = {}
        self._last_started = {}
        self._closed = False

    @property
    def available(self):
        return not self._closed and self._active()

    def state(self, kind):
        if not self.available or kind not in DURATIONS:
            return None
        return 'active' if kind in self._jobs else 'idle'

    def start(self, kind, operation_id):
        if (not self.available or kind not in DURATIONS or self._jobs
                or not isinstance(operation_id, str) or not re.fullmatch(r'[a-f0-9]{32}', operation_id)
                or self._last_started.get(kind) == operation_id):
            raise HomeAssistantError('Prazo de cadastro indisponível ou já iniciado')
        token = object()
        self._jobs[kind] = (operation_id, token, None)

        @callback
        def expire(_now):
            current = self._jobs.get(kind)
            if self.available and current is not None and current[1] is token:
                self._jobs.pop(kind)
                if self._on_expire is not None:
                    self._on_expire(kind, operation_id)
                self._emit(EVENT, {'kind': kind, 'operation_id': operation_id})

        try:
            remove = self._schedule(DURATIONS[kind], expire)
            self._jobs[kind] = (operation_id, token, remove)
            self._last_started[kind] = operation_id
        except BaseException:
            self._jobs.pop(kind, None)
            raise

    def matches_or_idle(self, kind, operation_id):
        if not self.available or kind not in DURATIONS:
            return False
        current = self._jobs.get(kind)
        return current is None or current[0] == operation_id

    def cancel(self, kind, operation_id=None):
        if not self.available or kind not in DURATIONS:
            raise HomeAssistantError('Prazo de cadastro indisponível')
        current = self._jobs.get(kind)
        if current is None:
            return
        if operation_id is not None and current[0] != operation_id:
            raise HomeAssistantError('Prazo pertence a outra operação de cadastro')
        self._jobs.pop(kind)
        if current[2] is not None:
            current[2]()

    def close(self):
        self._closed = True
        jobs, self._jobs = self._jobs, {}
        for _, _, remove in jobs.values():
            if remove is not None:
                remove()
