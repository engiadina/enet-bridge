"""Assignment of a transmitter: operating modes, lamps and key actions (sender.py helpers, the selects on the device
page) – queued on the device page, written with "Program transmitter", actions stored in the bridge only."""
from __future__ import annotations

import pytest
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components.enet_bridge import sender

from .bridge_sim import BridgeSim
from .conftest import make_installation, wait_synced
from .test_sender import SENDER_SN, _transmitter


def test_key_numbers() -> None:
    assert [sender.key_code(k) for k in (1, 2, 3, 8)] == [0, 15, 1, 6]
    assert sender.key_ga({"ga_basis": 2}, 3) == 2 * 256 + 12 + 6
    assert sender._scene_call([{"ia": "0.0.0", "handle": 300, "wert": "05"}]) == (300, 5)
    assert sender._scene_call([{"ia": "0.0.4", "handle": 1, "wert": "01"}]) is None


def _transmitter_entry() -> dict:
    return next(g for g in make_installation()["geraete"] if g["sn"] == SENDER_SN)


def test_needs_programming() -> None:
    g = _transmitter_entry()
    old = sender.assignment(g)
    assert not sender.needs_programming(g, old)
    lamp = {**old, 1: {"art": "wippe", "ziele": [{"ia": "0.0.4", "ch": 1}]}}
    assert sender.needs_programming(g, lamp)  # lamps of a rocker
    assert sender.needs_programming(g, {1: {"art": "tasten", "tasten": {}}})  # operating mode
    assert sender.needs_programming(g, {**old, 2: {"art": "wippe", "ziele": []}})  # rocker not yet programmed
    ha = {1: {"art": "wippe", "ziele": [], "ha_ziele": ["light.garden"]}}
    assert sender.needs_programming(g, ha)  # the bridge's answer is added
    g["tasten"] = sender.keys_from(g, ha)
    assert not sender.needs_programming(g, {1: {"art": "wippe", "ziele": [], "ha_ziele": ["light.porch"]}})


def test_planned_assignment_and_lamps() -> None:
    g = _transmitter_entry()
    g["geplant"] = {"1": "tasten", "2": "frei"}
    assert sender.mode(g, 1) == "tasten" and sender.mode(g, 2) == "wippe"  # old queued "frei" = rocker
    assert sender.planned_assignment(g)[1] == {"art": "tasten", "tasten": {}}
    assert sender.lamp_choices(g, 1) == 0
    g.pop("geplant")
    sender.queue_lamps(g, 1, ["0.0.4/1", "light.garden", "0.0.4/1"])
    assert g["geplant_lampen"] == {"1": ["0.0.4/1", "light.garden"]} and sender.pending(g)
    assert sender.rocker_lamps(g, 1) == ["0.0.4/1", "light.garden"]
    assert sender.lamp_choices(g, 1) == 3 and not sender.complex_(g, 1)
    assert sender.unlink_lamps(["0.0.4/1", "switch.fan"]) == ([{"ia": "0.0.4", "ch": 1}], ["switch.fan"])
    sender.queue_lamps(g, 1, [])  # back to the programmed state: nothing queued
    assert "geplant_lampen" not in g and not sender.pending(g)


def test_ha_lamps_change_without_programming() -> None:
    g = _transmitter_entry()
    g["tasten"] = sender.keys_from(g, {1: {"art": "wippe", "ziele": [], "ha_ziele": ["light.garden"],
                                           "antwort_ga": 1000}})
    sender.queue_lamps(g, 1, ["light.porch"])  # still only HA lamps: effective at once
    assert "geplant_lampen" not in g
    assert next(t for t in g["tasten"] if t["art"] == "wippe")["ha_ziele"] == ["light.porch"]
    assigned = {1: {"art": "wippe", "ziele": [], "ha_ziele": ["light.hall"]}}
    sender.apply_ha_targets(g, assigned)
    assert next(t for t in g["tasten"] if t["art"] == "wippe")["ha_ziele"] == ["light.hall"]


async def test_prepare_new_keys_avoids_used_gas(hass: HomeAssistant, setup_integration) -> None:
    hub = setup_integration.runtime_data
    assigned = {1: {"art": "tasten", "tasten": {1: {"antwort_ga": 1000, "code": 0}}},
                2: {"art": "wippe", "ziele": [], "ha_ziele": ["light.garden"]}}
    sender.prepare_new_keys(hub, assigned)
    assert assigned[1]["tasten"][2] == {"antwort_ga": 1001, "code": 15}
    assert assigned[2]["antwort_ga"] == 1002


