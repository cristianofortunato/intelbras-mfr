"""Non-transmitting administrative selection API, bound to the reviewed inventory."""
import hashlib
import hmac
import json
import secrets
from homeassistant.exceptions import HomeAssistantError
from .const import DOMAIN
from .enrollment_confirmation import committed_registry
from .selection import USER_PLACEHOLDER, CREDENTIAL_PLACEHOLDER
from collections.abc import Mapping


def _mapping(value):
    if isinstance(value, Mapping):
        return dict(value)
    raise TypeError("Unexpected inventory value")

SELECTION_KINDS = ('user', 'credential')


class SelectionForm:
    def __init__(self, hass, ctx):
        self.hass, self.ctx = hass, ctx
        self.secret = secrets.token_bytes(32)

    def _events(self, context, kind):
        if (kind not in SELECTION_KINDS or not getattr(context, 'user_id', None)
                or not self.hass.is_running or self.hass.data.get(DOMAIN) is not self.ctx
                or self.ctx.get('origin') != 'entry'):
            raise HomeAssistantError('Seleção administrativa indisponível.')
        return self.ctx['selection_events']

    def _read_locked(self, context, kind):
        events = self._events(context, kind)
        data = committed_registry(self.ctx['registry'], self.ctx['persistence'])
        snap = events.p.snapshot()
        view = events.view(kind)
        available = bool(data is not None and snap is not None and view is not None
                         and snap[1] == data['generation'] and events.active()
                         and not events.name_pending and events.generation == snap[1])
        result = {'kind': kind, 'available': available, 'options': [], 'selected': None,
                  'binding': None, 'transmitted': False}
        if not available:
            return result
        options, selected = view
        rows, generation = snap
        # Do not issue a token for an outdated projection, even if the
        # committed Registry has already changed but the HA state has not.
        user_view = events.view('user')
        for label in user_view[0]:
            if label == USER_PLACEHOLDER:
                continue
            owner = events._owner(rows, label, generation)
            row = data['users'].get(str(owner['id'])) if owner else None
            if (not row or row.get('user_id') != owner['id'] or row.get('name') != owner['name']
                    or row.get('generation') != generation or row.get('state') != owner.get('status')
                    or row.get('profile_id') != owner.get('profile_id')):
                result['available'] = False
                return result
        if kind == 'credential':
            owner = events._owner(rows, user_view[1], generation)
            for label in options:
                if label == CREDENTIAL_PLACEHOLDER:
                    continue
                identity = events._identity(owner, label, generation)
                if (identity is None or not identity[3] or sum(1 for c in data['credentials']
                        if c.get('user_id') == owner['id'] and c.get('state') == 'confirmed'
                        and (c.get('kind'), c.get('credential_id'), c.get('generation'), c.get('record_id')) == identity) != 1):
                    result['available'] = False
                    return result
        # Include identity evidence as well as the current inventory. Ordinary
        # access events and temporary PIN activity must not invalidate a choice.
        evidence = [e for e in data.get('history', []) if e.get('action') in (
            'user_registered_local', 'user_label_updated', 'user_confirmed_on_lock',
            'user_retired_locally_after_physical_confirmation',
            'credential_confirmed_on_lock', 'credential_retired_locally')]
        inventory = [data['generation'], data['users'], data['credentials'],
                     data.get('user_snapshots', []), evidence]
        # Never return the inventory itself or store the digest in an entity.
        payload = json.dumps([context.user_id, kind, inventory, snap, events.user,
                              events.credential, events.credential_identity, options, selected],
                             sort_keys=True, ensure_ascii=False, default=_mapping).encode()
        selected_owner = events._owner(rows, user_view[1], generation)
        result.update(profile_id=selected_owner.get("profile_id") if selected_owner else None,
                      options=list(options), selected=selected,
                      binding=hmac.new(self.secret, payload, hashlib.sha256).hexdigest())
        return result

    async def read(self, kind, context):
        events = self._events(context, kind)
        async with events.p.lock:
            return self._read_locked(context, kind)

    async def snapshot(self, context):
        events = self._events(context, 'user')
        async with events.p.lock:
            user = self._read_locked(context, 'user')
            credential = self._read_locked(context, 'credential')
            available = user['available'] and credential['available']
            return {'available': available,
                    'user': user['selected'] if available else None,
                    'credential': credential['selected'] if available else None,
                    'transmitted': False}

    async def choose(self, kind, context, binding, option, expected_profile_id=None):
        events = self._events(context, kind)
        def verify():
            current = self._read_locked(context, kind)
            if (not current['available'] or not isinstance(binding, str)
                    or not hmac.compare_digest(binding, current['binding'])
                    or option not in current['options']):
                raise HomeAssistantError('Seleção ou inventário alterado. Recarregue e escolha novamente.')
            if expected_profile_id is not None:
                snap = events.p.snapshot()
                owner = events._owner(snap[0], option if kind == 'user' else events.view('user')[1], snap[1]) if snap else None
                if owner is None or owner.get('profile_id') != expected_profile_id:
                    raise HomeAssistantError('Esta pessoa não está mais disponível.')
        try:
            await events.choose_option(kind, option, context, verify=verify)
        except ValueError as exc:
            raise HomeAssistantError(str(exc)) from exc
        return await self.read(kind, context)
