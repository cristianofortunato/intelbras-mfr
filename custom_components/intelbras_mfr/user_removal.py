"""Native generic CF flow with verified persistent snapshot.
Only validated live MQTT can confirm a new request; no automatic retry.
"""
from __future__ import annotations
import asyncio
from contextlib import asynccontextmanager
from copy import deepcopy
from .removal_storage import FLAGS, IDLE
import json
import logging
import time
from datetime import datetime
from homeassistant.exceptions import HomeAssistantError
from .internal_actions import async_call_action
from .const import DOMAIN
from .enrollment_confirmation import committed_registry

_LOG = logging.getLogger(__name__)
P = 'input_boolean.mfr_v42_exclusao_pendente'
A = 'input_boolean.mfr_v42_exclusao_tentada'
C = 'input_boolean.mfr_v42_exclusao_confirmada'
PHRASE = 'input_text.mfr_v42_confirmacao'
FIELDS = {'user_id': 'input_number.mfr_v42_alvo_usuario', 'generation': 'input_number.mfr_v42_alvo_geracao',
          'started_at': 'input_number.mfr_v42_inicio_epoch', 'name': 'input_text.mfr_v42_alvo_nome'}
AUDIT = 'user_removal_cf00_native_committed'
RECEIPT = 'user_removal_cf00_native_received'

def valid_snapshot(v):
    if type(v) is not dict or set(v) != {*FLAGS, 'target'} or any(type(v[k]) is not bool for k in FLAGS):
        return False
    if not v['attempted']:
        return v == IDLE
    if v['pending'] and v['confirmed']:
        return False
    t = v['target']
    return (type(t) is dict and set(t) in (set(FIELDS), set(FIELDS) | {"profile_id"})
            and ("profile_id" not in t or (isinstance(t["profile_id"], str) and __import__("re").fullmatch(r"[a-f0-9]{32}", t["profile_id"]) is not None))
            and all(type(t[k]) is int and lo <= t[k] <= hi for k,lo,hi in (
                ('user_id',1,65535),('generation',0,65535),('started_at',1,4102444800)))
            and isinstance(t['name'],str) and 0 < len(t['name']) <= 80
            and t['name'] not in ('unknown','unavailable'))


