"""Native local battery notification threshold."""
from homeassistant.components.number import NumberEntity, NumberMode
from .const import DOMAIN
from .preference_entity import PreferenceEntity


async def async_setup_entry(hass, entry, async_add_entities):
    ctx = hass.data[DOMAIN]
    async_add_entities([AlertBatteryThreshold(ctx, entry.entry_id, 'battery_threshold', 'mdi:battery-low')])


class AlertBatteryThreshold(PreferenceEntity, NumberEntity):
    _attr_native_min_value = 20
    _attr_native_max_value = 50
    _attr_native_step = 5
    _attr_native_unit_of_measurement = '%'
    _attr_mode = NumberMode.BOX

    @property
    def native_value(self):
        return self.value

    async def async_set_native_value(self, value):
        await self.async_set_preference(value)

