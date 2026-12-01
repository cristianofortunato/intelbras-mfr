"""Verified local Digital/PIN enrollment preference."""
from __future__ import annotations

import asyncio
import logging
from homeassistant.exceptions import HomeAssistantError

_LOGGER = logging.getLogger(__name__)
LEGACY = 'input_select.mfr_cadastro_modalidade'
MODES = ('Digital', 'PIN')


def valid_mode_storage(data):
    return isinstance(data, dict) and set(data) == {'mode'} and data['mode'] in MODES


class EnrollmentModeStorage:
    def __init__(self, hass, store, active):
        self.hass, self.store, self.active = hass, store, active
        self.values = None
        self.fault = False
        self._io = asyncio.Lock()
        self.listeners = set()
        self.writing = False

    async def load(self):
        try:
            data = await self.store.async_load()
            if data is not None and not valid_mode_storage(data):
                raise ValueError('Invalid enrollment mode snapshot')
            self.values = None if data is None else dict(data)
        except Exception:
            self.fault = True
            _LOGGER.exception('MFR: enrollment mode storage unavailable')

    def legacy_value(self):
        state = self.hass.states.get(LEGACY)
        value = state.state if state is not None else None
        return value if value in MODES else None

    def status(self):
        if not self.active():
            raise HomeAssistantError('Integração inativa.')
        legacy = self.legacy_value()
        return {
            'state': 'storage_error' if self.fault else 'native' if self.values is not None else 'not_migrated',
            'source': 'native' if self.mode is not None else 'unavailable',
            'values': dict(self.values) if self.values is not None else {},
            'legacy_values': {'mode': legacy},
            'matches_legacy': not self.fault and self.values is not None and self.values == {'mode': legacy},
            'invalid_legacy_fields': ['mode'] if legacy is None else [],
        }

    @property
    def mode(self):
        return self.values['mode'] if self.active() and not self.fault and not self.writing and self.values is not None else None

    def _notify(self):
        for listener in tuple(self.listeners):
            try:
                listener()
            except Exception:
                _LOGGER.exception('MFR: enrollment mode listener failed')

    async def set_mode(self, mode):
        if mode not in MODES:
            raise HomeAssistantError('Modalidade inválida.')
        async with self._io:
            if self.mode is None:
                raise HomeAssistantError('Armazenamento de modalidade indisponível.')
            if self.mode == mode:
                return
            self.writing = True
            self._notify()
            try:
                candidate = {'mode': mode}
                await self.store.async_save(candidate)
                self.values = candidate
            except (Exception, asyncio.CancelledError):
                self.fault = True
                _LOGGER.exception('MFR: enrollment mode write not verified')
                raise
            finally:
                self.writing = False
                self._notify()

    async def close(self):
        async with self._io:
            pass
