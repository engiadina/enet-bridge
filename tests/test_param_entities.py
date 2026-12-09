"""Writing device settings (entity.py): sleeping sensors only note them, the priority pair of a special function,
settings that control others (blind operating mode → constant slat time, reload), errors."""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import async_get_platforms

from custom_components.enet_bridge.bridge import BridgeError
from custom_components.enet_bridge.const import DOMAIN

from .bridge_sim import BridgeSim
from .conftest import device_entry, make_installation, setup_entry


def _param_entity(hass: HomeAssistant, hub, sn: str, param_id: str):
    """Setting entity built directly (many are disabled by default)."""
    from custom_components.enet_bridge.number import EnetParamNumber

    group, p = next((g, p) for g in hub.param_groups if g.enet_device["sn"] == sn for p in g.params
                    if p.id == param_id)
    ent = EnetParamNumber(hub, group, p)
    ent.hass, ent.async_write_ha_state = hass, lambda: None
    return ent


def _entity(hass: HomeAssistant, entity_id: str):
    for platform in async_get_platforms(hass, DOMAIN):
        if entity_id in platform.entities:
            return platform.entities[entity_id]
    raise KeyError(entity_id)


async def test_priority_pair_written_together(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    pid = next(p.id for g in hub.param_groups if g.enet_device["sn"] == "000a00000004" for p in g.params
               if p.id.startswith("PSN["))
    ent = _param_entity(hass, hub, "000a00000004", pid)
    writes = len(sim.sent("prop_write"))
    await ent.write(3)
    new = [c for c in sim.sent("prop_write")[writes:] if c["ia"] == "0.0.4" and c["pid"] == 79]
    assert len({c["start"] for c in new}) == 2  # call and cancel priority (beside the programming frame)


async def test_write_fails(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    ent = _entity(hass, "number.kitchen_switch_on_delay")
    sim.nack["0.0.4"] = 1
    with pytest.raises(HomeAssistantError):
        await ent.write(5)


async def test_operating_mode_controls_others(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    ent = _entity(hass, "select.blind_operating_mode")
    assert hub.controls_others(ent.param_group, ent.param)
    with patch.object(hub, "dependent_constants", return_value=[(ent.param_group, ent.param, "SHUTTER")]), \
            patch.object(hass.config_entries, "async_schedule_reload") as reload:
        await ent.write(ent.param.typ.get("standard"))
    reload.assert_called_once()
    with patch.object(hub, "dependent_constants", return_value=[(ent.param_group, ent.param, "SHUTTER")]), \
            patch.object(hub.params, "write", AsyncMock(side_effect=[None, BridgeError("timeout", "x")])), \
            pytest.raises(HomeAssistantError):
        await ent.write(ent.param.typ.get("standard"))
    assert isinstance(hub.dependent_constants(ent.param_group), list)


@pytest.mark.usefixtures("fake_serial", "flash", "unload_after")
async def test_sleeping_sensor_notes_settings(hass: HomeAssistant, port: str, sim: BridgeSim) -> None:
    installation = make_installation()
    installation["geraete"].append(device_entry("DVT_SF1S", "0.0.23", "000a00000023", "Sun"))
    entry = await setup_entry(hass, port, sim, installation)
    hub = entry.runtime_data
    pid = next(p.id for g in hub.param_groups if g.enet_device["sn"] == "000a00000023" for p in g.params
               if not p.read_only)
    ent = _param_entity(hass, hub, "000a00000023", pid)
    with patch.object(hass.config_entries, "async_schedule_reload"):
        await ent.write(7)
    assert ent.extra_state_attributes.get("vorgemerkt")
    assert not [c for c in sim.sent("prop_write") if c["ia"] == "0.0.23"]  # nothing sent: the sensor sleeps
