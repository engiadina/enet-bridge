"""Sun sensor and motion detector as scene senders (hub.py, sensor_scenes.py): brightness, scene telegrams, the
chosen scenes, "eNet direct" (actuators linked to the sensor so they react without HA), the HA part."""
from __future__ import annotations

import pytest
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import async_mock_service

from custom_components.enet_bridge import sensor_scenes
from custom_components.enet_bridge.params import dpt9_decode
from custom_components.enet_bridge.scenes import SCV_START

from .bridge_sim import BridgeSim
from .conftest import device_entry, make_installation, setup_entry, wait_for
from .test_measurements import dpt9

SUN, MOTION = "000a00000023", "000a00000021"
KITCHEN = "0.0.4/1"

pytestmark = pytest.mark.usefixtures("fake_serial", "flash", "unload_after")


@pytest.fixture
async def entry(hass: HomeAssistant, port: str, sim: BridgeSim):
    installation = make_installation()
    installation["geraete"] += [device_entry("DVT_SF1S", "0.0.23", SUN, "Sun"),
                                device_entry("DVT_BS1BP", "0.0.21", MOTION, "Motion")]
    return await setup_entry(hass, port, sim, installation)


def _device(entry, sn: str) -> dict:
    return next(g for g in entry.runtime_data.installation["geraete"] if g["sn"] == sn)


def _scene(sim: BridgeSim, sn: str, ga: int, nr: int, first: bool = True) -> None:
    sim.emit({"ev": "key", "sn": sn, "ga": ga, "kind": "wert1", "cmd": f"{(0x40 if first else 0) | nr:02x}"})


async def _enet_scene(entry, name: str, value: int):
    hub = entry.runtime_data
    s = await hub.scenes.create(name, [next(k for k in hub.channels_ if k.key == KITCHEN)])
    s.values_ = {KITCHEN: value}
    return s


async def test_brightness(hass: HomeAssistant, entry, sim: BridgeSim) -> None:
    sim.emit({"ev": "key", "sn": SUN, "ga": 4, "kind": "wert", "cmd": dpt9(1500).hex()})
    expected = str(round(dpt9_decode(dpt9(1500)), 2))  # 2-byte float: 1500.16
    await wait_for(hass, lambda: hass.states.get("sensor.sun_illuminance").state == expected, "brightness")


