"""Find legacy MQTT telemetry without changing its discovery or history."""
from homeassistant.helpers import device_registry as dr, entity_registry as er

from .const import DOMAIN

# Discovery object IDs are derived from the converter's expose names/properties.
# Older names are accepted only within the same exact physical device and route.
REPLACEMENTS = {
    "mfr_lock_state": ("lock", "native_lock"),
    "lock_state": ("lock", "native_lock"),
    "mfr_last_access_method": ("event", "access_event"),
    "last_access_method": ("event", "access_event"),
    "mfr_observed_at": ("event", "access_event"),
    "last_event": ("event", "access_event"),
    "battery": ("sensor", "battery"),
    "linkquality": ("sensor", "linkquality"),
    "volume": ("sensor", "mfr_volume_reported"),
    "mfr_volume_reported": ("sensor", "mfr_volume_reported"),
    "last_message_rssi": ("sensor", "mfr_last_message_rssi"),
    "mfr_last_message_rssi": ("sensor", "mfr_last_message_rssi"),
}


def candidates(hass, entry_id):
    """Return an exact registry snapshot only for the running, bound lock."""
    ctx = hass.data.get(DOMAIN, {})
    router = ctx.get("router")
    if (ctx.get("entry_id") != entry_id or router is None or not router.available
            or not router.bound_ieee or router.ieee != router.bound_ieee):
        return {}
    registry_data = getattr(ctx.get("registry"), "data", {})
    if registry_data.get("bound_lock_ieee") != router.ieee:
        return {}
    devices = dr.async_get(hass)
    entities = er.async_get(hass)
    allowed = {f"{router.ieee}_{key}_{router.base_topic}": native for key, native in REPLACEMENTS.items()}
    result = {}
    for record in entities.entities.values():
        if record.platform != "mqtt" or record.domain != "sensor" or record.disabled_by is not None:
            continue
        native = allowed.get(record.unique_id)
        if native is None or not record.device_id or not record.config_entry_id:
            continue
        device = devices.async_get(record.device_id)
        if (device is None or ("mqtt", f"zigbee2mqtt_{router.ieee}") not in device.identifiers
                or record.config_entry_id not in device.config_entries):
            continue
        mqtt_entry = hass.config_entries.async_get_entry(record.config_entry_id)
        if mqtt_entry is None or mqtt_entry.domain != "mqtt":
            continue
        domain, suffix = native
        native_id = entities.async_get_entity_id(domain, DOMAIN, f"intelbras_mfr_{entry_id}_{suffix}")
        replacement = entities.async_get(native_id) if native_id else None
        if (replacement is None or replacement.platform != DOMAIN or replacement.config_entry_id != entry_id
                or not replacement.device_id or replacement.device_id == record.device_id
                or replacement.disabled_by is not None or hass.states.get(native_id) is None):
            continue
        native_device = devices.async_get(replacement.device_id)
        if (native_device is None or (DOMAIN, entry_id) not in native_device.identifiers
                or entry_id not in native_device.config_entries):
            continue
        result[record.entity_id] = (record.id, record.unique_id, record.device_id, record.config_entry_id)
    return result


def disable_selected(hass, entry_id, selected):
    """Apply explicit consent to the unchanged snapshot; never remove records."""
    if not selected or candidates(hass, entry_id) != selected:
        return False
    entities = er.async_get(hass)
    for entity_id in selected:
        entities.async_update_entity(entity_id, disabled_by=er.RegistryEntryDisabler.USER)
    return True
