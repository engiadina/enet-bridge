"""Sun sensor and motion detector as scene senders (hub.py, sensor_scenes.py): brightness, scene telegrams, the
chosen scenes, "eNet direct" (actuators linked to the sensor so they react without HA), the HA part."""
from __future__ import annotations

from unittest.mock import patch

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


async def test_note_and_program_scenes(hass: HomeAssistant, entry, sim: BridgeSim) -> None:
    hub = entry.runtime_data
    on, off = await _enet_scene(entry, "Shade on", 255), await _enet_scene(entry, "Shade off", 0)
    g = _device(entry, SUN)
    previous = dict(g.get("sensor_aktionen", {}))
    reload = patch.object(hass.config_entries, "async_schedule_reload")
    reload.start()
    g["sensor_aktionen"] = {"1_ein": f"enet:{on.id}", "1_aus": f"enet:{off.id}"}
    await hub.note_scene_assignment(g, previous)
    assert g["sensor_vorgemerkt"] == previous and hub.scenes_pending(g)
    g["sensor_aktionen"] = previous  # back at the programmed choice: nothing pending
    await hub.note_scene_assignment(g, {"1_ein": f"enet:{on.id}", "1_aus": f"enet:{off.id}"})
    assert "sensor_vorgemerkt" not in g

    g["sensor_aktionen"] = {"1_ein": f"enet:{on.id}", "1_aus": f"enet:{off.id}"}
    await hub.note_scene_assignment(g, previous)
    await hub.program_scenes(g)
    assert "sensor_vorgemerkt" not in g and g["sensor_direkt"]
    reload.stop()
    await hass.async_block_till_done()


async def test_program_scenes_fails(hass: HomeAssistant, entry, sim: BridgeSim) -> None:
    from custom_components.enet_bridge.bridge import BridgeError

    hub = entry.runtime_data
    on, off = await _enet_scene(entry, "Shade on", 255), await _enet_scene(entry, "Shade off", 0)
    g = _device(entry, SUN)
    g["sensor_aktionen"] = {"1_ein": f"enet:{on.id}", "1_aus": f"enet:{off.id}"}
    sim.nack["0.0.4"] = 1
    with pytest.raises(BridgeError):
        await hub.program_scenes(g)
    hub.senders_active.add(SUN)  # already running: the second call does nothing
    await hub.program_scenes(g)
    hub.senders_active.discard(SUN)


async def test_read_parameters_wakes_the_sensor(hass: HomeAssistant, entry, sim: BridgeSim) -> None:
    from .bridge_sim import Device

    hub = entry.runtime_data
    g = _device(entry, SUN)
    assert hub.sleeps(g)
    sim.devices.append(Device.paired(SUN, "ffff52130200", "000a12345678", g["ia"]))
    n = await hub.read_parameters(g)
    assert n >= 0
    writes = [c for c in sim.sent("prop_write") if c["ia"] == g["ia"]]
    assert any(c["pid"] == 0x48 and c["data"] == "03" for c in writes)  # released at the end
    await hub.program_sensor(g)  # nothing noted: no wake-up
    await hass.async_block_till_done()


async def test_sensor_actions_with_ha_scenes(hass: HomeAssistant, entry, sim: BridgeSim,
                                             caplog: pytest.LogCaptureFixture) -> None:
    hub = entry.runtime_data
    turn_on = async_mock_service(hass, "scene", "turn_on")
    apply = async_mock_service(hass, "scene", "apply")
    hass.states.async_set("scene.shade", "unknown", {"id": "77"})
    hub.ha_scenes.cfg = [{"id": "77", "entities": {"light.kitchen": {"state": "on"}, "light.garden": "on"}}]
    g = _device(entry, SUN)
    await hub._sensor_action(g, 1, True, "ha:77")
    assert turn_on[0].data[ATTR_ENTITY_ID] == "scene.shade"
    g["sensor_direkt"] = {"1": {KITCHEN: [255, 0]}}  # kitchen switched itself: HA applies only the rest
    await hub._sensor_action(g, 1, True, "ha:77")
    assert list(apply[0].data["entities"]) == ["light.garden"]
    await hub._sensor_action(g, 1, True, "ha:78")
    await hub._sensor_action(g, 1, True, "enet:999")
    s = await _enet_scene(entry, "Shade", 255)
    calls = len(sim.sent("scene_call"))
    await hub._sensor_action(g, 1, True, f"enet:{s.id}")  # all members switched themselves
    assert len(sim.sent("scene_call")) == calls
    hub.ha_scenes.cfg = None  # broken: logged, the evaluation goes on
    await hub._sensor_action(g, 1, True, "ha:77")
    assert "not found" in caplog.text and "scene failed" in caplog.text


async def test_motion_actions(hass: HomeAssistant, entry, sim: BridgeSim, caplog: pytest.LogCaptureFixture) -> None:
    hub = entry.runtime_data
    apply = async_mock_service(hass, "scene", "apply")
    turn_on = async_mock_service(hass, "homeassistant", "turn_on")
    turn_off = async_mock_service(hass, "homeassistant", "turn_off")
    g = _device(entry, MOTION)
    hub.ha_scenes.cfg = [{"id": "5", "entities": {"light.kitchen": {"state": "on"}, "light.garden": {"state": "on"},
                                                   "light.dimmer": "off"}}]
    await hub._motion_action(g, 1, True, f"lampe:{KITCHEN}")  # eNet lamp, not linked: HA switches it
    assert turn_on[-1].data[ATTR_ENTITY_ID] == "light.kitchen"
    g["sensor_direkt"] = {"bewegung_1": [KITCHEN]}
    n = len(turn_on)
    await hub._motion_action(g, 1, True, f"lampe:{KITCHEN}")  # linked: runs on its own timer
    assert len(turn_on) == n
    await hub._motion_action(g, 1, True, "ha:5")
    assert sorted(apply[-1].data["entities"]) == ["light.dimmer", "light.garden"]
    await hub._motion_action(g, 1, False, "ha:5")
    assert turn_off[-1].data[ATTR_ENTITY_ID] == ["light.garden"]
    await hub._motion_action(g, 1, True, "ha:6")
    hub.ha_scenes.cfg = [{"id": "7", "entities": {"light.kitchen": {"state": "on"}}}]
    await hub._motion_action(g, 1, True, "ha:7")  # nothing left for HA
    s = await _enet_scene(entry, "Hall", 255)
    s.members.append("0.0.6/1")
    s.values_["0.0.6/1"] = 128
    await hub._motion_action(g, 1, False, f"enet:{s.id}")  # off: HA switches the members that are not linked
    assert turn_off[-1].data[ATTR_ENTITY_ID] == ["light.dimmer"]
    await hub._motion_action(g, 1, True, "enet:999")
    g["sensor_direkt"] = {"bewegung_1": [KITCHEN, "0.0.6/1"]}
    await hub._motion_action(g, 1, True, f"enet:{s.id}")
    hub.ha_scenes.cfg = None
    await hub._motion_action(g, 1, True, "ha:5")
    assert "not found" in caplog.text and "action failed" in caplog.text
