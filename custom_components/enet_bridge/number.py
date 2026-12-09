"""Numeric parameters of the actuators (brightness levels, times)."""
from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import LIGHT_LUX, PERCENTAGE, UnitOfElectricPotential, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import EnetConfigEntry
from .entity import EnetParamEntity, param_entities
from .visibility import filtered

# Commands go through the bridge, which queues and repeats them itself: no limit here (like before)
PARALLEL_UPDATES = 0

UNITS = {"%": PERCENTAGE, "s": UnitOfTime.SECONDS, "ms": UnitOfTime.MILLISECONDS, "h": UnitOfTime.HOURS,
             "Lux": LIGHT_LUX, "V": UnitOfElectricPotential.VOLT}


@filtered
async def async_setup_entry(hass: HomeAssistant, entry: EnetConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    async_add_entities(param_entities(entry.runtime_data, EnetParamNumber,
                                        lambda p: p.art == "zahl" and not p.read_only))


class EnetParamNumber(EnetParamEntity, NumberEntity):
    def __init__(self, hub, param_group, param) -> None:
        super().__init__(hub, param_group, param)
        t = param.typ
        self._attr_native_unit_of_measurement = UNITS.get(t.get("einheit", ""), t.get("einheit") or None)
        self._attr_mode = NumberMode.BOX  # typed value: a slider cannot hit small levels such as 3 %

    # range from the current value type: it can depend on another parameter (slat time: 0 for SHUTTER)
    @property
    def native_min_value(self) -> float:
        return self.param.typ.get("min", 0)

    @property
    def native_max_value(self) -> float:
        return self.param.typ.get("max", 255)

    @property
    def native_step(self) -> float:
        t = self.param.typ
        return t.get("schritt") or (0.1 if t.get("kodierung") == "dpt9" else 1)

    @property
    def native_value(self):
        return self.value

    async def async_set_native_value(self, value: float) -> None:
        await self.write(value)
