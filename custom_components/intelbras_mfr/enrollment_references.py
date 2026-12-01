"""Exact enrollment references stored in the verified Registry."""
from __future__ import annotations

import re


from .enrollment_operation import ACTIONS, FIELD, valid_binding

KEY = 'enrollment_operation_references'
KINDS = ('credential', 'profile')


def exact_operation(data, kind, nonce):
    if not isinstance(nonce, str) or re.fullmatch(r'[a-f0-9]{32}', nonce) is None:
        return None
    rows = [op for op in data['operations'] if op.get('id') == nonce]
    if len(rows) != 1 or ACTIONS.get(rows[0].get('action')) != kind:
        return None
    return rows[0]


def valid_references(data):
    refs = data.get(KEY, {})
    if not isinstance(refs, dict) or not set(refs).issubset(KINDS):
        return False
    for kind, nonce in refs.items():
        if nonce is not None:
            op = exact_operation(data, kind, nonce)
            if op is None or type(op.get('user_id')) is not int or not 1 <= op['user_id'] <= 65535:
                return False
    return True


def track_published(data, op):
    """Called under Registry lock in the SAME commit as native publication."""
    if op.get('state') != 'published' or not valid_binding(op):
        raise ValueError('Referência de cadastro sem identidade publicada válida')
    data.setdefault(KEY, {kind: None for kind in KINDS})[op[FIELD]['kind']] = op['id']



def ready(data):
    if data is None or not valid_references(data):
        return False
    refs = data.get(KEY, {})
    if set(refs) == set(KINDS):
        return True
    # A pristine installation has nothing to import. Never guess from history.
    return KEY not in data and not any(op.get('action') in ACTIONS for op in data['operations'])


def projection(data):
    """IDs only, from the exact committed references; no inferred recency."""
    if not ready(data):
        return {}
    result = {}
    for kind in KINDS:
        op = exact_operation(data, kind, data.get(KEY, {}).get(kind))
        if op is not None and type(op.get('user_id')) is int and 1 <= op['user_id'] <= 65535:
            result[kind] = {'operation_id': op['id'], 'user_id': op['user_id']}
    return result


def metadata(data, ieee):
    """Project only exact, current-generation native identities on the bound device.

    Historical references without a native binding remain visible as references,
    never reconstructed as a new transaction. No PIN or raw payload is exposed.
    """
    result = {}
    for kind, ref in projection(data).items():
        op = exact_operation(data, kind, ref['operation_id'])
        if not valid_binding(op) or op['generation'] != data['generation']:
            continue
        tx = op[FIELD]
        if tx['ieee'] != ieee:
            continue
        value = {'method': tx['method'], 'started_at': tx['started_at']}
        if kind == 'profile':
            name = op.get('enrollment_profile_name')
            if not isinstance(name, str) or not name.strip() or len(name) > 80:
                continue
            value['name'] = name
        result[kind] = value
    return result


