"""Pairing a device in learning mode (pair.py) against a simulated device on the air."""
from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components.enet_bridge import pair
from custom_components.enet_bridge.const import DOMAIN

from .bridge_sim import BridgeSim, Device
from .conftest import wait_synced

NEW_SN = "000a00000010"
SA1M = "ffff52113245"  # switching actuator: catalogue product 521132…, as the device reports it


async def test_pair_actuator(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    entry = setup_integration
    device = Device(NEW_SN, SA1M, ga_base=3)
    sim.devices.append(device)
    hellos = len(sim.sent("hello"))
    await hass.services.async_call(DOMAIN, "geraet_einlernen", {"name": "New lamp"}, blocking=True)
    await wait_synced(hass, entry, sim, count=hellos + 1)
    g = next(g for g in entry.runtime_data.installation["geraete"] if g["sn"] == NEW_SN)
    assert g["typ"] == "DVT_SA1M" and g["name"] == "New lamp" and g["rolle"] == "aktor" and g["ga_basis"] == 3
    assert device.domain.hex() == entry.runtime_data.installation["server"]["domain"]
    assert device.ia == pair.ia_int(g["ia"]) and g["ia"] not in ("0.0.4", "0.0.5", "0.0.6", "0.0.7", "0.0.9")
    assert hass.states.get("light.new_lamp") is not None
    assert not sim.monitor  # monitor mode switched off again


async def test_pair_finds_nothing(hass: HomeAssistant, setup_integration, sim: BridgeSim, monkeypatch) -> None:
    monkeypatch.setattr(pair, "SEARCH_S", 0.1)
    hellos = len(sim.sent("hello"))
    with pytest.raises(HomeAssistantError, match="(?i)no device|kein"):
        await hass.services.async_call(DOMAIN, "geraet_einlernen", {}, blocking=True)
    await wait_synced(hass, setup_integration, sim, count=hellos + 1)  # every pairing attempt reloads the entry


async def test_pair_skips_a_device_of_another_installation(hass: HomeAssistant, setup_integration, sim: BridgeSim,
                                                           monkeypatch) -> None:
    monkeypatch.setattr(pair, "SEARCH_S", 0.1)
    foreign = Device(NEW_SN, SA1M)
    foreign.domain = bytes.fromhex("000a99999999")
    sim.devices.append(foreign)
    hellos = len(sim.sent("hello"))
    with pytest.raises(HomeAssistantError, match="000a99999999"):
        await hass.services.async_call(DOMAIN, "geraet_einlernen", {}, blocking=True)
    await wait_synced(hass, setup_integration, sim, count=hellos + 1)  # every pairing attempt reloads the entry


async def test_pair_resumes_a_device_with_our_domain(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    """An earlier pairing set our domain but broke off before the address: the device is taken over, not skipped."""
    entry = setup_integration
    device = Device(NEW_SN, SA1M)
    device.domain = bytes.fromhex(entry.runtime_data.installation["server"]["domain"])
    sim.devices.append(device)
    hellos = len(sim.sent("hello"))
    await hass.services.async_call(DOMAIN, "geraet_einlernen", {"name": "Resumed"}, blocking=True)
    await wait_synced(hass, entry, sim, count=hellos + 1)
    g = next(g for g in entry.runtime_data.installation["geraete"] if g["sn"] == NEW_SN)
    assert device.ia == pair.ia_int(g["ia"]) and g["name"] == "Resumed"


async def test_pair_writes_the_domain_again_when_its_answer_is_lost(hass: HomeAssistant, setup_integration,
                                                                    sim: BridgeSim) -> None:
    entry = setup_integration
    device = Device(NEW_SN, SA1M)
    device.lost_domain_answers = 4  # every attempt of the first read goes unanswered
    sim.devices.append(device)
    hellos = len(sim.sent("hello"))
    await hass.services.async_call(DOMAIN, "geraet_einlernen", {}, blocking=True)
    await wait_synced(hass, entry, sim, count=hellos + 1)
    assert any(g["sn"] == NEW_SN for g in entry.runtime_data.installation["geraete"])


async def test_pair_unknown_product(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    sim.devices.append(Device(NEW_SN, "ffff99999901"))
    hellos = len(sim.sent("hello"))
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(DOMAIN, "geraet_einlernen", {}, blocking=True)
    await wait_synced(hass, setup_integration, sim, count=hellos + 1)  # every pairing attempt reloads the entry
    assert NEW_SN in setup_integration.runtime_data.unknown_devices  # kept for the diagnostics


DOMAIN_ID = "000a12345678"


async def test_remove_actuator_by_action(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    from homeassistant.helpers import device_registry as dr

    entry = setup_integration
    kitchen = Device.paired("000a00000004", SA1M, DOMAIN_ID, "0.0.4")
    sim.devices.append(kitchen)
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, "000a00000004"), entry.entry_id)
    hellos = len(sim.sent("hello"))
    await hass.services.async_call(DOMAIN, "geraet_entfernen", {"device_id": device.id}, blocking=True)
    assert kitchen.ia == 0 and kitchen.domain == bytes(6)  # factory state
    await wait_synced(hass, entry, sim, count=hellos + 1)
    hub = entry.runtime_data
    assert all(g["sn"] != "000a00000004" for g in hub.installation["geraete"])
    assert "000a00000004" in hub.installation["entfernt"]  # name/assignment kept for a later re-pairing
    assert hass.states.get("light.kitchen") is None


async def test_remove_unconfirmed(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    g = next(g for g in hub.installation["geraete"] if g["sn"] == "000a00000005")
    report = await pair.remove(hub, g)  # no device answers the reset
    assert report["bestaetigt"] is False and report["offen"]
    assert g not in hub.installation["geraete"]


async def test_delete_device_in_home_assistant(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    from homeassistant.helpers import device_registry as dr

    entry = setup_integration
    sim.devices.append(Device.paired("000a00000006", "ffff52113245", DOMAIN_ID, "0.0.6"))
    reg = dr.async_get(hass)
    device = reg.async_get_device_by_identifier((DOMAIN, "000a00000006"), entry.entry_id)
    from custom_components.enet_bridge import async_remove_config_entry_device

    hellos = len(sim.sent("hello"))
    assert await async_remove_config_entry_device(hass, entry, device)
    assert all(g["sn"] != "000a00000006" for g in entry.runtime_data.installation["geraete"])
    await wait_synced(hass, entry, sim, count=hellos + 1)  # the removal reloads: let it finish before teardown


async def test_bridge_device_cannot_be_deleted(hass: HomeAssistant, setup_integration) -> None:
    from homeassistant.helpers import device_registry as dr

    from custom_components.enet_bridge import async_remove_config_entry_device

    entry = setup_integration
    bridge_device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, f"bridge_{entry.entry_id}"),
                                                                      entry.entry_id)
    with pytest.raises(HomeAssistantError):
        await async_remove_config_entry_device(hass, entry, bridge_device)


JA1M = "ffff52116245"
WS3BG = "ffff52130245"


async def _pair(hass: HomeAssistant, entry, sim: BridgeSim, name: str | None = None) -> dict:
    hellos = len(sim.sent("hello"))
    await hass.services.async_call(DOMAIN, "geraet_einlernen", {"name": name} if name else {}, blocking=True)
    await wait_synced(hass, entry, sim, count=hellos + 1)
    return entry.runtime_data.installation


async def test_pair_blind_writes_the_travel_time(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    sim.devices.append(Device(NEW_SN, JA1M))
    installation = await _pair(hass, setup_integration, sim, "New blind")
    g = next(g for g in installation["geraete"] if g["sn"] == NEW_SN)
    assert g["typ"] == "DVT_JA1M" and g["kanaele"][0]["art"] == "jalousie"
    assert any(c["ia"] == g["ia"] and c["data"] == "0078" for c in sim.sent("prop_write"))  # 120 s default


async def test_new_actuator_loses_foreign_links(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    ia = pair._free_ia(hub)
    obj = pair._type_data(hub, "DVT_SA1M")[2][0]["obj"]
    own = (bytes([1]) + bytes.fromhex(NEW_SN) + bytes([0, 1, 0, 1])).hex()
    foreign = (bytes([0]) + bytes.fromhex("000affffffff") + bytes([0, 0x20, 0, 1])).hex()
    sim.links[(ia, obj)] = {1: [own, foreign]}
    sim.devices.append(Device(NEW_SN, SA1M))
    await _pair(hass, setup_integration, sim)
    deleted = [c for c in sim.sent("fp_cmd") if c["ia"] == ia and c["data"].startswith("02")]
    assert len(deleted) == 1 and "000affffffff" in deleted[0]["data"]


async def test_repair_after_a_factory_reset(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    entry = setup_integration
    sim.devices.append(Device("000a00000004", SA1M))  # the kitchen actuator, reset at the device
    installation = await _pair(hass, entry, sim)
    kitchen = [g for g in installation["geraete"] if g["sn"] == "000a00000004"]
    assert len(kitchen) == 1 and kitchen[0]["ia"] == "0.0.4" and kitchen[0]["name"] == "Kitchen"  # same address/name


async def test_pair_transmitter_programs_it(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    from custom_components.enet_bridge import sender

    hub = setup_integration.runtime_data
    sn = "000a00000011"
    ia = pair._free_ia(hub)
    central = sender.layout(hub, {"typ": "DVT_WS3BG"}).central[1]
    sim.links[(ia, central)] = {1: [(bytes([1]) + bytes.fromhex(sn) + bytes([4, 1, 0, 1])).hex()]}
    sim.devices.append(Device(sn, WS3BG))
    installation = await _pair(hass, setup_integration, sim, "Hand-held")
    g = next(g for g in installation["geraete"] if g["sn"] == sn)
    assert g["rolle"] == "sender" and g["ga_basis"] == 4 and g["ga_basis_geprueft"]
    assert any(c["ia"] == ia and c["pid"] == 0x48 for c in sim.sent("prop_write"))  # programmed and released


async def test_pair_with_an_uncalibrated_bridge(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    hub.bridge.info["radio"]["calibrated"] = False
    sim.calibrated, sim.freq_offset = False, 0
    device = Device(NEW_SN, SA1M)
    device.offset = 30  # only heard with this correction (one of the candidates)
    sim.devices.append(device)
    sim.freqest, sim.freqest_n = 1.6, 4  # the device's replies: fine tuning
    await _pair(hass, setup_integration, sim)
    saved = [c for c in sim.sent("radio") if c.get("save")]
    assert saved and saved[-1]["freq_offset"] in (31, 32)
