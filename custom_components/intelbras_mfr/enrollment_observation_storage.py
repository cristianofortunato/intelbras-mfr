"""Verified enrollment observation storage. No radio writes."""
import asyncio
import logging
import re

from homeassistant.exceptions import HomeAssistantError

_LOGGER = logging.getLogger(__name__)
COUNTERS = {'progress': 'input_number.mfr_cadastro_progresso'}
TEXT = {
    'status': 'input_text.mfr_cadastro_status',
    'diagnostic': 'input_text.mfr_cadastro_diagnostico',
    'last_key': 'input_text.mfr_cadastro_ultima_chave',
}
LEGACY = {**COUNTERS, **TEXT}
LIMIT = 5


def valid_value(key, value):
    if key in COUNTERS:
        return type(value) is int and 0 <= value <= LIMIT
    return (key in TEXT and type(value) is str and len(value) <= 255
            and value not in ('unknown', 'unavailable'))


def parse_legacy(key, value):
    if key in COUNTERS:
        # HA input_number states commonly contain a trailing '.0'. Never
        # round a fractional value, coerce unknown to zero, or clamp it.
        if not isinstance(value, str) or not re.fullmatch(r'[0-9]{1,8}(?:\.0+)?', value):
            return None
        value = int(value.split('.', 1)[0])
    return value if valid_value(key, value) else None


def valid_enrollment_observation_snapshot(data):
    return type(data) is dict and set(data) == set(LEGACY) and all(
        valid_value(key, value) for key, value in data.items())


def valid_enrollment_observation_file(data):
    return valid_enrollment_observation_snapshot(data) or (
        type(data) is dict and set(data) == {'native', 'values'}
        and data['native'] is True and valid_enrollment_observation_snapshot(data['values']))


class EnrollmentObservationStorage:
    """Serialize updates to one verified snapshot; imports cannot replace authoritative native values."""

    def __init__(self, hass, store, active):
        self.hass, self.store, self.active = hass, store, active
        self.values = None
        self.fault = False
        self.native = False
        self.cutover_error = False
        self.listeners = set()
        self._io = asyncio.Lock()

    async def load(self):
        try:
            values = await self.store.async_load()
            if values is not None and not valid_enrollment_observation_file(values):
                raise ValueError('Invalid enrollment observation snapshot')
            self.native = values is not None and values.get("native") is True
            self.values = None if values is None else dict(values["values"] if self.native else values)
        except Exception:
            self.fault = True
            _LOGGER.exception('MFR: staged enrollment observation storage unavailable')

    def legacy_values(self):
        values = {}
        # No await: collect all four states in the same event-loop turn.
        for key, entity in LEGACY.items():
            state = self.hass.states.get(entity)
            values[key] = parse_legacy(key, state.state if state is not None else None)
        return values

    def status(self):
        if not self.active():
            raise HomeAssistantError('Integração inativa.')
        legacy = self.legacy_values()
        return {
            'state': 'storage_error' if self.fault else 'legacy_invalid' if self.cutover_error else 'native' if self.native else 'staged' if self.values is not None else 'legacy',
            'source': 'native' if self.native else 'legacy',
            'values': dict(self.values) if self.values is not None else {},
            'legacy_values': legacy,
            'matches_legacy': not self.fault and self.values is not None and self.values == legacy,
            'invalid_legacy_fields': [key for key, value in legacy.items() if value is None],
        }

    def notify(self):
        for listener in tuple(self.listeners):
            try:
                listener()
            except Exception:
                _LOGGER.exception('MFR: enrollment observation listener failed')

    async def update(self, changes, *, dedup_key=None, guard=None):
        # Monitor preparation and RX observation share the same writer. A
        # staged snapshot is never used instead of current legacy values.
        async with self._io:
            if not self.active() or self.fault or self.values is None:
                raise HomeAssistantError('Armazenamento de acompanhamento indisponível.')
            if guard is not None and not guard():
                raise HomeAssistantError('O contexto do acompanhamento mudou.')
            values = dict(self.values) if self.native else self.legacy_values()
            if not valid_enrollment_observation_snapshot(values):
                self.cutover_error = True
                self.notify()
                raise HomeAssistantError('Campos legados do acompanhamento inválidos.')
            if (type(changes) is not dict or not changes or
                    not all(valid_value(k, v) for k, v in changes.items())):
                raise HomeAssistantError('Dados de acompanhamento inválidos.')
            if dedup_key is not None:
                if type(dedup_key) is not str or not dedup_key or len(dedup_key) > 255 or set(changes) != {'progress', 'status', 'diagnostic'}:
                    raise HomeAssistantError('Dados RX36 inválidos.')
                if values['last_key'] == dedup_key:
                    return False
                changes = {**changes, 'last_key': dedup_key}
            values.update(changes)
            try:
                if not self.native or values != self.values:
                    await self.store.async_save({'native': True, 'values': values})
            except (Exception, asyncio.CancelledError):
                self.fault = True
                self.notify()
                _LOGGER.exception('MFR: enrollment observation commit failed')
                raise
            self.values, self.native = values, True
            self.cutover_error = False
            self.notify()
            return self.active() and (guard is None or guard())

    async def close(self):
        async with self._io:
            pass
