"""Shared RX36 observation classifier. No transport or Registry mutations."""
from datetime import datetime
import logging
import time

_LOGGER = logging.getLogger(__name__)


def classify(event, ieee, now):
    if (not isinstance(event, dict) or event.get('event') != 'enrollment'
            or not isinstance(ieee, str) or not ieee
            or not isinstance(event.get('ieee_addr'), str)
            or event['ieee_addr'].lower() != ieee.lower()
            or event.get('method') not in ('bio', 'pin')
            or not isinstance(event.get('state'), str)):
        return 'recusar'
    for key, low, high in (('user_id', 1, 65535), ('credential_id', 0, 65535),
                           ('progress', 0, 5), ('detail', 0, 255)):
        if type(event.get(key)) is not int or not low <= event[key] <= high:
            return 'recusar'
    try:
        at = datetime.fromisoformat(event['observed_at'].replace('Z', '+00:00'))
        if at.tzinfo is None or not -5 <= now - at.timestamp() <= 90:
            return 'recusar'
    except (KeyError, AttributeError, TypeError, ValueError, OverflowError, OSError):
        return 'recusar'
    method, state, step, detail, cid = (event[k] for k in ('method', 'state', 'progress', 'detail', 'credential_id'))
    state = state.upper()
    if state == '00' and step in ((0, 5) if method == 'bio' else (0, 2)):
        return 'inicio'
    if state == 'FC':
        if method == 'bio' and detail > 0:
            return 'falha'
        if step in ((1, 2, 3, 4) if method == 'bio' else (1,)):
            return 'progresso'
    if state == 'FF' and cid > 0 and detail == 0 and step == (5 if method == 'bio' else 1):
        return 'sucesso'
    if state == 'FD':
        return 'falha'
    if state == 'FE':
        return 'encerrado'
    return 'recusar'


def presentation(event, category):
    method, state, step, detail, cid, uid, at = (event[k] for k in ('method', 'state', 'progress', 'detail', 'credential_id', 'user_id', 'observed_at'))
    state = state.upper()
    if category == 'inicio':
        status = f"Coleta {'biométrica' if method == 'bio' else 'PIN'} iniciada na fechadura."
    elif category == 'progresso':
        status = f"Progresso informado pela fechadura: {step}/{5 if method == 'bio' else 1}."
    elif category == 'sucesso':
        status = 'coleta concluída na fechadura. A associação ao inventário exige confirmação da operação.'
    elif category == 'encerrado':
        status = 'coleta encerrada. É a resposta esperada quando se solicita cancelamento pelo HA.'
    elif state == 'FD' and detail == 0:
        status = 'Coleta encerrada sem conclusão.'
    elif state == 'FD' and method == 'pin' and detail in (1, 2, 5, 10):
        status = {1: 'Confirmação pressionada sem digitar PIN.', 2: 'PIN já utilizado.', 5: 'Tamanho do PIN inválido.', 10: 'Confirmação do PIN divergente.'}[detail]
    elif state == 'FD' and method == 'bio' and detail == 1:
        status = 'Leitura digital encerrada pela tecla de confirmação antes de completar o cadastro.'
    elif state == 'FC' and method == 'bio' and detail > 0:
        status = f'Falha no cadastro da digital; motivo não informado.'
    else:
        status = f'Cadastro não concluído; motivo não informado.'
    key = f'{uid}|{method}|{cid}|{state}|{step}|{detail}|{at}'
    return dict(progress=0 if category == 'inicio' else step, status=status,
                diagnostic=f'RX 36/{state} | usuário #{uid} | {method} | credencial #{cid} | {at}'), key


async def observe(ctx, event, prep, *, now=None):
    """Process only live routed messages. Capture preparation before awaiting the conclusion and recheck it under the writer lock."""
    monitor, store = ctx.get('enrollment_monitor'), ctx.get('enrollment_observation_storage')
    if monitor is None or store is None or prep is None:
        return False
    try:
        ieee = ctx['router'].snapshot().get('ieee_address')
        category = classify(event, ieee, time.time() if now is None else now)
        mode = ctx['enrollment_mode_storage'].mode
        if not prep['monitoring']:
            diagnostic = 'RX de cadastro recebido, mas acompanhamento local não estava preparado.'
        elif category == 'recusar':
            diagnostic = 'RX de cadastro ignorado: campos inválidos, origem não reconhecida ou horário antigo.'
        elif (event['user_id'] != prep['user_id'] or event['method'] != prep['method']
              or mode not in ('Digital', 'PIN') or event['method'] != ('bio' if mode == 'Digital' else 'pin')):
            diagnostic = 'RX ignorado: usuário ou modalidade diferentes do acompanhamento preparado.'
        else:
            changes, key = presentation(event, category)
            return await monitor.record(store, changes, key, prep['token'], category in ('sucesso', 'falha', 'encerrado'), expected=prep)
        return await monitor.record(store, {'diagnostic': diagnostic}, None, '', False, expected=prep)
    except Exception:
        _LOGGER.exception('MFR: observação RX36 indisponível')
        return False
