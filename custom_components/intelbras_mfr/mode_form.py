"""Enrollment mode form: read and compare-and-set without an entity or Zigbee."""
from homeassistant.exceptions import HomeAssistantError
from .const import DOMAIN
from .enrollment_mode_storage import MODES


def snapshot(hass, ctx):
    monitor = ctx.get('enrollment_monitor')
    storage = ctx.get('enrollment_mode_storage')
    active = (hass.is_running and hass.data.get(DOMAIN) is ctx
              and ctx.get('origin') == 'entry' and monitor is not None and storage is not None)
    mode = storage.mode if active else None
    available = mode in MODES
    return {'mode': mode if available else None, 'available': available,
            'editable': bool(available and monitor.state('enrollment_credential_pending') == 'off'),
            'transmitted': False}


async def choose(hass, ctx, context, expected, option):
    current = snapshot(hass, ctx)
    if not current['editable'] or expected not in MODES or option not in MODES:
        raise HomeAssistantError('Modalidade indisponível ou cadastro pendente.')
    await ctx['enrollment_monitor'].set_mode(option, context, expected=expected)
    return snapshot(hass, ctx)
