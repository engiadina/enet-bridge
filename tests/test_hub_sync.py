"""Synchronisation with the bridge (hub.py): the variants of the first contact and the frequency correction."""
from __future__ import annotations

import asyncio
import logging
import time
from unittest.mock import MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.enet_bridge import hub as hub_module

from .bridge_sim import BridgeSim
from .conftest import make_installation, setup_entry, wait_for, wait_synced

pytestmark = pytest.mark.usefixtures("fake_serial", "unload_after")

ACTUATOR_IAS = ("0.0.4", "0.0.5", "0.0.6", "0.0.7")


async def test_outdated_firmware_is_updated_automatically(hass: HomeAssistant, port: str, sim: BridgeSim,
                                                           flash: MagicMock) -> None:
    sim.fw = "0.8.0"
    entry = await setup_entry(hass, port, sim, wait_sync=False)
    await wait_for(hass, lambda: flash.called, "automatic update")
    assert flash.call_args.args[1] == "esp32c6"
    await wait_synced(hass, entry, sim, count=2)  # after flashing: reconnect and a full synchronisation
    assert sim.sent("state")


async def test_no_bridge_answers(hass: HomeAssistant, port: str, sim: BridgeSim, flash: MagicMock,
                                 caplog: pytest.LogCaptureFixture) -> None:
    sim.answers = False  # e.g. a blank ESP32
    with patch.object(hub_module, "HELLO_ATTEMPTS", 1):
        entry = await setup_entry(hass, port, sim, wait_sync=False)
        await wait_for(hass, lambda: entry.runtime_data.no_bridge, "no bridge", timeout=8)
    assert "No eNet bridge answers" in caplog.text
    state = hass.states.get("update.enet_bridge_bridge_firmware")
    assert state.state == "on" and state.attributes["installed_version"] == "0.0.0"
    assert not flash.called  # installing over a blank ESP only after confirmation


async def test_radio_module_missing(hass: HomeAssistant, port: str, sim: BridgeSim,
                                    caplog: pytest.LogCaptureFixture) -> None:
    sim.radio_ok = False
    await setup_entry(hass, port, sim)
    assert "radio module (CC1101) not reachable" in caplog.text
    assert not sim.sent("state")  # no queries without radio


async def test_configuration_uploaded_once(hass: HomeAssistant, port: str, sim: BridgeSim) -> None:
    entry = await setup_entry(hass, port, sim)
    parts = len(sim.sent("config"))
    assert parts
    sim.emit({"ev": "start", "reset_reason": 1})  # bridge restarted: synchronise again
    await wait_synced(hass, entry, sim, count=2)
    assert len(sim.sent("config")) == parts  # same configuration (CRC) on the bridge: not sent again


async def test_server_switch_follows_the_installation(hass: HomeAssistant, port: str, sim: BridgeSim) -> None:
    installation = make_installation()
    installation["server"]["funktionen"] = False
    await setup_entry(hass, port, sim, installation)
    assert sim.sent("server")[-1]["on"] is False and not sim.server_on


async def test_listen_only(hass: HomeAssistant, port: str, sim: BridgeSim) -> None:
    installation = make_installation()
    installation["server"]["mithoeren"] = True
    await setup_entry(hass, port, sim, installation)
    assert sim.sent("server")[-1]["on"] is False  # the real server answers the buttons
    assert sim.sent("state") and not sim.sent("poll")  # states only from the bridge's table, nothing sent
    assert hass.states.get("switch.enet_bridge_listen_only").state == "on"


async def test_calibration_of_a_new_bridge(hass: HomeAssistant, port: str, sim: BridgeSim) -> None:
    sim.calibrated, sim.freq_offset = False, 60
    sim.freqest, sim.freqest_n = 2.4, 5  # the replies of the actuators: 2.4 steps off
    await setup_entry(hass, port, sim)
    saved = [c for c in sim.sent("radio") if c.get("save")]
    assert saved and saved[-1]["freq_offset"] == 62 and sim.calibrated


async def test_calibration_finds_no_actuator(hass: HomeAssistant, port: str, sim: BridgeSim,
                                             caplog: pytest.LogCaptureFixture) -> None:
    sim.calibrated = False
    sim.nack.update(dict.fromkeys(ACTUATOR_IAS, 1))
    sim.states.clear()  # freshly started bridge: no states in its table either
    await setup_entry(hass, port, sim)
    assert "no actuator answers at any frequency correction" in caplog.text
    tried = [c["freq_offset"] for c in sim.sent("radio") if "freq_offset" in c]
    assert set(hub_module.CAL_CANDIDATES) <= set(tried) and tried[-1] == 0  # back to the start value
    assert "does not answer the status request" in caplog.text


async def test_no_actuator_answers_searches_the_correction_again(hass: HomeAssistant, port: str, sim: BridgeSim,
                                                                caplog: pytest.LogCaptureFixture) -> None:
    sim.nack.update(dict.fromkeys(ACTUATOR_IAS, 1))
    await setup_entry(hass, port, sim)
    assert "searching the frequency correction again" in caplog.text


async def test_frequency_tracking(hass: HomeAssistant, port: str, sim: BridgeSim,
                                  caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="custom_components.enet_bridge.hub")
    entry = await setup_entry(hass, port, sim)
    hub = entry.runtime_data
    hub._tracking_task.cancel()
    hub._tracked_at = time.monotonic() - 2 * hub_module.TRACKING_INTERVAL_S  # last change long ago (fresh CI runner)
    sim.freq_offset, sim.freqest, sim.freqest_n = 10, -3.2, 40
    sleeps = iter([None, None, asyncio.CancelledError()])

    async def one_round(_s):
        if isinstance(v := next(sleeps), BaseException):
            raise v

    with patch.object(hub_module.asyncio, "sleep", one_round), pytest.raises(asyncio.CancelledError):
        await hub._track_frequency()
    assert "Frequency correction adjusted: 10 → 7" in caplog.text
    assert sum(1 for c in sim.sent("radio") if c.get("save")) == 1  # second round: too soon after the last change


async def test_bridge_errors_and_restarts_are_logged(hass: HomeAssistant, port: str, sim: BridgeSim,
                                                     caplog: pytest.LogCaptureFixture) -> None:
    entry = await setup_entry(hass, port, sim)
    sim.emit({"ev": "error", "err": "no_radio", "msg": "CC1101 nicht gefunden"})
    await wait_for(hass, lambda: "Bridge reports an error" in caplog.text, "error event")
    sim.emit({"ev": "start", "reset_reason": 4})
    await wait_synced(hass, entry, sim, count=2)
