"""Transient presentation state; never gates a physical transaction."""
from __future__ import annotations

import logging

from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError

_LOGGER = logging.getLogger(__name__)
DURATIONS = {'profile': 240, 'credential': 90}


class EnrollmentFeedback:
    """Own two non-restored feedback windows and the displayed RX36 credential ID.

    All methods run synchronously on HA's event loop. A stale expiry callback
    cannot close a restarted window, even if cancellation was too late.
    """
    def __init__(self, schedule, active):
        self._schedule = schedule
        self._active = active
        self._handles = {}
        self._tokens = {}
        self._credential_id = 0
        self._closed = False
        self.listeners = set()

    @property
    def available(self):
        return not self._closed and self._active()

    def snapshot(self):
        return {'profile': 'active' if 'profile' in self._tokens else 'idle',
                'credential': 'active' if 'credential' in self._tokens else 'idle',
                'last_credential_id': self._credential_id}

    def _notify(self):
        for listener in tuple(self.listeners):
            try:
                listener()
            except Exception:
                _LOGGER.exception('MFR: enrollment feedback listener failed')

    def _cancel(self, kind):
        self._tokens.pop(kind, None)
        remove = self._handles.pop(kind, None)
        if remove is not None:
            remove()

    def start(self, kind):
        if not self.available or kind not in DURATIONS:
            raise HomeAssistantError('Feedback de cadastro indisponível ou inválido')
        self._cancel(kind)
        token = object()
        self._tokens[kind] = token

        @callback
        def expire(_now):
            if self.available and self._tokens.get(kind) is token:
                self._tokens.pop(kind, None)
                self._handles.pop(kind, None)
                self._notify()

        try:
            self._handles[kind] = self._schedule(DURATIONS[kind], expire)
        except Exception:
            self._tokens.pop(kind, None)
            self._notify()
            raise
        self._notify()

    def reset_credential(self):
        if not self.available:
            raise HomeAssistantError('Feedback de cadastro indisponível')
        self._cancel('credential')
        self._credential_id = 0
        self._notify()

    def set_credential(self, value):
        if not self.available or type(value) is not int or not 1 <= value <= 65535:
            raise HomeAssistantError('Identificador de feedback inválido ou indisponível')
        self._credential_id = value
        self._notify()

    def close(self):
        self._closed = True
        for kind in DURATIONS:
            self._cancel(kind)
        self._credential_id = 0
        self._notify()
        self.listeners.clear()
