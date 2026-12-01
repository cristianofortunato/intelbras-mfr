"""Sanitized Registry projection, independent of the HA state machine.

No HA sensor is published. Native readers fail closed if live data is not
the verified commit. No state writes, storage writes or MQTT.
"""
from copy import deepcopy
from types import SimpleNamespace
from .const import DOMAIN
from .device_identity import model_name
from .enrollment_confirmation import committed_registry

EVENT = 'intelbras_mfr_projection_changed'

def build_projection(ctx):
    if ctx["persistence"].fault:
        # Do not let old credential IDs drive emergency alerts or access
        # attribution while persistence is uncertain. list_registry still
        # exposes the last verified data for administrative recovery.
        return "unavailable", {
            "registry_storage": ctx["persistence"].status(),
            "mqtt_routing": ctx["router"].snapshot(),
            "friendly_name": f'{model_name(ctx["router"])} - Registro',
        }
    registry = ctx["registry"]
    from .enrollment_references import projection, ready, metadata
    from .enrollment_outcome import failure_message, projection as outcome_projection
    from .enrollment_pending import attributes as pending_attributes
    from .enrollment_confirmation import committed_registry
    verified = committed_registry(registry, ctx["persistence"])
    summary = registry.summary()
    rows = []
    for user in sorted(registry.data["users"].values(), key=lambda u: (u["state"] == "retired", u["user_id"])):
        rows.append({
            "id": user["user_id"], "name": user["name"], "profile_id": user.get("profile_id"),
            "status": user["state"], "generation": user["generation"],
            "ha_account_linked": bool(user.get("ha_account_link")),
            "ha_account_id": (user.get("ha_account_link") or {}).get("account_id"),
            "dashboard_history_cleared": user.get("dashboard_history_cleared") is True,
            "access_policy": user.get("access_policy"),
            "access_policy_operation_id": user.get("access_policy_operation_id"),
            "policy_evidence": registry.user_policy_evidence(user["user_id"]),
            "credentials": [
                {"record_id": c["record_id"], "id": c["credential_id"],
                 "kind": c["kind"], "label": c["label"],
                 "status": c["state"], "generation": c["generation"],
                 "emergency": c.get("emergency") is True,
                 "emergency_since": c.get("emergency_since")}
                for c in registry.data["credentials"] if c["user_id"] == user["user_id"]
            ],
        })
    # Expose only sanitized temporary credential metadata; never include PIN values.
    temporary_rows = [
        {key: row[key] for key in (
            "record_id", "reference_id", "credential_id", "mode", "state",
            "start_epoch", "end_epoch", "days_mask", "from_hh", "from_mm",
            "to_hh", "to_mm", "generation", "created_at", "retired_at",
            "label", "consumed_at", "consumption_source", "updated_at", "time_zone", "dashboard_history_cleared", "retirement_source"
        ) if key in row}
        for row in registry.data["temporary_pins"]
    ]
    from .temporary_recovery import unresolved, uncertain_records, requested_validity_ended, delete_retry_target
    from datetime import datetime, timezone
    at = int(datetime.now(timezone.utc).timestamp())
    uncertain = uncertain_records(registry.data)
    temporary_uncertain = [
        {'action': op['action'], 'operation_id': op['id'], 'record_id': op.get('record_id'),
         'reference_id': op['profile']['reference_id'],
         'label': op.get('label', ''), 'mode': op['profile'].get('mode'),
         'end_epoch': op['profile'].get('end_epoch'), 'created_at': op['at'],
         'requested_validity_ended': requested_validity_ended(op, at),
         'retry_allowed': delete_retry_target(registry.data, op, at) is not None,
         'time_zone': op.get('time_zone')}
        for op in unresolved(registry.data)
    ]
    for row in temporary_rows:
        if row['record_id'] in uncertain:
            row['operation_inconclusive'] = True
    temporary_pending = [
        {"operation_id": op["id"], "action": op["action"], "state": op["state"],
         "reference_id": op.get("profile", {}).get("reference_id"), "created_at": op.get("at")}
        for op in registry.data["operations"]
        if op.get("action") in ("temporary_create", "temporary_delete", "temporary_edit")
        and op.get("state") in ("queued", "published", "transport_accepted", "dispatch_uncertain")
    ]
    # Expose only sanitized recent outcomes, never profiles or raw MQTT payloads.
    recent_temporary_ops = [
        {"operation_id": op["id"], "action": op["action"], "state": op["state"],
         "reference_id": op.get("profile", {}).get("reference_id"),
         "record_id": op.get("record_id"), "created_at": op.get("at"),
         "updated_at": op.get("updated_at")}
        for op in registry.data["operations"]
        if op.get("action") in ("temporary_create", "temporary_delete", "temporary_edit")
    ]
    # Only enrollments physically correlated to a new immutable record can
    # open the post-enrollment details view. No inference from numeric IDs.
    recent_enrollments = [
        {"operation_id": op["id"], "record_id": op["record_id"],
         "generation": op["generation"], "updated_at": op["updated_at"]}
        for op in registry.data["operations"]
        if op["action"] in ("enroll_bio", "enroll_pin") and op["state"] == "confirmed"
        and op.get("record_id") and op["generation"] == registry.data["generation"]
    ]
    # This is an on-demand projection, not a Recorder entity. Never truncate
    # people or hide an active temporary credential behind historical entries.
    from .capacity import temporary_in_use
    recent_ids = {row['record_id'] for row in temporary_rows[-40:]}
    visible_temporary = [row for row in temporary_rows if row['record_id'] in recent_ids
                         or row['record_id'] in uncertain or temporary_in_use(row, registry.data['generation'], at)]
    routing = ctx["router"].snapshot()
    return summary["users_confirmed"], {
        "mqtt_routing": routing,
        "lock_position": {
            "last_known": ctx["lock_state"],
            "source": ctx["lock_state_source"],
            "reported_at": ctx["lock_state_reported_at"],
            "current": routing["available"] and ctx["lock_state_source"] == "mqtt_report",
        },
        "registry_storage": ctx["persistence"].status(),
        "enrollment_references_ready": ready(verified),
        "enrollment_references": projection(verified),
        "enrollment_metadata": metadata(verified, routing.get("ieee_address")),
        "enrollment_outcome": outcome_projection(verified, routing.get("ieee_address")),
        "enrollment_failure_message": failure_message(verified, routing.get("ieee_address")),
        **pending_attributes(verified),
        "recent_confirmed_enrollments": recent_enrollments[-12:],
        "temporary_pins": visible_temporary,
        "temporary_pending_operations": temporary_pending[-20:],
        "temporary_inconclusive_operations": temporary_uncertain,
        "temporary_recent_operations": recent_temporary_ops[-12:],
        "temporary_display_truncated": len(temporary_rows) > len(visible_temporary),
        **summary, "friendly_name": f'{model_name(ctx["router"])} - Registro',
        "icon": "mdi:account-key", "users": rows,
        "display_truncated": False,
    }


def native_view(hass, ctx):
    """A detached, state-shaped view for existing read-only consumers."""
    if hass.data.get(DOMAIN) is not ctx or ctx.get('origin') != 'entry':
        return None
    try:
        if committed_registry(ctx['registry'], ctx['persistence']) is None:
            return None
        value, attrs = build_projection(ctx)
        clock = ctx.get("clock_sync")
        attrs["clock_time_zone"] = clock.effective_zone() if clock is not None else None
        if value == 'unavailable':
            return None
        return SimpleNamespace(state=str(value), attributes=deepcopy(attrs))
    except Exception:
        return None


def snapshot(hass, ctx):
    """Administrator service wrapper; never authorize an operation from this."""
    view = native_view(hass, ctx) if hass.is_running else None
    return dict(available=view is not None,
                state='native' if view is not None else 'unavailable',
                registry_state=view.state if view is not None else None,
                values=view.attributes if view is not None else {},
                diagnostic_only=True, transmitted=False)