async def test_scene_telegrams(hass: HomeAssistant, entry, sim: BridgeSim, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("INFO", logger="custom_components.enet_bridge.hub")
    _scene(sim, SUN, 3, 48)  # sun protection on (factory scene numbers)
    await wait_for(hass, lambda: hass.states.get("binary_sensor.sun_sun_protection").state == "on", "on")
    await wait_for(hass, lambda: hass.states.get("event.sun_sun_protection_scene").state != "unknown", "event")
    _scene(sim, SUN, 7, 50)  # twilight on: sun protection off
    await wait_for(hass, lambda: hass.states.get("binary_sensor.sun_twilight").state == "on", "twilight")
    assert hass.states.get("binary_sensor.sun_sun_protection").state == "off"
    _scene(sim, SUN, 7, 51)
    _scene(sim, SUN, 7, 51, first=False)  # repetition: ignored
    await wait_for(hass, lambda: hass.states.get("binary_sensor.sun_twilight").state == "off", "twilight off")
    _scene(sim, SUN, 9, 48)  # unknown GA
    sim.emit({"ev": "key", "sn": SUN, "ga": 5, "kind": "direkt", "cmd": "4000"})
    await wait_for(hass, lambda: "unknown GA" in caplog.text or "not evaluated" in caplog.text, "logged")


async def test_chosen_scene_is_called(hass: HomeAssistant, entry, sim: BridgeSim) -> None:
    s = await _enet_scene(entry, "Shade", 255)
    _device(entry, SUN)["sensor_aktionen"] = {"1_ein": f"enet:{s.id}"}
    _scene(sim, SUN, 3, 48)
    await wait_for(hass, lambda: any(c["ga"] == s.ga and not c.get("learn") for c in sim.sent("scene_call")),
                   "scene called")


async def test_program_enet_direct(hass: HomeAssistant, entry, sim: BridgeSim) -> None:
    hub = entry.runtime_data
    on, off = await _enet_scene(entry, "Shade on", 255), await _enet_scene(entry, "Shade off", 0)
    g = _device(entry, SUN)
    g["sensor_aktionen"] = {"1_ein": f"enet:{on.id}", "1_aus": f"enet:{off.id}"}
    assert sensor_scenes.differs(hub, g)
    links = len(sim.sent("fp_cmd"))
    assert await sensor_scenes.program(hub, g) == []
    kitchen = next(k for k in hub.channels_ if k.key == KITCHEN)
    linked = [c for c in sim.sent("fp_cmd")[links:] if c["data"].startswith("00")]
    assert len(linked) == 1 and SUN in linked[0]["data"]  # the kitchen listens to the sensor's scene GA
    values = sim.values[(kitchen.ia, kitchen.obj, 79, SCV_START + 48)]
    assert values == "ff00"  # scene 48 on, 49 off, written in one frame
    assert g["sensor_direkt"] == {"1": {KITCHEN: [255, 0]}} and not sensor_scenes.differs(hub, g)

    calls = len(sim.sent("scene_call"))
    _scene(sim, SUN, 3, 48)  # every member switches itself: no scene telegram from HA
    await hass.async_block_till_done()
    assert len(sim.sent("scene_call")) == calls

    g["sensor_aktionen"] = {}  # choice removed: the link goes again
    assert await sensor_scenes.program(hub, g) == []
    assert "sensor_direkt" not in g
    assert sim.sent("fp_cmd")[-1]["data"].startswith("02")


async def test_motion_detector_lamp(hass: HomeAssistant, entry, sim: BridgeSim) -> None:
    hub = entry.runtime_data
    g = _device(entry, MOTION)
    g["sensor_aktionen"] = {"bewegung_1": f"lampe:{KITCHEN}"}
    kitchen = next(k for k in hub.channels_ if k.key == KITCHEN)
    if not sensor_scenes.linkable(kitchen):
        pytest.skip("switching channel without timed start in this catalogue")
    assert await sensor_scenes.program(hub, g) == []
    assert g["sensor_direkt"] == {"bewegung_1": [KITCHEN]}
    links = [c for c in sim.sent("fp_cmd") if c["ia"] == "0.0.4" and MOTION in c["data"]]
    assert len(links) == 2  # timed start and retrigger


async def test_motion_ha_part(hass: HomeAssistant, entry, sim: BridgeSim) -> None:
    hub = entry.runtime_data
    turn_on = async_mock_service(hass, "homeassistant", "turn_on")
    turn_off = async_mock_service(hass, "homeassistant", "turn_off")
    _device(entry, MOTION)["sensor_aktionen"] = {"bewegung_1": "lampe:light.garden"}  # HA lamp: HA switches it
    hub.motion_changed(MOTION, 1, True)
    await wait_for(hass, lambda: turn_on, "on")
    hub.motion_changed(MOTION, 1, False)
    await wait_for(hass, lambda: turn_off, "off")
    assert turn_on[0].data[ATTR_ENTITY_ID] == "light.garden"


async def test_motion_enet_scene(hass: HomeAssistant, entry, sim: BridgeSim) -> None:
    hub = entry.runtime_data
    s = await _enet_scene(entry, "Hall light", 255)
    _device(entry, MOTION)["sensor_aktionen"] = {"bewegung_1": f"enet:{s.id}"}
    hub.motion_changed(MOTION, 1, True)
    await wait_for(hass, lambda: any(c["ga"] == s.ga for c in sim.sent("scene_call")), "scene called")


async def test_listen_only_runs_no_actions(hass: HomeAssistant, entry, sim: BridgeSim) -> None:
    hub = entry.runtime_data
    s = await _enet_scene(entry, "Shade", 255)
    _device(entry, SUN)["sensor_aktionen"] = {"1_ein": f"enet:{s.id}"}
    hub.installation["server"]["mithoeren"] = True
    hub.bridge.listen_only_mode = True
    calls = len(sim.sent("scene_call"))
    _scene(sim, SUN, 3, 48)
    await wait_for(hass, lambda: hass.states.get("binary_sensor.sun_sun_protection").state == "on", "state only")
    assert len(sim.sent("scene_call")) == calls


def test_scene_numbers_and_action_keys() -> None:
    from types import SimpleNamespace

    hub = SimpleNamespace(params=SimpleNamespace(values_={SUN: {"3/79/6": "30", "3/79/7": "31",
                                                                "4/79/6": "33", "4/79/7": "32"}}))
    assert sensor_scenes.scene_numbers(hub, {"sn": SUN}, 1) == (0x30, 0x31)
    assert sensor_scenes.scene_numbers(hub, {"sn": SUN}, 2) == (0x32, 0x33)
    assert sensor_scenes.scene_numbers(hub, {"sn": "other"}, 2) == (50, 51)
    assert sensor_scenes.action_key(1, True) == "1_ein" and sensor_scenes.motion_key(2) == "bewegung_2"
