"""Durable access delivery. Recovery writes history, not live automation events."""
import logging
from datetime import datetime, timezone
from .access_classifier import classify, parse_time, positive, KINDS
from .account_link import linked_account, eligible
from .remote_access import actor_for, valid_token
from .enrollment_confirmation import committed_registry
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)
MAX_AGE = 86400
METHODS = frozenset(('inside','fingerprint','pin','temporary_pin','administrator_pin','remote'))
FIELDS = frozenset(('ieee_addr','observed_at','event','method','credential_id','access_ref_be32','remote_operation_id'))


def validated(raw, ieee, *, now=None):
    if not isinstance(raw, dict) or not set(raw) <= FIELDS or raw.get('event') != 'access' or raw.get('ieee_addr') != ieee or not ieee or raw.get('method') not in METHODS:
        return None
    if 'remote_operation_id' in raw and (raw['method'] != 'remote' or not valid_token(raw['remote_operation_id'])):
        return None
    at = parse_time(raw.get('observed_at'))
    now = now or datetime.now(timezone.utc)
    if at is None or not -2 <= (now-at).total_seconds() <= MAX_AGE:
        return None
    for key, maximum in (('credential_id',65535),('access_ref_be32',0xffffffff)):
        if key in raw and (type(raw[key]) is not int or not 0 <= raw[key] <= maximum):
            return None
    return raw


def delivery_key(event):
    return f"{event['ieee_addr']}|{event['observed_at']}|{event['method']}|{positive(event.get('credential_id'))}"


def stable_inventory(inventory, event):
    """Never attribute delayed personal access using an identity changed later."""
    kind, cid = KINDS.get(event['method']), positive(event.get('credential_id'))
    if not kind or not cid or inventory is None:
        return inventory
    at = parse_time(event['observed_at'])
    for row in inventory['credentials']:
        if row.get('kind') != kind or row.get('credential_id') != cid:
            continue
        created, updated = parse_time(row.get('created_at')), parse_time(row.get('updated_at'))
        if created is None or updated is None:
            return None
        if created <= at:
            owner = inventory['users'].get(str(row.get('user_id')))
            if updated > at or owner is None:
                return None
            owner_updated = parse_time(owner.get('updated_at'))
            if owner_updated is None or owner_updated > at:
                return None
    # A removed user may have had their credential rows purged. Do not use a
    # current mapping if a deletion or reset occurred after the observation.
    for h in inventory.get('history', ()):
        when = parse_time(h.get('at'))
        action = str(h.get('action',''))
        if when is not None and when > at and any(x in action for x in ('retir','delet','remov','reset','purge')):
            return None
    return inventory


async def recover(hass, ctx, raw, zone, save_registry):
    router, history = ctx['router'], ctx['access_history']
    generation = router.transport_generation
    def active():
        return hass.data.get(DOMAIN) is ctx and router.ready and router.transport_generation == generation and router.ieee == raw.get('ieee_addr')
    if not active():
        return False
    key = delivery_key(raw)
    seen = await history.contains(key)
    if seen is None or not active():
        return False
    if seen and raw['method'] != 'temporary_pin':
        return not ctx['persistence'].fault
    async with ctx['lock']:
        if not active():
            return False
        registry, persistence = ctx['registry'], ctx['persistence']
        inventory = committed_registry(registry,persistence)
        if inventory is None:
            return False
        match = None
        if raw['method'] == 'temporary_pin':
            count = len(registry.data['history'])
            match = registry.resolve_temporary_access(raw, zone, clock_observation=None,
                                                      model_id=router.model_id, recovery=True)
            if len(registry.data['history']) != count:
                await save_registry(hass)
            inventory = committed_registry(registry,persistence)
            if inventory is None:
                return False
        if seen:
            # The existing journal snapshot is immutable. A temporary access
            # may still need a verified consumption commit after a disk fault.
            return active()
        inventory = stable_inventory(inventory,raw)
        from zoneinfo import ZoneInfo
        try:
            display_zone = ZoneInfo(hass.config.time_zone)
        except (ValueError,TypeError,KeyError,AttributeError):
            display_zone = timezone.utc
        decision,event,_ = classify(raw,router.ieee,inventory,match,zone=display_zone,max_age=MAX_AGE)
        if decision['validation'] != 'ok' or decision['key'] != key:
            return False
        account_id = (actor_for(ctx, raw) if event['method'] == 'remote'
                      else linked_account(inventory,event))
    account_name = ''
    if account_id:
        try:
            user = await hass.auth.async_get_user(account_id)
            if eligible(user):
                account_name = user.name or 'Sem nome'
        except Exception:
            _LOGGER.exception('MFR: recovered access account lookup failed')
    if not active():
        return False
    return await history.append(event,key,account_name)
