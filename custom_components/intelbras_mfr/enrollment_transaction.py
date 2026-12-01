"""Read-only projection of verified native enrollment interlocks.

Never save this snapshot, clear a latch, infer physical success or authorize
transmission from it.
"""
from __future__ import annotations


FLAGS = {
    'pending': 'enrollment_credential_pending',
    'review_required': 'enrollment_review_required',
    'cancel_attempted': 'enrollment_cancel_attempted',
    'profile_pending': 'enrollment_profile_pending',
}


def runtime_flag(hass, ctx, key):
    if ctx.get('origin') != 'entry':
        return None
    from .const import DOMAIN
    from .enrollment_confirmation import committed_registry
    from .enrollment_pending import attributes
    if hass.data.get(DOMAIN) is not ctx:
        return None
    try:
        data = committed_registry(ctx['registry'], ctx['persistence'])
        value = attributes(data).get(FLAGS[key]) if data is not None else None
        return value if value in ('on', 'off') else None
    except Exception:
        return None

