"""Explicit delegation for household access; administrative actions stay private."""
from homeassistant.exceptions import HomeAssistantError

OPTION = "operator_user_ids"
TEMPORARY_SERVICES = frozenset({"temporary_create_v49", "temporary_one_time_v491", "temporary_edit_v509", "temporary_delete_v49", "temporary_label_set_v508", "temporary_access_snapshot"})


def operator_ids(value):
    # Fail closed on malformed configuration. IDs are HA account IDs, not lock profiles.
    if not isinstance(value, (list, tuple)) or any(not isinstance(x, str) or not x for x in value):
        return frozenset()
    return frozenset(value)


async def role(hass, ctx, context):
    uid = getattr(context, "user_id", None)
    if not uid or hass.data.get("intelbras_mfr") is not ctx:
        return "denied"
    user = await hass.auth.async_get_user(uid)
    if hass.data.get("intelbras_mfr") is not ctx or user is None or not user.is_active:
        return "denied"
    if user.is_admin:
        return "admin"
    if uid not in ctx.get(OPTION, ()) or getattr(user, "system_generated", False):
        return "denied"
    # Delegation never grants a permission the HA account does not have.
    from homeassistant.helpers import entity_registry as er
    from homeassistant.auth.permissions.const import POLICY_CONTROL
    entry_id = ctx.get("entry_id")
    if not entry_id:
        return "denied"
    entity_id = er.async_get(hass).async_get_entity_id("lock", "intelbras_mfr", f"intelbras_mfr_{entry_id}_native_lock")
    if not entity_id or not user.permissions.check_entity(entity_id, POLICY_CONTROL):
        return "denied"
    return "operator"


async def require(hass, ctx, context, *, admin=False, system=False):
    if context is not None and getattr(context, "user_id", None) is None and system and hass.data.get("intelbras_mfr") is ctx:
        return "system"
    value = await role(hass, ctx, context)
    if value == "admin" or (not admin and value == "operator"):
        return value
    raise HomeAssistantError("Você não tem permissão para esta operação.")


def temporary_view(result):
    """Do not expose permanent people, enrollment, or administrative metadata."""
    values = result.get("values", {})
    keys = ("generation", "clock_time_zone", "temporary_pins", "temporary_pending_operations", "temporary_recent_operations", "temporary_inconclusive_operations", "temporary_display_truncated")
    route = values.get("mqtt_routing", {})
    return {"available": result.get("available") is True, "state": result.get("state"), "transmitted": False,
            "values": {**{k: values[k] for k in keys if k in values},
                       "registry_storage": {"status": values.get("registry_storage", {}).get("status")},
                       "mqtt_routing": {k: route[k] for k in ("status", "compatible_devices", "available") if k in route}}}
