"""Programming a transmitter (sender.py) against a simulated wall transmitter and the actuator side."""
from __future__ import annotations

import pytest
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant

from custom_components.enet_bridge import sender
from custom_components.enet_bridge.bridge import BridgeError

from .bridge_sim import BridgeSim, Device
from .conftest import wait_synced

SENDER_SN = "000a00000009"
WS3BG = "ffff52130200"
DOMAIN_ID = "000a12345678"


def _transmitter(entry, sim: BridgeSim, base: int = 2) -> tuple[Device, dict]:
    hub = entry.runtime_data
    g = next(g for g in hub.installation["geraete"] if g["sn"] == SENDER_SN)
    device = Device.paired(SENDER_SN, WS3BG, DOMAIN_ID, g["ia"])
    sim.devices.append(device)
    central = sender.layout(hub, g).central[1]
    factory = (bytes([1]) + bytes.fromhex(SENDER_SN) + bytes([base, 1]) + (1).to_bytes(2, "big")).hex()
    sim.links[(g["ia"], central)] = {1: [factory]}
    sim.values[(g["ia"], 1, 6, 1)] = "01"  # load state after programming: loaded
    return device, g


async def _press(hass: HomeAssistant, entry, sim: BridgeSim) -> None:
    hellos = len(sim.sent("hello"))
    await hass.services.async_call("button", "press", {ATTR_ENTITY_ID: "button.wall_switch_program_sender"},
                                   blocking=True)
    await wait_synced(hass, entry, sim, count=hellos + 1)  # reloaded after programming


async def test_program_transmitter(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    entry = setup_integration
    _, g = _transmitter(entry, sim, base=2)
    await _press(hass, entry, sim)
    g = next(g for g in entry.runtime_data.installation["geraete"] if g["sn"] == SENDER_SN)
    assert g["ga_basis"] == 2 and g["ga_basis_geprueft"]
    assert any(f[16] & 3 == 3 and f[17] == 0x81 for f in sim.frames)  # links of the channels reset (A_Restart)
    writes = [c for c in sim.sent("prop_write") if c["ia"] == g["ia"]]
    assert any(c["pid"] == 0x48 and c["data"] == "03" for c in writes)  # transmitter released at the end
    assert len(sender.assignment(g)) == sender.rocker_count(entry.runtime_data, g)  # every rocker programmed


async def test_program_with_lamps_on_a_rocker(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    entry = setup_integration
    hub = entry.runtime_data
    _, g = _transmitter(entry, sim)
    kitchen = next(k for k in hub.channels_ if k.ia == "0.0.4")
    own = (bytes([1]) + bytes.fromhex("000a00000004") + bytes([0, 1]) + (1).to_bytes(2, "big")).hex()
    sim.links[("0.0.4", kitchen.obj)] = {1: [own]}  # the actuator's table: only its factory entry
    assigned = sender.assignment(g)
    assigned[1] = {"art": "wippe", "ziele": [{"ia": "0.0.4", "ch": 1}]}
    links = len(sim.sent("fp_cmd"))
    await sender.program(hub, g, assigned)
    actuator_side = [c for c in sim.sent("fp_cmd")[links:] if c["ia"] == "0.0.4"]
    assert len(actuator_side) == 2 and all(c["data"].startswith("00" + "00" + SENDER_SN) for c in actuator_side)
    status = [c for c in sim.sent("fp_cmd")[links:] if c["ia"] == g["ia"] and c["data"].startswith("00")]
    assert any("000a00000004" in c["data"] for c in status)  # status LED of the rocker: link to the actuator
    rocker = next(t for t in g["tasten"] if t["art"] == "wippe" and t["nr"] == 1)
    assert rocker["ziele"] == [{"ia": "0.0.4", "ch": 1}]


async def test_transmitter_does_not_wake_up(hass: HomeAssistant, setup_integration, sim: BridgeSim,
                                            monkeypatch) -> None:
    monkeypatch.setattr(sender, "WAKE_S", 0.3)
    device, g = _transmitter(setup_integration, sim)
    device.awake_on_request = False
    hub = setup_integration.runtime_data
    with pytest.raises(BridgeError) as err:
        await sender.program(hub, g)
    assert err.value.err == "timeout" and "Wall switch" in str(err.value)
    assert not hub.senders_active  # unlocked again


async def test_second_run_is_rejected(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    _, g = _transmitter(setup_integration, sim)
    hub.senders_active.add(SENDER_SN)
    with pytest.raises(BridgeError) as err:
        await sender.program(hub, g)
    assert err.value.err == "laeuft"
    assert hass.states.get("button.wall_switch_program_sender").state == "unknown"  # still listed
    hub.senders_active.discard(SENDER_SN)
