"""Shared local preference entity behavior; no MQTT or optimistic updates."""
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import EntityCategory

from .device_identity import device_info
from .access_permissions import require


class PreferenceEntity:
    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, ctx, entry_id, key, icon):
        self._attr_device_info = device_info(entry_id, ctx.get("router"))
        self._ctx = ctx
        self._prefs = ctx['alert_preferences']
        self._key = key
        self._attr_unique_id = f'intelbras_mfr_{entry_id}_preference_{key}'
        self._attr_translation_key = f'alert_{key}'
        self._attr_icon = icon

    @property
    def available(self):
        return self._prefs.available

    @property
    def extra_state_attributes(self):
        return {'configuration_kind': 'alert_preference', 'preference_key': self._key}

    @property
    def value(self):
        return self._prefs.values.get(self._key) if self._prefs.values is not None else None

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self._prefs.listeners.add(self.async_write_ha_state)

    async def async_will_remove_from_hass(self):
        self._prefs.listeners.discard(self.async_write_ha_state)
        await super().async_will_remove_from_hass()

    async def async_set_preference(self, value):
        await require(self.hass, self._ctx, self._context, admin=True, system=True)
        try:
            await self._prefs.set_value(self._key, value)
        except Exception as exc:
            raise HomeAssistantError('Não foi possível salvar a preferência de aviso.') from exc
