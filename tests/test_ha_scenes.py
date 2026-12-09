"""HA scenes with their eNet part (ha_scenes.py): every scene stays an HA scene, editable in HA; the part the eNet
actuators can run is programmed into them as an eNet scene. Tested against Home Assistant's scene integration."""
from __future__ import annotations

from pathlib import Path

import pytest
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from homeassistant.util.yaml import dump, load_yaml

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


async def test_convert_enet_scene_into_an_ha_scene(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    """An eNet scene (import or action szene_anlegen) becomes an HA scene with eNet part at the next sync."""
    Path(hass.config.path("configuration.yaml")).write_text("scene: !include scenes.yaml\n")
    assert await async_setup_component(hass, "homeassistant", {})
    hub = setup_integration.runtime_data
    kitchen = next(k for k in hub.channels_ if k.key == "0.0.4/1")
    s = await hub.scenes.create("Room on", [kitchen])
    sim.values[(kitchen.ia, kitchen.obj, 79, scenes_module.SCV_START + s.nr)] = "ff"  # value in the actuator
    await hub.ha_scenes.convert()
    assert s.art == "ha" and s.ha_id and s.values_ == {"0.0.4/1": 255}
    written = load_yaml(hass.config.path("scenes.yaml"))
    assert written[0]["name"] == "Room on" and written[0]["entities"] == {"light.kitchen": {"state": "on"}}
    await wait_for(hass, lambda: hass.states.get("scene.room_on") is not None, "HA scene loaded")


async def test_convert_waits_for_unreadable_values(hass: HomeAssistant, setup_integration, sim: BridgeSim,
                                                   caplog: pytest.LogCaptureFixture) -> None:
    hub = setup_integration.runtime_data
    kitchen = next(k for k in hub.channels_ if k.key == "0.0.4/1")
    s = await hub.scenes.create("Room on", [kitchen])
    sim.nack["0.0.4"] = 1
    await hub.ha_scenes.convert()
    assert s.art != "ha" and "converting on next start" in caplog.text


async def test_convert_bridge_scene(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    """A bridge scene of the eNet Server (single commands) becomes an HA scene; its keys call the HA scene."""
    Path(hass.config.path("configuration.yaml")).write_text("scene: !include scenes.yaml\n")
    assert await async_setup_component(hass, "homeassistant", {})
    hub = setup_integration.runtime_data
    kitchen = next(k for k in hub.channels_ if k.key == "0.0.4/1")
    off = next(x["offset"] for x in kitchen.enet_device["kanaele"] if x["nr"] == 1)
    esp = hub.installation.setdefault("esp", {})
    esp["szenen"] = {"Lights on": [{"ia": "0.0.4", "handle": off + 2, "wert": "01"}],
                     "Recall": [{"ia": "0.0.0", "handle": 300, "wert": "05"}]}  # recalls an eNet scene: stays
    await hub.ha_scenes.convert()
    assert set(esp["szenen"]) == {"Recall"}
    written = load_yaml(hass.config.path("scenes.yaml"))
    assert written[0]["name"] == "Lights on" and written[0]["entities"] == {"light.kitchen": {"state": "on"}}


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
