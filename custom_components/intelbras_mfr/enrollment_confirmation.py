"""Evaluate enrollment evidence from the private post-commit Registry callback. No MQTT or Registry mutations."""
from __future__ import annotations

from datetime import datetime

from .enrollment_transaction_engine import valid_transaction


def _positive_id(value):
    return type(value) is int and 1 <= value <= 65535


def committed_registry(registry, persistence):
    """Use the last verified snapshot, not the mutable sensor or message."""
    data = persistence.committed
    if (persistence.fault or not isinstance(data, dict) or registry.data != data
            or type(data.get('generation')) is not int or data['generation'] < 0
            or not isinstance(data.get('users'), dict)
            or not isinstance(data.get('operations'), list)
            or not isinstance(data.get('credentials'), list)):
        return None
    return data


def registry_proof(registry, persistence, tx, event):
    data = committed_registry(registry, persistence)
    if data is None or not valid_transaction(tx) or not isinstance(event, dict):
        return False
    if (data['generation'] != tx['generation'] or event.get('operation_id') != tx['operation_id']
            or event.get('ieee_addr') != tx['ieee'] or event.get('application_confirmed') is not True
            or not _positive_id(event.get('user_id')) or event['user_id'] != tx['user_id']):
        return False
    ops = [op for op in data['operations'] if isinstance(op, dict) and op.get('id') == tx['operation_id']]
    owners = [u for u in data['users'].values() if isinstance(u, dict) and u.get('user_id') == tx['user_id']]
    if len(ops) != 1 or len(owners) != 1:
        return False
    op, owner = ops[0], owners[0]
    if (op.get('state') != 'confirmed' or op.get('generation') != tx['generation']
            or type(op.get('generation')) is not int or type(owner.get('generation')) is not int
            or not _positive_id(owner.get('user_id'))
            or owner.get('state') != 'confirmed' or owner.get('generation') != tx['generation']):
        return False
    if tx['kind'] == 'profile':
        evidence = registry.user_policy_evidence(tx['user_id'])
        return (event.get('event') == 'user_created' and isinstance(evidence, dict)
                and evidence.get('source') == 'correlated_cd00'
                and evidence.get('operation_id') == tx['operation_id'])
    cid, record = event.get('credential_id'), op.get('record_id')
    if (event.get('event') != 'credential_created' or event.get('kind') != tx['method']
            or not _positive_id(cid) or op.get('action') != 'enroll_' + tx['method']
            or not isinstance(record, str) or not record):
        return False
    records = [c for c in data['credentials'] if isinstance(c, dict) and c.get('record_id') == record]
    if len(records) != 1:
        return False
    c = records[0]
    return (_positive_id(c.get('user_id')) and _positive_id(c.get('credential_id'))
            and type(c.get('generation')) is int
            and c.get('user_id') == tx['user_id'] and c.get('credential_id') == cid
            and c.get('kind') == tx['method'] and c.get('state') == 'confirmed'
            and c.get('generation') == tx['generation'])


def normalize(states, registry, router, event):
    """Capture only the exact persisted native identity; never synthesize an RX36 from a commit."""
    kind = {'user_created': 'profile', 'credential_created': 'credential'}.get(event.get('event'))
    if kind is None or not router.ready or not isinstance(router.ieee, str):
        return None
    from .enrollment_operation import persisted_binding
    tx = persisted_binding(registry.data, event.get('operation_id'))
    if tx is None or tx['kind'] != kind or tx['ieee'] != router.ieee or tx['generation'] != registry.data.get('generation'):
        return None
    if not valid_transaction(tx) or event.get('operation_id') != tx['operation_id']:
        return None
    try:
        observed = datetime.fromisoformat(event['observed_at'].replace('Z', '+00:00'))
        if observed.tzinfo is None:
            return None
        at = observed.timestamp()
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError, OSError):
        return None
    response = {**event, 'observed_at': at, 'generation': tx['generation']}
    if isinstance(response.get('ieee_addr'), str):
        response['ieee_addr'] = response['ieee_addr'].lower()
    return tx, response


