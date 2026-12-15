"""HA scenes with their eNet part (ha_scenes.py): every scene stays an HA scene, editable in HA; the part the eNet
actuators can run is programmed into them as an eNet scene. Tested against Home Assistant's scene integration."""
from __future__ import annotations

from pathlib import Path

import pytest
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from homeassistant.util.yaml import dump

from homeassistant.helpers import entity_registry as er

from custom_components.enet_bridge import ha_scenes as ha_scenes_module
from custom_components.enet_bridge import scenes as scenes_module

from .bridge_sim import BridgeSim
from .conftest import wait_for, wait_synced


def _write_scenes(hass: HomeAssistant, scenes: list[dict]) -> None:
    Path(hass.config.path("configuration.yaml")).write_text("scene: !include scenes.yaml\n")
    Path(hass.config.path("scenes.yaml")).write_text(dump(scenes))


EVENING = {"id": "1700000000001", "name": "Evening",
           "entities": {"light.kitchen": {"state": "on"}, "light.dimmer": {"state": "on", "brightness": 128},
                        "light.garden": {"state": "on"}},  # a lamp of another integration: HA switches it
           "metadata": {}}


@pytest.fixture
async def ha_scenes_ready(hass: HomeAssistant, setup_integration, sim: BridgeSim):
    """HA's scene integration with scenes.yaml, the eNet part reconciled."""
    _write_scenes(hass, [EVENING])
    assert await async_setup_component(hass, "homeassistant", {})
    hub = setup_integration.runtime_data
    # the scene platform runs already (the integration's own scenes): load scenes.yaml like the scene editor does
    await hass.services.async_call("scene", "reload", blocking=True)
    await wait_for(hass, lambda: hub.scenes.ha_scene(EVENING["id"]) is not None
                   and len(hub.scenes.ha_scene(EVENING["id"]).values_) == 2 and not hub.ha_scenes.in_progress
                   and hub.scene_in_progress is None, "eNet part transferred")
    return hub


async def test_ha_scene_gets_its_enet_part(hass: HomeAssistant, ha_scenes_ready, sim: BridgeSim) -> None:
    hub = ha_scenes_ready
    s = hub.scenes.ha_scene(EVENING["id"])
    assert s is not None and s.art == "ha" and s.name == "Evening"
    assert s.values_ == {"0.0.4/1": 255, "0.0.6/1": 128}  # only the eNet lamps
    assert hub.ha_scenes.names_() == {EVENING["id"]: "Evening"}
    assert hass.states.get("scene.evening") is not None  # an ordinary HA scene


async def test_calling_the_scene_sends_one_telegram(hass: HomeAssistant, ha_scenes_ready, sim: BridgeSim) -> None:
    hub = ha_scenes_ready
    s = hub.scenes.ha_scene(EVENING["id"])
    single = len(sim.sent("switch")) + len(sim.sent("dim"))
    await hass.services.async_call("scene", "turn_on", {ATTR_ENTITY_ID: "scene.evening"}, blocking=True)
    await wait_for(hass, lambda: any(c["ga"] == s.ga and not c.get("learn") for c in sim.sent("scene_call")),
                   "scene telegram")
    await hass.async_block_till_done()
    assert len(sim.sent("switch")) + len(sim.sent("dim")) == single  # HA's single commands to eNet lamps suppressed


async def test_editing_and_deleting_in_ha(hass: HomeAssistant, ha_scenes_ready, sim: BridgeSim) -> None:
    hub = ha_scenes_ready
    edited = dict(EVENING, name="Evening 2", entities={"light.kitchen": {"state": "off"}})
    _write_scenes(hass, [edited])
    await hass.services.async_call("scene", "reload", blocking=True)  # what the scene editor does when saving
    await wait_for(hass, lambda: hub.scenes.ha_scene(EVENING["id"]).name == "Evening 2", "reconciled")
    await wait_for(hass, lambda: hub.scenes.ha_scene(EVENING["id"]).members == ["0.0.4/1"], "dimmer left")
    await wait_for(hass, lambda: hub.scenes.ha_scene(EVENING["id"]).values_ == {"0.0.4/1": 0}, "new value")

    _write_scenes(hass, [])  # deleted in HA: its eNet part is deleted from the actuators
    await hass.services.async_call("scene", "reload", blocking=True)
    await wait_for(hass, lambda: hub.scenes.ha_scene(EVENING["id"]) is None, "deleted")


