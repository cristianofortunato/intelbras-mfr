"""Native local notification preferences; no radio or registry writes."""
from __future__ import annotations

import asyncio
import logging
import math
import json
from pathlib import Path

_LOGGER = logging.getLogger(__name__)

LEGACY = {
    "repeated_failures": "input_boolean.mfr_v46_notificar_falhas_acesso",
    "jammed": "input_boolean.mfr_alertas_jammed",
    "low_battery": "input_boolean.mfr_alertas_bateria_baixa",
    "battery_threshold": "input_number.mfr_alertas_bateria_limiar",
}
BY_ENTITY = {entity: key for key, entity in LEGACY.items()}
DEFAULTS = {"repeated_failures": False, "jammed": False, "low_battery": False, "battery_threshold": 20, "tamper": False}



def valid_value(key, value):
    if key == "battery_threshold":
        return type(value) in (int, float) and 20 <= value <= 50 and math.isfinite(value)
    return key in DEFAULTS and type(value) is bool


def parse_state(key, state):
    if key == "battery_threshold":
        try:
            value = float(state)
        except (TypeError, ValueError, OverflowError):
            return None
        return value if valid_value(key, value) else None
    return {"on": True, "off": False}.get(state)


def valid_snapshot(data):
    return (isinstance(data, dict) and set(data) in (set(LEGACY), set(DEFAULTS))
            and all(valid_value(key, value) for key, value in data.items()))


class VerifiedPreferenceStore:
    """Use HA's atomic writer, verify the actual file (Store may log write errors).

    Read the small isolated envelope directly in the executor, so a corrupt
    file is never mistaken for a first installation or automatically moved.
    """
    def __init__(self, hass, store, key, validator=valid_snapshot):
        self.hass = hass
        self.store = store
        self.key = key
        self.validator = validator
        self._loaded = False
        self._expected = None

    def _read(self):
        try:
            with Path(self.store.path).open("rb") as f:
                raw = f.read(16385)
        except FileNotFoundError:
            return None
        if len(raw) > 16384:
            raise ValueError("Alert preference file unexpectedly large")
        envelope = json.loads(raw)
        if (not isinstance(envelope, dict) or envelope.get("key") != self.key
                or type(envelope.get("version")) is not int or envelope["version"] != 1
                or type(envelope.get("minor_version", 1)) is not int
                or envelope.get("minor_version", 1) != 1
                or not self.validator(envelope.get("data"))):
            raise ValueError("Invalid alert preference storage envelope")
        return dict(envelope["data"])

    async def async_load(self):
        result = await self.hass.async_add_executor_job(self._read)
        self._expected = result
        self._loaded = True
        return dict(result) if result is not None else None

    async def async_save(self, values):
        if not self.validator(values):
            raise ValueError("Invalid storage snapshot")
        # Detect unexpected edits or corruption before overwriting a file.
        current = await self.hass.async_add_executor_job(self._read)
        if self._loaded and current != self._expected:
            raise OSError("Alert preference file changed outside this runtime")
        await self.store.async_save(dict(values))
        verified = await self.hass.async_add_executor_job(self._read)
        if verified != values:
            raise OSError("Alert preference write not verified on disk")
        self._expected = verified
        self._loaded = True


class AlertPreferences:
    """Maintain a verified preference snapshot. Failed writes disable edits and retain the last verified value; failed reads never initialize defaults."""

    def __init__(self, hass, store, active):
        self.hass = hass
        self.store = store
        self.active = active
        self.values = None
        self.fault = False
        self.listeners = set()
        self._io = asyncio.Lock()

    async def load(self):
        try:
            data = await self.store.async_load()
            if data is not None:
                if not valid_snapshot(data):
                    raise ValueError("Invalid alert preference snapshot")
                self.values = {**DEFAULTS, **data}
        except Exception:
            self.fault = True
            _LOGGER.exception("MFR: alert preference storage unavailable; native controls disabled")

    def legacy_value(self, key):
        state = self.hass.states.get(LEGACY[key])
        return parse_state(key, state.state if state is not None else None)

    def legacy_values(self):
        return {key: self.legacy_value(key) for key in LEGACY}

    @property
    def available(self):
        return self.active() and self.values is not None and not self.fault

    def read(self, entity):
        """Receive-only alerts use the last verified snapshot, even on write fault."""
        key = BY_ENTITY[entity]
        value = self.values[key] if self.values is not None else None
        if value is None:
            return None
        if key == "battery_threshold":
            return str(value)
        return "on" if value else "off"

    def status(self):
        legacy = self.legacy_values()
        return {
            "state": "storage_error" if self.fault else "native" if self.values is not None else "legacy",
            "source": ("native_cached" if self.fault else "native") if self.values is not None else "unconfigured",
            "values": dict(self.values) if self.values is not None else {},
            "legacy_values": legacy,
            "matches_legacy": self.values is not None and legacy == {key: self.values[key] for key in LEGACY},
        }

    def notify(self):
        for listener in tuple(self.listeners):
            try:
                listener()
            except Exception:
                _LOGGER.exception("MFR: alert preference status listener failed")

    async def _save(self, values):
        if not valid_snapshot(values):
            raise ValueError("Invalid preference values")
        try:
            await self.store.async_save(dict(values))
        except (Exception, asyncio.CancelledError):
            self.fault = True
            _LOGGER.exception("MFR: alert preference write failed; retaining last verified runtime snapshot")
            self.notify()
            raise
        self.values = dict(values)
        self.notify()

    async def set_value(self, key, value):
        async with self._io:
            if not self.available:
                raise ValueError("Native preferences unavailable")
            if not valid_value(key, value):
                raise ValueError("Invalid preference value")
            if self.values[key] != value:
                await self._save({**self.values, key: value})

    async def close(self):
        # Await any in-flight save before the runtime can be replaced.
        async with self._io:
            pass
