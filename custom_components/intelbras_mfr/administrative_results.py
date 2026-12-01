"""Native storage of display-only administrative results. No transaction or radio writes."""
import asyncio
import logging

from homeassistant.exceptions import HomeAssistantError

_LOGGER = logging.getLogger(__name__)
# Only display/audit results; never use this store for transaction gates.
LEGACY = {
    'clock_result': 'input_text.mfr_v471_clock_resultado',
    'policy_result': 'input_text.mfr_v47_resultado',
    'reconciliation_result': 'input_text.mfr_reconciliacao_local_resultado_v40',
    'profile_result': 'input_text.mfr_perfil_criacao_resultado_v38',
    'enrollment_registry_result': 'input_text.mfr_cadastro_registry_resultado_v37',
    'enrollment_repair_result': 'input_text.mfr_cadastro_reparo_resultado_v37',
    'enrollment_preflight_result': 'input_text.mfr_cadastro_preflight',
    'local_operation_result': 'input_text.mfr_ui_ultima_operacao',
    'test_profile_removal_result': 'input_text.mfr_exclusao_resultado_v39',
    'user_removal_result': 'input_text.mfr_v42_resultado',
}


EXTRA = ('enrollment_physical_result', 'credential_removal_result')
RETIRED_KEYS = frozenset(('reconciliation_result', 'enrollment_repair_result',
                          'enrollment_preflight_result', 'local_operation_result',
                          'test_profile_removal_result'))
RESULT_KEYS = tuple(k for k in (*LEGACY, *EXTRA) if k not in RETIRED_KEYS)
REQUIRED_KEYS = set(LEGACY) - RETIRED_KEYS

def valid_value(key, value):
    return (key in (*RESULT_KEYS, *RETIRED_KEYS) and type(value) is str and len(value) <= 255
            and value not in ('unknown', 'unavailable'))


def valid_result_storage(data):
    return type(data) is dict and REQUIRED_KEYS <= set(data) <= set(RESULT_KEYS) | RETIRED_KEYS and all(
        valid_value(key, value) for key, value in data.items())


class AdministrativeResultStorage:
    """Native verified results; never participate in transaction decisions."""
    def __init__(self, hass, store, active):
        self.hass, self.store, self.active = hass, store, active
        self.values = None
        self.fault = False
        self._io = asyncio.Lock()
        self.listeners = set()

    async def load(self):
        try:
            values = await self.store.async_load()
            if values is not None and not valid_result_storage(values):
                raise ValueError('Invalid administrative result snapshot')
            self.values = None if values is None else dict(values)
        except Exception:
            self.fault = True
            _LOGGER.exception('MFR: administrative result storage unavailable')

    def legacy_values(self):
        values = {}
        for key, entity in LEGACY.items():
            state = self.hass.states.get(entity)
            value = state.state if state is not None else None
            values[key] = value if valid_value(key, value) else None
        return values

    def status(self):
        if not self.active():
            raise HomeAssistantError('Integração inativa.')
        legacy = self.legacy_values()
        return {
            'state': 'storage_error' if self.fault else 'native' if self.values is not None else 'not_configured',
            'source': 'native_cached' if self.fault and self.values is not None else 'native' if self.values is not None else 'unconfigured',
            'values': dict(self.values) if self.values is not None else {},
            'legacy_values': legacy,
            'matches_legacy': not self.fault and self.values is not None and all(self.values.get(k) == v for k, v in legacy.items()),
            'invalid_legacy_fields': [key for key, value in legacy.items() if value is None],
        }

    def notify(self):
        for listener in tuple(self.listeners):
            try:
                listener()
            except Exception:
                _LOGGER.exception('MFR: administrative result listener failed')

    async def set_result(self, key, value):
        # Informational only: a storage failure must not abort a physical workflow.
        # Never replace the last verified snapshot or silently initialize missing data.
        async with self._io:
            if not self.active() or self.fault or self.values is None:
                _LOGGER.warning('MFR: administrative result not recorded (storage unavailable): %s', key)
                return False
            if key not in RESULT_KEYS or not valid_value(key, value):
                _LOGGER.warning('MFR: invalid administrative result: %s', key)
                return False
            if self.values.get(key) == value:
                return True
            values = {**self.values, key: value}
            try:
                await self.store.async_save(values)
            except asyncio.CancelledError:
                self.fault = True
                self.notify()
                raise
            except Exception:
                self.fault = True
                self.notify()
                _LOGGER.exception('MFR: administrative result write failed; last verified snapshot retained')
                return False
            self.values = values
            self.notify()
            return True

    async def close(self):
        async with self._io:
            pass
