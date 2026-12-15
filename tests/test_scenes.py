"""eNet scenes in the actuators (scenes.py, the scene actions and entities)."""
from __future__ import annotations

import pytest
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er

from custom_components.enet_bridge.const import DOMAIN

from .bridge_sim import BridgeSim
from .conftest import wait_for, wait_synced

LINKS = 63  # link table PID


async def _create(hass: HomeAssistant, entry, sim: BridgeSim, name: str, lights: list[str], learn: bool = True):
    hellos = len(sim.sent("hello"))
    await hass.services.async_call(DOMAIN, "szene_anlegen", {"name": name, ATTR_ENTITY_ID: lights, "lernen": learn},
                                   blocking=True)
    await wait_synced(hass, entry, sim, count=hellos + 1)  # reloaded with the new scene entity
    hub = entry.runtime_data
    return next(s for s in hub.scenes.scenes if s.name == name)


async def test_create_call_store_delete(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    entry = setup_integration
    links = len(sim.sent("fp_cmd"))
    s = await _create(hass, entry, sim, "Evening", ["light.kitchen", "light.living_kanal_1"])
    created = sim.sent("fp_cmd")[links:]
    assert len(created) == 4 and all(c["pid"] == LINKS and c["data"].startswith("00") for c in created)
    learn = sim.sent("scene_call")[-1]
    assert learn["learn"] is True and learn["ga"] == s.ga and learn["nr"] == s.nr

    entity_id = er.async_get(hass).async_get_entity_id("scene", DOMAIN, f"{entry.entry_id}_szene_{s.id}")
    assert entity_id and hass.states.get(entity_id)
    await hass.services.async_call("scene", "turn_on", {ATTR_ENTITY_ID: entity_id}, blocking=True)
    call = sim.sent("scene_call")[-1]
    assert call["ga"] == s.ga and not call.get("learn")

    store = er.async_get(hass).async_get_entity_id("button", DOMAIN, f"{entry.entry_id}_szene_{s.id}_speichern")
    if store:  # "store current state" button of the scene
        await hass.services.async_call("button", "press", {ATTR_ENTITY_ID: store}, blocking=True)
        assert sim.sent("scene_call")[-1]["learn"] is True

    hellos = len(sim.sent("hello"))
    links = len(sim.sent("fp_cmd"))
    await hass.services.async_call(DOMAIN, "szene_loeschen", {ATTR_ENTITY_ID: entity_id}, blocking=True)
    await wait_synced(hass, entry, sim, count=hellos + 1)
    deleted = sim.sent("fp_cmd")[links:]
    assert deleted and all(c["data"].startswith("02") for c in deleted)
    assert not entry.runtime_data.scenes.scenes
    assert hass.states.get(entity_id) is None


async def test_create_without_learning(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    calls = len(sim.sent("scene_call"))
    await _create(hass, setup_integration, sim, "Plain", ["light.dimmer"], learn=False)
    assert len(sim.sent("scene_call")) == calls


async def test_two_scenes_share_nothing(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    a = await _create(hass, setup_integration, sim, "A", ["light.kitchen"])
    b = await _create(hass, setup_integration, sim, "B", ["light.kitchen", "light.dimmer"])
    assert a.nr != b.nr and a.ga != b.ga and a.ga_status != b.ga_status


async def test_create_fails_and_is_rolled_back(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    sim.nack["0.0.5"] = 4  # the second lamp refuses the link
    links = len(sim.sent("fp_cmd"))
    with pytest.raises(HomeAssistantError, match="Broken"):
        await hass.services.async_call(DOMAIN, "szene_anlegen",
                                       {"name": "Broken", ATTR_ENTITY_ID: ["light.kitchen", "light.living_kanal_1"]},
                                       blocking=True)
    removed = [c for c in sim.sent("fp_cmd")[links:] if c["ia"] == "0.0.4" and c["data"].startswith("02")]
    assert len(removed) == 2  # the links already made in the first lamp are removed again
    assert not setup_integration.runtime_data.scenes.scenes


async def test_create_with_invalid_lights(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "szene_anlegen",
                                       {"name": "X", ATTR_ENTITY_ID: ["light.does_not_exist"]}, blocking=True)


async def test_delete_with_an_unreachable_member(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    entry = setup_integration
    s = await _create(hass, entry, sim, "Evening", ["light.kitchen", "light.living_kanal_1"])
    entity_id = er.async_get(hass).async_get_entity_id("scene", DOMAIN, f"{entry.entry_id}_szene_{s.id}")
    sim.nack["0.0.5"] = 4
    hellos = len(sim.sent("hello"))
    await hass.services.async_call(DOMAIN, "szene_loeschen", {ATTR_ENTITY_ID: entity_id}, blocking=True)
    await wait_synced(hass, entry, sim, count=hellos + 1)
    assert not entry.runtime_data.scenes.scenes  # removed; the actuator that did not answer is reported


async def test_delete_unknown_scene(hass: HomeAssistant, setup_integration) -> None:
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "szene_loeschen", {ATTR_ENTITY_ID: "scene.nothing"}, blocking=True)


async def test_scene_call_fails(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    entry = setup_integration
    s = await _create(hass, entry, sim, "Evening", ["light.kitchen"])
    entity_id = er.async_get(hass).async_get_entity_id("scene", DOMAIN, f"{entry.entry_id}_szene_{s.id}")

    def refuse(cid, cmd):
        return [{"re": cid, "ok": False, "err": "queue_full", "msg": "full"}]

    sim._cmd_scene_call = refuse  # type: ignore[method-assign]
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call("scene", "turn_on", {ATTR_ENTITY_ID: entity_id}, blocking=True)


async def test_status_after_the_call(hass: HomeAssistant, setup_integration, sim: BridgeSim, monkeypatch) -> None:
    from custom_components.enet_bridge import scenes as scenes_module

    monkeypatch.setattr(scenes_module, "STATUS_AFTER_S", 0)
    entry = setup_integration
    s = await _create(hass, entry, sim, "Evening", ["light.kitchen", "light.living_kanal_1"])
    entity_id = er.async_get(hass).async_get_entity_id("scene", DOMAIN, f"{entry.entry_id}_szene_{s.id}")
    polls = len(sim.sent("poll"))
    await hass.services.async_call("scene", "turn_on", {ATTR_ENTITY_ID: entity_id}, blocking=True)
    await wait_for(hass, lambda: len(sim.sent("poll")) >= polls + 2, "status polls after the scene")


async def test_removed_device_leaves_no_scene_values(hass: HomeAssistant, setup_integration) -> None:
    """A value left from a removed device would be applied to the next device paired at its address."""
    from custom_components.enet_bridge.scenes import SceneDef

    manager = setup_integration.runtime_data.scenes
    s = SceneDef(name="Office on", nr=1, ga=102, ga_status=103, art="ha", ha_id="1",
                 members=["0.0.4/1", "0.0.9/1"], values_={"0.0.4/1": 255, "0.0.9/1": 255}, open_items=["0.0.9/1"])
    manager.scenes.append(s)
    await manager.remove_member("0.0.9")
    assert s.members == ["0.0.4/1"] and s.values_ == {"0.0.4/1": 255} and s.open_items == []

    s.values_["0.0.8/1"] = 0  # store written by an older version
    await manager._save()
    await manager.laden()
    loaded = next(x for x in manager.scenes if x.name == "Office on")
    assert loaded.values_ == {"0.0.4/1": 255}
