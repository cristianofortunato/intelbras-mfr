"""Persist a correlated RX36/timeout outcome, independent of presentation text.

The persistent native pending/review markers own release. A recorded RX36 success
is not application confirmation and never creates a credential or sends MQTT.
"""
from __future__ import annotations

import logging
import time

from homeassistant.exceptions import HomeAssistantError
from .const import DOMAIN
from .enrollment_confirmation import committed_registry
from .enrollment_operation import FIELD, valid_binding
from .enrollment_references import exact_operation, metadata, projection as references
from .enrollment_pending import state as pending_state, latch_state, REVIEW

_LOGGER = logging.getLogger(__name__)
OUTCOMES = ('success', 'failed', 'cancelled', 'timeout', 'restart')
UNCERTAIN = ('timeout', 'restart')
KEY = 'enrollment_outcome'


def valid_outcome(op):
    return (valid_binding(op) and op[FIELD]['kind'] == 'credential'
            and op.get(KEY) in OUTCOMES)


def _current_outcome(data, ieee):
    """No historical guesses or fallback to the display message."""
    if data is None:
        return None
    ref = references(data).get('credential', {})
    op = exact_operation(data, 'credential', ref.get('operation_id'))
    if (op is None or not valid_outcome(op) or op['generation'] != data['generation']
            or op[FIELD]['ieee'] != ieee):
        return None
    return op


def projection(data, ieee):
    op = _current_outcome(data, ieee)
    return op[KEY] if op is not None else None


def failure_message(data, ieee):
    """Expose only recognized reasons from the exact committed enrollment."""
    op = _current_outcome(data, ieee)
    if (op is None or op[KEY] not in ('failed', 'cancelled')
            or op.get('state') != op[KEY] or pending_state(data, 'credential') != 'off'):
        return None
    if op[KEY] == 'cancelled':
        return 'O cadastro foi cancelado.'
    detail = op.get('detail')
    if op[FIELD]['method'] == 'pin':
        messages = {
            'RX36/FD detalhe=2': 'Este PIN já está cadastrado. Escolha outro PIN.',
            'RX36/FD detalhe=5': 'O PIN tem uma quantidade de dígitos inválida. Confira o tamanho e tente novamente.',
            'RX36/FD detalhe=10': 'Os PINs digitados não coincidem. Digite a mesma senha nas duas etapas.',
            'RX36/FD detalhe=1': 'Nenhum PIN foi digitado antes da confirmação.',
        }
        if isinstance(detail, str) and detail in messages:
            return messages[detail]
    else:
        if detail == 'RX36/FD detalhe=1':
            return 'A leitura da digital foi encerrada antes de concluir o cadastro. Complete todas as leituras antes de confirmar.'
        if isinstance(detail, str) and detail.startswith('RX36/FC detalhe='):
            code = detail.removeprefix('RX36/FC detalhe=')
            if code.isascii() and code.isdecimal() and len(code) <= 3 and 1 <= int(code) <= 255:
                return 'A fechadura não conseguiu cadastrar a digital. O motivo específico não foi identificado. Confira o leitor e tente novamente.'
    if detail == 'RX36/FD detalhe=0':
        return 'O cadastro foi encerrado sem ser concluído.'
    return 'Não foi possível concluir o cadastro. O motivo específico não foi identificado.'


def profile_failure(data, ieee, outcome, now):
    if outcome not in ('failed', 'cancelled', 'timeout'):
        return None
    refs, meta = references(data), metadata(data, ieee)
    pr, cr = refs.get('profile', {}), refs.get('credential', {})
    pm, cm = meta.get('profile', {}), meta.get('credential', {})
    start, collected = pm.get('started_at'), cm.get('started_at')
    if (pr.get('user_id', 0) <= 0 or pr.get('user_id') != cr.get('user_id')
            or start is None or collected is None or collected < start - 5
            or not 0 <= now - start <= 240):
        return None
    # Only warn about an actually confirmed profile, not a local reservation.
    op = exact_operation(data, 'profile', pr.get('operation_id'))
    if op is None or op.get('state') != 'confirmed':
        return None
    return (f"O perfil de {pm['name']} já foi criado fisicamente, mas a primeira "
            "credencial NÃO teve confirmação de sucesso. Não recrie a pessoa. "
            "Use Cadastro para verificar ou continuar a coleta após conferência.")[:255]


async def record(hass, ctx, data, persist):
    """Serialize with the existing Registry; commit BEFORE pending can be cleared."""
    outcome, nonce = data['outcome'], data['operation_id']
    async with ctx['lock']:
        verified = committed_registry(ctx['registry'], ctx['persistence'])
        if (hass.data.get(DOMAIN) is not ctx or not hass.is_running
                or verified is None or outcome not in OUTCOMES
                or pending_state(verified, 'credential') != 'on'
                or pending_state(verified, 'profile') != 'off'
                or (outcome in UNCERTAIN and latch_state(verified, REVIEW) != 'on')):
            raise HomeAssistantError('Desfecho recusado: cadastro ou armazenamento indisponível')
        ref = references(verified).get('credential', {})
        op = exact_operation(verified, 'credential', nonce)
        if (op is None or ref.get('operation_id') != nonce or not valid_binding(op)
                or op['generation'] != verified['generation'] or op['state'] == 'queued'):
            raise HomeAssistantError('Desfecho não pertence ao cadastro pendente')
        ieee = ctx['router'].snapshot().get('ieee_address')
        if outcome not in UNCERTAIN and op[FIELD]['ieee'] != ieee:
            raise HomeAssistantError('Desfecho não pertence à fechadura atual')
        previous = op.get(KEY)
        if previous == outcome:
            return
        # An interrupted release may be recovered conservatively; never replace
        # an uncertain outcome with a later ordinary RX36 result.
        if previous is not None and outcome not in UNCERTAIN:
            raise HomeAssistantError('Desfecho anterior registrado; mantenha a pendência para revisão')
        live = ctx['registry'].operation_for_id(nonce)
        live[KEY] = outcome
        await persist()
        committed = committed_registry(ctx['registry'], ctx['persistence'])
        if committed is None:
            raise HomeAssistantError('Desfecho não verificado em disco')
        warning = profile_failure(committed, ieee, outcome, time.time())
        # This is presentation only. Never let a cosmetic error release or
        # invalidate the persistent outcome, or prevent timeout recovery.
        if warning and hass.data.get(DOMAIN) is ctx:
            try:
                results = ctx.get('administrative_results')
                feedback = ctx.get('enrollment_feedback')
                if results is not None and await results.set_result('profile_result', warning):
                    if feedback is not None and feedback.available:
                        feedback.start('profile')
            except Exception:
                _LOGGER.exception('MFR: aviso de primeira credencial indisponível')
