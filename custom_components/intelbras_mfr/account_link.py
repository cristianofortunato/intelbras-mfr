"""Local attribution only; never an authorization or physical credential."""
import hashlib
import hmac
import json
import re
import secrets
from datetime import datetime, timezone

from homeassistant.exceptions import HomeAssistantError
from .access_permissions import require
from .access_classifier import parse_time
from .const import DOMAIN
from .enrollment_confirmation import committed_registry
from .user_id_lifecycle import valid_profile_id


def eligible(user):
    return (user is not None and user.is_active
            and not getattr(user, 'system_generated', False)
            and valid_profile_id(user.id))


def account_badge(name: str) -> str:
    parts = [p for p in re.split(r'\s+', (name or '').strip()) if p]
    if not parts:
        return 'HA'
    if len(parts) == 1:
        letters = parts[0][:2]
    else:
        letters = parts[0][0] + parts[-1][0]
    return ''.join(ch for ch in letters if ch.isalnum()).upper()[:2] or 'HA'


def linked_account(inventory, event):
    """Unique confirmed personal credential only; no retroactive attribution."""
    if (inventory is None or event.get('credential_match_status') != 'identified'
            or event.get('credential_match_count') != 1
            or event.get('credential_kind') not in ('bio', 'pin')):
        return None
    row = inventory['users'].get(str(event.get('user_id')))
    if not row or row.get('state') != 'confirmed' or row.get('generation') != inventory['generation']:
        return None
    link = row.get('ha_account_link')
    if not isinstance(link, dict) or not valid_profile_id(row.get('profile_id')):
        return None
    since, observed = parse_time(link.get('since')), parse_time(event.get('observed_at'))
    if (link.get('profile_id') != row['profile_id'] or link.get('generation') != row['generation']
            or not valid_profile_id(link.get('account_id')) or since is None or observed is None or observed < since):
        return None
    return link['account_id']


class AccountLinkForm:
    def __init__(self, hass, ctx, persist):
        self.hass, self.ctx, self.persist = hass, ctx, persist
        self.secret = secrets.token_bytes(32)

    def current(self, context, profile_id, generation):
        data = committed_registry(self.ctx['registry'], self.ctx['persistence'])
        if (self.hass.data.get(DOMAIN) is not self.ctx or not self.hass.is_running
                or data is None or generation != data['generation']):
            raise HomeAssistantError('Cadastro indisponível ou alterado.')
        rows = [r for r in data['users'].values() if r.get('profile_id') == profile_id
                and r.get('generation') == generation and r.get('state') == 'confirmed']
        if len(rows) != 1:
            raise HomeAssistantError('Pessoa confirmada não encontrada.')
        row = rows[0]
        payload = json.dumps([context.user_id, generation, row], sort_keys=True).encode()
        return row, hmac.new(self.secret, payload, hashlib.sha256).hexdigest()

    async def _accounts_list(self):
        users = await self.hass.auth.async_get_users()
        return sorted(({'id': u.id, 'name': u.name or 'Sem nome', 'badge': account_badge(u.name or 'Sem nome')}
                      for u in users if eligible(u)),
                      key=lambda u: (u['name'].casefold(), u['id']))

    async def accounts(self, context):
        async with self.ctx['lock']:
            await require(self.hass, self.ctx, context, admin=True)
            return {'accounts': await self._accounts_list(), 'transmitted': False}

    async def read(self, context, profile_id, generation):
        async with self.ctx['lock']:
            await require(self.hass, self.ctx, context, admin=True)
            row, binding = self.current(context, profile_id, generation)
            accounts = await self._accounts_list()
            return {'profile_id': profile_id, 'generation': generation, 'name': row['name'],
                    'account_id': (row.get('ha_account_link') or {}).get('account_id', ''),
                    'accounts': accounts, 'binding': binding, 'transmitted': False}

    async def save(self, context, profile_id, generation, binding, account_id):
        async with self.ctx['lock']:
            await require(self.hass, self.ctx, context, admin=True)
            if account_id and not eligible(await self.hass.auth.async_get_user(account_id)):
                raise HomeAssistantError('Conta indisponível. Selecione outro usuário.')
            row, expected = self.current(context, profile_id, generation)
            if not hmac.compare_digest(binding, expected):
                raise HomeAssistantError('Cadastro alterado. Abra novamente antes de salvar.')
            old = (row.get('ha_account_link') or {}).get('account_id', '')
            if old != account_id:
                live = self.ctx['registry'].data['users'][str(row['user_id'])]
                if account_id:
                    live['ha_account_link'] = {'account_id': account_id, 'profile_id': profile_id,
                                               'generation': generation, 'since': datetime.now(timezone.utc).isoformat()}
                else:
                    live.pop('ha_account_link', None)
                await self.persist()
            return {'profile_id': profile_id, 'account_id': account_id, 'transmitted': False}
