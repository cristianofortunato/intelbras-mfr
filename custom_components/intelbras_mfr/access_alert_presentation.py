"""Read-only, session-scoped observations; never confirm or execute commands."""
from datetime import datetime
from .const import DOMAIN

EVENT = 'intelbras_mfr_access_alert_presentation_changed'
FIELDS = {'security_alert': ('method', 'identity_known')}


def snapshot(hass, ctx):
    active = hass.is_running and hass.data.get(DOMAIN) is ctx and ctx.get('origin') == 'entry'
    out = dict(available=bool(active), state='unavailable', observations={}, transmitted=False)
    if not active or not ctx['router'].available:
        return out
    out['state'] = 'native'
    for kind, fields in FIELDS.items():
        record = ctx['diagnostics'].get(kind)
        if not isinstance(record, dict) or not all(k in record for k in ('observed_at', *fields)):
            continue
        # The ingress validator already checks the protocol record. Do not
        # expose arbitrary extra fields; do not publish anything on read.
        try:
            at = datetime.fromisoformat(record['observed_at'].replace('Z', '+00:00'))
            if at.tzinfo is None:
                continue
        except (ValueError, TypeError, AttributeError):
            continue
        out['observations'][kind] = {k: record[k] for k in ('observed_at', *fields)}
    return out


def notify(hass, ctx):
    if hass.data.get(DOMAIN) is ctx and ctx.get('origin') == 'entry':
        hass.bus.async_fire(EVENT)
