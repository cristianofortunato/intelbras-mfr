"""Explicit IANA zone for local scheduling; no browser/host/Brazil fallback."""
from datetime import datetime, timezone
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def require_zone(value):
    if (not isinstance(value, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_+./-]{0,63}", value)
            or value in ("localtime", "posixrules") or value.startswith(("posix/", "right/"))):
        raise ValueError("Fuso horário do Home Assistant ausente ou inválido")
    try:
        return ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
        raise ValueError("Fuso horário IANA inválido") from exc


def local_epoch(text, zone):
    local = datetime.fromisoformat(text.replace(" ", "T"))
    if local.tzinfo is not None:
        raise ValueError("Informe data/hora local sem deslocamento UTC")
    candidates = set()
    for fold in (0, 1):
        bound = local.replace(tzinfo=zone, fold=fold)
        utc = bound.astimezone(timezone.utc)
        if utc.astimezone(zone).replace(tzinfo=None) == local:
            candidates.add(int(utc.timestamp()))
    if not candidates:
        raise ValueError("Horário inexistente devido ao ajuste sazonal")
    if len(candidates) != 1:
        raise ValueError("Hora ambígua devido ao ajuste sazonal; escolha outro horário")
    value = candidates.pop()
    if not 0 <= value <= 0xffffffff:
        raise ValueError("Data fora do intervalo BE32")
    return value


def schedule_zone(hass, ctx, expected=None):
    name = getattr(getattr(hass, "config", None), "time_zone", None)
    zone = require_zone(name)
    if expected is not None and expected != name:
        raise ValueError("Fuso horário mudou; revise a programação antes de enviar")
    clock = ctx.get("clock_sync")
    # Existing RTC preference is never rewritten. A different zone could
    # reinterpret weekly routines or trigger an incompatible auto-TX24.
    if clock is None or clock.effective_zone() != name:
        raise ValueError("Fuso do RTC indisponível ou divergente do HA; confira os ajustes do relógio")
    return zone


def clock_reference_valid(record, expected_zone):
    """RX23 comparison is usable only with a coherent explicit reference.

    Host default is evidence of the reference used, not of lock configuration.
    Do not infer successful RTC adjustment from this check.
    """
    try:
        zone = require_zone(expected_zone)
        if record["time_zone"] != zone.key:
            return False
        at = datetime.fromisoformat(record["observed_at"].replace("Z", "+00:00"))
        if at.tzinfo is None:
            return False
        offset = int(at.astimezone(zone).utcoffset().total_seconds())
        return (record["timezone_offset_seconds"] == offset and
                abs(record["expected_local_epoch"] - (int(at.timestamp()) + offset)) <= 2)
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return False
