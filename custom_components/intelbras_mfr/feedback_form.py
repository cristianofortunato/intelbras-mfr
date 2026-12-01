"""Read-only, non-restored feedback projection; no HA state or transmission."""
from .const import DOMAIN


def feedback_snapshot(hass, ctx):
    feedback = ctx.get('enrollment_feedback')
    available = bool(hass.is_running and hass.data.get(DOMAIN) is ctx
                     and ctx.get('origin') == 'entry' and feedback is not None
                     and feedback.available)
    return {'available': available,
            **(feedback.snapshot() if available else {'profile': 'idle', 'credential': 'idle', 'last_credential_id': 0}),
            'transmitted': False}
