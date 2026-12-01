"""Serialized access bookkeeping with atomic activation from current helper values."""
import asyncio
import logging
import re

from homeassistant.exceptions import HomeAssistantError

_LOGGER = logging.getLogger(__name__)
COUNTERS = {
    'received': 'input_number.mfr_auditoria_rx_contador',
    'accepted': 'input_number.mfr_auditoria_acessos_contador',
    'rejected': 'input_number.mfr_auditoria_rejeitados_contador',
}
TEXT = {
    'last_access': 'input_text.mfr_auditoria_ultimo_acesso',
    'last_identification': 'input_text.mfr_auditoria_ultima_identificacao',
    'last_received': 'input_text.mfr_auditoria_rx_ultimo',
    'last_diagnostic': 'input_text.mfr_auditoria_rx_diagnostico',
    'dedup_key_1': 'input_text.mfr_auditoria_evento_chave',
    'dedup_key_2': 'input_text.mfr_auditoria_chave_2',
    'dedup_key_3': 'input_text.mfr_auditoria_chave_3',
}
LEGACY = {**COUNTERS, **TEXT}
LIMIT = 10_000_000


def valid_value(key, value):
    if key in COUNTERS:
        return type(value) is int and 0 <= value <= LIMIT
    return (key in TEXT and type(value) is str and len(value) <= 255
            and value not in ('unknown', 'unavailable'))


def parse_legacy(key, value):
    if key in COUNTERS:
        # HA input_number states commonly contain a trailing '.0'. Never
        # round a fractional value, coerce unknown to zero, or clamp it.
        if not isinstance(value, str) or not re.fullmatch(r'[0-9]{1,8}(?:\.0+)?', value):
            return None
        value = int(value.split('.', 1)[0])
    return value if valid_value(key, value) else None


def valid_access_audit_snapshot(data):
    return type(data) is dict and set(data) == set(LEGACY) and all(
        valid_value(key, value) for key, value in data.items())


def valid_access_audit_file(data):
    # Staged flat snapshots are not authoritative; commit the marker and values together.
    return valid_access_audit_snapshot(data) or (
        type(data) is dict and set(data) == {'native', 'values'}
        and data['native'] is True and valid_access_audit_snapshot(data['values']))


DIAGNOSTICS = {
    'json_invalido': 'JSON inválido', 'ieee_incorreto': 'IEEE incorreto',
    'nao_acesso': 'Evento não é acesso (normal)',
    'horario_invalido': 'Acesso sem horário válido',
    'horario_fora_da_janela': 'Acesso fora da janela de 1h / +5min',
}


class AccessAuditStorage:
    """Serialized native bookkeeping; no direct events, helpers or radio writes."""

    def __init__(self, hass, store, active):
        self.hass, self.store, self.active = hass, store, active
        self.values = None
        self.fault = False
        self.native = False
        self.cutover_error = False
        self.listeners = set()
        self._io = asyncio.Lock()

    async def load(self):
        try:
            values = await self.store.async_load()
            if values is not None and not valid_access_audit_file(values):
                raise ValueError('Invalid access audit snapshot')
            self.native = values is not None and values.get("native") is True
            self.values = None if values is None else dict(values["values"] if self.native else values)
        except Exception:
            self.fault = True
            _LOGGER.exception('MFR: staged access audit storage unavailable')

    def legacy_values(self):
        values = {}
        # No await: collect all ten states in the same event-loop turn.
        for key, entity in LEGACY.items():
            state = self.hass.states.get(entity)
            values[key] = parse_legacy(key, state.state if state is not None else None)
        return values

    def status(self):
        if not self.active():
            raise HomeAssistantError('Integração inativa.')
        legacy = self.legacy_values()
        return {
            'state': 'storage_error' if self.fault else 'legacy_invalid' if self.cutover_error else 'native' if self.native else 'staged' if self.values is not None else 'legacy',
            'source': 'native' if self.native else 'legacy',
            'values': dict(self.values) if self.values is not None else {},
            'legacy_values': legacy,
            'matches_legacy': not self.fault and self.values is not None and self.values == legacy,
            'invalid_legacy_fields': [key for key, value in legacy.items() if value is None],
        }

    def notify(self):
        for listener in tuple(self.listeners):
            try:
                listener()
            except Exception:
                _LOGGER.exception('MFR: access audit listener failed')

    async def record(self, *, validation, synthetic, key, last_received,
                     last_access, last_identification):
        # Read current helper values before activating native bookkeeping.
        async with self._io:
            if not self.active() or self.fault or self.values is None:
                self.cutover_error = self.values is None
                self.notify()
                _LOGGER.error('MFR: access audit unavailable; event not committed')
                return {'accepted': False, 'state': 'storage_error'}
            values = dict(self.values) if self.native else self.legacy_values()
            if not valid_access_audit_snapshot(values):
                self.cutover_error = True
                self.notify()
                _LOGGER.error('MFR: live audit helpers invalid; cutover refused')
                return {'accepted': False, 'state': 'legacy_invalid'}
            if (validation not in (*DIAGNOSTICS, 'ok') or type(synthetic) is not bool
                    or type(key) is not str or not valid_value('last_received', last_received)
                    or not valid_value('last_access', last_access)
                    or not valid_value('last_identification', last_identification)):
                _LOGGER.error('MFR: invalid audit decision input')
                return {'accepted': False, 'state': 'invalid_input'}
            values['received'] = min(LIMIT, values['received'] + 1)
            values['last_received'] = last_received
            accepted = False
            if validation != 'ok':
                values['last_diagnostic'] = DIAGNOSTICS[validation]
                rejected = validation != 'nao_acesso'
            elif synthetic:
                values['last_diagnostic'] = 'Evento sintético recusado no tópico real.'
                rejected = True
            elif key in (values['dedup_key_1'], values['dedup_key_2'], values['dedup_key_3']):
                values['last_diagnostic'] = 'Acesso MQTT duplicado (janela de três eventos), descartado.'
                rejected = True
            else:
                accepted, rejected = True, False
                values.update(last_access=last_access, last_identification=last_identification,
                              dedup_key_3=values['dedup_key_2'], dedup_key_2=values['dedup_key_1'],
                              dedup_key_1=key[:255],
                              last_diagnostic='Acesso válido recebido e gravado na auditoria.',
                              accepted=min(LIMIT, values['accepted'] + 1))
            if rejected:
                values['rejected'] = min(LIMIT, values['rejected'] + 1)
            try:
                await self.store.async_save({'native': True, 'values': values})
            except asyncio.CancelledError:
                self.fault = True
                self.notify()
                raise
            except Exception:
                self.fault = True
                self.notify()
                _LOGGER.exception('MFR: access audit commit failed; event not emitted')
                return {'accepted': False, 'state': 'storage_error'}
            self.values, self.native = values, True
            self.cutover_error = False
            self.notify()
            return {'accepted': accepted and self.active(), 'state': 'native'}

    async def close(self):
        async with self._io:
            pass
