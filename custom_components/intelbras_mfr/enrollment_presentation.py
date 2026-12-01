"""Read-only enrollment progress, independent of the HA state machine."""
from .const import DOMAIN
from .user_messages import readable
from .enrollment_observation_storage import valid_enrollment_observation_snapshot

EVENT = 'intelbras_mfr_enrollment_presentation_changed'


def snapshot(hass, ctx):
    active = hass.is_running and hass.data.get(DOMAIN) is ctx and ctx.get('origin') == 'entry'
    out = dict(available=bool(active), state='unavailable', values={}, transmitted=False)
    if not active:
        return out
    try:
        store = ctx['enrollment_observation_storage']
        status = store.status()
        if status['state'] != 'native' or not store.native:
            out['state'] = status['state'] if status['state'] in ('staged','legacy','legacy_invalid','storage_error') else 'storage_error'
            return out
        values = status['values']
        monitoring = ctx['enrollment_monitor'].snapshot()['monitoring']
        if not valid_enrollment_observation_snapshot(values) or type(monitoring) is not bool:
            raise ValueError('Invalid enrollment observation')
        out.update(state='native', values=dict(progress=values['progress'], status=readable(values['status']), monitoring=monitoring))
    except Exception:
        out.update(state='storage_error', values={})
    return out


def attach(hass, ctx):
    def changed():
        if hass.data.get(DOMAIN) is ctx:
            hass.bus.async_fire(EVENT)
    for key in ('enrollment_observation_storage', 'enrollment_monitor'):
        listeners = ctx[key].listeners
        listeners.add(changed)
        ctx['unsubs'].append(lambda listeners=listeners: listeners.discard(changed))
