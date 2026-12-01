"""Reference IDs correlate temporary-PIN commands; not physical credential slots."""
from datetime import datetime, timezone

REUSE_DELAY = 120


def reusable_reference(data, now=None):
    """Fallback after the initial monotonic 16-bit sequence is exhausted.

    Reuse only a reference whose last operation is an exact confirmed physical
    deletion. Local expiry, consumption, or uncertain commands never free it.
    """
    now = datetime.now(timezone.utc).timestamp() if now is None else now
    latest = {}
    for op in data['operations']:
        if op.get('action', '').startswith('temporary_'):
            latest[op.get('profile', {}).get('reference_id')] = op
    rows = {r['record_id']: r for r in data['temporary_pins']}
    occupied = {r['reference_id'] for r in rows.values() if r['state'] != 'retired'}
    evidence = {(e.get('operation_id'), e.get('record_id'), e.get('reference_id'), e.get('credential_id'))
                for e in data['history'] if e.get('action') == 'temporary_deleted_confirmed'}
    for ref in sorted(k for k in latest if type(k) is int and 1 <= k <= 65535):
        op = latest[ref]
        row = rows.get(op.get('record_id'))
        if (ref in occupied or op.get('action') != 'temporary_delete' or op.get('state') != 'confirmed'
                or row is None or row['state'] != 'retired' or row['reference_id'] != ref
                or row['credential_id'] != op['profile'].get('credential_id')
                or row['generation'] != op['generation']
                or (op['id'], row['record_id'], ref, row['credential_id']) not in evidence):
            continue
        try:
            deleted_at = datetime.fromisoformat(row['retired_at'].replace('Z', '+00:00'))
            confirmed_at = datetime.fromisoformat(op['updated_at'].replace('Z', '+00:00'))
            if deleted_at.tzinfo is None or confirmed_at.tzinfo is None:
                continue
            if now - max(deleted_at.timestamp(), confirmed_at.timestamp()) >= REUSE_DELAY:
                return ref
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
            continue
    return None