async def test_scene_without_enet_lamps_has_no_enet_part(hass: HomeAssistant, setup_integration) -> None:
    _write_scenes(hass, [{"id": "2", "name": "Garden", "entities": {"light.garden": {"state": "on"}}}])
    hub = setup_integration.runtime_data
    await hub.ha_scenes.reconcile()
    assert hub.scenes.ha_scene("2") is None and hub.ha_scenes.names_() == {"2": "Garden"}


async def test_listen_only_writes_nothing(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    await hub.set_listen_only(True)
    _write_scenes(hass, [EVENING])
    links = len(sim.sent("fp_cmd"))
    await hub.ha_scenes.reconcile()
    assert hub.scenes.ha_scene(EVENING["id"]) is None and len(sim.sent("fp_cmd")) == links


async def test_broken_scenes_yaml(hass: HomeAssistant, setup_integration, caplog: pytest.LogCaptureFixture) -> None:
    Path(hass.config.path("scenes.yaml")).write_text("- id: [unclosed\n")
    await setup_integration.runtime_data.ha_scenes.reconcile()
    assert "scenes.yaml not readable" in caplog.text


async def _enet_scene(hass: HomeAssistant, hub, sim: BridgeSim, name: str = "Room on"):
    """An imported eNet scene with the kitchen at 100 % and the dimmer at 50 %, values only in the actuators."""
    kitchen = next(k for k in hub.channels_ if k.key == "0.0.4/1")
    dimmer = next(k for k in hub.channels_ if k.key == "0.0.6/1")
    s = await hub.scenes.create(name, [kitchen, dimmer])
    sim.values[(kitchen.ia, kitchen.obj, 79, scenes_module.SCV_START + s.nr)] = "ff"
    sim.values[(dimmer.ia, dimmer.obj, 79, scenes_module.SCV_START + s.nr)] = "80"
    return s


ROOM_ON = {"light.kitchen": {"state": "on"}, "light.dimmer": {"state": "on", "brightness": 128}}


async def test_scene_as_yaml(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    """The action reads the values from the actuators and returns YAML for the scene editor; nothing is written."""
    hub = setup_integration.runtime_data
    s = await _enet_scene(hass, hub, sim)
    hub.installation.setdefault("esp", {})["szenen"] = {"Lights on": [
        {"ia": "0.0.4", "handle": _offset(hub, "0.0.4/1") + 2, "wert": "01"}]}
    answer = await hass.services.async_call("enet_bridge", "szene_als_yaml", {}, blocking=True, return_response=True)
    assert [x["name"] for x in answer["szenen"]] == ["Room on", "Lights on"] and answer["nicht_lesbar"] == []
    assert load_yaml_dict(answer["szenen"][0]["yaml"]) == {"name": "Room on", "entities": ROOM_ON}
    assert [x["name"] for x in load_yaml_dict(answer["scenes_yaml"])] == ["Room on", "Lights on"]
    assert s.art != "ha" and s.values_ == {"0.0.4/1": 255, "0.0.6/1": 128}  # kept for the take-over
    assert not Path(hass.config.path("scenes.yaml")).exists()


async def test_scene_as_yaml_unreadable_and_selection(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    from homeassistant.exceptions import ServiceValidationError

    hub = setup_integration.runtime_data
    await _enet_scene(hass, hub, sim)
    await hass.config_entries.async_reload(setup_integration.entry_id)
    await wait_synced(hass, setup_integration, sim)
    hub = setup_integration.runtime_data
    sim.nack["0.0.6"] = 3
    answer = await hass.services.async_call("enet_bridge", "szene_als_yaml", {ATTR_ENTITY_ID: _scene_entity(hass, hub)},
                                            blocking=True, return_response=True)
    assert answer == {"szenen": [], "scenes_yaml": "", "nicht_lesbar": ["Room on"]}
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call("enet_bridge", "szene_als_yaml", {ATTR_ENTITY_ID: "scene.no_such"},
                                       blocking=True, return_response=True)
    await hub.set_listen_only(True)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call("enet_bridge", "szene_als_yaml", {}, blocking=True, return_response=True)


async def test_ha_scene_from_yaml_takes_the_enet_scene_over(hass: HomeAssistant, setup_integration,
                                                            sim: BridgeSim) -> None:
    """Saving the pasted scene: the eNet scene becomes its eNet part – no links, no values over the radio; the
    integration's own scene entity goes."""
    hub = setup_integration.runtime_data
    await _enet_scene(hass, hub, sim)
    await hass.config_entries.async_reload(setup_integration.entry_id)
    await wait_synced(hass, setup_integration, sim)
    hub = setup_integration.runtime_data
    assert hass.states.get(_scene_entity(hass, hub)) is not None
    await hass.services.async_call("enet_bridge", "szene_als_yaml", {}, blocking=True, return_response=True)
    s = next(x for x in hub.scenes.scenes if x.name == "Room on")
    radio = len(sim.sent("fp_cmd")) + len(sim.sent("prop_write"))
    _write_scenes(hass, [{"id": "1700000000002", "name": "Room on", "entities": ROOM_ON}])
    assert await async_setup_component(hass, "homeassistant", {})
    await hub.ha_scenes.reconcile()
    assert s.art == "ha" and s.ha_id == "1700000000002" and hub.scenes.ha_scene("1700000000002") is s
    assert len(sim.sent("fp_cmd")) + len(sim.sent("prop_write")) == radio
    assert er.async_get(hass).async_get_entity_id("scene", "enet_bridge", f"{hub.entry_id}_szene_{s.id}") is None


async def test_changed_scene_is_not_taken_over(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    """Values changed before saving: a new eNet part, the imported eNet scene stays."""
    hub = setup_integration.runtime_data
    s = await _enet_scene(hass, hub, sim)
    await hub.ha_scenes.as_yaml()
    _write_scenes(hass, [{"id": "3", "name": "Room on",
                          "entities": {**ROOM_ON, "light.dimmer": {"state": "on", "brightness": 40}}}])
    await hub.ha_scenes.reconcile()
    assert s.art != "ha" and hub.scenes.ha_scene("3") is not None and hub.scenes.ha_scene("3") is not s


async def test_ha_scene_from_yaml_takes_a_bridge_scene_over(hass: HomeAssistant, setup_integration,
                                                            sim: BridgeSim) -> None:
    """Bridge scene of the import: its server keys call the new HA scene, the bridge scene goes."""
    hub = setup_integration.runtime_data
    esp = hub.installation.setdefault("esp", {})
    esp["szenen"] = {"Lights on": [{"ia": "0.0.4", "handle": _offset(hub, "0.0.4/1") + 2, "wert": "01"}],
                     "Recall": [{"ia": "0.0.0", "handle": 300, "wert": "05"}]}  # recalls an eNet scene: stays
    esp["server_tasten"] = [{"name": "Hall", "sender": "000a00000009", "ga": 6, "szene": "Lights on"}]
    _write_scenes(hass, [{"id": "4", "name": "lights on", "entities": {"light.kitchen": {"state": "on"}}}])
    from unittest.mock import AsyncMock, patch

    with patch.object(hub.ha_scenes, "_refresh_keys", AsyncMock()):  # the key's transmitter is not in the test
        await hub.ha_scenes.reconcile()
    assert set(esp["szenen"]) == {"Recall"} and esp["server_tasten"][0] == {
        "name": "Hall", "sender": "000a00000009", "ga": 6, "ha": "4"}


async def test_bridge_scene_with_other_values_stays(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    """Same name, but the HA scene switches differently (or a lamp the bridge does not know): the bridge scene stays."""
    hub = setup_integration.runtime_data
    esp = hub.installation.setdefault("esp", {})
    esp["szenen"] = {"Lights on": [{"ia": "0.0.4", "handle": _offset(hub, "0.0.4/1") + 2, "wert": "01"}],
                     "Unknown": [{"ia": "0.9.9", "handle": 2, "wert": "01"}]}
    _write_scenes(hass, [{"id": "5", "name": "Lights on", "entities": {"light.kitchen": {"state": "off"}}},
                         {"id": "6", "name": "Unknown", "entities": {"light.kitchen": {"state": "on"}}}])
    await hub.ha_scenes.reconcile()
    assert set(esp["szenen"]) >= {"Lights on", "Unknown"}


def _scene_entity(hass: HomeAssistant, hub, name: str = "Room on") -> str:
    s = next(x for x in hub.scenes.scenes if x.name == name)
    return er.async_get(hass).async_get_entity_id("scene", "enet_bridge", f"{hub.entry_id}_szene_{s.id}")


def _offset(hub, key: str) -> int:
    k = next(k for k in hub.channels_ if k.key == key)
    return next(x["offset"] for x in k.enet_device["kanaele"] if x["nr"] == k.nr)


def load_yaml_dict(text: str):
    import yaml

    return yaml.safe_load(text)





async def test_server_key_calls_the_rest_of_the_scene(hass: HomeAssistant, ha_scenes_ready, sim: BridgeSim,
                                                       monkeypatch) -> None:
    """Server key with an HA scene: the bridge has sent the eNet part, HA switches the rest."""
    hub = ha_scenes_ready
    hub.installation.setdefault("esp", {})["server_tasten"] = [
        {"name": "Hall", "sender": "000a00000009", "ga": 6, "ha": EVENING["id"]}]
    calls = []
    monkeypatch.setattr(ha_scenes_module.HaScenes, "_switch_rest",
                        lambda self, ha_id: _record(calls, ha_id))
    key = {"ev": "key", "sn": "000a00000009", "ga": 6, "kind": "server", "cmd": "4000", "scene": -1}
    hub.ha_scenes.key_press({**key, "press": False})  # release without catching up: nothing
    hub.ha_scenes.key_press({**key, "press": True})
    await wait_for(hass, lambda: calls == [EVENING["id"]], "rest of the scene")


async def test_rest_of_the_scene_via_ha(hass: HomeAssistant, ha_scenes_ready, sim: BridgeSim) -> None:
    hub = ha_scenes_ready
    calls = len(sim.sent("scene_call"))
    await hub.ha_scenes._switch_rest(EVENING["id"])  # the bridge sent the eNet part: HA calls the scene, no telegram
    await hass.async_block_till_done()
    assert len(sim.sent("scene_call")) == calls
    assert hass.states.get("scene.evening").state != "unknown"  # activated (timestamp) like any HA scene


async def _record(calls: list, ha_id: str) -> None:
    calls.append(ha_id)


async def test_rest_of_the_scene_edge_cases(hass: HomeAssistant, ha_scenes_ready, sim: BridgeSim) -> None:
    from pytest_homeassistant_custom_component.common import async_mock_service

    hub = ha_scenes_ready
    await hub.ha_scenes._switch_rest("no-such-scene")  # unknown: nothing
    hub.ha_scenes.in_progress.add(EVENING["id"])  # eNet part not finished: HA calls the whole scene
    turn_on = async_mock_service(hass, "scene", "turn_on")
    await hub.ha_scenes._switch_rest(EVENING["id"])
    assert turn_on and turn_on[0].data[ATTR_ENTITY_ID] == "scene.evening"
    hub.ha_scenes.in_progress.discard(EVENING["id"])
    apply = async_mock_service(hass, "scene", "apply")
    hass.states.async_remove("scene.evening")  # no scene entity: only the rest is applied
    await hub.ha_scenes._switch_rest(EVENING["id"])
    assert list(apply[0].data["entities"]) == ["light.garden"]


async def test_enet_call_fails(hass: HomeAssistant, ha_scenes_ready, sim: BridgeSim) -> None:
    from unittest.mock import AsyncMock, patch

    from custom_components.enet_bridge.bridge import BridgeError

    hub = ha_scenes_ready
    s = hub.scenes.ha_scene(EVENING["id"])
    hub.scenes.lock.update({key: 1.0 for key in s.members})
    with patch.object(hub.scenes, "call_scene", AsyncMock(side_effect=BridgeError("timeout", "x"))), \
            patch.object(hub.scenes, "poll_status") as poll:
        await hub.ha_scenes._call(s)
    assert not any(key in hub.scenes.lock for key in s.members)  # single commands go through again
    poll.assert_called_once_with(s)


async def test_server_keys_follow_their_ha_scene(hass: HomeAssistant, ha_scenes_ready, sim: BridgeSim) -> None:
    hub = ha_scenes_ready
    s = hub.scenes.ha_scene(EVENING["id"])
    hub.installation["esp"] = {"server_tasten": [{"name": "Hall", "sender": "000a00000009", "ga": 6,
                                                  "ha": EVENING["id"]}], "szenen": {}}
    from unittest.mock import patch

    from custom_components.enet_bridge import sender

    with patch.object(sender, "sender_actions", return_value={1: f"ha:{EVENING['id']}"}):
        await hub.ha_scenes._refresh_keys()  # the eNet part is recalled by the bridge now
    key = hub.installation["esp"]["server_tasten"][0]
    assert key.get("szene") and hub.installation["esp"]["szenen"][key["szene"]][0]["handle"] == s.ga
