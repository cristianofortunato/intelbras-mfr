"""Coordinate permission updates through verified reservations, deadlines and feedback. Never retry or assume physical confirmation."""
from __future__ import annotations
import asyncio
import json
import logging
import time
import re
from copy import deepcopy
from contextlib import asynccontextmanager
from .removal_storage import FLAGS
from homeassistant.exceptions import HomeAssistantError
from .internal_actions import async_call_action
from .const import DOMAIN
from .enrollment_confirmation import committed_registry
from .enrollment_operation import ACTIVE

P='input_boolean.mfr_v47_pendente'
A='input_boolean.mfr_v47_tentada'
C='input_boolean.mfr_v47_confirmada'
OP='input_text.mfr_v47_operacao'
UID='input_number.mfr_v47_alvo_usuario'
PHRASE='input_text.mfr_v47_confirmacao'
_LOG=logging.getLogger(__name__)

LEGACY=(P,A,C,OP,UID,PHRASE)

def valid_snapshot(v):
    if type(v) is not dict or set(v)!={*FLAGS,'target'} or any(type(v[k]) is not bool for k in FLAGS):return False
    f=tuple(v[k] for k in FLAGS)
    if f==(False,False,False):return v['target'] is None
    if f not in ((True,True,False),(False,False,True)):return False
    t=v['target']
    return (type(t) is dict and set(t)=={'id','user_id','generation'} and isinstance(t['id'],str)
            and re.fullmatch('[0-9a-f]{32}',t['id']) is not None
            and type(t['user_id']) is int and 1<=t['user_id']<=65535
            and type(t['generation']) is int and 0<=t['generation']<=65535)

