"""Local presentation only: no radio, registry writes or allocation of IDs."""
from __future__ import annotations

import asyncio
import logging
import re

NEW_NAME_PLACEHOLDER = 'Informe o nome'
_LOGGER = logging.getLogger(__name__)
USER_PLACEHOLDER = 'Escolha um usuário'
CREDENTIAL_PLACEHOLDER = 'Escolha uma credencial'


def positive_id(value):
    return value if type(value) is int and value > 0 else 0


def user_label(row):
    return f"#{row['id']} · {row['name']}"


def visible_users(rows):
    """Exclude retired users, preserve local draft visibility."""
    return sorted((u for u in rows if isinstance(u, dict)
                   and positive_id(u.get('id')) and isinstance(u.get('name'), str)
                   and u.get('status') != 'retired'),
                  key=lambda u: u['id'])


def user_options(rows, previous):
    users = visible_users(rows)
    options = [USER_PLACEHOLDER] + list(dict.fromkeys(user_label(u) for u in users))
    match = re.fullmatch(r'#([1-9][0-9]*) · .*', previous or '', re.DOTALL)
    # Compare text, not an unchecked conversion of an arbitrary numeric ID.
    matches = [user_label(u) for u in users if match and str(u['id']) == match[1]]
    return options, matches[0] if len(matches) == 1 else USER_PLACEHOLDER


def selected_user(rows, selection):
    matches = [u for u in visible_users(rows) if user_label(u) == selection]
    return matches[0] if len(matches) == 1 else None


def credential_options(user, generation):
    options = [CREDENTIAL_PLACEHOLDER]
    if not user or type(generation) is not int or generation < 0:
        return options
    for c in user.get('credentials') or []:
        if (isinstance(c, dict) and c.get('status') == 'confirmed'
                and type(c.get('generation')) is int and c['generation'] == generation
                and c.get('kind') in ('bio', 'pin') and positive_id(c.get('id'))):
            label = f"{'Digital' if c['kind'] == 'bio' else 'PIN'} #{c['id']}"
            if label not in options:
                options.append(label)
    return options


class SelectionPresentation:
    """Read only the injected, verified Registry projection."""
    def __init__(self, hass, _sensor_id, active, *, registry_view):
        self.hass = hass
        self.active = active
        self.registry_view = registry_view
        self.lock = asyncio.Lock()

    def registry_state(self):
        return self.registry_view()

    def snapshot(self):
        state = self.registry_state()
        if not self.active() or state is None or state.state in ('unknown', 'unavailable'):
            return None
        rows = state.attributes.get('users')
        if not isinstance(rows, (list, tuple)):
            return None
        return rows, state.attributes.get('generation')


def _registry_signature(state):
    if state is None or state.state in ('unknown', 'unavailable'):
        return None
    attrs = state.attributes
    return attrs.get('users'), attrs.get('generation'), attrs.get('display_truncated')


class _SelectionScheduler:
    """Coalesce local refreshes without touching Home Assistant helpers."""
    def __init__(self, hass, presentation, context_factory, delay=2.0):
        self.hass = hass
        self.p = presentation
        self.context_factory = context_factory
        self.delay = delay
        self.timer = None
        self.task = None
        self.pending_full = False
        self.closed = False


    def active(self):
        return not self.closed and self.p.active()


    def schedule_full(self, _event=None):
        if not self.active():
            return
        if self.timer is not None:
            self.timer.cancel()
        self.timer = asyncio.get_running_loop().call_later(self.delay, self._full_due)


    def _full_due(self):
        self.timer = None
        if self.active():
            self.pending_full = True
            self._kick()


    async def select_confirmed_user(self, option, context):
        """Local selection after the existing correlated profile confirmation."""
        initial = self.p.snapshot()
        generation = initial[1] if initial else None
        try:
            await self.choose_option('user', option, context, confirmed_only=True)
        except ValueError:
            return {'selected': False}
        task = self.task
        if task is not None and not task.done():
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=5.0)
            except asyncio.TimeoutError:
                return {'selected': False}
        result = await self.read_selection()
        snap = self.p.snapshot()
        owner = selected_user(snap[0], option) if snap else None
        return {'selected': bool(result['user'] == option and owner
                                 and owner.get('status') == 'confirmed'
                                 and type(generation) is int and generation >= 0
                                 and snap[1] == generation
                                 and type(owner.get('generation')) is int
                                 and owner['generation'] == generation)}


    def _kick(self):
        if self.active() and (self.task is None or self.task.done()):
            self.task = self.hass.async_create_task(self._work())


    async def close(self):
        self.closed = True
        if self.timer is not None:
            self.timer.cancel()
            self.timer = None
        if self.task is not None and not self.task.done():
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        self.pending_full = False


