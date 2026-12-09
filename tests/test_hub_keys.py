"""Key telegrams in hub.py: GA base learnt from a press, GA base of the actuators from their link table, the
switch-on brightness read again after holding both keys of a rocker."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from homeassistant.core import HomeAssistant

from custom_components.enet_bridge.bridge import BridgeError

from .bridge_sim import BridgeSim
from .conftest import wait_for

SENDER_SN, KITCHEN_SN = "000a00000009", "000a00000004"


def _device(hub, sn: str) -> dict:
    return next(g for g in hub.installation["geraete"] if g["sn"] == sn)


async def test_ga_base_learnt_from_a_press(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    g = _device(hub, SENDER_SN)
    ga = next(t.offset + 1 for t in hub.keys_ if t.enet_device is g)
    g["ga_basis_geprueft"] = False
    key = hub._learn_sender_base(SENDER_SN, (3 << 8) | ga)
    assert key is not None and g["ga_basis"] == 3 and g["ga_basis_geprueft"]
    assert hub._learn_sender_base(SENDER_SN, (4 << 8) | ga) is None  # confirmed: not changed again
    await hass.async_block_till_done()


async def test_actuator_bases_from_the_link_table(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    g = _device(hub, KITCHEN_SN)
    k = next(k for k in hub.all_channels if k.enet_device is g)
    g["ga_basis_geprueft"] = False
    foreign = (bytes([0]) + bytes.fromhex("000affffffff") + bytes([0, 1, 0, 1])).hex()
    factory = (bytes([1]) + bytes.fromhex(KITCHEN_SN) + bytes([5, 1, 0, 1])).hex()
    sim.links[(g["ia"], k.obj)] = {1: [foreign, factory]}
    with patch.object(hub, "_sync_config", AsyncMock()) as sync:
        await hub._read_actuator_bases()
    assert g["ga_basis"] == 5 and g["ga_basis_geprueft"]
    sync.assert_awaited_once()  # changed: configuration transferred again


async def test_switch_on_brightness_read_after_holding(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    dimmer = next(g for g in hub.param_groups if g.channel is not None and any(p.id == "OSV" for p in g.params))
    target = {"ia": dimmer.enet_device["ia"], "ch": dimmer.channel}
    key = SimpleNamespace(nr=1, enet_device={"tasten": [{"nr": 1, "ziele": [target]}]})
    read = AsyncMock(side_effect=[None, BridgeError("timeout", "x")])
    with patch.object(hub.params, "read", read):
        hub._check_switch_on_brightness(key, {"cmd": "c000", "hold_ms": 5000})
        await wait_for(hass, lambda: read.await_count == 1, "read")
        assert [p.id for p in read.await_args.args[2]] == ["OSV"]
        hub._check_switch_on_brightness(key, {"cmd": "c000", "hold_ms": 5000})  # error only logged
        await wait_for(hass, lambda: read.await_count == 2, "read again")
        for msg in ({"cmd": "c000", "hold_ms": 100}, {"cmd": "4000", "hold_ms": 5000},
                    {"cmd": "c000", "hold_ms": 5000, "press": True}):
            hub._check_switch_on_brightness(key, msg)
        hub._check_switch_on_brightness(SimpleNamespace(nr=2, enet_device={}), {"cmd": "c000", "hold_ms": 5000})
        await hass.async_block_till_done()
    assert read.await_count == 2
