"""Read-only projection of audit counters; no HA entity or radio operations."""
from .const import DOMAIN
from .access_audit_storage import valid_access_audit_snapshot

EVENT = 'intelbras_mfr_audit_presentation_changed'
KEYS = ('last_access',)


def snapshot(hass, ctx):
    active = hass.is_running and hass.data.get(DOMAIN) is ctx and ctx.get('origin') == 'entry'
    out = dict(available=bool(active), state='unavailable', values={}, transmitted=False)
    if not active:
        return out
    try:
        audit = ctx['access_audit_storage']
        status = audit.status()
        state = status['state']
        out['state'] = state if state in ('native','staged','legacy','legacy_invalid','storage_error') else 'storage_error'
        values = status['values'] if audit.native else status['legacy_values']
        if out['state'] in ('native','staged','legacy') and valid_access_audit_snapshot(values):
            out['values'] = {k: values[k] for k in KEYS}
        elif out['state'] in ('native','staged','legacy'):
            out['state'] = 'storage_error'
    except Exception:
        out['state'] = 'storage_error'
    return out


def attach(hass, ctx):
    def changed():
        if hass.data.get(DOMAIN) is ctx:
            hass.bus.async_fire(EVENT)
    listeners = ctx['access_audit_storage'].listeners
    listeners.add(changed)
    ctx['unsubs'].append(lambda: listeners.discard(changed))
