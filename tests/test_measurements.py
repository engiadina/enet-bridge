"""Measuring devices (measurements.py): energy sensor, motion detector, repeater – values from their telegrams,
polling, motion on/off. These device types are mapped from the catalogue only ("untested" in HA)."""
from __future__ import annotations

import struct
from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.enet_bridge import measurements
from custom_components.enet_bridge.params import dpt9_decode

from .bridge_sim import BridgeSim
from .conftest import device_entry, make_installation, setup_entry, wait_for

ENERGY, MOTION, REPEATER = "000a00000020", "000a00000021", "000a00000022"

pytestmark = pytest.mark.usefixtures("fake_serial", "flash", "unload_after")


def dpt9(value: float) -> bytes:
    """KNX 2-byte float."""
    m, e = round(value * 100), 0
    while not -2048 <= m <= 2047:
        m, e = round(m / 2), e + 1
    return (((1 if m < 0 else 0) << 15) | (e << 11) | (m & 0x7FF)).to_bytes(2, "big")


@pytest.fixture
async def entry(hass: HomeAssistant, port: str, sim: BridgeSim):
    installation = make_installation()
    installation["geraete"] += [device_entry("DVT_ES1M", "0.0.20", ENERGY, "Energy"),
                                device_entry("DVT_BS1BP", "0.0.21", MOTION, "Motion"),
                                device_entry("DVT_RPZS", "0.0.22", REPEATER, "Repeater")]
    return await setup_entry(hass, port, sim, installation)


def _value(sim: BridgeSim, sn: str, ga: int, kind: str, data: bytes) -> None:
    sim.emit({"ev": "key", "sn": sn, "ga": ga, "kind": kind, "cmd": data.hex(), "rssi": -70})


async def test_energy_sensor_values(hass: HomeAssistant, entry, sim: BridgeSim) -> None:
    _value(sim, ENERGY, 3, "wert", dpt9(230000))  # voltage, mV
    _value(sim, ENERGY, 5, "wert4", struct.pack(">f", 1234.5))  # active power, W
    _value(sim, ENERGY, 8, "wert4", struct.pack(">i", 4567000))  # energy, Wh
    expected_voltage = round(dpt9_decode(dpt9(230000)) * 0.001, 3)
    await wait_for(hass, lambda: hass.states.get("sensor.energy_voltage").state == str(expected_voltage), "voltage")
    await wait_for(hass, lambda: hass.states.get("sensor.energy_active_power").state == "1234.5", "power")
    await wait_for(hass, lambda: hass.states.get("sensor.energy_energy").state == "4567.0", "energy")
    assert hass.states.get("sensor.energy_signal").state == "-70"


async def test_unassigned_telegrams_go_to_diagnostics(hass: HomeAssistant, entry, sim: BridgeSim) -> None:
    hub = entry.runtime_data
    _value(sim, ENERGY, 9, "wert", b"\x00\x01")  # a GO without a value of ours
    _value(sim, ENERGY, 3, "wert4", b"\x00\x00\x00\x01")  # wrong length for the voltage
    sim.emit({"ev": "key", "sn": ENERGY, "ga": 2, "kind": "direkt", "cmd": "4000"})  # not a value
    await wait_for(hass, lambda: len(hub.measurements.unknown) == 3, "unassigned")
    d = hub.measurements.diagnose()
    assert len(d["unbekannt"]) == 3 and d["werte"] == {}


async def test_motion_on_and_off(hass: HomeAssistant, entry, sim: BridgeSim) -> None:
    _value(sim, MOTION, 3, "wert", dpt9(30))  # timed start: 30 s
    await wait_for(hass, lambda: hass.states.get("binary_sensor.motion_motion").state == "on", "motion")
    _value(sim, MOTION, 4, "wert", dpt9(30))  # retriggered
    _value(sim, MOTION, 7, "wert", dpt9(120))  # brightness, lx
    await wait_for(hass, lambda: hass.states.get("sensor.motion_illuminance").state == "120.0", "brightness")
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=31))
    await wait_for(hass, lambda: hass.states.get("binary_sensor.motion_motion").state == "off", "motion over")


async def test_polling(hass: HomeAssistant, port: str, sim: BridgeSim, monkeypatch) -> None:
    monkeypatch.setattr(measurements, "POLL_S", 0.01)
    sim.values[("0.0.20", "read", 3)] = dpt9(231000).hex()
    sim.values[("0.0.20", "read", 5)] = struct.pack(">f", 99.5).hex()
    sim.nack["0.0.22"] = 1  # the repeater rejects the read – it is reachable all the same
    installation = make_installation()
    installation["geraete"] += [device_entry("DVT_ES1M", "0.0.20", ENERGY, "Energy"),
                                device_entry("DVT_RPZS", "0.0.22", REPEATER, "Repeater")]
    entry = await setup_entry(hass, port, sim, installation)
    await wait_for(hass, lambda: hass.states.get("sensor.energy_active_power").state == "99.5", "polled power")
    reads = {c["handle"] for c in sim.sent("read") if c["ia"] == "0.0.20"}
    assert {3, 4, 5, 8} <= reads
    assert any(c["ia"] == "0.0.22" and c["handle"] == 2 for c in sim.sent("read"))  # repeater: address
    assert entry.runtime_data.diag["0.0.22"].time_ is not None


async def test_no_polling_in_listen_only(hass: HomeAssistant, port: str, sim: BridgeSim, monkeypatch) -> None:
    monkeypatch.setattr(measurements, "POLL_S", 0.01)
    installation = make_installation()
    installation["server"]["mithoeren"] = True
    installation["geraete"].append(device_entry("DVT_ES1M", "0.0.20", ENERGY, "Energy"))
    await setup_entry(hass, port, sim, installation)
    await hass.async_add_executor_job(__import__("time").sleep, 0.1)
    await hass.async_block_till_done()
    assert not sim.sent("read")


def test_is_measuring_device() -> None:
    assert measurements.is_measuring_device({"rolle": "sensor", "kanaele": [{"art": "energie"}]})
    assert measurements.is_measuring_device({"rolle": "aktor", "kanaele": [{"art": "bewegung"}, {"art": "schalten"}]})
    assert not measurements.is_measuring_device({"rolle": "aktor", "kanaele": [{"art": "schalten"}]})


def test_untested_marking():
    """DA4R is tested (issue #43); SJAR only in switching mode, its blind mode stays untested."""
    from custom_components.enet_bridge.measurements import untested

    assert not untested({"typ": "DVT_DA4R", "kanaele": [{"nr": 1, "art": "dimmen"}]})
    assert not untested({"typ": "DVT_SJAR", "kanaele": [{"nr": 1, "art": "schalten"}, {"nr": 2, "art": "schalten"}]})
    assert untested({"typ": "DVT_SJAR", "kanaele": [{"nr": 1, "art": "jalousie"}, {"nr": 2, "art": "schalten"}]})
    assert untested({"typ": "DVT_JA1R"})
    assert not untested({"typ": "DVT_SA1M"})
    assert not untested({"typ": "DVT_SA1R"})  # tested 2026-12-21
    assert not untested({"typ": "DVT_SV1M"})
    for typ in ("DVT_DA1R", "DVT_S2A1", "DVT_US2M"):  # still untested
        assert untested({"typ": typ})