class NativeSelectionEvents(_SelectionScheduler):
    """Keep selection and draft values local to the current runtime. Never restore an administrative target across reloads or Registry generation changes."""
    def __init__(self, hass, presentation, context_factory, delay=2.0):
        super().__init__(hass, presentation, context_factory, delay)
        self.user = USER_PLACEHOLDER
        self.credential = CREDENTIAL_PLACEHOLDER
        self.generation = None
        self.profile_id = None
        self.credential_identity = None
        self.name_pending = True
        self.edit_name = ''
        self.new_profile_name = NEW_NAME_PLACEHOLDER
        self.listeners = set()
        self._native_signature = None

    def notify(self):
        for listener in tuple(self.listeners):
            listener()

    @staticmethod
    def _owner(rows, option, generation):
        owner = selected_user(rows, option)
        if (owner is None or type(generation) is not int or generation < 0
                or type(owner.get('generation')) is not int or owner['generation'] != generation
                or sum(1 for row in rows if isinstance(row, dict)
                       and row.get('id') == owner['id']) != 1):
            return None
        return owner

    @staticmethod
    def _identity(owner, option, generation):
        if owner is None or option == CREDENTIAL_PLACEHOLDER:
            return None
        matches = [c for c in owner.get('credentials') or []
                   if isinstance(c, dict) and c.get('status') == 'confirmed'
                   and type(c.get('generation')) is int and c['generation'] == generation
                   and c.get('kind') in ('bio', 'pin') and positive_id(c.get('id'))
                   and f"{'Digital' if c['kind'] == 'bio' else 'PIN'} #{c['id']}" == option]
        if len(matches) != 1:
            return None
        c = matches[0]
        return (c['kind'], c['id'], c['generation'], c.get('record_id'))

    def _effective(self, snap):
        if snap is None:
            return USER_PLACEHOLDER, CREDENTIAL_PLACEHOLDER, None
        rows, generation = snap
        if type(generation) is not int or generation < 0 or generation != self.generation:
            return USER_PLACEHOLDER, CREDENTIAL_PLACEHOLDER, None
        _, user = user_options(rows, self.user)
        owner = self._owner(rows, user, generation)
        if owner is None or owner.get("profile_id") != self.profile_id:
            return USER_PLACEHOLDER, CREDENTIAL_PLACEHOLDER, None
        identity = self._identity(owner, self.credential, generation)
        if user != self.user or identity is None or identity != self.credential_identity:
            return user, CREDENTIAL_PLACEHOLDER, None
        return user, self.credential, identity

    def _reconcile(self, snap):
        user, credential, identity = self._effective(snap)
        if user != self.user or (snap is not None and snap[1] != self.generation):
            self.name_pending = True
            self.edit_name = ''
        self.user, self.credential, self.credential_identity = user, credential, identity
        self.generation = snap[1] if snap is not None and type(snap[1]) is int else None
        owner = self._owner(snap[0], user, self.generation) if snap else None
        self.profile_id = owner.get("profile_id") if owner else None

    def projection_changed(self):
        """Called synchronously by the native publisher, never from HA states."""
        if not self.active():
            return
        signature = _registry_signature(self.p.registry_state())
        previous = self._native_signature
        self._native_signature = signature
        if signature is None:
            # Do not keep the selected identity across a storage outage.
            self._reconcile(None)
        elif signature == previous:
            return
        else:
            self._reconcile(self.p.snapshot())
        self.notify()
        self.schedule_full()

    def view(self, key):
        snap = self.p.snapshot()
        if not self.active() or snap is None:
            return None
        rows, generation = snap
        if type(generation) is not int or generation < 0:
            return None
        user, credential, _ = self._effective(snap)
        if key == 'user':
            options, _ = user_options(rows, user)
            options = [x for x in options if x == USER_PLACEHOLDER or self._owner(rows, x, generation)]
            return options, user
        owner = self._owner(rows, user, generation)
        options = [CREDENTIAL_PLACEHOLDER] + [x for x in credential_options(owner, generation)
                   if self._identity(owner, x, generation) is not None]
        return options, credential

    async def _sync_name(self, context):
        if not self.name_pending or not self.active():
            return
        snap = self.p.snapshot()
        choice = self.user
        owner = self._owner(snap[0], choice, snap[1]) if snap else None
        self.edit_name = owner['name'].strip() if owner else ''
        self.name_pending = False

    def new_profile_view(self):
        return self.new_profile_name if self.active() else None

    async def replace_new_profile_name(self, expected, value, context):
        if (context is None or not isinstance(expected, str) or not isinstance(value, str)
                or len(value) > 80 or len(expected) > 80):
            raise ValueError('Nome inválido.')
        async with self.p.lock:
            if not self.active() or self.new_profile_name != expected:
                raise ValueError('Rascunho alterado. Recarregue o formulário.')
            self.new_profile_name = value
            self.notify()
            return value

    async def clear_new_profile(self, expected_name, context):
        async with self.p.lock:
            if (context is None or not self.active() or not isinstance(expected_name, str)
                    or not expected_name.strip() or self.new_profile_name.strip() != expected_name.strip()):
                return False
            self.new_profile_name = NEW_NAME_PLACEHOLDER
            self.notify()
            return True

    async def refresh_users(self, context):
        async with self.p.lock:
            if not self.active():
                return
            self._reconcile(self.p.snapshot())
            try:
                await self._sync_name(context)
            finally:
                self.notify()

    async def refresh_credentials(self, context):
        await self.refresh_users(context)

    async def _work(self):
        while self.active() and self.pending_full:
            self.pending_full = False
            context = self.context_factory()
            try:
                await self.refresh_users(context)
            except Exception:
                _LOGGER.warning('Não foi possível atualizar a seleção nativa', exc_info=True)

    async def choose_option(self, key, option, context, *, confirmed_only=False, verify=None):
        if context is None:
            raise ValueError('Seleção sem contexto de execução.')
        async with self.p.lock:
            if not self.active():
                raise ValueError('Seleção indisponível.')
            if verify is not None:
                verify()
            snap = self.p.snapshot()
            self._reconcile(snap)
            view = self.view(key)
            if view is None or option not in view[0]:
                raise ValueError('Lista em atualização. Aguarde e selecione novamente.')
            if key == 'credential':
                if self.name_pending:
                    raise ValueError('A seleção da pessoa ainda está sendo atualizada.')
                owner = self._owner(snap[0], self.user, snap[1])
                self.credential = option
                self.credential_identity = self._identity(owner, option, snap[1])
                self.notify()
                return
            owner = self._owner(snap[0], option, snap[1])
            if confirmed_only and (owner is None or owner.get('status') != 'confirmed'):
                raise ValueError('Perfil confirmado não encontrado na geração atual.')
            if option != self.user:
                self.profile_id = owner.get("profile_id") if owner else None
                self.user = option
                self.credential = CREDENTIAL_PLACEHOLDER
                self.credential_identity = None
                self.name_pending = True
            try:
                await self._sync_name(context)
                if (not self.active() or self.name_pending or self.p.snapshot() != snap
                        or self._effective(self.p.snapshot())[0] != option):
                    raise ValueError('A pessoa ou o inventário mudou. Selecione novamente.')
            except (Exception, asyncio.CancelledError):
                # Never leave a selected target paired with an unverified edit field.
                self.user, self.credential = USER_PLACEHOLDER, CREDENTIAL_PLACEHOLDER
                self.credential_identity = None
                self.name_pending = True
                self.edit_name = ''
                self.schedule_full()
                raise
            finally:
                self.notify()

    async def read_selection(self):
        async with self.p.lock:
            if not self.active() or self.name_pending:
                return {'user': USER_PLACEHOLDER, 'credential': CREDENTIAL_PLACEHOLDER}
            snap = self.p.snapshot()
            user, credential, _ = self._effective(snap)
            # A rename awaiting a state event must not expose an old edit field.
            if user != self.user:
                return {'user': USER_PLACEHOLDER, 'credential': CREDENTIAL_PLACEHOLDER}
            return {'user': user, 'credential': credential}

    async def close(self):
        await super().close()
        self.listeners.clear()
        self.user, self.credential = USER_PLACEHOLDER, CREDENTIAL_PLACEHOLDER
        self.credential_identity = None
        self.name_pending = True
        self.edit_name = ''
        self.new_profile_name = NEW_NAME_PLACEHOLDER