class UserPolicyEdit:
    def __init__(self,hass,ctx,persist,storage):
        self.hass,self.ctx,self.persist=hass,ctx,persist
        self.storage=storage
        self.listeners=storage.listeners
        self.confirmation=""
        self.confirmation_user=self.confirmation_key=None
        self.lock=asyncio.Lock()
        self.closed=False
        self.deadline=None
        self.handle=None
        self.tasks=set()

    def active(self):
        return not self.closed and self.ctx['enrollment_monitor'].active()


    def legacy_present(self):
        for e in LEGACY:
            st=self.hass.states.get(e)
            if st is None or (st.state=='unavailable' and getattr(st,'attributes',{}).get('restored') is True):continue
            return True
        return False

    def operational(self):
        return self.active() and not self.storage.fault and not self.legacy_present() and valid_snapshot(self.storage.values)

    @asynccontextmanager
    async def guarded(self):
        try:
            async with self.lock:
                self.storage.notify()
                yield
        finally:self.storage.notify()

    def flags(self):
        f=self.storage.flags()
        return tuple(f[k] for k in FLAGS)

    def data(self):
        return committed_registry(self.ctx['registry'],self.ctx['persistence'])

    def reference(self,data,target=None):
        if data is None:return None
        if target is None:
            if not valid_snapshot(self.storage.values) or self.storage.fault:return None
            target=self.storage.values['target']
        if target is None:return None
        rows=[o for o in data['operations'] if o.get('id')==target['id'] and o.get('action')=='user_policy_edit']
        if len(rows)!=1:return None
        op=rows[0]
        latest=next((o for o in reversed(data['operations']) if o.get('action')=='user_policy_edit' and o.get('generation')==data['generation']),None)
        if latest is None or latest['id']!=op['id']:return None
        if any(op.get(k)!=target[k] for k in ('user_id','generation')) or op['generation']!=data['generation']:return None
        owner=data['users'].get(str(op['user_id']),{})
        if owner.get('state')!='confirmed' or owner.get('name')!=op.get('expected_name') or owner.get('generation')!=op['generation']:return None
        return op

    async def transition(self,flags,target=None):
        if not self.operational():raise HomeAssistantError('Armazenamento de permissões indisponível.')
        await self.storage.replace(deepcopy(self.storage.values),dict(zip(FLAGS,flags),target=deepcopy(target)))



    def proof(self,data,op):
        if op is None or op['state']!='confirmed' or any(o.get('action')=='user_policy_edit' and o.get('state') in ACTIVE for o in data['operations']):return False
        evidence=self.ctx['registry'].user_policy_evidence(op['user_id'])
        return (evidence['status']=='confirmed' and evidence['operation_id']==op['id'] and evidence['policy']==op['profile'])

    def interlock(self):
        data=self.data()
        return (self.operational() and not self.lock.locked() and self.flags()[:2]==('off','off') and self.flags()[2] in ('on','off')
                and data is not None and not any(o.get('action')=='user_policy_edit' and o.get('state') in ACTIVE for o in data['operations']))

    def other_idle(self):
        return (self.ctx['credential_removal'].interlock() and self.ctx['user_removal'].interlock()
                and self.ctx['credential_removal'].enrollment_idle())

    async def authorize(self,context):
        await self.ctx['enrollment_monitor'].authorize(context)
        if not context.user_id or not self.active():raise HomeAssistantError('Alteração de permissões exige administrador identificado.')

    async def call(self,domain,name,data,context,response=False):
        kw={'blocking':True,'context':context}
        if response:kw['return_response']=True
        return await async_call_action(self.hass, self.ctx, domain,name,data,**kw)

    def clear_draft(self):
        self.confirmation='';self.confirmation_user=self.confirmation_key=None
        self.storage.notify()

    async def key(self):
        if not self.operational():return None
        data=self.data()
        if data is None:return None
        if self.flags()==('on','on','off'):
            op=self.reference(data)
            if op is None or op['state']=='confirmed':return None
            return ('review',op['id'],op['state'])
        if self.flags()[:2]==('off','off') and not any(o.get('state') in ACTIVE for o in data['operations']):
            selection,policy=await self.draft()
            owner=self.find(self.data(),selection)
            if owner is not None:return ('request',owner['user_id'],owner['generation'],selection,deepcopy(policy),owner.get('profile_id'))
        return None

    async def set_draft(self,value,context,*,expected_target=None):
        await self.authorize(context)
        if not isinstance(value,str) or len(value)>50 or self.lock.locked():raise HomeAssistantError('Confirmação da alteração de permissões indisponível.')
        key=await self.key()
        if key is None or self.lock.locked() or (expected_target is not None and key != expected_target):raise HomeAssistantError('Selecione uma alteração de permissões válida.')
        self.confirmation=value;self.confirmation_user=context.user_id;self.confirmation_key=key
        self.storage.notify()

    async def matches(self,phrase,context):
        key=await self.key()
        return key is not None and self.confirmation_key==key and self.confirmation_user==context.user_id and self.confirmation.strip()==phrase

    async def result(self,message,context):
        try:await self.call(DOMAIN,'set_administrative_result',{'key':'policy_result','value':message[:255]},context)
        except Exception:_LOG.exception('MFR: resultado CE indisponível')

    async def preflight(self,context,ticket=None):
        args={'for_transmission':True}
        if ticket is not None:args['expected']=ticket
        return await self.call(DOMAIN,'transmission_check_v5026',args,context,True)

    def route(self,ticket):
        try:self.ctx['router'].verify_ticket(ticket)
        except ValueError as e:raise HomeAssistantError(str(e)) from e

    async def draft(self):
        selection=(await self.ctx['selection_events'].read_selection()).get('user')
        return selection,self.ctx['edit_profile_policy'].snapshot()

    def find(self,data,selection):
        if data is None:return None
        rows=[u for u in data['users'].values() if u.get('state')=='confirmed' and u.get('generation')==data['generation'] and selection==f"#{u['user_id']} · {u['name']}"]
        return rows[0] if len(rows)==1 else None

    def require(self,nonce,ticket):
        data=self.data();op=self.reference(data)
        if (not self.operational() or self.ctx.get('allow_transmit') is not True or not self.other_idle()
                or self.flags()!=('on','on','off') or op is None or op['id']!=nonce
                or op['state'] not in ('published','transport_accepted') or any(o['id']!=nonce and o.get('state') in ACTIVE for o in data['operations']) or self.deadline is None
                or self.deadline[0]!=nonce or time.monotonic()>=self.deadline[1]):
            raise HomeAssistantError('Identidade, prazo ou bloqueio da alteração de permissões mudou. Não repita.')
        self.route(ticket)
        return op

    async def arm_delay(self):await asyncio.sleep(.4)

    async def request(self,context,expected_binding=None,*,return_operation_id=False):
        await self.authorize(context)
        if self.lock.locked():raise HomeAssistantError('Alteração de permissões em andamento.')
        async with self.guarded():
            draft=await self.draft()
            from .policy_draft import action_binding
            if expected_binding is not None and action_binding(draft,self.data())!=expected_binding:
                raise HomeAssistantError("Rascunho ou pessoa alterados. Revise novamente.")
            ticket=await self.preflight(context)
            if (not self.operational() or self.flags()[:2]!=('off','off') or self.flags()[2] not in ('on','off')
                    or not await self.matches('ALTERAR',context) or not self.other_idle() or draft!=await self.draft()):return False
            selection,policy=draft
            async with self.ctx['lock']:
                data=self.data();owner=self.find(data,selection)
                if (owner is None or not self.operational() or self.ctx.get('allow_transmit') is not True or not self.other_idle()
                        or self.flags()[:2]!=('off','off') or not await self.matches('ALTERAR',context)
                        or draft!=await self.draft() or (expected_binding is not None and action_binding(draft,data)!=expected_binding) or policy['mode'] not in ('Permanente','Por período') or not 0<policy['days_mask']<=127):return False
                self.route(ticket)
                repo=self.ctx['registry']
                policy_zone=self.hass.config.time_zone
                try:
                    op=repo.request_user_policy(owner['user_id'],owner['name'],'permanent' if policy['mode']=='Permanente' else 'period',**{k:policy[k] for k in ('start_date','end_date','start_time','end_time','days_mask')}, time_zone=policy_zone)
                except ValueError as e:raise HomeAssistantError(str(e)) from e
                nonce,uid,profile=op['id'],op['user_id'],dict(op['profile'])
                self.clear_draft()
                await self.persist()
                await self.transition((True,True,False),{k:op[k] for k in ('id','user_id','generation')})
            # Registry and control snapshot are durable before any transmission.
            if draft!=await self.draft():raise HomeAssistantError('Seleção para alteração de permissões alterada; trava mantida.')
            async with self.ctx['lock']:
                op=self.reference(self.data())
                if op is None or op['id']!=nonce or op['state']!='queued' or not self.other_idle() or self.flags()!=('on','on','off') or not self.active() or self.ctx.get('allow_transmit') is not True:raise HomeAssistantError('Reserva da alteração de permissões alterada.')
                self.route(ticket)
                self.ctx['registry'].set_operation_state(nonce,'published')
                await self.persist()
            self.start_deadline(nonce,context)
            await self.result(f'Solicitando alteração de permissões para {owner["name"]}. Aguarde a confirmação da fechadura.',context)
            await self.preflight(context,ticket)
            if draft!=await self.draft():raise HomeAssistantError('Seleção ou política alterada.')
            self.require(nonce,ticket)
            if profile['mode']=='period' and self.hass.config.time_zone!=policy_zone:
                raise HomeAssistantError('Fuso horário alterado; revise a reserva. Nenhuma alteração de permissões solicitada.')
            await self.call('mqtt','publish',{'topic':ticket['topic'],'payload':'{"mfr_arm":1}','retain':False},context)
            await self.arm_delay()
            await self.preflight(context,ticket)
            if draft!=await self.draft():raise HomeAssistantError('Seleção ou política alterada.')
            self.require(nonce,ticket)
            if profile['mode']=='period' and self.hass.config.time_zone!=policy_zone:
                raise HomeAssistantError('Fuso horário alterado; revise a reserva. Nenhuma alteração de permissões solicitada.')
            await self.call('mqtt','publish',{'topic':ticket['topic'],'payload':json.dumps({'mfr_user_policy_edit':json.dumps({'user_id':uid,'operation_id':nonce,'profile':profile})}),'retain':False},context)
            return nonce if return_operation_id else True

    def spawn(self,coro):
        if self.closed:coro.close();return
        task=asyncio.create_task(coro);self.tasks.add(task)
        def done(t):
            self.tasks.discard(t)
            if not t.cancelled() and t.exception() is not None:_LOG.error('MFR CE: %s',t.exception())
        task.add_done_callback(done)

    def stop_deadline(self):
        if self.handle:self.handle.cancel()
        self.handle=self.deadline=None

    def start_deadline(self,nonce,context):
        self.stop_deadline();self.deadline=(nonce,time.monotonic()+45)
        self.handle=asyncio.get_running_loop().call_later(45,lambda:self.spawn(self.timeout(nonce,context)))

    async def timeout(self,nonce,context):
        async with self.guarded():
            if not self.active() or self.deadline is None or self.deadline[0]!=nonce:return
            self.stop_deadline()
            if self.operational() and self.flags()[1]=='on' and self.storage.values['target']['id']==nonce:
                if not await self._reflect(context):await self.result('Alteração de permissões inconclusiva: verifique presencialmente antes de REVISEI. Não repita automaticamente.',context)

    async def _reflect(self,context):
        if not self.operational() or self.flags()[1]!='on':return False
        data=self.data();op=self.reference(data)
        if not self.proof(data,op):return False
        nonce=op['id'];self.stop_deadline()
        async with self.ctx['lock']:
            data=self.data();current=self.reference(data)
            if not self.operational() or current is None or current['id']!=nonce or not self.proof(data,current):raise HomeAssistantError('Confirmação da alteração de permissões alterada; trava mantida.')
            await self.transition((False,False,True),{k:current[k] for k in ('id','user_id','generation')})
        self.clear_draft()
        await self.result(f'Permissões confirmadas: {op["expected_name"]} ({op["profile"]["mode"]}). Permissões atualizadas no registro local.',context)
        return True

    async def reflect(self,context):
        async with self.guarded():return await self._reflect(context)

    async def diagnostic(self,event,context):
        async with self.guarded():
            op=self.reference(self.data())
            if self.operational() and self.flags()[0]=='on' and op is not None and event.get('user_id')==op['user_id'] and op['state'] in ACTIVE:
                await self.result('Alteração de permissões sem confirmação válida. Não repita antes de verificar a fechadura.',context)

    async def review(self,context):
        await self.authorize(context)
        if self.lock.locked():raise HomeAssistantError('Alteração de permissões em andamento.')
        async with self.guarded():
            if not self.operational() or not await self.matches('REVISEI',context) or self.flags()!=('on','on','off'):return False
            async with self.ctx['lock']:
                op=self.reference(self.data())
                if not await self.matches('REVISEI',context) or op is None or op['state']=='confirmed' or any(o.get('action')=='user_policy_edit' and o.get('state') in ACTIVE and o['id']!=op['id'] for o in self.data()['operations']):return False
                nonce=op['id']
                self.ctx['registry'].close_ha_operation(nonce,'failed','CE inconclusivo revisado presencialmente; nenhum resultado inferido')
                await self.persist()
                op=self.reference(self.data())
                if op is None or op['id']!=nonce or op['state'] not in ('failed','cancelled') or not self.operational():raise HomeAssistantError('Revisão da alteração de permissões alterada; trava mantida.')
                await self.transition((False,False,False))
            self.stop_deadline();self.clear_draft()
            await self.result('Revisão presencial registrada. O estado das permissões na fechadura permanece a confirmar antes de novo envio.',context)
            return True

    async def recover(self,context):
        async with self.guarded():
            # A crash between the two durable stores can leave a queued operation
            # without a snapshot. Reconstruct only this exact queued reservation,
            # never resend it and never infer physical confirmation.
            if self.operational() and self.flags()[:2]==('off','off'):
                async with self.ctx['lock']:
                    data=self.data()
                    active=[] if data is None else [o for o in data['operations'] if o.get('state') in ACTIVE]
                    if len(active)==1 and active[0].get('action')=='user_policy_edit' and active[0]['state']=='queued':
                        t={k:active[0][k] for k in ('id','user_id','generation')}
                        if self.reference(data,t) is not None:
                            await self.transition((True,True,False),t)
            if not await self._reflect(context) and self.operational() and self.flags()[1]=='on':
                await self.result('Alteração de permissões inconclusiva após reinício; verifique presencialmente antes de REVISEI. Não repita automaticamente.',context)

    def startup(self,context):self.spawn(self.recover(context))

    def status(self):
        data=self.data();flags=self.flags();op=self.reference(data)
        active=[] if data is None else [o['id'] for o in data['operations'] if o.get('action')=='user_policy_edit' and o.get('state') in ACTIVE]
        invalid=[e for e,v in zip((P,A,C),flags) if v not in ('on','off')]
        return {'source':'native_ce_storage','legacy_present':self.legacy_present(),'storage_fault':self.storage.fault,'cutover_prepared':not self.storage.fault and valid_snapshot(self.storage.values),'recovery_ready':self.operational() and data is not None,'pending':flags[0],'attempted':flags[1],'confirmed':flags[2],
                'timer':'active' if self.deadline is not None and time.monotonic()<self.deadline[1] else 'idle',
                'active_operations':len(active),'registry_ready':data is not None,'reference_valid':op is not None,
                'invalid_state_fields':invalid,'diagnostic_only':True}

    async def close(self):
        self.closed=True;self.stop_deadline();self.clear_draft()
        for task in tuple(self.tasks):task.cancel()
        if self.tasks:await asyncio.gather(*tuple(self.tasks),return_exceptions=True)
        async with self.guarded():pass
