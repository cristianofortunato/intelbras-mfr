"""Separate an expired response window from evidence of physical failure."""
from datetime import datetime, timezone

ACTIONS = frozenset(('temporary_create', 'temporary_edit', 'temporary_delete'))
PENDING = frozenset(('queued', 'published', 'transport_accepted', 'dispatch_uncertain'))
RESPONSE_WINDOW = 120
CONFIRMATION_DELIVERY_WINDOW = 180


def is_delete_retry(op, previous):
    """Only an explicitly linked attempt for the same immutable credential."""
    return (op.get('retry_of') == previous.get('id')
            and op.get('action') == previous.get('action') == 'temporary_delete'
            and op.get('generation') == previous.get('generation')
            and op.get('record_id') == previous.get('record_id')
            and op.get('profile') == previous.get('profile'))


def unresolved(data):
    operations = [op for op in data['operations'] if op['generation'] == data['generation']]
    by_id = {}
    superseded = set()
    for op in operations:
        previous = by_id.get(op.get('retry_of'))
        # Keep the original review during dispatch and after a failed local
        # attempt. A new unknown or resolved physical outcome takes its place.
        if (previous is not None and is_delete_retry(op, previous)
                and op['state'] in ('inconclusive', 'confirmed', 'reviewed_absent')):
            superseded.add(previous['id'])
        by_id[op['id']] = op
    return [op for op in operations if op['action'] in ACTIONS
            and op['state'] == 'inconclusive' and op['id'] not in superseded]


def delete_retry_target(data, op, at=None):
    """Return the exact current credential, or None if a retry is unsafe."""
    if (op is None or op.get('action') != 'temporary_delete'
            or op not in unresolved(data)
            or any(other['state'] in PENDING for other in data['operations'])):
        return None
    profile = op['profile']
    ref, cid = profile.get('reference_id'), profile.get('credential_id')
    if not all(type(v) is int and 1 <= v <= 65535 for v in (ref, cid)):
        return None
    index = data['operations'].index(op)
    if any(other['generation'] == op['generation'] and other['action'] in ACTIONS
           and other['profile'].get('reference_id') == ref
           and not (other['state'] in ('failed', 'cancelled') and is_delete_retry(other, op))
           for other in data['operations'][index+1:]):
        return None
    current = [r for r in data['temporary_pins'] if r['generation'] == op['generation']]
    rows = [r for r in current if r['reference_id'] == ref and r['state'] != 'retired']
    if len(rows) != 1:
        return None
    row = rows[0]
    at = int(datetime.now(timezone.utc).timestamp()) if at is None else at
    if (row['record_id'] != op.get('record_id') or row['credential_id'] != cid
            or row['state'] != 'confirmed' or row.get('consumed_at')
            or type(row.get('end_epoch')) is not int or row['end_epoch'] <= at):
        return None
    # Do not use an old physical slot if a newer record has reused it, or
    # if another still-usable or unresolved record could own that slot.
    from .capacity import temporary_in_use
    uncertain = uncertain_records(data)
    row_index = current.index(row)
    if any(other is not row and other['credential_id'] == cid and
           (i > row_index or temporary_in_use(other, op['generation'], at)
            or other['record_id'] in uncertain)
           for i, other in enumerate(current)):
        return None
    return row


def uncertain_records(data):
    return {op['record_id'] for op in unresolved(data) if op.get('record_id')}


def expire(registry, in_flight=(), at=None):
    """Release only the global interlock; never invent a physical outcome."""
    at = datetime.now(timezone.utc) if at is None else at
    changed = False
    for op in registry.data['operations']:
        if op['action'] not in ACTIONS or op['state'] not in PENDING or op['id'] in in_flight:
            continue
        try:
            started = datetime.fromisoformat(op['at'].replace('Z', '+00:00'))
            if started.tzinfo is None or (at - started).total_seconds() <= RESPONSE_WINDOW:
                continue
        except (TypeError, ValueError, AttributeError, OverflowError):
            continue
        registry.set_operation_state(op['id'], 'inconclusive', 'Sem confirmação física dentro do prazo; resultado desconhecido')
        changed = True
    return changed


def observe_creation_access(registry, credential_id, observed):
    """Record possible one-time use before the create confirmation arrives."""
    data = registry.data
    matching = False
    for op in data['operations']:
        if (op['action'] != 'temporary_create' or op['generation'] != data['generation']
                or op['state'] not in PENDING | {'inconclusive'}
                or op['profile'].get('mode') != 'one_time'):
            continue
        try:
            started = datetime.fromisoformat(op['at'].replace('Z', '+00:00'))
            if not -2 <= (observed - started).total_seconds() <= CONFIRMATION_DELIVERY_WINDOW:
                continue
        except (TypeError, ValueError, AttributeError, OverflowError):
            continue
        matching = True
        if not creation_access_seen(data, op['id'], credential_id):
            registry.event('temporary_creation_access_observed', operation_id=op['id'],
                           credential_id=credential_id, observed_at=observed.isoformat())
    return matching


