"""Read-only, authenticated presentation; no new HA state or radio operations."""
from .const import DOMAIN
from .user_messages import readable
from .administrative_results import valid_result_storage
from .alert_preferences import valid_snapshot

EVENT = 'intelbras_mfr_result_presentation_changed'
KEYS = ('credential_removal_result', 'profile_result', 'policy_result',
        'enrollment_physical_result', 'user_removal_result')


def snapshot(hass, ctx):
    active = (hass.is_running and hass.data.get(DOMAIN) is ctx and ctx.get('origin') == 'entry')
    result = {'available': active, 'administrative_state': 'unavailable',
              'preferences_state': 'unavailable', 'values': {}, 'transmitted': False}
    if not active:
        return result
    try:
        status = ctx['administrative_results'].status()
        state = status['state']
        if state == 'native' and valid_result_storage(status['values']):
            result['administrative_state'] = 'native'
            result['values'] = {k: readable(status['values'].get(k, '')) for k in KEYS}
        else:
            result['administrative_state'] = state if state in ('not_configured', 'storage_error') else 'storage_error'
    except Exception:
        result['administrative_state'] = 'storage_error'
    try:
        status = ctx['alert_preferences'].status()
        state = status['state']
        result['preferences_state'] = ('native' if state == 'native' and valid_snapshot(status['values'])
                                       else state if state in ('legacy', 'storage_error') else 'storage_error')
    except Exception:
        result['preferences_state'] = 'storage_error'
    return result


def attach(hass, ctx):
    def changed():
        if hass.data.get(DOMAIN) is ctx:
            hass.bus.async_fire(EVENT)
    for key in ('administrative_results', 'alert_preferences'):
        listeners = ctx[key].listeners
        listeners.add(changed)
        ctx['unsubs'].append(lambda listeners=listeners: listeners.discard(changed))