class UserRemoval:
    def __init__(self, hass, ctx, persist, storage):
        self.hass, self.ctx, self.persist = hass, ctx, persist
        self.storage = storage
        self.listeners = storage.listeners
        self.draft = ""
        self.draft_user = self.draft_target = None
        self.send_lock, self.rx_lock = asyncio.Lock(), asyncio.Lock()
        self.closed = self.ready = False
        self.sent = self.deadline = self.handle = self.startup_handle = None
        self.tasks = set()
        self.last_completed = None

    def active(self):
        return not self.closed and self.ctx['enrollment_monitor'].active()

    def state(self, entity):
        s = self.hass.states.get(entity)
        return s.state if s is not None else None

    def legacy_present(self):
        for e in (P,A,C,PHRASE,*FIELDS.values()):
            st = self.hass.states.get(e)
            if st is None or (st.state == 'unavailable' and getattr(st,'attributes',{}).get('restored') is True):
                continue
            return True
        return False

    def operational(self):
        return self.active() and not self.storage.fault and not self.legacy_present() and valid_snapshot(self.storage.values)

    @asynccontextmanager
    async def guarded(self, lock):
        try:
            async with lock:
                self.storage.notify()
                yield
        finally:
            self.storage.notify()

    def flags(self):
        f = self.storage.flags()
        return tuple(f[k] for k in FLAGS)

    def data(self):
        return committed_registry(self.ctx['registry'], self.ctx['persistence'])

    def target(self):
        v = self.storage.values
        return dict(v['target']) if valid_snapshot(v) and not self.storage.fault and v['target'] is not None else None

    async def transition(self, flags, target=None):
        expected = deepcopy(self.storage.values)
        new = dict(zip(FLAGS, flags), target=deepcopy(target))
        await self.storage.replace(expected,new)

    async def set_draft(self,value,context,*,expected_target=None):
        await self.ctx['enrollment_monitor'].authorize(context)
        if not context.user_id or not isinstance(value,str) or len(value)>100 or not self.interlock():
            raise HomeAssistantError('Confirmação exclusão de pessoa indisponível.')
        target = await self.selection()
        if not self.interlock() or target is None or (expected_target is not None and target != expected_target):
            raise HomeAssistantError('Selecione uma pessoa válida.')
        self.draft,self.draft_user,self.draft_target = value,context.user_id,target
        self.storage.notify()

    def clear_draft(self):
        self.draft = ''
        self.draft_user = self.draft_target = None
        self.storage.notify()

    def phrase_matches(self,selected,context):
        return (selected is not None and self.draft_target == selected and self.draft_user == context.user_id
                and self.draft.strip() == 'EXCLUIR '+selected['name'])

    def validated(self, target):
        data = self.data()
        if target is None or data is None or data['generation'] != target['generation']:
            return None
        u = data['users'].get(str(target['user_id']))
        if not u or any(u.get(k) != target[k] for k in ('user_id', 'generation', 'name')) or ('profile_id' in target and u.get('profile_id') != target['profile_id']):
            return None
        if u.get('state') == 'confirmed':
            return 'confirmed'
        if u.get('state') == 'retired' and any(
            h.get('action') == AUDIT and all(h.get(k) == v for k,v in target.items()) for h in data['history']):
            return 'retired'
        return None

    def receipt(self, target):
        data = self.data()
        return (target is not None and data is not None and any(
            h.get('action') == RECEIPT and all(h.get(k) == v for k,v in target.items())
            for h in data['history']))

    def can_remove(self, target):
        data = self.data()
        return (self.validated(target) == 'confirmed' and data is not None and
                sum(u.get('state') == 'confirmed' and u.get('generation') == data['generation']
                    for u in data['users'].values()) > 1
                and not any(op.get('user_id') == target['user_id'] and op.get('state') in ('queued','published','transport_accepted','dispatch_uncertain') for op in data['operations']))

    async def selection(self):
        selected = await self.ctx['selection_events'].read_selection()
        data = self.data()
        if data is None:
            return None
        matches = [dict(user_id=u['user_id'], generation=u['generation'], name=u['name'], **({'profile_id':u['profile_id']} if 'profile_id' in u else {})) for u in data['users'].values()
                   if u.get('state') == 'confirmed' and u.get('generation') == data['generation']
                   and selected.get('user') == f"#{u['user_id']} · {u['name']}"]
        return matches[0] if len(matches) == 1 else None

    def interlock(self):
        return (self.operational() and self.ready and self.flags() == ('off','off','off')
                and not self.send_lock.locked() and not self.rx_lock.locked())

    def safe(self):
        edit = self.ctx.get('policy_edit')
        if edit is not None and not edit.interlock():
            return False
        removal = self.ctx['credential_removal']
        return (self.operational() and self.ready and self.ctx.get('allow_transmit') is True
                and removal.enrollment_idle() and removal.interlock())

    async def call(self, domain, name, data, context):
        return await async_call_action(self.hass, self.ctx, domain, name, data, blocking=True, context=context)

    async def result(self, value, context):
        try:
            await self.call(DOMAIN, 'set_administrative_result', {'key':'user_removal_result','value':value[:255]}, context)
        except Exception:
            _LOG.exception('MFR: resultado CF indisponível')

    async def preflight(self, context, ticket=None):
        data = {'for_transmission':True}
        if ticket is not None: data['expected'] = ticket
        return await async_call_action(self.hass, self.ctx, DOMAIN, 'transmission_check_v5026', data, blocking=True, context=context, return_response=True)

    def require(self, target, ticket, flags):
        if not self.safe() or self.flags() != flags or self.target() != target or not self.can_remove(target) or not 0 <= time.time()-target['started_at'] < 45:
            raise HomeAssistantError('Alvo ou intertravamento exclusão de pessoa mudou; não repita a exclusão.')
        try: self.ctx['router'].verify_ticket(ticket)
        except ValueError as exc: raise HomeAssistantError(str(exc)) from exc

    async def arm_delay(self):
        await asyncio.sleep(.350)

    async def request(self, context, expected_binding=None):
        await self.ctx['enrollment_monitor'].authorize(context)
        if not context.user_id or self.send_lock.locked():
            raise HomeAssistantError('Exclusão exige administrador identificado e fluxo livre.')
        async with self.guarded(self.send_lock):
            selected = await self.selection()
            if expected_binding is not None:
                import hmac
                form = self.ctx.get('confirmation_form')
                binding = form.binding('user', context, selected) if form and selected else None
                if binding is None or not hmac.compare_digest(binding, expected_binding):
                    raise HomeAssistantError('O alvo da exclusão mudou. Confira novamente.')
            ticket = await self.preflight(context)
            if (not self.safe() or self.flags() != ('off','off','off') or selected is None
                    or selected != await self.selection() or not self.phrase_matches(selected,context) or not self.can_remove(selected)):
                return False
            target = {**selected, 'started_at':int(time.time())}
            # Reserve the exact target atomically before any transmission.
            await self.transition((False,True,False),target)
            self.require(target,ticket,('off','on','off'))
            if selected != await self.selection() or not self.phrase_matches(selected,context):
                raise HomeAssistantError('Confirmação exclusão de pessoa alterada; trava mantida.')
            self.clear_draft()
            await self.transition((True,True,False),target)
            self.start_deadline(target,context)
            await self.result('Exclusão solicitada; aguardando confirmação da fechadura. Não repita em timeout.',context)
            await self.preflight(context,ticket)
            if selected != await self.selection(): raise HomeAssistantError('Seleção alterada.')
            self.require(target,ticket,('on','on','off'))
            await self.call('mqtt','publish',{'topic':ticket['topic'],'payload':'{"mfr_arm":1}','qos':1,'retain':False},context)
            await self.arm_delay()
            await self.preflight(context,ticket)
            if selected != await self.selection(): raise HomeAssistantError('Seleção alterada.')
            self.require(target,ticket,('on','on','off'))
            self.sent = (dict(target),dict(ticket),time.time())
            await self.call('mqtt','publish',{'topic':ticket['topic'],'payload':json.dumps({'mfr_user_delete':target['user_id']}),'qos':1,'retain':False},context)
            return True

    def spawn(self, coro):
        if self.closed: coro.close(); return
        task=asyncio.create_task(coro); self.tasks.add(task)
        def done(t):
            self.tasks.discard(t)
            if not t.cancelled() and t.exception() is not None:
                _LOG.error('MFR: controle CF falhou; não repita exclusão: %s',t.exception())
        task.add_done_callback(done)

    def start_deadline(self,target,context):
        self.stop_deadline()
        self.deadline=object(); token=self.deadline
        self.handle=asyncio.get_running_loop().call_later(max(0,45-(time.time()-target['started_at'])),lambda:self.spawn(self.timeout(token,context)))

    def stop_deadline(self):
        if self.handle is not None: self.handle.cancel()
        self.handle=self.deadline=self.sent=None

    def matches(self,event,now):
        if not self.operational() or not self.ready or self.deadline is None or self.sent is None or self.flags()!=('on','on','off') or not isinstance(event,dict): return False
        target,ticket,sent_at=self.sent
        if self.target()!=target or self.validated(target)!='confirmed': return False
        try:
            self.ctx['router'].verify_ticket(ticket)
            stamp=datetime.fromisoformat(event['observed_at'].replace('Z','+00:00'))
            if stamp.tzinfo is None: return False
            at=stamp.timestamp()
        except (ValueError,KeyError,TypeError,AttributeError,OverflowError,OSError): return False
        return (event.get('event')=='user_deleted' and event.get('application_confirmed') is True
                and isinstance(event.get('ieee_addr'),str) and event['ieee_addr'].lower()==ticket['ieee']
                and type(event.get('user_id')) is int and event['user_id']==target['user_id']
                and 0<=now-at<=45 and at>=sent_at-2 and 0<=now-target['started_at']<45)

    async def receive(self,event,context):
        async with self.guarded(self.rx_lock):
            if not self.matches(event,time.time()): return False
            target = self.target()
            async with self.ctx['lock']:
                if not self.matches(event,time.time()) or self.target() != target:
                    return False
                # Persist the exact correlated receipt before changing helper flags.
                if not self.receipt(target):
                    self.ctx['registry'].event(RECEIPT, **target)
                    await self.persist()
            if self.target() != target or not self.receipt(target) or self.flags() != ('on','on','off'):
                raise HomeAssistantError('exclusão de pessoa recebido, mas identidade mudou; verifique o Registry.')
            await self.transition((False,True,True),target)
            self.stop_deadline()
            return await self._finalize(context, target)

    async def finalize(self,context):
        await self.ctx['enrollment_monitor'].authorize(context)
        async with self.guarded(self.rx_lock):
            return await self._finalize(context)

    async def _finalize(self,context,expected=None):
        if not self.operational() or self.flags()!=('off','on','on'): return False
        target=self.target()
        if (expected is not None and target != expected) or not self.receipt(target): return False
        async with self.ctx['lock']:
            if self.target()!=target or self.flags()!=('off','on','on') or not self.receipt(target): return False
            status=self.validated(target)
            if status=='confirmed':
                repo=self.ctx['registry']
                repo.retire_user_local(target['user_id'],target['name'],target['generation'],'EXCLUSAO FISICA CONFIRMADA')
                repo.event(AUDIT,**target)
                await self.persist()
        if status is None or self.validated(target)!='retired' or self.target()!=target or self.flags()!=('off','on','on'): return False
        await self.call(DOMAIN,'refresh_users',{},context)
        await self.call(DOMAIN,'refresh_credentials',{},context)
        if self.validated(target)!='retired' or self.target()!=target or self.flags()!=('off','on','on'): return False
        # Only release after the exact audited commit is verified.
        await self.transition((False,False,False))
        await self.purge_deleted()
                # Retain only immutable identity after verified removal.
        if target.get('profile_id') and self.data() is not None:
            self.last_completed = {k: target[k] for k in ('user_id', 'generation', 'profile_id', 'started_at')}
        await self.result(f"Pessoa excluída com sucesso: {target['name']}.",context)
        return True

    def completion(self):
        """Bound, session-local UI receipt, only for a verified committed deletion.

        No retained names or additional durable history; never authorizes TX.
        """
        result, data = self.last_completed, self.data()
        if result is None or data is None or data['generation'] != result['generation']:
            return None
        user = data['users'].get(str(result['user_id']))
        if user and user.get('profile_id') == result['profile_id'] and user.get('state') != 'retired':
            return None
        return dict(result)

    async def purge_deleted(self):
        # Caller owns the removal coordinator lock. Never remove the durable
        # evidence while deletion is still awaiting crash recovery.
        if self.flags() != ('off','off','off') or not self.operational():
            return 0
        async with self.ctx['lock']:
            if self.data() is None or self.flags() != ('off','off','off'):
                return 0
            from .user_id_lifecycle import purge_confirmed
            count = purge_confirmed(self.ctx['registry'].data)
            if count:
                await self.persist()
            return count

    async def timeout(self,token,context):
        async with self.guarded(self.rx_lock):
            if self.closed or token is not self.deadline: return False
            self.stop_deadline()
            if self.flags()!=('on','on','off'): return False
            await self.transition((False,True,False),self.target())
            await self.result('Sem confirmação da fechadura no prazo; resultado físico desconhecido. Bloqueio mantido.',context)
            return True

    def startup(self,context):
        if not self.closed and self.startup_handle is None:
            self.startup_handle=asyncio.get_running_loop().call_later(12,lambda:self.spawn(self.recover(context)))

    async def recover(self,context):
        async with self.guarded(self.rx_lock):
            if not self.operational() or self.ready: return False
            flags=self.flags()
            if flags in (('on','on','off'),('off','on','off')) and self.receipt(self.target()):
                await self.transition((False,True,True),self.target())
                flags=self.flags()
            if flags==('off','on','on'):
                if not await self._finalize(context): return False
            elif flags==('on','on','off'):
                await self.transition((False,True,False),self.target())
                await self.result('Reinício durante exclusão; resultado desconhecido. Não repita exclusão de pessoa.',context)
            elif flags not in (('off','off','off'),('off','on','off')): return False
            self.ready=True
            if self.flags() == ('off','off','off'):
                # Legacy cleanup runs only after this coordinator is recovered.
                other = self.ctx.get('credential_removal')
                policy = self.ctx.get('policy_edit')
                if other and other.interlock() and other.enrollment_idle() and policy and policy.interlock():
                    await self.purge_deleted()
            return True

    def status(self):
        flags=dict(zip(FLAGS,self.flags()))
        return {'source':'native_cf_storage','recovery_ready':self.operational() and self.ready,**flags,
                'timer':'active' if self.deadline is not None else 'idle','live_request':self.sent is not None,
                'invalid_state_fields':[k for k,v in flags.items() if v not in ('on','off')],
                'legacy_present':self.legacy_present(),'storage_fault':self.storage.fault,
                'cutover_prepared':valid_snapshot(self.storage.values) and not self.storage.fault,
                'diagnostic_only':True}

    async def close(self):
        self.closed=True; self.ready=False
        self.clear_draft()
        if self.startup_handle is not None: self.startup_handle.cancel()
        self.stop_deadline()
        async with self.guarded(self.rx_lock): pass
        if self.tasks: await asyncio.gather(*tuple(self.tasks),return_exceptions=True)
        async with self.guarded(self.send_lock): pass
