"""Manual RTC request and verified local timezone preference. No automatic TX."""
import asyncio
import json
import logging
from .time_zone import require_zone
from homeassistant.exceptions import HomeAssistantError
from .const import DOMAIN
from .enrollment_confirmation import committed_registry
from .enrollment_operation import ACTIVE

_LOGGER = logging.getLogger(__name__)
ZONE = 'input_text.mfr_v48_time_zone_override'
PHRASE = 'input_text.mfr_v471_clock_confirmacao'
LEGACY = (ZONE, PHRASE)


def valid_zone(value):
    if type(value) is not str or len(value) > 64 or value != value.strip():
        return False
    if not value:
        return True
    try:
        require_zone(value)
    except ValueError:
        return False
    return True


def valid_snapshot(value):
    return type(value) is dict and set(value) == {'time_zone_override'} and valid_zone(value['time_zone_override'])


class ClockSync:
    def __init__(self, hass, ctx, store):
        self.hass, self.ctx, self.store = hass, ctx, store
        self.values = None
        self.fault = False
        self.closed = False
        self.lock = asyncio.Lock()

    async def load(self):
        try:
            data = await self.store.async_load()
            if data is not None and not valid_snapshot(data):
                raise ValueError('Invalid clock preferences')
            self.values = data
        except Exception:
            self.fault = True
            _LOGGER.exception('MFR: preferências de relógio indisponíveis')

    def active(self):
        return not self.closed and self.hass.data.get(DOMAIN) is self.ctx and self.hass.is_running

    def legacy_present(self):
        for entity in LEGACY:
            s = self.hass.states.get(entity)
            if s is not None and not (s.state == 'unavailable' and getattr(s, 'attributes', {}).get('restored') is True):
                return True
        return False

    def prepared(self):
        return not self.fault and valid_snapshot(self.values)

    def effective_zone(self):
        if not self.prepared():
            return None
        zone = self.values['time_zone_override'] or getattr(self.hass.config, 'time_zone', None)
        return zone if zone and valid_zone(zone) else None

    def ready(self):
        return self.active() and self.prepared() and not self.legacy_present() and self.effective_zone() is not None

    def operations_idle(self):
        data = committed_registry(self.ctx['registry'], self.ctx['persistence'])
        return (data is not None and not self.ctx['lock'].locked() and not any(o.get('state') in ACTIVE for o in data['operations'])
                and self.ctx['credential_removal'].enrollment_idle()
                and self.ctx['credential_removal'].interlock()
                and self.ctx['user_removal'].interlock()
                and self.ctx['policy_edit'].interlock())

    async def authorize(self, context):
        await self.ctx['enrollment_monitor'].authorize(context)
        if not context.user_id or not self.active():
            raise HomeAssistantError('Relógio exige administrador identificado.')

    def status(self):
        return {'source':'native_clock_storage', 'legacy_present':self.legacy_present(),
                'storage_fault':self.fault, 'cutover_prepared':self.prepared(),
                'recovery_ready':self.ready(), 'time_zone_override':self.values['time_zone_override'] if self.prepared() else None,
                'effective_time_zone':self.effective_zone(), 'operations_idle':self.operations_idle(),
                'ha_time_zone':getattr(self.hass.config, 'time_zone', None),
                'time_zone_matches_ha':bool(self.effective_zone()) and self.effective_zone() == getattr(self.hass.config, 'time_zone', None),
                'busy':self.lock.locked(), 'diagnostic_only':True}

    async def save(self, values):
        try:
            await self.store.async_save(values)
        except (Exception, asyncio.CancelledError):
            self.fault = True
            raise
        self.values = dict(values)

    async def configure(self, context, value):
        await self.authorize(context)
        if self.lock.locked():
            raise HomeAssistantError('Relógio ocupado.')
        async with self.lock:
            if not self.ready() or not self.operations_idle() or not valid_zone(value):
                raise HomeAssistantError('Fuso inválido ou operações indisponíveis.')
            if self.values['time_zone_override'] != value:
                await self.save({'time_zone_override':value})
                for listener in tuple(self.ctx.get('diagnostic_listeners', ())):
                    listener()
        return self.status()

    def guard(self, zone, ticket=None):
        if (not self.ready() or self.ctx.get('allow_transmit') is not True or not self.operations_idle()
                or zone != self.effective_zone()):
            raise HomeAssistantError('Sincronização bloqueada: estado ou fuso mudou.')
        try:
            return self.ctx['router'].require_ticket() if ticket is None else self.ctx['router'].verify_ticket(ticket)
        except ValueError as exc:
            raise HomeAssistantError(str(exc)) from exc

    async def result(self, text):
        try:
            await self.ctx['administrative_results'].set_result('clock_result',text[:255])
        except Exception:
            _LOGGER.exception('MFR: resultado do relógio indisponível')

    async def arm_delay(self):
        await asyncio.sleep(.4)

    async def publish(self, ticket, payload, context):
        await self.hass.services.async_call('mqtt','publish',{'topic':ticket['topic'], 'payload':json.dumps(payload), 'retain':False}, blocking=True, context=context)

    async def request(self, context, confirmation, expected_time_zone):
        await self.authorize(context)
        if confirmation != 'SINCRONIZAR' or self.lock.locked():
            raise HomeAssistantError('Confirme SINCRONIZAR; somente uma solicitação por vez.')
        async with self.lock:
            ticket = self.guard(expected_time_zone)
            await self.result('Solicitando ajuste do relógio. Isto não confirma que o relógio da fechadura foi ajustado.')
            try:
                await self.authorize(context)
                self.guard(expected_time_zone,ticket)
                await self.publish(ticket,{'mfr_arm':1},context)
                await self.arm_delay()
                await self.authorize(context)
                self.guard(expected_time_zone,ticket)
                await self.publish(ticket,{'mfr_clock_sync_tz':json.dumps({'time_zone':expected_time_zone})},context)
            except (Exception, asyncio.CancelledError):
                await self.result('Pedido de relógio interrompido ou inconclusivo. Não houve repetição automática; confira o relógio da fechadura.')
                raise
            await self.result(f'Pedido solicitado ao Z2M em {expected_time_zone}. O envio não confirma o ajuste. Aguarde uma nova leitura do relógio.')
        return {'requested':True,'time_zone':expected_time_zone,'rtc_confirmed':False}

    async def close(self):
        self.closed = True
        async with self.lock:
            pass
