"""Private coordinator calls, scoped to one live config-entry runtime.

No HA service registration, event listener or remote endpoint is provided here.
Existing handlers keep their authorization, schema and persistence checks.
"""
from __future__ import annotations

from types import SimpleNamespace
from homeassistant.exceptions import HomeAssistantError
from .const import DOMAIN

INTERNAL_ACTIONS = frozenset({
    'clear_new_profile_draft',
    'refresh_users',
    'refresh_credentials',
    'read_administrative_selection',
    'read_enrollment_mode',
    'select_administrative_user',
    'set_enrollment_mode',

    'mark_enrollment_cancel',
    'operation_begin_v461',
    'operation_publish_v461',
    'reset_enrollment_feedback',
    'set_administrative_result',
    'start_enrollment_deadline',
    'start_enrollment_feedback',
    'start_enrollment_assistant',
    'transmission_check_v5026',
})


def register_internal(ctx, name, handler, *, schema):
    if name not in INTERNAL_ACTIONS:
        raise ValueError('Unknown private coordinator action')
    handlers = ctx.setdefault('internal_actions', {})
    if name in handlers:
        raise ValueError('Duplicate private coordinator action')
    handlers[name] = (handler, schema)


async def async_call_action(hass, ctx, domain, name, data, *, blocking=True,
                            context, return_response=False):
    """Dispatch private operations directly; external HA calls remain unchanged.

    Never fall back to a public HA action for a missing private handler.
    Preserve the caller's context (including the trusted system context).
    """
    if domain != DOMAIN or name not in INTERNAL_ACTIONS:
        kwargs = {'blocking': blocking, 'context': context}
        if return_response:
            kwargs['return_response'] = True
        return await hass.services.async_call(domain, name, data, **kwargs)
    if (hass.data.get(DOMAIN) is not ctx or context is None or not blocking):
        raise HomeAssistantError('Operação interna indisponível')
    entry = ctx.get('internal_actions', {}).get(name)
    if entry is None:
        raise HomeAssistantError('Operação interna não inicializada')
    handler, schema = entry
    validated = schema(dict(data))
    result = await handler(SimpleNamespace(data=validated, context=context))
    return result if return_response else None
