"""Frequency correction without sending: tracking during operation and the passive calibration while listening
only (hub.py). The waits are patched away; the simulated bridge reports the mean offset of received telegrams."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.enet_bridge import hub as hub_module

from .bridge_sim import BridgeSim


class _NoWait:
    def __getattr__(self, name: str):
        return getattr(asyncio, name)

    @staticmethod
    def sleep(delay: float, *args):
        return asyncio.sleep(0)


async def test_tracking_adjusts_the_correction(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    sim.freq_offset, sim.freqest, sim.freqest_n = 10, 3.4, 25
    hub._tracked_at = -1e9
    with patch.object(hub_module, "asyncio", _NoWait()):
        task = hass.async_create_background_task(hub._track_frequency(), "test tracking")
        for _ in range(200):
            await asyncio.sleep(0)
            if sim.freq_offset == 13:
                break
        task.cancel()
    assert sim.freq_offset == 13  # 10 + round(3.4)


async def test_tracking_survives_errors(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    sim._cmd_radio = lambda cid, cmd: [{"re": cid, "ok": False, "err": "busy", "msg": "x"}]
    with patch.object(hub_module, "asyncio", _NoWait()):
        task = hass.async_create_background_task(hub._track_frequency(), "test tracking")
        for _ in range(50):
            await asyncio.sleep(0)
        assert not task.done()  # errors are only logged
        task.cancel()


@pytest.mark.parametrize("telegrams", [5, 0])
async def test_passive_calibration(hass: HomeAssistant, setup_integration, sim: BridgeSim, telegrams: int) -> None:
    hub = setup_integration.runtime_data
    hub.installation["server"]["mithoeren"] = True
    sim.freqest, sim.freqest_n = -2.2, telegrams
    clock = [0.0]

    def monotonic() -> float:
        clock[0] += 100
        if telegrams == 0 and clock[0] > 5000:
            hub.installation["server"]["mithoeren"] = False  # "listen only" switched off: normal calibration
        return clock[0]

    with patch.object(hub_module, "asyncio", _NoWait()), \
            patch.object(hub_module, "time", SimpleNamespace(monotonic=monotonic)):
        f = await hub._calibrate_passive()
    if telegrams:
        assert f == sim.freq_offset == 0 - 2  # first candidate (stored correction 0) fine-tuned
        assert sim.calibrated
    else:
        assert f is None


async def test_after_bridge_scene_polls_the_members(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    kitchen = next(k for k in hub.channels_ if k.ia == "0.0.4")
    s = await hub.scenes.create("Bridge scene", [kitchen])
    hub.installation.setdefault("esp", {})["szenen"] = {
        "All": [{"ia": "0.0.0", "handle": s.ga, "wert": f"{s.nr:02x}"}, {"ia": "0.0.4", "handle": 1, "wert": "01"}]}
    with patch.object(hub.scenes, "poll_status") as poll:
        hub._after_bridge_scene(0)
        hub._after_bridge_scene(5)  # no such scene
    poll.assert_called_once_with(s)
