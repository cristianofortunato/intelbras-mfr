"""Validate the persisted identity and deadline of an enrollment operation."""
from __future__ import annotations

import math
import re


DURATIONS = {'credential': 120, 'profile': 60}
TX_KEYS = {'kind', 'user_id', 'method', 'operation_id', 'ieee', 'generation', 'started_at', 'deadline'}


def _time(value):
    return type(value) in (int, float) and math.isfinite(value) and 0 < value <= 4102444800


def _op(value):
    return isinstance(value, str) and re.fullmatch(r'[0-9a-f]{32}', value) is not None


def _ieee(value):
    return isinstance(value, str) and re.fullmatch(r'0x[0-9a-f]{16}', value) is not None


def valid_transaction(tx):
    return (isinstance(tx, dict) and set(tx) == TX_KEYS
            and isinstance(tx['kind'], str) and tx['kind'] in DURATIONS
            and type(tx['user_id']) is int and 1 <= tx['user_id'] <= 65535
            and tx['method'] in ('bio', 'pin') and _op(tx['operation_id'])
            and _ieee(tx['ieee']) and type(tx['generation']) is int and tx['generation'] >= 0
            and _time(tx['started_at']) and _time(tx['deadline'])
            and tx['deadline'] == tx['started_at'] + DURATIONS[tx['kind']])


