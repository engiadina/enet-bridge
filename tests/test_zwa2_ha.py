"""Home Assistant Connect ZWA-2 in Home Assistant: status LED entity, modem update, converting by USB discovery."""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from homeassistant import config_entries
from homeassistant.components.light import ATTR_BRIGHTNESS
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.service_info.usb import UsbServiceInfo
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.enet_bridge import firmware
from custom_components.enet_bridge.const import CONF_BRIDGE_ID, CONF_PORT, DOMAIN

from .bridge_sim import BridgeSim
from .conftest import make_installation, setup_entry, wait_for

BY_ID = "/dev/serial/by-id/"
ORIGINAL = BY_ID + "usb-Nabu_Casa_ZWA-2_90706911AAA0-if00"
OURS = BY_ID + "usb-eNet_Bridge_eNet_Bridge_90706911AAA0-if00"
LED = "light.enet_bridge_status_led"


def _usb(device: str = "/dev/ttyACM0", description: str = "ZWA-2") -> UsbServiceInfo:
    return UsbServiceInfo(device=device, vid="303A", pid="4001", serial_number="90706911AAA0",
                          manufacturer="Nabu Casa", description=description)


@pytest.mark.usefixtures("fake_serial", "flash", "unload_after")
async def test_status_led(hass: HomeAssistant, port: str, sim: BridgeSim) -> None:
    sim.zwa2 = True
    entry = await setup_entry(hass, port, sim)
    await wait_for(hass, lambda: hass.states.get(LED) is not None, "status LED entity")
    state = hass.states.get(LED)
    assert state.state == "on" and state.attributes[ATTR_BRIGHTNESS] == 255

    await hass.services.async_call("light", "turn_on", {ATTR_ENTITY_ID: LED, ATTR_BRIGHTNESS: 100}, blocking=True)
    assert sim.led == {"on": True, "brightness": 100}
    assert hass.states.get(LED).attributes[ATTR_BRIGHTNESS] == 100
    await hass.services.async_call("light", "turn_off", {ATTR_ENTITY_ID: LED}, blocking=True)
    assert sim.led["on"] is False and hass.states.get(LED).state == "off"

    hub = entry.runtime_data
    assert hub.is_zwa2
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, f"bridge_{entry.entry_id}"), entry.entry_id)
    assert device.manufacturer == "Nabu Casa" and "ZWA-2" in device.model
    assert "0.2.0" in device.hw_version


@pytest.mark.usefixtures("fake_serial", "unload_after")
async def test_no_status_led_without_led(hass: HomeAssistant, port: str, sim: BridgeSim, flash) -> None:
    """Bridges that report no LED (older firmware, ESP32 without LED) get no entity."""
    await setup_entry(hass, port, sim)
    assert hass.states.get(LED) is None


@pytest.mark.usefixtures("fake_serial", "unload_after")
async def test_radio_led_of_a_cc1101_bridge(hass: HomeAssistant, port: str, sim: BridgeSim, flash) -> None:
    """CUL32 / XIAO with LED: on/off only, a brightness from Home Assistant is not sent."""
    sim.radio_led = True
    await setup_entry(hass, port, sim)
    await wait_for(hass, lambda: hass.states.get(LED) is not None, "radio LED entity")
    assert hass.states.get(LED).attributes["supported_color_modes"] == ["onoff"]
    await hass.services.async_call("light", "turn_off", {ATTR_ENTITY_ID: LED}, blocking=True)
    assert sim.led["on"] is False and hass.states.get(LED).state == "off"
    await hass.services.async_call("light", "turn_on", {ATTR_ENTITY_ID: LED}, blocking=True)
    assert sim.sent("led")[-1] == {"cmd": "led", "id": sim.sent("led")[-1]["id"], "on": True}
    assert hass.states.get(LED).state == "on"


@pytest.mark.usefixtures("fake_serial", "unload_after")
async def test_outdated_modem_is_updated_alone(hass: HomeAssistant, port: str, sim: BridgeSim, flash) -> None:
    """Same bridge firmware, older radio modem: only the modem is written (automatic update at start)."""
    sim.zwa2, sim.modem = True, "0.1.0"
    with patch.object(firmware, "flash_modem", side_effect=lambda *_: setattr(sim, "modem", "0.2.0")) as modem, \
            patch.object(firmware, "bundled_modem", return_value="0.2.0"):
        await setup_entry(hass, port, sim)
        await wait_for(hass, lambda: modem.called and sim.modem == "0.2.0", "modem update")
    flash.assert_not_called()


async def _start_conversion(hass: HomeAssistant) -> dict:
    with patch("homeassistant.components.usb.get_serial_by_id", return_value=ORIGINAL):
        return await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USB},
                                                          data=_usb())


