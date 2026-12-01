"""Durable enrollment interlocks committed with each Registry operation. Missing native markers never imply an idle state."""
from __future__ import annotations

import time
from homeassistant.exceptions import HomeAssistantError
from .enrollment_operation import ACTIONS, FIELD, valid_binding
from .enrollment_references import exact_operation, ready, projection
from .enrollment_confirmation import committed_registry

VERSION_KEY = 'enrollment_interlocks_version'
KEY = 'enrollment_pending'
REVIEW = 'enrollment_review_required'
CANCEL = 'enrollment_cancel_attempted'
MARKERS = (KEY, REVIEW, CANCEL)
KINDS = ('credential', 'profile')
ATTRS = {'credential': 'enrollment_credential_pending', 'profile': 'enrollment_profile_pending'}


def valid_marker(op):
    return (isinstance(op, dict) and all(type(op.get(k)) is bool for k in MARKERS)
            and valid_binding(op) and op.get('state') != 'queued'
            and (not op[CANCEL] or (op[FIELD]['kind'] == 'credential' and (op[KEY] or op[REVIEW]))))


def interlocks_ready(data):
    if not ready(data):
        return False
    if VERSION_KEY in data:
        return type(data[VERSION_KEY]) is int and data[VERSION_KEY] == 1
    # The first reservation may already be queued before publication.
    return not projection(data) and all(op.get('state') == 'queued'
              for op in data['operations'] if op.get('action') in ACTIONS)


def pending(data, kind):
    """True/False/None. None is unavailable, never a permission to transmit."""
    if kind not in KINDS or not interlocks_ready(data):
        return None
    nonce = projection(data).get(kind, {}).get('operation_id')
    op = exact_operation(data, kind, nonce)
    for row in data['operations']:
        if ACTIONS.get(row.get('action')) != kind or row['id'] == nonce:
            continue
        if row.get(KEY) is True or (KEY not in row and row.get('state') in
                                  ('published', 'transport_accepted', 'dispatch_uncertain')):
            return None
    if op is None:
        return False if nonce is None else None
    if not any(k in op for k in MARKERS):
        return False if op.get('state') in ('confirmed', 'failed', 'cancelled') else None
    if not valid_marker(op) or (op[KEY] and op['generation'] != data['generation']):
        return None
    return op[KEY]


def latch(data, key):
    if key not in (REVIEW, CANCEL) or not interlocks_ready(data):
        return None
    rows = [op for op in data['operations'] if any(k in op for k in MARKERS)]
    if any(not valid_marker(op) for op in rows):
        return None
    if any(op[key] for op in rows):
        return True
    if any(pending(data, kind) is None for kind in KINDS):
        return None
    return False


def state(data, kind):
    return {True: 'on', False: 'off', None: None}[pending(data, kind)]


def latch_state(data, key):
    return {True: 'on', False: 'off', None: None}[latch(data, key)]


def attributes(data):
    return {**{attr: state(data, kind) for kind, attr in ATTRS.items()},
            REVIEW: latch_state(data, REVIEW), CANCEL: latch_state(data, CANCEL),
            "enrollment_interlocks_ready": interlocks_ready(data)}


def require_start(hass, ctx, data):
    deadlines = ctx.get('enrollment_deadlines')
    if (any(pending(data, kind) is not False for kind in KINDS)
            or latch(data, REVIEW) is not False or latch(data, CANCEL) is not False
            or deadlines is None or any(deadlines.state(kind) != 'idle' for kind in KINDS)):
        raise ValueError('Cadastro pendente, revisão ou prazo indisponível; não repita a operação')


def profile_confirmed(data, op):
    user = data['users'].get(str(op['user_id']), {})
    return (op['state'] == 'confirmed' and user.get('state') == 'confirmed'
            and user.get('generation') == data['generation']
            and user.get('access_policy_operation_id') == op['id']
            and isinstance(op.get('profile'), dict)
            and user.get('access_policy') == op['profile']
            and any(event.get('action') == 'user_policy_confirmed_on_lock'
                    and event.get('operation_id') == op['id']
                    and event.get('user_id') == op['user_id']
                    and event.get('generation') == data['generation']
                    and event.get('profile') == op['profile']
                    for event in data['history']))


def _verified(hass, ctx, domain):
    data = committed_registry(ctx['registry'], ctx['persistence'])
    if hass.data.get(domain) is not ctx or not hass.is_running or data is None:
        raise HomeAssistantError('Armazenamento de cadastro indisponível')
    return data


def _current(data, kind, nonce):
    op = exact_operation(data, kind, nonce)
    if (not valid_marker(op) or projection(data).get(kind, {}).get('operation_id') != nonce
            or op['generation'] != data['generation']):
        raise HomeAssistantError('Identidade da operação de cadastro indisponível')
    return op


async def mark_cancel(hass, ctx, domain, data, persist):
    nonce = data['operation_id']
    async with ctx['lock']:
        verified = _verified(hass, ctx, domain)
        op = _current(verified, 'credential', nonce)
        deadlines = ctx.get('enrollment_deadlines')
        if (pending(verified, 'credential') is not True or pending(verified, 'profile') is not False
                or latch(verified, REVIEW) is not False or latch(verified, CANCEL) is not False
                or deadlines is None or deadlines.state('credential') != 'active'
                or op.get('enrollment_outcome') is not None or op['state'] != 'published'
                or not ctx.get('allow_transmit')
                or ctx['router'].snapshot().get('ieee_address') != op[FIELD]['ieee']
                or not 1 <= time.time() - op[FIELD]['started_at'] <= 115):
            raise HomeAssistantError('Cancelamento não autorizado ou já solicitado')
        ctx['registry'].operation_for_id(nonce)[CANCEL] = True
        await persist()




async def acknowledge(hass, ctx, domain, data, persist, *, guard=None):
    """Admin-only service; explicit physical review, no RF, no auto-release."""
    async with ctx['lock']:
        verified = _verified(hass, ctx, domain)
        refs = projection(verified)
        deadlines = ctx.get('enrollment_deadlines')
        if ((guard is not None and not guard())
                or data['confirmation'] != 'REVISEI' or data['references'] != refs
                or latch(verified, REVIEW) is not True
                or any(pending(verified, kind) is not False for kind in KINDS)
                or deadlines is None or any(deadlines.state(kind) != 'idle' for kind in KINDS)):
            raise HomeAssistantError('Revisão recusada: confira presencialmente a operação atual')
        # Close and release only the exact referenced enrollment operations.
        marked = [op for op in verified['operations'] if op.get(REVIEW) or op.get(CANCEL)]
        if not marked or any(refs.get(ACTIONS.get(op['action']), {}).get('operation_id') != op['id']
                             or not valid_marker(op) or op[KEY] for op in marked):
            raise HomeAssistantError('Referência da revisão não corresponde à operação atual')
        for op in marked:
            live = ctx['registry'].operation_for_id(op['id'])
            ctx['registry'].close_ha_operation(op['id'], 'failed', 'Revisado presencialmente apos resultado inconclusivo')
            live[REVIEW] = live[CANCEL] = False
        await persist()


def latch_late_confirmation(data, event):
    """Persist late confirmation and its review latch in the same Registry commit."""
    if event.get('event') != 'credential_created':
        return
    op = exact_operation(data, 'credential', event.get('operation_id'))
    if (valid_marker(op) and projection(data).get('credential', {}).get('operation_id') == op['id']
            and op['state'] == 'confirmed' and op.get('enrollment_outcome') in ('cancelled', 'timeout', 'restart')):
        op[REVIEW] = True


