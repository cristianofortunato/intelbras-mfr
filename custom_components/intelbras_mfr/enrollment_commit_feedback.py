"""Present correlated credential commits.

Called under the Registry lock after a newly applied event is persisted; never authorizes or transmits commands."""
from __future__ import annotations

import logging
import time

from .enrollment_confirmation import committed_registry, normalize, registry_proof
from .enrollment_references import projection, exact_operation
from .enrollment_pending import REVIEW, pending

_LOGGER = logging.getLogger(__name__)


async def present_credential_commit(hass, ctx, event, *, now=None):
    """Use the exact committed record, never an event or sensor alone."""
    if event.get('event') != 'credential_created':
        return False
    data = committed_registry(ctx['registry'], ctx['persistence'])
    if data is None:
        return False
    pair = normalize(hass.states, ctx['registry'], ctx['router'], event)
    if pair is None:
        return False
    tx, response = pair
    nonce = tx['operation_id']
    if projection(data).get('credential', {}).get('operation_id') != nonce:
        return False
    now = time.time() if now is None else now
    at, start = response['observed_at'], tx['started_at']
    if not (0 <= now - start <= 120 and at >= start - 5 and -5 <= now - at <= 45):
        return False
    results = ctx.get('administrative_results')
    if results is None:
        return False
    if not registry_proof(ctx['registry'], ctx['persistence'], tx, response):
        _LOGGER.warning('MFR: confirmação de credencial sem vínculo persistido verificável')
        await results.set_result('enrollment_registry_result',
            'A fechadura respondeu, mas o vínculo desta operação no Registry não foi comprovado. '
            'Confira presencialmente antes de tentar novamente.')
        return False
    op = exact_operation(data, 'credential', nonce)
    uid, cid = tx['user_id'], response['credential_id']
    # The late-review latch was already committed with the credential itself.
    # Do not perform a second write or re-arm review from a presentation event.
    if (op.get(REVIEW) is True and pending(data, 'credential') is False
            and op.get('enrollment_outcome') in ('cancelled', 'timeout', 'restart')):
        await results.set_result('enrollment_physical_result',
            f'Confirmação tardia: credencial #{cid} criada na fechadura apesar do encerramento anterior. '
            'Confira o vinculo no Registry e revise antes de novo cadastro.')
    label = 'Digital' if tx['method'] == 'bio' else 'PIN'
    recorded = await results.set_result('enrollment_registry_result',
        f'Vínculo confirmado: {label} #{cid} associada automaticamente ao usuário #{uid}.')
    # Selection reconciliation is handled by the verified Registry publisher.
    return recorded is True


async def present_profile_commit(hass, ctx, event, *, now=None):
    """Show first-credential feedback only for the exact verified profile and credential commit."""
    if event.get('event') != 'credential_created':
        return False
    data = committed_registry(ctx['registry'], ctx['persistence'])
    if data is None:
        return False
    pair = normalize(hass.states, ctx['registry'], ctx['router'], event)
    if pair is None:
        return False
    tx, response = pair
    from .enrollment_references import metadata
    refs, meta = projection(data), metadata(data, tx['ieee'])
    pr, cr = refs.get('profile', {}), refs.get('credential', {})
    pm, cm = meta.get('profile', {}), meta.get('credential', {})
    now = time.time() if now is None else now
    start, collected = pm.get('started_at'), cm.get('started_at')
    if (cr.get('operation_id') != tx['operation_id'] or pr.get('user_id') != tx['user_id']
            or cr.get('user_id') != tx['user_id'] or pm.get('method') != tx['method']
            or cm.get('method') != tx['method'] or pending(data, 'profile') is not False
            or start is None or collected is None or not 0 <= now - start <= 240
            or collected < start - 5 or response['observed_at'] < collected - 5
            or not -5 <= now - response['observed_at'] <= 30):
        return False
    profile = exact_operation(data, 'profile', pr.get('operation_id'))
    owners = [u for u in data['users'].values() if u.get('user_id') == tx['user_id']]
    if (profile is None or profile.get('state') != 'confirmed' or len(owners) != 1
            or owners[0].get('name') != pm.get('name')
            or not registry_proof(ctx['registry'], ctx['persistence'], tx, response)):
        return False
    results = ctx.get('administrative_results')
    if results is None:
        return False
    label = 'Digital' if tx['method'] == 'bio' else 'PIN'
    saved = await results.set_result('profile_result',
        f"Concluído: {pm['name']} criada na fechadura, e {label} vinculada ao inventário.")
    feedback = ctx.get('enrollment_feedback')
    if saved and feedback is not None and feedback.available:
        feedback.start('profile')
    return saved is True
