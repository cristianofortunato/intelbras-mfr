"""Local rename form. Bind the reviewed person to a verified Registry snapshot.

No entity draft, no MQTT, no physical enrolment or allocation of a user ID.
"""
import hashlib
import hmac
import json
import secrets

from homeassistant.exceptions import HomeAssistantError
from .const import DOMAIN
from .enrollment_confirmation import committed_registry
from .selection import NativeSelectionEvents


class RenameForm:
    def __init__(self, hass, ctx, persist):
        self.hass, self.ctx, self.persist = hass, ctx, persist
        self.secret = secrets.token_bytes(32)

    def _current(self, context):
        if (not getattr(context, 'user_id', None) or not self.hass.is_running
                or self.hass.data.get(DOMAIN) is not self.ctx or self.ctx.get('origin') != 'entry'):
            raise HomeAssistantError('Formulário de nome indisponível.')
        selection = self.ctx['selection_events']
        repo = self.ctx['registry']
        data = committed_registry(repo, self.ctx['persistence'])
        snap = selection.p.snapshot()
        if data is None or snap is None or snap[1] != data['generation'] or not selection.active():
            raise HomeAssistantError('Inventário indisponível ou não verificado.')
        view = selection.view('user')
        owner = NativeSelectionEvents._owner(snap[0], view[1], snap[1]) if view and not selection.name_pending else None
        if owner is None:
            return None, None
        uid = owner['id']
        row = data['users'].get(str(uid))
        if (not isinstance(row, dict) or row.get('user_id') != uid or row.get('state') not in ('planned', 'confirmed')
                or row.get('generation') != snap[1] or row.get('name') != owner['name']
                or row.get('state') != owner.get('status') or not isinstance(row.get('name'), str)):
            raise HomeAssistantError('A pessoa selecionada mudou. Recarregue o formulário.')
        # Relevant history distinguishes rename-away-and-back and reuse, even
        # when timestamps have only second resolution. Unrelated accesses do not.
        evidence = [e for e in data.get('history', []) if e.get('user_id') == uid and e.get('action') in (
            'user_registered_local', 'user_label_updated', 'user_confirmed_on_lock', 'user_retired_locally_after_physical_confirmation')]
        payload = json.dumps([context.user_id, data['generation'], view[1], row, evidence], sort_keys=True, ensure_ascii=False).encode()
        return row, hmac.new(self.secret, payload, hashlib.sha256).hexdigest()

    async def read(self, context):
        async with self.ctx['lock']:
            row, binding = self._current(context)
            return {'available': row is not None, 'name': row['name'] if row else '',
                    'selection': f"#{row['user_id']} · {row['name']}" if row else None,
                    'profile_id': row.get('profile_id') if row else None,
                    'binding': binding, 'transmitted': False}

    async def save(self, context, binding, name):
        if not isinstance(name, str) or not 0 < len(name.strip()) <= 80 or any(ord(c) < 32 or ord(c) == 127 for c in name):
            raise HomeAssistantError('Informe um nome válido de até 80 caracteres.')
        name = name.strip()
        async with self.ctx['lock']:
            row, expected = self._current(context)
            if row is None or not isinstance(binding, str) or not hmac.compare_digest(binding, expected):
                raise HomeAssistantError('A pessoa ou o nome mudou. Recarregue antes de salvar.')
            if row['name'] == name:
                return {'changed': False, 'name': name, 'transmitted': False}
            self.ctx['registry'].register_user(row['user_id'], name)
            await self.persist()
            return {'changed': True, 'name': name, 'transmitted': False}
