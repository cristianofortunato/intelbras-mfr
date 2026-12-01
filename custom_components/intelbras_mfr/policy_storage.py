"""Native persistent CD/CE drafts. No transaction or radio writes."""
import asyncio
import logging
from datetime import date, time

from homeassistant.exceptions import HomeAssistantError

_LOGGER = logging.getLogger(__name__)
DAYS = ('seg', 'ter', 'qua', 'qui', 'sex', 'sab', 'dom')
LEGACY = {
    'cd_start_date': 'input_datetime.mfr_cd_data_inicio',
    'cd_end_date': 'input_datetime.mfr_cd_data_fim',
    'ce_start_date': 'input_datetime.mfr_v47_data_inicio',
    'ce_end_date': 'input_datetime.mfr_v47_data_fim',
    'ce_start_time': 'input_datetime.mfr_v47_horario_inicio',
    'ce_end_time': 'input_datetime.mfr_v47_horario_fim',
    **{f'ce_{day}': f'input_boolean.mfr_v471_{day}' for day in DAYS},
}


def valid_value(key, value):
    if key in {f'ce_{day}' for day in DAYS}:
        return type(value) is bool
    if key not in LEGACY or not isinstance(value, str):
        return False
    try:
        if key.endswith('_date'):
            return date.fromisoformat(value).isoformat() == value
        parsed = time.fromisoformat(value)
        return parsed.tzinfo is None and parsed.microsecond == 0 and parsed.isoformat() == value
    except ValueError:
        return False


def valid_policy_storage(data):
    return isinstance(data, dict) and set(data) == set(LEGACY) and all(
        valid_value(key, value) for key, value in data.items())


class PolicyStorage:
    """Use only the previously verified snapshot; fail closed if unavailable."""
    def __init__(self, hass, store, active):
        self.hass, self.store, self.active = hass, store, active
        self.values = None
        self.fault = False
        self._io = asyncio.Lock()
        self.listeners = set()

    async def load(self):
        try:
            values = await self.store.async_load()
            if values is not None and not valid_policy_storage(values):
                raise ValueError('Invalid policy snapshot')
            self.values = None if values is None else dict(values)
        except Exception:
            self.fault = True
            _LOGGER.exception('MFR: policy draft storage unavailable')

    def legacy_values(self):
        values = {}
        for key, entity in LEGACY.items():
            state = self.hass.states.get(entity)
            value = state.state if state is not None else None
            if entity.startswith('input_boolean.'):
                value = {'on': True, 'off': False}.get(value)
            values[key] = value if valid_value(key, value) else None
        return values

    def status(self):
        if not self.active():
            raise HomeAssistantError('Integração inativa.')
        legacy = self.legacy_values()
        return {
            'state': 'storage_error' if self.fault else 'native' if self.values is not None else 'not_migrated',
            'source': 'native' if self.ready() else 'unavailable',
            'values': dict(self.values) if self.values is not None else {},
            'legacy_values': legacy,
            'matches_legacy': not self.fault and self.values is not None and self.values == legacy,
            'invalid_legacy_fields': [key for key, value in legacy.items() if value is None],
        }

    def ready(self):
        return self.active() and not self.fault and self.values is not None

    def _notify(self):
        for listener in tuple(self.listeners):
            try:
                listener()
            except Exception:
                _LOGGER.exception('MFR: policy draft listener failed')

    async def update(self, key, value):
        async with self._io:
            if not self.ready() or not valid_value(key, value):
                raise HomeAssistantError('Campo persistente de política inválido ou indisponível.')
            await self._save_candidate({**self.values, key: value})

    async def _save_candidate(self, candidate, *, notify=True):
        """Persist one complete verified snapshot while holding the shared IO lock."""
        if not self._io.locked() or not self.ready() or not valid_policy_storage(candidate):
            raise HomeAssistantError('Rascunho persistente inválido ou indisponível.')
        if candidate == self.values:
            return
        try:
            await self.store.async_save(candidate)
        except (Exception, asyncio.CancelledError):
            self.fault = True
            self._notify()
            _LOGGER.exception('MFR: policy draft write not verified')
            raise
        self.values = candidate
        if notify:
            self._notify()

    async def close(self):
        # Drain in-flight persistence before replacing the runtime.
        async with self._io:
            pass
