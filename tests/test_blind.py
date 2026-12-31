"""Blind (cover + hub): movement from the actuator's status reports, end of travel, follow-up queries."""
from __future__ import annotations

import time
from datetime import timedelta
from unittest.mock import patch

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.enet_bridge import hub as hub_module

from .bridge_sim import BridgeSim
from .conftest import wait_for

IA = "0.0.7"


def _report(sim: BridgeSim, percent: int, source: str = "status", **extra) -> None:
    sim.emit({"ev": "state", "ia": IA, "ch": 1, "on": percent > 0, "percent": percent, "kind": "blind", "slat": 0,
              "source": source, "rssi": -60, **extra})


async def _state(hass: HomeAssistant, expected: str) -> None:
    await wait_for(hass, lambda: hass.states.get("cover.blind").state == expected, f"cover {expected}")


async def test_travel_down_and_end_position(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    _report(sim, 30)
    await _state(hass, "closing")
    _report(sim, 70)
    await _state(hass, "closing")
    _report(sim, 100)
    await _state(hass, "closed")
    assert hass.states.get("cover.blind").attributes["current_position"] == 0


async def test_travel_up(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    _report(sim, 80)
    await wait_for(hass, lambda: hass.states.get("cover.blind").attributes.get("current_position") == 20, "80 %")
    _report(sim, 40)
    await _state(hass, "opening")
    _report(sim, 0)
    await _state(hass, "open")


async def test_stop_after_a_move_queries_the_exact_position(hass: HomeAssistant, setup_integration,
                                                            sim: BridgeSim) -> None:
    _report(sim, 50)
    await _state(hass, "closing")
    polls = len(sim.sent("poll"))
    _report(sim, 50)  # unchanged report: the relay switched off
    _report(sim, 50)
    await wait_for(hass, lambda: len(sim.sent("poll")) > polls, "follow-up query")
    await _state(hass, "open")  # stopped half way (HA: open = not fully closed)


async def test_motion_reported_by_the_actuator(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    _report(sim, 0, move=2)  # moving down according to the actuator
    await wait_for(hass, lambda: setup_integration.runtime_data.state_[f"{IA}/1"].motion == 2, "motion")


async def test_travel_ends_without_further_reports(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    _report(sim, 20)
    await _state(hass, "closing")
    later = time.monotonic() + hub_module.BLIND_TRAVEL_S + hub_module.BLIND_MARGIN_S + 1
    with patch.object(hub_module.time, "monotonic", return_value=later):
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=2))
        await hass.async_block_till_done()
    await _state(hass, "open")


async def test_query_result_does_not_start_a_movement(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    _report(sim, 60, source="poll", pos_raw=153, slat_raw=128)
    await wait_for(hass, lambda: hass.states.get("cover.blind").attributes.get("current_position") == 40, "40 %")
    assert hass.states.get("cover.blind").state == "open"


async def test_awning_open_means_extended(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    """Awning (operating mode MARQUEE): the actuator counts from retracted (0 %) to extended (100 %); in HA an
    extended awning is open, so open/close drive it down/up and the position is not inverted."""
    from unittest.mock import PropertyMock

    from custom_components.enet_bridge.cover import EnetBlind

    with patch.object(EnetBlind, "_mode", new_callable=PropertyMock, return_value="MARQUEE"):
        _report(sim, 30)  # extending
        await _state(hass, "opening")
        _report(sim, 100)
        await _state(hass, "open")
        assert hass.states.get("cover.blind").attributes["current_position"] == 100
        _report(sim, 60)
        await _state(hass, "closing")
        _report(sim, 0)
        await _state(hass, "closed")

        covers = len(sim.sent("cover"))
        await hass.services.async_call("cover", "open_cover", {"entity_id": "cover.blind"}, blocking=True)
        await hass.services.async_call("cover", "close_cover", {"entity_id": "cover.blind"}, blocking=True)
        await hass.services.async_call("cover", "set_cover_position", {"entity_id": "cover.blind", "position": 25},
                                       blocking=True)
        sent = sim.sent("cover")[covers:]
        assert [c["action"] for c in sent] == ["down", "up", "position"]
        assert sent[2]["raw"] == round(25 * 2.55)  # 25 % extended, not 75 %
