"""Complete the current physical enrollment from a validated live MQTT RX36.

The application confirmation is separate: FF does not create a credential.
Only the exact pending operation may be closed. No transmission is performed.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime

from .const import DOMAIN
from .enrollment_pending import KEY, CANCEL, pending, _verified, _current
from .enrollment_operation import FIELD
from .enrollment_outcome import KEY as OUTCOME, profile_failure

_LOGGER = logging.getLogger(__name__)


def classify(event, tx, now):
    if not isinstance(event, dict) or event.get('event') != 'enrollment':
        return None
    if (event.get('operation_id') != tx['operation_id']
            or not isinstance(event.get('ieee_addr'), str)
            or event['ieee_addr'].lower() != tx['ieee']
            or event.get('method') != tx['method']
            or type(event.get('user_id')) is not int or event['user_id'] != tx['user_id']):
        return None
    for key, maximum in (('credential_id', 65535), ('progress', 5), ('detail', 255)):
        if type(event.get(key)) is not int or not 0 <= event[key] <= maximum:
            return None
    try:
        observed = datetime.fromisoformat(event['observed_at'].replace('Z', '+00:00'))
        if observed.tzinfo is None:
            return None
        at = observed.timestamp()
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError, OSError):
        return None
    if not (-5 <= now - at <= 120 and at >= tx['started_at'] - 5):
        return None
    state = event.get('state')
    if not isinstance(state, str):
        return None
    state = state.upper()
    if (state == 'FF' and event['credential_id'] > 0 and event['detail'] == 0
            and event['progress'] == (5 if tx['method'] == 'bio' else 1)):
        return 'success'
    if state == 'FE':
        return 'cancelled'
    if state == 'FD' or (state == 'FC' and tx['method'] == 'bio' and event['detail'] > 0):
        return 'failed'
    return None


def message(event, outcome, cancelled_by_ha):
    uid, cid, method, state, detail = (event[k] for k in ('user_id', 'credential_id', 'method', 'state', 'detail'))
    state = state.upper()
    if outcome == 'success':
        return (f'digital/PIN confirmado pela fechadura para usuário #{uid}, '
                f'credencial #{cid}. Associação ao inventário em processamento.')
    if outcome == 'cancelled':
        if cancelled_by_ha:
            return f'coleta encerrada após solicitação de cancelamento pelo HA, usuário #{uid}. Nenhuma credencial confirmada neste retorno.'
        return f'coleta encerrada para usuário #{uid}. Não há pedido de cancelamento pelo HA registrado nesta sessão.'
    if state == 'FD':
        if detail == 0:
            return 'coleta encerrada sem conclusão.'
        if method == 'pin':
            messages = {2: 'PIN já utilizado. Cadastro recusado.', 10: 'confirmação do PIN divergente.', 5: 'tamanho de PIN inválido.', 1: 'confirmação pressionada sem digitar PIN.'}
            if detail in messages:
                return '' + messages[detail]
        if method == 'bio' and detail == 1:
            return 'tecla de confirmação encerrou a leitura digital antes de concluir o cadastro.'
    if state == 'FC' and method == 'bio' and detail > 0:
        return f'Falha no cadastro da digital; motivo não informado.'
    return f'Cadastro não concluído; motivo não informado.'


async def conclude(hass, ctx, event, persist, *, now=None):
    """One verified commit under the Registry lock; presentation is best effort."""
    if not isinstance(event, dict):
        return False
    try:
        async with ctx['lock']:
            data = _verified(hass, ctx, DOMAIN)
            if pending(data, 'credential') is not True or pending(data, 'profile') is not False:
                return False
            nonce = event.get('operation_id')
            if not isinstance(nonce, str) or len(nonce) != 32:
                return False
            from .enrollment_references import projection
            if projection(data).get('credential', {}).get('operation_id') != nonce:
                return False
            op = _current(data, 'credential', nonce)
            tx = op[FIELD]
            ieee = ctx['router'].snapshot().get('ieee_address')
            if ieee != tx['ieee']:
                return False
            now = time.time() if now is None else now
            outcome = classify(event, tx, now)
            if outcome is None or op.get(OUTCOME) not in (None, outcome):
                return False
            # Conflicting terminal evidence must not silently release a pending op.
            if (op['state'] == 'confirmed' and outcome != 'success'
                    or op['state'] in ('failed', 'cancelled') and op['state'] != outcome):
                return False
            if op['state'] == 'confirmed':
                rows = [r for r in data['credentials'] if r.get('record_id') == op.get('record_id')]
                if len(rows) != 1 or rows[0].get('credential_id') != event['credential_id']:
                    return False
            deadlines = ctx.get('enrollment_deadlines')
            if deadlines is None or not deadlines.matches_or_idle('credential', nonce):
                return False
            cancelled = op[CANCEL]
            live = ctx['registry'].operation_for_id(nonce)
            if outcome != 'success':
                ctx['registry'].close_ha_operation(nonce, outcome, f"RX36/{event['state'].upper()} detalhe={event['detail']}")
            live[OUTCOME] = outcome
            live[KEY] = live[CANCEL] = False
            await persist()
            checked = _current(_verified(hass, ctx, DOMAIN), 'credential', nonce)
            if checked[KEY] or checked[CANCEL] or checked.get(OUTCOME) != outcome:
                raise RuntimeError('Conclusão RX36 não verificada em disco')
            deadlines.cancel('credential', nonce)
            try:
                results, feedback = ctx.get('administrative_results'), ctx.get('enrollment_feedback')
                warning = profile_failure(ctx['persistence'].committed, ieee, outcome, now)
                if warning and results is not None and await results.set_result('profile_result', warning):
                    if feedback is not None and feedback.available:
                        feedback.start('profile')
                if feedback is not None and feedback.available and outcome == 'success':
                    feedback.set_credential(event['credential_id'])
                if results is not None:
                    await results.set_result('enrollment_physical_result', message(event, outcome, cancelled))
                if feedback is not None and feedback.available:
                    feedback.start('credential')
            except Exception:
                _LOGGER.exception('MFR: feedback RX36 indisponível')
            return True
    except Exception:
        _LOGGER.exception('MFR: conclusão RX36 não verificada; confira o estado antes de repetir')
        return False
