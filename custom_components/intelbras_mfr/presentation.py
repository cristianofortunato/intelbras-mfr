"""Resolve native entities and render the integration-managed dashboard."""
from __future__ import annotations

from pathlib import Path
import re

from .const import DOMAIN

# Canonical references in the shipped templates, not guesses about a live HA.
# Match the unique IDs already used by lock.py and sensor.py; never names/IEEE.
ENTITY_SPECS = {
    "lock.intelbras_mfr": ("lock", "native_lock"),
    "sensor.intelbras_mfr_bateria": ("sensor", "battery"),
    "sensor.intelbras_mfr_rssi": ("sensor", "mfr_last_message_rssi"),
    "sensor.intelbras_mfr_qualidade_zigbee": ("sensor", "linkquality"),
    "sensor.intelbras_mfr_volume_confirmado": ("sensor", "mfr_volume_reported"),
}
TEMPLATES = Path(__file__).parent / "templates"
# One pass, with exact token boundaries: replacement IDs may themselves contain
# old IDs or be equal to a different canonical ID. Do not replace recursively.
_PATTERN = re.compile(r"(?<![a-zA-Z0-9_.])(?:" + "|".join(
    re.escape(key) for key in sorted(ENTITY_SPECS, key=len, reverse=True)
) + r")(?![a-zA-Z0-9_.])")


def resolve_entities(registry, entry_id: str) -> dict[str, str]:
    """Resolve only entities belonging to the selected config entry."""
    mapping = {}
    missing = []
    for canonical, (entity_domain, suffix) in ENTITY_SPECS.items():
        unique_id = f"intelbras_mfr_{entry_id}_{suffix}"
        entity_id = registry.async_get_entity_id(entity_domain, DOMAIN, unique_id)
        record = registry.async_get(entity_id) if entity_id else None
        if (not record or record.config_entry_id != entry_id
                or record.platform != DOMAIN or record.unique_id != unique_id
                or record.disabled_by is not None
                or not re.fullmatch(rf"{entity_domain}\.[a-z0-9_]+", entity_id)):
            missing.append(suffix)
            continue
        mapping[canonical] = entity_id
    if missing:
        raise ValueError("Entidades nativas ausentes ou desativadas: " + ", ".join(missing))
    if len(set(mapping.values())) != len(ENTITY_SPECS):
        raise ValueError("Registro de entidades inconsistente; exportação cancelada")
    return mapping


def render(template: str, mapping: dict[str, str]) -> str:
    if set(mapping) != set(ENTITY_SPECS) or len(set(mapping.values())) != len(ENTITY_SPECS):
        raise ValueError("Mapa de entidades incompleto ou duplicado")
    for old, value in mapping.items():
        domain = ENTITY_SPECS[old][0]
        if not isinstance(value, str) or not re.fullmatch(rf"{domain}\.[a-z0-9_]+", value):
            raise ValueError("Identificador de entidade inválido")
    return _PATTERN.sub(lambda match: mapping[match.group(0)], template)
