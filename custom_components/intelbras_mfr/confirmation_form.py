"""Administrator-bound, non-transmitting confirmation form adapter."""
import hashlib
import hmac
import json
import secrets
from copy import deepcopy
from homeassistant.exceptions import HomeAssistantError
from .const import DOMAIN

KINDS = ('enrollment', 'credential', 'user', 'policy')
KEYS = dict(zip(KINDS, ('enrollment_controls', 'credential_removal', 'user_removal', 'policy_edit')))

class ConfirmationForm:
    def __init__(self, hass, ctx):
        self.hass, self.ctx = hass, ctx
        self.secret = secrets.token_bytes(32)

    def active(self, context):
        if (not getattr(context, 'user_id', None) or not self.hass.is_running
                or self.hass.data.get(DOMAIN) is not self.ctx or self.ctx.get('origin') != 'entry'):
            raise HomeAssistantError('Formulário administrativo indisponível.')

    async def target(self, kind, context):
        self.active(context)
        c = self.ctx[KEYS[kind]]
        if kind == 'enrollment':
            key = c.review_key() if not c.lock.locked() else None
            label, phrase = 'Revisão presencial do cadastro', 'REVISEI'
        elif kind in ('credential', 'user'):
            key = await c.selection() if c.interlock() else None
            if not c.interlock(): key = None
            if key is None:
                label, phrase = '', ''
            elif kind == 'credential':
                label = f"{key['name']} · {'Digital' if key['kind']=='bio' else 'PIN'} #{key['credential_id']}"
                phrase = 'REMOVER'
            else:
                label, phrase = key['name'], 'EXCLUIR '+key['name']
        else:
            key = await c.key() if not c.lock.locked() else None
            if c.lock.locked(): key = None
            if key and key[0] == 'request':
                label, phrase = key[3], 'ALTERAR'
            else:
                label, phrase = 'Revisão presencial de permissões', 'REVISEI'
        self.active(context)
        return c, deepcopy(key), label, phrase

    def binding(self, kind, context, key):
        if key is None: return None
        payload = json.dumps([kind, context.user_id, key], sort_keys=True, ensure_ascii=False).encode()
        return hmac.new(self.secret, payload, hashlib.sha256).hexdigest()

    async def read(self, kind, context):
        _, key, label, phrase = await self.target(kind, context)
        return {'kind':kind, 'available':key is not None, 'label':label if key is not None else '',
                'phrase':phrase if key is not None else '', 'binding':self.binding(kind,context,key), 'transmitted':False,
                **({'target': {k:key[k] for k in ('user_id','generation','record_id','profile_id') if k in key}}
                   if key is not None and kind in ('user','credential') else {})}

    async def save(self, kind, context, binding, value):
        c,key,_,phrase = await self.target(kind,context)
        expected = self.binding(kind,context,key)
        if (expected is None or not isinstance(binding,str) or not hmac.compare_digest(expected,binding)
                or not isinstance(value,str) or value.strip() != phrase):
            raise HomeAssistantError('Confirmação ou alvo alterado. Recarregue e revise.')
        # The coordinator rechecks the exact target after its own awaits.
        await c.set_draft(value, context, expected_target=key)
        return {'kind':kind, 'saved':True, 'transmitted':False}
