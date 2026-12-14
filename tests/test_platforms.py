"""Entity platforms against the simulated bridge: commands, states, errors."""
from __future__ import annotations

from unittest.mock import patch
import pytest
from homeassistant.components.cover import ATTR_POSITION, ATTR_TILT_POSITION
from homeassistant.components.light import ATTR_BRIGHTNESS
from homeassistant.const import ATTR_ENTITY_ID, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_send

from .bridge_sim import BridgeSim
from .conftest import wait_for


async def _call(hass: HomeAssistant, domain: str, service: str, entity_id: str, **data) -> None:
    await hass.services.async_call(domain, service, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True)
    await hass.async_block_till_done()


# --- Lights ---------------------------------------------------------------------------------------------------------

async def test_switch_light_on_and_off(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    await _call(hass, "light", "turn_on", "light.kitchen")
    assert sim.sent("switch")[-1] | {"id": 0} == {"cmd": "switch", "id": 0, "ia": "0.0.4", "ch": 1, "on": True}
    assert hass.states.get("light.kitchen").state == "on"
    await _call(hass, "light", "turn_off", "light.kitchen")
    assert sim.sent("switch")[-1]["on"] is False
    assert hass.states.get("light.kitchen").state == "off"


async def test_dim(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    await _call(hass, "light", "turn_on", "light.dimmer", **{ATTR_BRIGHTNESS: 128})
    assert sim.sent("dim")[-1]["percent"] == 50
    state = hass.states.get("light.dimmer")
    assert state.state == "on" and state.attributes[ATTR_BRIGHTNESS] == 128
    await _call(hass, "light", "turn_on", "light.dimmer")  # without brightness: switch on
    assert sim.sent("switch")[-1]["on"] is True
    await _call(hass, "light", "turn_off", "light.dimmer")
    assert hass.states.get("light.dimmer").state == "off"


async def test_light_errors(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    sim.nack["0.0.4"] = 2
    with pytest.raises(HomeAssistantError, match="Kitchen"):
        await _call(hass, "light", "turn_on", "light.kitchen")
    assert hass.states.get("light.kitchen").state == "off"


async def test_state_report_from_the_actuator(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    sim.emit({"ev": "state", "ia": "0.0.5", "ch": 2, "on": True, "percent": 100, "source": "status", "rssi": -70})
    await wait_for(hass, lambda: hass.states.get("light.living_kanal_2").state == "on", "state report")
    await wait_for(hass, lambda: hass.states.get("sensor.living_signal").state == "-70", "signal")


async def test_retries_are_logged(hass: HomeAssistant, setup_integration, sim: BridgeSim,
                                  caplog: pytest.LogCaptureFixture) -> None:
    original = sim._result

    def three_tries(cid, cmd, **extra):
        out = original(cid, cmd, **extra)
        if len(out) > 1:
            out[1]["tries"] = 3
        return out

    sim._result = three_tries  # type: ignore[method-assign]
    await _call(hass, "light", "turn_on", "light.kitchen")
    assert "acknowledged only after 3 tries" in caplog.text


# --- Blind ----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("service", "data", "expected"),
    [
        ("open_cover", {}, {"action": "up"}),
        ("close_cover", {}, {"action": "down"}),
        ("stop_cover", {}, {"action": "stop"}),
        ("set_cover_position", {ATTR_POSITION: 25}, {"action": "position"}),
        ("open_cover_tilt", {}, {"action": "slat", "percent": 0}),
        ("close_cover_tilt", {}, {"action": "slat", "percent": 100}),
        ("set_cover_tilt_position", {ATTR_TILT_POSITION: 40}, {"action": "slat", "percent": 60}),
    ],
)
async def test_cover_commands(hass: HomeAssistant, setup_integration, sim: BridgeSim, service: str, data: dict,
                              expected: dict) -> None:
    await _call(hass, "cover", service, "cover.blind", **data)
    cmd = sim.sent("cover")[-1]
    assert {k: cmd[k] for k in expected} == expected
    assert cmd["ia"] == "0.0.7" and cmd["ch"] == 1


async def test_cover_error(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    sim.nack["0.0.7"] = 1
    with pytest.raises(HomeAssistantError, match="Blind"):
        await _call(hass, "cover", "close_cover", "cover.blind")


# --- Bridge switches and sensors ------------------------------------------------------------------------------------

async def test_server_functions_switch(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    await _call(hass, "switch", "turn_off", "switch.enet_bridge_server_functions")
    assert sim.sent("server")[-1]["on"] is False
    assert hass.states.get("switch.enet_bridge_server_functions").state == "off"
    await _call(hass, "switch", "turn_on", "switch.enet_bridge_server_functions")
    assert sim.sent("server")[-1]["on"] is True


async def test_listen_only_switch(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    await _call(hass, "switch", "turn_on", "switch.enet_bridge_listen_only")
    await wait_for(hass, lambda: hass.states.get("switch.enet_bridge_listen_only").state == "on", "listen only")
    with pytest.raises(HomeAssistantError):
        await _call(hass, "light", "turn_on", "light.kitchen")  # listen only: no radio commands
    await _call(hass, "switch", "turn_off", "switch.enet_bridge_listen_only")
    await wait_for(hass, lambda: hass.states.get("switch.enet_bridge_listen_only").state == "off", "listen only off")


async def test_entities_unavailable_without_bridge(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    await hass.async_add_executor_job(hub.bridge.release)
    await wait_for(hass, lambda: hass.states.get("light.kitchen").state == STATE_UNAVAILABLE, "unavailable")
    assert hass.states.get("binary_sensor.enet_bridge_radio_module").state == STATE_UNAVAILABLE
    hub.bridge.reconnect()
    await wait_for(hass, lambda: hass.states.get("light.kitchen").state != STATE_UNAVAILABLE, "available again")


async def test_radio_module_lost_and_back(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    sim.emit({"ev": "radio", "radio": {"ok": False}})
    await wait_for(hass, lambda: hass.states.get("binary_sensor.enet_bridge_radio_module").state == "off", "radio off")
    sim.emit({"ev": "radio", "radio": {"ok": True, "version": 20, "freq_offset": 0, "calibrated": True}})
    await wait_for(hass, lambda: hass.states.get("binary_sensor.enet_bridge_radio_module").state == "on", "radio on")


async def test_real_server_reported(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    sim.emit({"ev": "real_server"})
    await wait_for(hass, lambda: hass.states.get("binary_sensor.enet_bridge_real_enet_server_active").state == "on",
                   "real server")


# --- Transmitter --------------------------------------------------------------------------------------------------

async def test_rocker_press_is_an_event(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    key = next(k for k in hub.keys_ if k.enet_device["sn"] == "000a00000009")
    sim.emit({"ev": "key", "sn": "000a00000009", "ga": key.offset + 1, "kind": "direkt", "cmd": "4000", "press": True,
              "richtung": "links", "hold_ms": 0, "battery": "ok", "rssi": -65})
    await wait_for(hass, lambda: hass.states.get("event.wall_switch_rocker_1_buttons_1_2").state != "unknown",
                   "event")
    await wait_for(hass, lambda: hass.states.get("binary_sensor.wall_switch_battery").state == "off", "battery ok")


async def test_battery_weak(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    key = next(k for k in hub.keys_ if k.enet_device["sn"] == "000a00000009")
    sim.emit({"ev": "key", "sn": "000a00000009", "ga": key.offset + 1, "kind": "direkt", "cmd": "8000", "press": True,
              "richtung": "rechts", "hold_ms": 0, "battery": "weak", "rssi": -65})
    await wait_for(hass, lambda: hass.states.get("binary_sensor.wall_switch_battery").state == "on", "battery weak")


# --- Parameters ------------------------------------------------------------------------------------------------------

async def test_write_parameters(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    before = len(sim.sent("prop_write"))
    await hass.services.async_call("number", "set_value", {ATTR_ENTITY_ID: "number.kitchen_switch_on_delay",
                                                           "value": 2.5}, blocking=True)
    await hass.services.async_call("select", "select_option",
                                   {ATTR_ENTITY_ID: "select.kitchen_behaviour_on_power_return", "option": "On"},
                                   blocking=True)
    await hass.services.async_call("switch", "turn_on", {ATTR_ENTITY_ID: "switch.kitchen_invert_output"},
                                   blocking=True)
    await hass.async_block_till_done()
    written = sim.sent("prop_write")[before:]
    assert written and all(c["ia"] == "0.0.4" for c in written)
    assert any(c["pid"] == 79 for c in written)  # parameter memory (with neighbouring properties of the device)
    assert hass.states.get("number.kitchen_switch_on_delay").state == "2.5"
    assert hass.states.get("switch.kitchen_invert_output").state == "on"
    assert hass.states.get("select.kitchen_behaviour_on_power_return").state == "On"


async def test_write_parameter_fails(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    sim.nack["0.0.4"] = 1
    with pytest.raises(HomeAssistantError, match="Kitchen"):
        await hass.services.async_call("number", "set_value", {ATTR_ENTITY_ID: "number.kitchen_switch_on_delay",
                                                               "value": 1}, blocking=True)


async def test_read_parameters_button(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    before = len(sim.sent("prop_read"))
    await _call(hass, "button", "press", "button.kitchen_read_parameters")
    assert len(sim.sent("prop_read")) > before


# --- Firmware update entity ----------------------------------------------------------------------------------------

async def test_update_entity_current(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    state = hass.states.get("update.enet_bridge_bridge_firmware")
    assert state.state == "off"
    assert state.attributes["installed_version"] == sim.fw == state.attributes["latest_version"]


async def test_update_install(hass: HomeAssistant, setup_integration, sim: BridgeSim, flash) -> None:
    hub = setup_integration.runtime_data
    sim.fw, bundled = "0.8.0", hub.fw_bundle  # the bridge runs an older firmware than the bundle
    hub.bridge.info["fw"] = "0.8.0"
    async_dispatcher_send(hass, hub.signal("bridge"))
    await hass.async_block_till_done()
    assert hass.states.get("update.enet_bridge_bridge_firmware").state == "on"
    await _call(hass, "update", "install", "update.enet_bridge_bridge_firmware")
    flash.assert_called_once()
    assert flash.call_args.args[1] == "esp32c6"  # package from the hello
    await wait_for(hass, lambda: hub.bridge.connected and hub.bridge.info.get("fw") == bundled, "new firmware")


async def test_update_install_fails(hass: HomeAssistant, setup_integration, sim: BridgeSim, flash) -> None:
    hub = setup_integration.runtime_data
    hub.bridge.info["fw"] = "0.8.0"
    flash.side_effect = RuntimeError("esptool exited with 2")
    with pytest.raises(HomeAssistantError, match="esptool"):
        await _call(hass, "update", "install", "update.enet_bridge_bridge_firmware")
    await wait_for(hass, lambda: hub.bridge.connected, "reconnected after the failed attempt")


async def test_update_install_silent_zwa2(hass: HomeAssistant, setup_integration, sim: BridgeSim, flash) -> None:
    """A ZWA-2 with our firmware that does not answer: the ZWA-2 package (command mode), not esptool's chip
    detection – that leaves the stick in the ROM bootloader."""
    hub = setup_integration.runtime_data
    for ours, package in ((True, "zwa2"), (False, None)):  # any other blank ESP: esptool detects the chip
        await wait_for(hass, lambda: hub.bridge.connected and not hub.flashing, "connected")
        flash.reset_mock()
        hub.no_bridge = True
        with patch("custom_components.enet_bridge.hub.zwa2.is_ours", return_value=ours):
            await hub.update_firmware()
        assert flash.call_args.args[1] == package


async def test_airtime_sensor(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    """Transmit time of the last hour in % of the hour (1 % allowed): 4.6 s → 0.128 %."""
    from homeassistant.helpers import entity_registry as er
    from homeassistant.helpers.entity_component import async_update_entity
    from custom_components.enet_bridge.const import DOMAIN
    entry = setup_integration
    entity_id = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_sendezeit")
    await async_update_entity(hass, entity_id)
    state = hass.states.get(entity_id)
    assert float(state.state) == pytest.approx(0.128, abs=0.001)
    assert state.attributes["sendezeit_s"] == 4.6 and state.attributes["grenze_s"] == 36
