"""Local profile lifecycle. A radio slot is not a persistent person identity."""
from datetime import datetime, timezone
from uuid import uuid4
import re

ACTIVE = {'queued', 'published', 'transport_accepted', 'dispatch_uncertain'}
MARKERS = ('enrollment_pending', 'enrollment_review_required', 'enrollment_cancel_attempted')
RECEIPT = 'user_removal_cf00_native_received'
COMMIT = 'user_removal_cf00_native_committed'
# Avoid immediate reuse within the longest enrollment correlation window.
REUSE_DELAY = 120


def valid_profile_id(value):
    return isinstance(value, str) and re.fullmatch('[a-f0-9]{32}', value) is not None


def initialize_identities(data):
    changed = False
    for user in data['users'].values():
        if 'profile_id' not in user:
            user['profile_id'] = uuid4().hex
            changed = True
    return changed


def proof(data, user):
    """Only the exact native deletion receipt AND durable commit release a slot."""
    if user.get('state') != 'retired':
        return None
    keys = ('user_id', 'generation', 'name')
    events = data['history']
    for event in reversed(events):
        if event.get('action') != COMMIT or any(event.get(k) != user.get(k) for k in keys):
            continue
        if event.get('profile_id') is not None and event['profile_id'] != user.get('profile_id'):
            continue
        stamp = event.get('started_at')
        if type(stamp) is not int or stamp <= 0:
            continue
        if any(r.get('action') == RECEIPT and all(r.get(k) == event.get(k) for k in (*keys, 'started_at', 'profile_id')) for r in events):
            return event
    return None


def legacy_proof(data, user):
    """Recognize the pre-profile-identity retirement transaction.

    Old versions persisted an immutable pre-retirement snapshot and an explicit
    physical-confirmation audit event. Both must match the retired row. Do not
    infer deletion from state or reason alone, or override incomplete native
    receipts. New snapshots already have a profile_id and cannot use this path.
    """
    if (user.get('state') != 'retired' or user.get('generation') != data.get('generation')
            or user.get('retired_reason') != 'exclusao fisica previamente confirmada'):
        return None
    keys = ('user_id', 'generation', 'name')
    def same(row):
        return all(row.get(k) == user.get(k) for k in keys)
    stamp = user.get('retired_at')
    try:
        dt = datetime.fromisoformat(stamp.replace('Z', '+00:00'))
        if dt.tzinfo is None:
            return None
        retired_epoch = int(dt.timestamp())
        if not 0 < retired_epoch <= datetime.now(timezone.utc).timestamp():
            return None
    except (AttributeError, ValueError, TypeError, OverflowError, OSError):
        return None
    # A native receipt/commit for this slot without a matching pair must remain
    # reserved, rather than being reinterpreted by the legacy migration.
    if any(e.get('action') in (RECEIPT, COMMIT) and
           e.get('user_id') == user.get('user_id') and e.get('generation') == user.get('generation')
           for e in data['history']):
        return None
    if any(c.get('user_id') == user.get('user_id') and c.get('state') != 'retired'
           for c in data['credentials']):
        return None
    snapshots = [s for s in data.get('user_snapshots', []) if same(s)
                 and s.get('profile_id') is None and s.get('state') == 'confirmed'
                 and s.get('created_at') == user.get('created_at')
                 and s.get('snapshot_reason') == 'physical_deletion_confirmed'
                 and s.get('snapshot_at') == stamp]
    if len(snapshots) != 1:
        return None
    events = [e for e in data['history'] if same(e)
              and e.get('profile_id') is None
              and e.get('action') == 'user_retired_locally_after_physical_confirmation'
              and e.get('evidence') == 'confirmed_cf00_external_v39']
    for event in reversed(events):
        try:
            event_dt = datetime.fromisoformat(event['at'].replace('Z', '+00:00'))
            if event_dt.tzinfo is None:
                continue
            if 0 <= (event_dt - dt).total_seconds() <= 2:
                return {'at': stamp, 'started_at': retired_epoch}
        except (KeyError, AttributeError, ValueError, TypeError, OverflowError):
            continue
    return None


def purge_confirmed(data):
    """Remove full retired profiles only when all transactions are conclusively idle.

    Called under the registry lock AFTER deletion recovery released its durable
    latch, or before allocation with the same interlocks. No radio side effects.
    Retain a small numeric release marker, not a retired user or credential.
    """
    if any(op.get('state') in ACTIVE or any(op.get(k) is True for k in MARKERS) for op in data['operations']):
        return 0
    candidates = [(key, user, proof(data, user) or legacy_proof(data, user)) for key, user in data['users'].items() if user.get('state') == 'retired']
    candidates = [(key, user, event) for key, user, event in candidates if event is not None]
    if not candidates:
        return 0
    ids = {u['user_id'] for _, u, _ in candidates}
    records = {c['record_id'] for c in data['credentials'] if c['user_id'] in ids}
    removed_ops = {op['id'] for op in data['operations'] if op['user_id'] in ids}
    refs = data.get('enrollment_operation_references')
    if isinstance(refs, dict):
        for kind, nonce in refs.items():
            if nonce in removed_ops:
                refs[kind] = None
    data['operations'][:] = [op for op in data['operations'] if op['id'] not in removed_ops]
    data['credentials'][:] = [c for c in data['credentials'] if c['user_id'] not in ids]
    data['user_snapshots'][:] = [u for u in data.get('user_snapshots', []) if u.get('user_id') not in ids]
    # The SQLite access journal already stores a display snapshot. Do not touch it.
    data['history'][:] = [e for e in data['history'] if e.get('user_id') not in ids and e.get('record_id') not in records and e.get('operation_id') not in removed_ops]
    released = data.setdefault('released_user_ids', {})
    for key, user, event in candidates:
        # Start delay from the confirmed commit rather than the request if possible.
        try:
            t = int(datetime.fromisoformat(event['at'].replace('Z', '+00:00')).timestamp())
        except (KeyError, ValueError, TypeError, OverflowError):
            t = int(datetime.now(timezone.utc).timestamp())
        released[key] = max(t, event['started_at']) + REUSE_DELAY
        del data['users'][key]
    return len(candidates)


def allocate(data, now=None):
    """Lowest currently available local slot; not a physical occupancy query."""
    now = int(datetime.now(timezone.utc).timestamp()) if now is None else now
    reserved = data.get('released_user_ids', {})
    return next((i for i in range(1, 65536) if str(i) not in data['users'] and reserved.get(str(i), 0) <= now), None)
