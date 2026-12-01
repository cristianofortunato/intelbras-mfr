"""Validated, passive telemetry from the discovered Zigbee2MQTT lock.

The registry does not poll the physical lock. Values originate only from
published device-state MQTT snapshots. Invalid/absent fields are not evidence.
"""
from __future__ import annotations

import math
from typing import Any


def sanitize_telemetry(payload: dict[str, Any]) -> dict[str, int | float | str]:
    """Take only reported, type-checked values. No optimistic defaults."""
    if not isinstance(payload, dict):
        return {}
    valid: dict[str, int | float | str] = {}
    numeric = {
        "battery": (0, 100),
        "linkquality": (0, 255),
        "mfr_last_message_rssi": (-128, 0),
        "mfr_volume_reported": (0, 5),
    }
    for key, (minimum, maximum) in numeric.items():
        value = payload.get(key)
        if (isinstance(value, (int, float)) and not isinstance(value, bool)
                and math.isfinite(value) and minimum <= value <= maximum):
            if key == "mfr_volume_reported" and not float(value).is_integer():
                continue
            valid[key] = int(value) if float(value).is_integer() else float(value)
    return valid
