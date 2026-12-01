"""Persist the exact enrollment identity in the Registry operation. Publication records local intent, not physical confirmation."""
from __future__ import annotations

from datetime import datetime, timezone

from .enrollment_transaction_engine import DURATIONS, valid_transaction

FIELD = 'enrollment_transaction'
ACTIONS = {'user_create': 'profile', 'enroll_bio': 'credential', 'enroll_pin': 'credential'}
ACTIVE = ('queued', 'published', 'transport_accepted', 'dispatch_uncertain')


def valid_binding(op):
    tx = op.get(FIELD)
    action = op.get('action')
    return (valid_transaction(tx) and ACTIONS.get(action) == tx['kind']
            and tx['operation_id'] == op.get('id')
            and type(op.get('user_id')) is int and tx['user_id'] == op['user_id']
            and type(op.get('generation')) is int and tx['generation'] == op['generation']
            and (action == 'user_create' or action == 'enroll_' + tx['method']))


def prepare_binding(repo, operation_id, method, ieee, now=None):
    """Validate before mutation; called under the Registry lock before publish."""
    op = repo.operation_for_id(operation_id)
    if (op is None or op.get('state') != 'queued' or FIELD in op
            or op.get('action') not in ACTIONS
            or op.get('generation') != repo.data['generation']):
        raise ValueError('Operação de cadastro não está enfileirada na geração atual')
    kind = ACTIONS[op['action']]
    now = int(datetime.now(timezone.utc).timestamp()) if now is None else now
    tx = dict(kind=kind, user_id=op['user_id'], method=method, operation_id=operation_id,
              ieee=ieee, generation=op['generation'], started_at=now, deadline=now+DURATIONS[kind])
    if not valid_binding({**op, FIELD:tx}):
        raise ValueError('Identidade transacional de cadastro inválida')
    return tx


def persisted_binding(data, operation_id):
    """Return a detached exact identity; invalid data must not fall back silently."""
    rows = [op for op in data['operations'] if op.get('id') == operation_id]
    if len(rows) != 1 or FIELD not in rows[0]:
        return None
    if not valid_binding(rows[0]):
        raise ValueError('Identidade transacional persistida inválida')
    return dict(rows[0][FIELD])


