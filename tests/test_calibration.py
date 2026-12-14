"""Measuring the travel time of a blind on its device page (calibration.py, the measuring buttons and sensors)."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from custom_components.enet_bridge import calibration as cal_module
from custom_components.enet_bridge.const import DOMAIN

from .bridge_sim import BridgeSim
from .conftest import wait_synced

SN = "000a00000007"
MUDT = ("0.0.7", 3, 79, 280)  # travel time in the simulated actuator (2 bytes, seconds)


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def _button(hass: HomeAssistant, suffix: str) -> str | None:
    return er.async_get(hass).async_get_entity_id("button", DOMAIN, f"{SN}_1_{suffix}")


async def _press(hass: HomeAssistant, entry, sim: BridgeSim, suffix: str, reload: bool) -> None:
    hellos = len(sim.sent("hello"))
    entity_id = _button(hass, suffix)
    assert entity_id, suffix
    await hass.services.async_call("button", "press", {ATTR_ENTITY_ID: entity_id}, blocking=True)
    if reload:  # the page switches between the normal entities and the measuring buttons
        await wait_synced(hass, entry, sim, count=hellos + 1)


def _travel_writes(sim: BridgeSim, start: int) -> list[str]:
    return [c["data"] for c in sim.sent("prop_write")[start:] if c["ia"] == "0.0.7"]


async def test_measure_venetian_blind(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    entry = setup_integration
    clock = Clock()
    sim.values[MUDT] = "0078"  # 120 s before the measurement
    writes = len(sim.sent("prop_write"))
    # only the measuring logic's clock (cal_module.time is the time module itself: patching its monotonic would
    # freeze the event loop as well)
    with patch.object(cal_module, "time", SimpleNamespace(monotonic=clock)):
        await _press(hass, entry, sim, "einmessen_start", reload=True)
        assert sim.sent("cover")[-1]["action"] == "up"
        assert "0258" in _travel_writes(sim, writes)  # MUDT set to the maximum (600 s) first
        assert hass.states.get(f"button.blind_measure_travel_time") is None  # page switched
        await _press(hass, entry, sim, "einmessen_endlage", reload=False)  # at the top: now down
        assert [c["action"] for c in sim.sent("cover")[-2:]] == ["stop", "down"]
        clock.t += 42.3
        await _press(hass, entry, sim, "einmessen_endlage", reload=False)  # at the bottom: reverse the slats
        assert sim.sent("cover")[-1]["action"] == "up"
        clock.t += 1.5
        await _press(hass, entry, sim, "einmessen_endlage", reload=True)  # slats reversed: finished
    data = _travel_writes(sim, writes)
    assert "002b" in data  # 43 s (rounded up)
    assert any(d.endswith("05dc") for d in data)  # slat time 1500 ms
    assert sim.sent("cover")[-1]["action"] == "up"  # back to the top like the manual procedure
    assert _button(hass, "einmessen_start") is not None  # normal page again


async def test_cancel_writes_the_old_time_back(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    entry = setup_integration
    hub = entry.runtime_data
    blind = next(k for k in hub.blinds if k.ia == "0.0.7")
    sim.values[MUDT] = "005a"  # 90 s in the actuator
    await _press(hass, entry, sim, "einmessen_start", reload=True)
    assert hub.installation[cal_module.STORE][blind.key] == 90  # stored with the installation
    writes = len(sim.sent("prop_write"))
    await _press(hass, entry, sim, "einmessen_abbrechen", reload=True)
    assert sim.sent("cover")[-1]["action"] == "stop"
    assert "005a" in _travel_writes(sim, writes)  # 90 s back
    assert not hub.calibrations[blind.key].running
    assert blind.key not in entry.runtime_data.installation[cal_module.STORE]  # hub renewed by the reload


async def test_no_start_without_the_current_travel_time(hass: HomeAssistant, setup_integration,
                                                        sim: BridgeSim) -> None:
    """HACS review: without the current travel time the measurement must not start (it would stay at 600 s)."""
    hub = setup_integration.runtime_data
    blind = next(k for k in hub.blinds if k.ia == "0.0.7")
    sim.values[MUDT] = "0000"
    writes = len(sim.sent("prop_write"))
    with pytest.raises(cal_module.BridgeError, match="not readable"):
        await cal_module.calibration(hub, blind).start()
    assert "0258" not in _travel_writes(sim, writes) and not sim.sent("cover")
    assert blind.key not in hub.installation.get(cal_module.STORE, {})


async def test_interrupted_measurement_restored_at_start(hass: HomeAssistant, setup_integration,
                                                         sim: BridgeSim) -> None:
    """Home Assistant restarted in the middle of a measurement: the stored travel time goes back at the next start."""
    hub = setup_integration.runtime_data
    blind = next(k for k in hub.blinds if k.ia == "0.0.7")
    hub.installation[cal_module.STORE] = {blind.key: 75, "0.0.99/1": 30}  # second: blind no longer there
    hub.calibrations.clear()
    writes = len(sim.sent("prop_write"))
    await cal_module.restore_interrupted(hub)
    assert "004b" in _travel_writes(sim, writes)  # 75 s
    assert hub.installation[cal_module.STORE] == {}


async def test_finish_failure_restores(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    blind = next(k for k in hub.blinds if k.ia == "0.0.7")
    sim.values[MUDT] = "005a"
    c = cal_module.calibration(hub, blind)
    c._switch_page = lambda text: None  # no page-switch reload in this test
    await c.start()
    c.step, c.down = cal_module.DOWN, 40.0
    with patch.object(c, "_write", side_effect=[cal_module.BridgeError("timeout", "x"), None]) as write:
        with pytest.raises(cal_module.BridgeError):
            await c._finish(None)
    assert write.call_args_list[-1].args == ("MUDT", 90)  # restored after the failed write
    assert blind.key not in hub.installation[cal_module.STORE] and not c.running


async def test_errors(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    blind = next(k for k in hub.blinds if k.ia == "0.0.7")
    c = cal_module.calibration(hub, blind)
    with pytest.raises(cal_module.BridgeError):
        await c.end_reached()  # not started
    await c.cancel()  # nothing to cancel
    c.step = cal_module.DOWN
    with pytest.raises(cal_module.BridgeError):
        await c.start()  # already running
    c.step = cal_module.IDLE
    sim.nack["0.0.7"] = 1
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call("button", "press", {ATTR_ENTITY_ID: _button(hass, "einmessen_start")},
                                       blocking=True)


def test_status_texts() -> None:
    c = cal_module.Calibration(SimpleNamespace(), SimpleNamespace(key="0.0.7/1"))
    assert c.status() == "" and c.elapsed() is None
    for step in (cal_module.TO_TOP, cal_module.DOWN, cal_module.SLATS):
        c.step = step
        assert c.status()
    c.mode, c.step = cal_module.MARQUEE, cal_module.DOWN
    assert c.status() and c.elapsed() is not None


async def test_second_press_refused_and_original_kept(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    """HACS review: a second start while the first is still writing is refused, and an original that could not be
    written back yet is kept (not replaced by the temporary 600 s)."""
    hub = setup_integration.runtime_data
    blind = next(k for k in hub.blinds if k.ia == "0.0.7")
    c = cal_module.calibration(hub, blind)
    c._switch_page = lambda text: None
    c.step = cal_module.STARTING
    with pytest.raises(cal_module.BridgeError, match="already running"):
        await c.start()
    with pytest.raises(cal_module.BridgeError):
        await c.cancel()
    c.step = cal_module.IDLE
    hub.installation[cal_module.STORE] = {blind.key: 90}  # restore failed earlier, actuator still at 600 s
    sim.values[MUDT] = "0258"
    await c.start()
    assert c.old == 90 and hub.installation[cal_module.STORE][blind.key] == 90
    writes = len(sim.sent("prop_write"))
    await c.cancel()
    assert "005a" in _travel_writes(sim, writes)


async def test_finish_error_after_the_new_time_was_written(hass: HomeAssistant, setup_integration,
                                                          sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    blind = next(k for k in hub.blinds if k.ia == "0.0.7")
    sim.values[MUDT] = "005a"
    c = cal_module.calibration(hub, blind)
    texts: list[str] = []
    c._switch_page = texts.append
    await c.start()
    c.step, c.down = cal_module.DOWN, 40.0
    with patch.object(c, "_move", side_effect=cal_module.BridgeError("timeout", "x")):
        with pytest.raises(cal_module.BridgeError):
            await c._finish(None)
    assert "40 s" in texts[-1] and "restored" not in texts[-1]  # the new time is in the actuator
    assert blind.key not in hub.installation[cal_module.STORE]