async def _select(hass: HomeAssistant, entity_id: str, option: str) -> None:
    await hass.services.async_call("select", "select_option", {ATTR_ENTITY_ID: entity_id, "option": option},
                                   blocking=True)


async def test_single_keys_from_the_device_page(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    entry = setup_integration
    _transmitter(entry, sim)
    hellos = len(sim.sent("hello"))
    await _select(hass, "select.wall_switch_rocker_2_mode", "tasten")
    await wait_synced(hass, entry, sim, count=hellos + 1)  # reloaded: key action selects appear
    g = next(g for g in entry.runtime_data.installation["geraete"] if g["sn"] == SENDER_SN)
    assert g["geplant"] == {"2": "tasten"}
    assert hass.states.get("select.wall_switch_rocker_2_mode").attributes["vorgemerkt"]

    _transmitter(entry, sim)  # the reload created a new hub: register the device again
    hellos = len(sim.sent("hello"))
    await hass.services.async_call("button", "press", {ATTR_ENTITY_ID: "button.wall_switch_program_sender"},
                                   blocking=True)
    await wait_synced(hass, entry, sim, count=hellos + 1)
    g = next(g for g in entry.runtime_data.installation["geraete"] if g["sn"] == SENDER_SN)
    assert "geplant" not in g
    keys = {t["nr"]: t for t in g["tasten"] if t["art"] == "taste"}
    assert set(keys) == {3, 4} and keys[3]["antwort_ga"] and keys[4]["code"] == sender.key_code(4)
    key_select = "select.wall_switch_rocker_2_key_3_action"
    hub = entry.runtime_data

    # a bridge scene and an eNet scene to choose from
    hub.installation.setdefault("esp", {}).setdefault("szenen", {})["Evening"] = [
        {"ia": "0.0.4", "handle": 1, "wert": "01"}]
    kitchen = next(k for k in hub.channels_ if k.ia == "0.0.4")
    enet_scene = await hub.scenes.create("All on", [kitchen])
    labels = {v: label for v, label in sender.action_options(hub)}

    configs = len(sim.sent("config"))
    await _select(hass, key_select, labels["esp:Evening"])
    assert len(sim.sent("config")) > configs  # only the bridge configuration changes (server keys)
    assert sender.key_action(hub, g, 3) == "esp:Evening"
    assert any(k["sender"] == SENDER_SN and k["szene"] == "Evening" for k in hub.installation["esp"]["server_tasten"])

    await _select(hass, key_select, labels[f"enet:{enet_scene.id}"])
    assert sender.key_action(hub, g, 3) == f"enet:{enet_scene.id}"
    recall = hub.installation["esp"]["szenen"]["All on"]  # bridge scene that recalls the eNet scene
    assert sender._scene_call(recall) == (enet_scene.ga, enet_scene.nr)

    await _select(hass, key_select, labels[sender.REPORT])  # report only: the recall scene is dropped again
    assert sender.key_action(hub, g, 3) == sender.REPORT and "All on" not in hub.installation["esp"]["szenen"]


async def test_lamp_of_a_rocker_from_the_device_page(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    entry = setup_integration
    hellos = len(sim.sent("hello"))
    option = next(o for o in hass.states.get("select.wall_switch_rocker_1_actuator_1").attributes["options"]
                  if "0.0.4/1" in o)
    await _select(hass, "select.wall_switch_rocker_1_actuator_1", option)
    await wait_synced(hass, entry, sim, count=hellos + 1)
    g = next(g for g in entry.runtime_data.installation["geraete"] if g["sn"] == SENDER_SN)
    assert g["geplant_lampen"] == {"1": ["0.0.4/1"]}
    assert hass.states.get("select.wall_switch_rocker_1_actuator_2") is not None  # the next lamp can be chosen


async def test_mode_change_refused_for_a_complex_rocker(hass: HomeAssistant, setup_integration) -> None:
    hub = setup_integration.runtime_data
    g = next(g for g in hub.installation["geraete"] if g["sn"] == SENDER_SN)
    many = [{"ia": "0.0.4", "ch": 1}] * (sender.LAMP_SIDE + 1)
    g["tasten"] = sender.keys_from(g, {1: {"art": "wippe", "ziele": many}})
    with pytest.raises(HomeAssistantError):
        await _select(hass, "select.wall_switch_rocker_1_mode", "tasten")
