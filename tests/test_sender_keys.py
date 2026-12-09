"""Server keys of a transmitter (sender.py): the action of a single key (report, HA scene, eNet scene, bridge
scene), how it is stored in the bridge configuration, and when a change needs the transmitter programmed."""
from __future__ import annotations

from homeassistant.core import HomeAssistant

from custom_components.enet_bridge import sender

SENDER_SN = "000a00000009"


def _sender(hub) -> dict:
    return next(g for g in hub.installation["geraete"] if g["sn"] == SENDER_SN)


async def test_key_actions_round_trip(hass: HomeAssistant, setup_integration) -> None:
    hub = setup_integration.runtime_data
    g = _sender(hub)
    s = await hub.scenes.create("Evening", [next(k for k in hub.channels_ if k.ia == "0.0.4")])
    hub.installation["esp"] = {"szenen": {"Evening": [{"ia": "0.0.4", "handle": 2, "wert": "01"}]},
                               "server_tasten": []}
    assert sender.key_action(hub, g, 2) == sender.REPORT
    sender.set_server_keys(hub, g, {2: f"enet:{s.id}", 4: "esp:Evening", 6: "ha:4711", 8: sender.REPORT,
                                    10: "enet:no-such-scene"})
    esp = hub.installation["esp"]
    assert sender.key_action(hub, g, 2) == f"enet:{s.id}"
    assert sender.key_action(hub, g, 4) == "esp:Evening"
    assert sender.key_action(hub, g, 6) == "ha:4711"  # HA scene without eNet part: HA switches it
    assert sender.key_action(hub, g, 8) == sender.REPORT
    assert "Evening'" in esp["szenen"]  # the eNet scene's recall, beside the bridge scene of the same name
    s.ha_id = "0815"  # meanwhile the eNet part of an HA scene
    assert sender.key_action(hub, g, 2) == "ha:0815"
    sender.set_server_keys(hub, g, {})  # all keys report only: unused recall scenes dropped
    assert esp["server_tasten"] == [] and "Evening'" not in esp["szenen"] and "Evening" in esp["szenen"]


async def test_ha_scene_with_enet_part_is_recalled_by_the_bridge(hass: HomeAssistant, setup_integration) -> None:
    hub = setup_integration.runtime_data
    g = _sender(hub)
    s = await hub.scenes.create("Night", [next(k for k in hub.channels_ if k.ia == "0.0.4")])
    s.ha_id, s.values_ = "77", {"0.0.4/1": 0}
    hub.scenes.ha_scene = lambda ha_id: s if ha_id == "77" else None
    sender.set_server_keys(hub, g, {2: "ha:77"})
    key = hub.installation["esp"]["server_tasten"][0]
    assert key["ha"] == "77" and key["szene"] == "Night"
    assert hub.installation["esp"]["szenen"]["Night"] == [{"ia": "0.0.0", "handle": s.ga, "wert": f"{s.nr:02x}"}]


async def test_needs_programming(hass: HomeAssistant, setup_integration) -> None:
    hub = setup_integration.runtime_data
    g = _sender(hub)
    old = sender.assignment(g)
    assert not sender.needs_programming(g, old)
    n = next(n for n, b in old.items() if b["art"] == "wippe")
    changed = {**old, n: {**old[n], "ziele": [{"ia": "0.0.6", "ch": 1}]}}
    assert sender.needs_programming(g, changed)
    with_ha = {**old, n: {**old[n], "ha_ziele": ["light.garden"]}}
    assert sender.needs_programming(g, with_ha) != bool(old[n].get("ha_ziele"))
    keys = {**old, n: {"art": "tasten", "tasten": {2 * n - 1: {}, 2 * n: {}}}}
    assert sender.needs_programming(g, keys)
    assert sender.needs_programming(g, {**old, 99: {"art": "wippe", "ziele": []}})
    sender.prepare_new_keys(hub, keys)
    assert all(t["antwort_ga"] >= sender.REPLY_GA_FROM for t in keys[n]["tasten"].values())
    with_ha[n].pop("antwort_ga", None)
    sender.prepare_new_keys(hub, with_ha)
    assert with_ha[n]["antwort_ga"] >= sender.REPLY_GA_FROM


async def test_change_assignment_without_programming(hass: HomeAssistant, setup_integration, sim) -> None:
    hub = setup_integration.runtime_data
    g = _sender(hub)
    assert await sender.change_assignment(hub, g, sender.assignment(g), {2: sender.REPORT}) is False
    assert not sim.sent("wake")  # nothing on the transmitter
