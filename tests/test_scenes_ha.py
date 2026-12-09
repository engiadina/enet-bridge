"""The eNet part of an HA scene (scenes.reconcile_ha), restoring scene values, the lock after a scene call."""
from __future__ import annotations

from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant

from custom_components.enet_bridge import scenes as scenes_module

from .bridge_sim import BridgeSim
from .conftest import wait_for

KITCHEN, DIMMER = "0.0.4/1", "0.0.6/1"


def _channel(hub, key):
    return next(k for k in hub.channels_ if k.key == key)


def _scv(sim: BridgeSim, hub, key: str, nr: int) -> str | None:
    k = _channel(hub, key)
    return sim.values.get((k.ia, k.obj, 79, scenes_module.SCV_START + nr))


async def test_new_ha_scene_written(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    links = len(sim.sent("fp_cmd"))
    errors = await hub.scenes.reconcile_ha("scene.evening", "Evening", {KITCHEN: 255, DIMMER: 128})
    assert errors == []
    s = hub.scenes.ha_scene("scene.evening")
    assert s.art == "ha" and sorted(s.members) == [KITCHEN, DIMMER] and s.values_ == {KITCHEN: 255, DIMMER: 128}
    assert len(sim.sent("fp_cmd")) - links == 4  # scene + status link in both channels
    assert _scv(sim, hub, KITCHEN, s.nr) == "ff" and _scv(sim, hub, DIMMER, s.nr) == "80"

    # unchanged: nothing goes over the air
    before = len(sim.commands)
    assert await hub.scenes.reconcile_ha("scene.evening", "Evening", {KITCHEN: 255, DIMMER: 128}) == []
    assert len(sim.commands) == before

    # the dimmer leaves the scene: its links are deleted
    links = len(sim.sent("fp_cmd"))
    assert await hub.scenes.reconcile_ha("scene.evening", "Evening 2", {KITCHEN: 255}) == []
    assert s.members == [KITCHEN] and s.name == "Evening 2"
    gone = sim.sent("fp_cmd")[links:]
    assert len(gone) == 2 and all(c["ia"] == "0.0.6" and c["data"].startswith("02") for c in gone)


async def test_lamps_already_at_the_scene_are_learned(hass: HomeAssistant, setup_integration, sim: BridgeSim,
                                                       monkeypatch) -> None:
    hub = setup_integration.runtime_data
    monkeypatch.setattr(scenes_module.asyncio, "sleep", _no_sleep)
    await hass.services.async_call("light", "turn_on", {ATTR_ENTITY_ID: "light.kitchen"}, blocking=True)
    s_nr = scenes_module.NR_FREE[0]
    k = _channel(hub, KITCHEN)
    sim.values[(k.ia, k.obj, 79, scenes_module.SCV_START + s_nr)] = "ff"  # what the actuator learns
    writes = len(sim.sent("prop_write"))
    assert await hub.scenes.reconcile_ha("scene.on", "On", {KITCHEN: 255}) == []
    assert sim.sent("scene_call")[-1]["learn"] is True
    scv = scenes_module.SCV_START + s_nr
    assert not [c for c in sim.sent("prop_write")[writes:] if c["pid"] == 79 and c["start"] == scv]  # learned
    assert hub.scenes.ha_scene("scene.on").values_ == {KITCHEN: 255}


async def test_learned_value_differs_and_is_written(hass: HomeAssistant, setup_integration, sim: BridgeSim,
                                                    monkeypatch) -> None:
    hub = setup_integration.runtime_data
    monkeypatch.setattr(scenes_module.asyncio, "sleep", _no_sleep)
    await hass.services.async_call("light", "turn_on", {ATTR_ENTITY_ID: "light.kitchen"}, blocking=True)
    assert await hub.scenes.reconcile_ha("scene.on", "On", {KITCHEN: 255}) == []  # learned 00 ≠ ff
    s = hub.scenes.ha_scene("scene.on")
    assert _scv(sim, hub, KITCHEN, s.nr) == "ff"


async def test_unreachable_member(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    sim.nack["0.0.6"] = 4
    errors = await hub.scenes.reconcile_ha("scene.evening", "Evening", {KITCHEN: 255, DIMMER: 128})
    assert len(errors) == 1 and "Dimmer" in errors[0]
    s = hub.scenes.ha_scene("scene.evening")
    assert s.members == [KITCHEN] and s.open_items == [DIMMER]


async def test_shared_scene_number_gets_its_own(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    other = await hub.scenes.create("Room on", [_channel(hub, KITCHEN)])
    await hub.scenes.reconcile_ha("scene.x", "X", {DIMMER: 255})
    s = hub.scenes.ha_scene("scene.x")
    s.nr = other.nr  # e.g. imported room scenes share a number
    await hub.scenes.reconcile_ha("scene.x", "X", {DIMMER: 255, KITCHEN: 0})
    assert s.nr != other.nr


async def test_restore_values_after_a_reset(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    await hub.scenes.reconcile_ha("scene.evening", "Evening", {KITCHEN: 255})
    s = hub.scenes.ha_scene("scene.evening")
    k = _channel(hub, KITCHEN)
    sim.values[(k.ia, k.obj, 79, scenes_module.SCV_START + s.nr)] = "00"  # factory reset lost the value
    assert await hub.scenes.restore_values("0.0.4") == []
    assert _scv(sim, hub, KITCHEN, s.nr) == "ff"
    writes = len(sim.sent("prop_write"))
    assert await hub.scenes.restore_values("0.0.4") == []  # now equal: nothing written
    assert len(sim.sent("prop_write")) == writes
    sim.nack["0.0.4"] = 1
    assert len(await hub.scenes.restore_values("0.0.4")) == 1


async def test_scene_call_suppresses_the_single_commands(hass: HomeAssistant, setup_integration,
                                                         sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    await hub.scenes.reconcile_ha("scene.evening", "Evening", {KITCHEN: 255, DIMMER: 128})
    s = hub.scenes.ha_scene("scene.evening")
    hub.scenes.suppress(s)
    switches = len(sim.sent("switch")) + len(sim.sent("dim"))
    await hass.services.async_call("light", "turn_on", {ATTR_ENTITY_ID: "light.kitchen"}, blocking=True)
    await hass.services.async_call("light", "turn_on", {ATTR_ENTITY_ID: "light.dimmer", "brightness": 128},
                                   blocking=True)
    assert len(sim.sent("switch")) + len(sim.sent("dim")) == switches  # done by the scene telegram
    await hass.services.async_call("light", "turn_off", {ATTR_ENTITY_ID: "light.kitchen"}, blocking=True)
    assert len(sim.sent("switch")) == switches + 1 or sim.sent("switch")[-1]["on"] is False  # lock consumed


async def test_correction_after_a_lost_scene_telegram(hass: HomeAssistant, setup_integration, sim: BridgeSim,
                                                      monkeypatch) -> None:
    hub = setup_integration.runtime_data
    monkeypatch.setattr(scenes_module, "STATUS_AFTER_S", 0)
    await hub.scenes.reconcile_ha("scene.evening", "Evening", {KITCHEN: 255})
    s = hub.scenes.ha_scene("scene.evening")
    sim.silent.add("0.0.4")  # the kitchen hears neither the scene nor the status query
    await hub.scenes.call_scene(s)
    sim.silent.discard("0.0.4")
    await wait_for(hass, lambda: any(c["ia"] == "0.0.4" for c in sim.sent("switch")), "individual correction",
                   timeout=15)


async def _no_sleep(*_args) -> None:
    return None
