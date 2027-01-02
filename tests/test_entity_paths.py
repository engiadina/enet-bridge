"""Edge paths of the device page entities: programming buttons that are running or fail, rocker settings that can
only be changed in the dialog, the dim-down choice, key and sensor actions."""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components.enet_bridge import button, select, sender
from custom_components.enet_bridge.bridge import BridgeError

from .bridge_sim import BridgeSim

SENDER_SN = "000a00000009"


def _device(hub, sn: str) -> dict:
    return next(g for g in hub.installation["geraete"] if g["sn"] == sn)


def _attach(hass: HomeAssistant, entity):
    entity.hass = hass
    entity.async_write_ha_state = lambda: None
    return entity


async def test_program_buttons(hass: HomeAssistant, setup_integration) -> None:
    hub = setup_integration.runtime_data
    g = _device(hub, SENDER_SN)
    for cls, method in ((button.ProgramSensor, "program_sensor"), (button.ProgramScenes, "program_scenes")):
        b = _attach(hass, cls(hub, g))
        with patch.object(hub, method, AsyncMock()) as run:
            await b.async_press()
            run.assert_awaited_once()
        with patch.object(hub, method, AsyncMock(side_effect=BridgeError("timeout", "x"))), \
                pytest.raises(HomeAssistantError):
            await b.async_press()
        hub.senders_active.add(g["sn"])
        assert not b.available
        with pytest.raises(HomeAssistantError):
            await b.async_press()
        hub.senders_active.discard(g["sn"])

    b = _attach(hass, button.ProgramSender(hub, g))
    hub.senders_active.add(g["sn"])
    with pytest.raises(HomeAssistantError):
        await b.async_press()
    hub.senders_active.discard(g["sn"])
    with patch.object(sender, "planned_programming", AsyncMock(side_effect=BridgeError("timeout", "x"))), \
            patch.object(hub, "reload_after_radio") as reload, pytest.raises(HomeAssistantError):
        await b.async_press()
    reload.assert_called_once()


async def test_read_parameters_and_store_scene_fail(hass: HomeAssistant, setup_integration) -> None:
    hub = setup_integration.runtime_data
    b = _attach(hass, button.ParamRead(hub, _device(hub, "000a00000004")))
    with patch.object(hub, "read_parameters", AsyncMock(side_effect=BridgeError("timeout", "x"))), \
            pytest.raises(HomeAssistantError):
        await b.async_press()
    s = await hub.scenes.create("Evening", [next(k for k in hub.channels_ if k.ia == "0.0.4")])
    b = _attach(hass, button.SceneStore(hub, s))
    with patch.object(hub.scenes, "learn", AsyncMock(side_effect=BridgeError("timeout", "x"))), \
            pytest.raises(HomeAssistantError):
        await b.async_press()


async def test_rocker_with_many_lamps(hass: HomeAssistant, setup_integration) -> None:
    """More than ten lamps: every one is shown and can be changed on the device page."""
    hub = setup_integration.runtime_data
    g = _device(hub, SENDER_SN)
    rocker = next(t for t in g["tasten"] if t["art"] == "wippe" and (t["nr"] + 1) // 2 == 1)
    rocker["ziele"] = [{"ia": "0.0.4", "ch": 1}, {"ia": "0.0.5", "ch": 1}, {"ia": "0.0.5", "ch": 2}]
    rocker["ha_ziele"] = [f"light.l{i}" for i in range(1, 9)]
    for i in range(1, 9):
        hass.states.async_set(f"light.l{i}", "off", {"friendly_name": f"L{i}"})
    assert sender.lamp_choices(g, 1) == 12
    lamp = _attach(hass, select.RockerLamp(hub, g, 1, 11))
    assert lamp.current_option.startswith("L8")
    await lamp.async_select_option(lamp.NONE_CHOICE)
    assert sender.rocker_lamps(g, 1)[-1] == "light.l7" and len(sender.rocker_lamps(g, 1)) == 10


async def test_rocker_lamp_of_another_integration(hass: HomeAssistant, setup_integration) -> None:
    hub = setup_integration.runtime_data
    g = _device(hub, SENDER_SN)
    hass.states.async_set("light.garden", "off", {"friendly_name": "Garden"})
    hass.states.async_set("switch.garden", "off", {"friendly_name": "Garden"})
    lamp = _attach(hass, select.RockerLamp(hub, g, 1, 1))
    garden = [o for o in lamp.options if "light.garden" in o or o.startswith("Garden")]
    assert len(garden) >= 1 and any("switch.garden" in o for o in lamp.options)  # same name: with entity_id
    lamp2 = _attach(hass, select.RockerLamp(hub, g, 1, 5))
    assert lamp2.current_option == lamp2.NONE_CHOICE


async def test_dim_down_choice(hass: HomeAssistant, setup_integration) -> None:
    hub = setup_integration.runtime_data
    g = _device(hub, SENDER_SN)
    dim = _attach(hass, select.RockerDimDown(hub, g, 2))
    assert dim.current_option == "aus"
    await dim.async_select_option("an")
    assert g["abdimmen_an"] == ["2"] and dim.current_option == "an"
    await dim.async_select_option("aus")
    assert "abdimmen_an" not in g


async def test_key_action_fails(hass: HomeAssistant, setup_integration) -> None:
    hub = setup_integration.runtime_data
    g = _device(hub, SENDER_SN)
    action = _attach(hass, select.KeyAction(hub, g, 2))
    with patch.object(sender, "set_action", AsyncMock(side_effect=BridgeError("timeout", "x"))), \
            pytest.raises(HomeAssistantError):
        await action.async_select_option(action.options[0])


async def test_sensor_action_follows_a_converted_scene(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    g = _device(hub, SENDER_SN)  # any device: the entity only keeps the choice
    s = await hub.scenes.create("Shade", [next(k for k in hub.channels_ if k.ia == "0.0.4")])
    g["sensor_aktionen"] = {"1_ein": f"enet:{s.id}"}
    s.ha_id = "4711"
    act = _attach(hass, select.SensorAction(hub, g, 1, True))
    with patch.object(sender, "action_options", return_value=[(sender.REPORT, "Report"), ("ha:4711", "Shade")]), \
            patch.object(hub, "note_scene_assignment", AsyncMock()):
        assert act.current_option == "Shade"
        await act.async_select_option("Report")
    assert "sensor_aktionen" not in g
