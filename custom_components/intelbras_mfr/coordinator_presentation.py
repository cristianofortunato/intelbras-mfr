"""Read-only presentation of the three existing administrative coordinators."""
from .const import DOMAIN
from .registry_projection import EVENT as PROJECTION_EVENT

EVENT = 'intelbras_mfr_coordinator_presentation_changed'
KEYS = ('credential_removal', 'user_removal', 'policy_edit')


def snapshot(hass, ctx):
    active = hass.is_running and hass.data.get(DOMAIN) is ctx and ctx.get('origin') == 'entry'
    out = dict(available=bool(active), state='unavailable', values={}, transmitted=False)
    if not active:
        return out
    for key in KEYS:
        row = dict(state='unavailable', pending=False, confirmed=False)
        try:
            control = ctx[key]
            status = control.status()
            flags = tuple(status[k] for k in ('pending', 'attempted', 'confirmed'))
            if (any(v not in ('on', 'off') for v in flags)
                    or status.get('storage_fault') is not False
                    or status.get('legacy_present') is not False
                    or status.get('recovery_ready') is not True):
                raise ValueError('Coordinator unavailable')
            idle = control.interlock()
            if type(idle) is not bool:
                raise ValueError('Invalid interlock')
            state = 'idle' if idle else 'blocked'
            if (not idle and key == 'user_removal' and control.operational()
                    and control.ready and flags == ('off', 'on', 'on')
                    and control.flags() == flags):
                state = 'confirmed'
            row = dict(state=state, pending=flags[0]=='on', confirmed=flags[2]=='on')
            if key == 'user_removal':
                row['completion'] = control.completion()
        except Exception:
            pass
        out['values'][key] = row
    if all(v['state'] != 'unavailable' for v in out['values'].values()):
        out['state'] = 'native'
    return out


def attach(hass, ctx):
    from homeassistant.core import callback
    from homeassistant.helpers.event import async_track_state_change_event
    from .user_policy_edit import LEGACY

    @callback
    def changed(*_args):
        if hass.data.get(DOMAIN) is ctx:
            hass.bus.async_fire(EVENT)
    for key in KEYS:
        listeners = ctx[key].listeners
        listeners.add(changed)
        ctx['unsubs'].append(lambda listeners=listeners: listeners.discard(changed))
    ctx['unsubs'].append(async_track_state_change_event(hass, list(LEGACY), changed))
    ctx['unsubs'].append(hass.bus.async_listen(PROJECTION_EVENT, changed))
