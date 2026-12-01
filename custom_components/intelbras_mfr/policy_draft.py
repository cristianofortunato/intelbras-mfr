"""Native CD and CE form drafts; no radio, registry or transaction mutations."""
from datetime import date, time
from homeassistant.exceptions import HomeAssistantError

MODES = ("Permanente", "Por período")
DAYS = ("seg", "ter", "qua", "qui", "sex", "sab", "dom")
TIMES = ("start_time", "end_time")
DATES = ("start_date", "end_date")


class NewProfilePolicy:
    def __init__(self, hass, active, storage, kind="cd"):
        self.hass, self._active, self.storage, self.kind = hass, active, storage, kind
        self.values = {"mode": MODES[0], **dict.fromkeys(DAYS, True),
                       "start_time": time(0, 0), "end_time": time(23, 59)}

    def active(self):
        return self._active() and self.storage.ready()

    def persistent(self, key):
        return key in DATES or (self.kind == "ce" and key in (*DAYS, *TIMES))

    def get(self, key):
        if not self.active():
            return None
        if not self.persistent(key):
            return self.values[key]
        value = self.storage.values[f"{self.kind}_{key}"]
        if key in DATES:
            return date.fromisoformat(value)
        if key in TIMES:
            return time.fromisoformat(value)
        return value

    async def set(self, key, value, context):
        if not self.active() or context is None:
            raise HomeAssistantError("Rascunho de política indisponível ou sem contexto.")
        valid = (key == "mode" and isinstance(value, str) and value in MODES
                 or key in DAYS and type(value) is bool
                 or key in DATES and type(value) is date
                 or key in TIMES and isinstance(value, time) and value.tzinfo is None
                 and value.microsecond == 0)
        if not valid:
            raise HomeAssistantError("Campo de política inválido.")
        if self.persistent(key):
            await self.storage.update(f"{self.kind}_{key}", value.isoformat() if key in (*DATES, *TIMES) else value)
        else:
            async with self.storage._io:
                if not self.active():
                    raise HomeAssistantError('Rascunho indisponível.')
                self.values[key] = value

    def form_fields(self):
        if not self.active() or self.storage._io.locked():
            raise HomeAssistantError('Rascunho indisponível ou sendo gravado.')
        return self._form_fields()

    def _form_fields(self):
        return {key: (self.get(key).isoformat() if key in (*TIMES, *DATES) else self.get(key))
                for key in ('mode', *DAYS, *TIMES, *DATES)}

    async def replace_form(self, expected, fields, context):
        """Compare and replace the complete draft; no transaction or MQTT action."""
        expected = parse_form(expected)
        fields = parse_form(fields)
        if context is None:
            raise HomeAssistantError('Contexto obrigatório.')
        async with self.storage._io:
            if not self.active() or self._form_fields() != expected:
                raise HomeAssistantError('Rascunho alterado ou indisponível. Recarregue antes de editar.')
            candidate = dict(self.storage.values)
            transient = dict(self.values)
            for key, value in fields.items():
                if self.persistent(key):
                    candidate[f'{self.kind}_{key}'] = value
                else:
                    transient[key] = time.fromisoformat(value) if key in TIMES else value
            await self.storage._save_candidate(candidate, notify=False)
            if not self.active():
                raise HomeAssistantError('Integração descarregada durante a gravação.')
            self.values = transient
            self.storage._notify()
            return self._form_fields()

    def snapshot(self):
        if not self.active() or self.storage._io.locked():
            raise HomeAssistantError("Rascunho de política indisponível ou sendo gravado.")
        mode = self.get("mode")
        return {"mode": mode,
                "days_mask": 127 if self.kind == "ce" and mode == MODES[0] else
                sum(1 << i for i, day in enumerate(DAYS) if self.get(day)),
                **{key: self.get(key).isoformat() for key in (*TIMES, *DATES)}}


def parse_form(fields):
    """Strict, canonical field representation, including hidden weekdays."""
    if not isinstance(fields, dict) or set(fields) != {'mode', *DAYS, *TIMES, *DATES}:
        raise HomeAssistantError('Formulário incompleto ou com campos extras.')
    try:
        if fields['mode'] not in MODES or any(type(fields[k]) is not bool for k in DAYS):
            raise ValueError('mode or weekdays')
        for key in DATES:
            value = fields[key]
            if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
                raise ValueError(key)
        for key in TIMES:
            value = fields[key]
            if not isinstance(value, str):
                raise ValueError(key)
            parsed = time.fromisoformat(value)
            if parsed.tzinfo is not None or parsed.microsecond or parsed.isoformat() != value:
                raise ValueError(key)
    except (ValueError, TypeError) as exc:
        raise HomeAssistantError('Campo de formulário inválido.') from exc
    return dict(fields)


def action_binding(draft, data, account_id=""):
    """Bind the displayed operation to the current draft and registry generation."""
    import hashlib
    import json
    if not isinstance(data, dict) or type(data.get('generation')) is not int:
        raise HomeAssistantError('Registry indisponível para revisão.')
    owner_id = None
    if len(draft) == 2:
        owner = next((u for u in data.get('users', {}).values() if draft[0] == f"#{u['user_id']} · {u['name']}"), None)
        owner_id = owner.get('profile_id') if owner else None
    payload = json.dumps([data['generation'], draft, owner_id], sort_keys=True, separators=(',', ':'))
    if account_id:
        # Preserve legacy bindings for operations without a selected account.
        payload = json.dumps([payload, account_id], separators=(',', ':'))
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()