def creation_access_seen(data, operation_id, credential_id):
    return any(entry.get('action') == 'temporary_creation_access_observed'
               and entry.get('operation_id') == operation_id
               and entry.get('credential_id') == credential_id for entry in data['history'])


def requested_validity_ended(op, at):
    """Display-only expiry; an unknown physical slot remains reserved."""
    end = op.get('profile', {}).get('end_epoch')
    return (op.get('action') == 'temporary_create' and op.get('state') == 'inconclusive'
            and type(end) is int and end > 0 and at > end)


def creation_no_longer_competes(op, observed, zone, clock):
    """Use fresh, matching clock evidence before ruling out an expired schedule.

    Clock observations support attribution, not physical deletion. Missing or
    stale evidence leaves the access anonymous. Allow a margin for clock drift.
    """
    if not requested_validity_ended(op, observed.timestamp()) or not zone or op.get('time_zone') != zone:
        return False
    if not isinstance(clock, dict) or clock.get('time_zone') != zone:
        return False
    try:
        from zoneinfo import ZoneInfo
        stamp = datetime.fromisoformat(clock['observed_at'].replace('Z', '+00:00'))
        if stamp.tzinfo is None or not 0 <= (observed - stamp).total_seconds() <= 300:
            return False
        drift = clock['drift_seconds']
        if type(drift) is not int or abs(drift) > 15 or clock.get('within_15_seconds') is not True:
            return False
        offset = observed.astimezone(ZoneInfo(zone)).utcoffset().total_seconds()
        if clock.get('timezone_offset_seconds') != offset:
            return False
        if stamp.astimezone(ZoneInfo(zone)).utcoffset().total_seconds() != offset:
            return False
        end = op['profile']['end_epoch']
        return stamp.timestamp() > end + 300 and observed.timestamp() > end + 300
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return False


def creation_excluded_by_slot_cycle(data, unknown, row, observed):
    """A completed later allocation/deletion cycle fences an older unknown slot.

    This is restricted by the caller to the model with observed exclusive slot
    reuse. A confirmation for a different slot or an unverified retirement
    cannot exclude an unknown creation. No reservation is released here.
    """
    from .access_classifier import parse_time
    operations = data['operations']
    generation = data['generation']
    cid = row['credential_id']
    unknown_at = parse_time(unknown.get('at'))
    if (unknown_at is None or unknown.get('generation') != generation or unknown.get('record_id')
            or unknown.get('profile', {}).get('credential_id') is not None):
        return False
    competing = [r for r in data['temporary_pins']
                 if r.get('record_id') != row['record_id'] and r.get('generation') == generation
                 and r.get('credential_id') == cid and r.get('state') == 'confirmed'
                 and not r.get('consumed_at')]
    def proof(action, record, after, before):
        event_name = {'temporary_create': 'temporary_created_confirmed',
                      'temporary_delete': 'temporary_deleted_confirmed'}[action]
        matches = []
        for op in operations:
            if (op.get('action') != action or op.get('state') != 'confirmed'
                    or op.get('generation') != generation or op.get('record_id') != record['record_id']
                    or op.get('profile', {}).get('reference_id') != record['reference_id']):
                continue
            started, ended = parse_time(op.get('at')), parse_time(op.get('updated_at'))
            if started is None or ended is None or not after <= started <= ended <= before:
                continue
            if action == 'temporary_delete' and op['profile'].get('credential_id') != cid:
                continue
            if any(h.get('action') == event_name and h.get('operation_id') == op['id']
                   and h.get('record_id') == record['record_id'] and h.get('reference_id') == record['reference_id']
                   and h.get('credential_id') == cid for h in data['history']):
                matches.append((started, ended))
        return matches[0] if len(matches) == 1 else None
    from datetime import timedelta
    fence = unknown_at + timedelta(seconds=CONFIRMATION_DELIVERY_WINDOW)
    current = proof('temporary_create', row, fence, observed)
    if current is None:
        return False
    for previous in data['temporary_pins']:
        if (previous.get('record_id') == row['record_id'] or previous.get('generation') != generation
                or previous.get('credential_id') != cid or previous.get('state') != 'retired'):
            continue
        created = proof('temporary_create', previous, fence, current[0])
        if not created or not proof('temporary_delete', previous, created[1], current[0]):
            continue
        # An expired historical record cannot compete if a verified later
        # allocation/deletion cycle also fences that record. Keep it intact.
        def fenced(record):
            started = parse_time(record.get('created_at'))
            updated = parse_time(record.get('updated_at'))
            end = record.get('end_epoch')
            return (started is not None and updated is not None
                    and started <= updated < created[0]
                    and type(end) is int and 0 < end < observed.timestamp())
        if all(fenced(record) for record in competing):
            return True
    return False