@pytest.fixture
def stick():
    """A ZWA-2 with the Nabu Casa firmware attached; flashing it does not touch hardware."""
    with patch("custom_components.enet_bridge.zwa2.originals", return_value=[ORIGINAL]), \
            patch.object(firmware, "zwa2_bundled", return_value=True), \
            patch.object(firmware, "flash_modem") as modem, \
            patch.object(firmware, "flash", return_value=OURS) as esp:
        yield MagicMock(modem=modem, esp=esp)


async def _confirm(hass: HomeAssistant, flow_id: str) -> dict:
    result = await hass.config_entries.flow.async_configure(flow_id, {CONF_PORT: ORIGINAL, "bestaetigt": False})
    assert result["errors"] == {"bestaetigt": "zwa2_confirm"}  # Z-Wave is lost: needs the tick
    result = await hass.config_entries.flow.async_configure(flow_id, {CONF_PORT: ORIGINAL, "bestaetigt": True})
    while result["type"] in (FlowResultType.SHOW_PROGRESS, FlowResultType.SHOW_PROGRESS_DONE):
        await hass.async_block_till_done()
        result = await hass.config_entries.flow.async_configure(flow_id)
    return result


async def test_convert_new_installation(hass: HomeAssistant, stick) -> None:
    result = await _start_conversion(hass)
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "zwa2"
    result = await _confirm(hass, result["flow_id"])
    stick.modem.assert_called_once_with(ORIGINAL)
    assert stick.esp.call_args.args == (ORIGINAL, firmware.ZWA2) and stick.esp.call_args.kwargs == {"convert": True}
    assert result["type"] is FlowResultType.MENU and result["step_id"] == "user"  # setup continues on the new port


async def test_convert_for_a_running_installation(hass: HomeAssistant, stick) -> None:
    """The installation already uses this stick (converted back and forth): reloaded, no new setup."""
    entry = MockConfigEntry(domain=DOMAIN, unique_id="000a12345678",
                            data={CONF_PORT: OURS, "anlage_daten": make_installation()})
    entry.add_to_hass(hass)
    result = await _start_conversion(hass)
    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        result = await _confirm(hass, result["flow_id"])
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "zwa2_converted"
    reload.assert_called_once_with(entry.entry_id)


async def test_convert_fails(hass: HomeAssistant, stick) -> None:
    stick.modem.side_effect = RuntimeError("The radio chip bootloader does not answer")
    result = await _confirm(hass, (await _start_conversion(hass))["flow_id"])
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "zwa2_failed"
    assert "bootloader" in result["description_placeholders"]["fehler"]
    stick.esp.assert_not_called()


async def test_our_stick_on_a_new_port_is_followed(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id="000a12345678",
                            data={CONF_PORT: BY_ID + "old", CONF_BRIDGE_ID: "90706911aaa0"})
    entry.add_to_hass(hass)
    with patch("homeassistant.components.usb.get_serial_by_id", return_value=OURS), \
            patch.object(hass.config_entries, "async_schedule_reload"):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USB}, data=_usb(description="eNet Bridge"))
    assert result["type"] is FlowResultType.ABORT
    assert entry.data[CONF_PORT] == OURS


def _freq_sensor(hass: HomeAssistant, entry) -> str | None:
    from homeassistant.helpers import entity_registry as er
    return er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_frequenzkorrektur")


@pytest.mark.usefixtures("fake_serial", "unload_after")
async def test_frequency_correction_only_for_cc1101(hass: HomeAssistant, port: str, sim: BridgeSim, flash) -> None:
    entry = await setup_entry(hass, port, sim)
    await wait_for(hass, lambda: _freq_sensor(hass, entry) is not None, "frequency correction sensor")


@pytest.mark.usefixtures("fake_serial", "flash", "unload_after")
async def test_no_frequency_correction_on_a_zwa2(hass: HomeAssistant, port: str, sim: BridgeSim) -> None:
    """A ZWA-2 needs no frequency correction: no sensor, and one left from a CC1101 bridge is removed."""
    from homeassistant.helpers import entity_registry as er
    sim.zwa2 = True
    entry = MockConfigEntry(domain=DOMAIN, unique_id="000a12345678", title="eNet 000a12345678",
                            data={CONF_PORT: port, "anlage_daten": make_installation()})
    entry.add_to_hass(hass)
    er.async_get(hass).async_get_or_create("sensor", DOMAIN, f"{entry.entry_id}_frequenzkorrektur",
                                          config_entry=entry)
    from pathlib import Path
    config_dir = Path(port).parent / "config"
    config_dir.mkdir(exist_ok=True)
    (config_dir / "configuration.yaml").touch()
    hass.config.config_dir = str(config_dir)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await wait_for(hass, lambda: hass.states.get(LED) is not None, "ZWA-2 recognised")
    assert _freq_sensor(hass, entry) is None
