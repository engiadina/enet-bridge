"""Installation check (check.py): devices that do not answer, unknown transmitters, scene links of HA scenes that
are missing in the actuators (e.g. after a factory reset) and their repair, link tables read once per actuator."""
from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from custom_components.enet_bridge import repairs
from custom_components.enet_bridge.const import DOMAIN

from .bridge_sim import BridgeSim
from .conftest import wait_for
from .test_ha_scenes import EVENING, ha_scenes_ready  # noqa: F401 (fixture)

KITCHEN_SN = "000a00000004"


def _issue(hass: HomeAssistant, issue_id: str):
    return ir.async_get(hass).async_get_issue(DOMAIN, issue_id)


async def test_scene_links_complete(hass: HomeAssistant, ha_scenes_ready, sim: BridgeSim) -> None:  # noqa: F811
    hub = ha_scenes_ready
    await hub.check.check_links(force=True)
    assert hub.check.missing_links == {} and _issue(hass, "szenen_links_fehlen") is None
    assert hub.installation["pruefung_szenen_links"]["fehlend"] == {}
    reads = len(sim.sent("fp_read"))
    await hub.check.check_links()  # unchanged since the last complete check: nothing read
    assert len(sim.sent("fp_read")) == reads


async def test_missing_scene_links_repaired(hass: HomeAssistant, ha_scenes_ready, sim: BridgeSim) -> None:  # noqa: F811
    hub = ha_scenes_ready
    kitchen = next(k for k in hub.channels_ if k.ia == "0.0.4")
    sim.links[("0.0.4", kitchen.obj)] = {}  # factory reset: the link table is empty
    await hub.check.check_links(force=True)
    assert list(hub.check.missing_links) == ["0.0.4/1"]
    assert _issue(hass, "szenen_links_fehlen") is not None

    flow = await repairs.async_create_fix_flow(hass, "szenen_links_fehlen", {"entry_id": hub.entry_id})
    flow.hass, flow.flow_id, flow.handler = hass, "test", DOMAIN
    assert (await flow.async_step_init({}))["type"] == "create_entry"
    assert hub.check.missing_links == {} and _issue(hass, "szenen_links_fehlen") is None
    s = hub.scenes.ha_scene(EVENING["id"])
    assert any(int(e[14:18], 16) == s.ga for e in sim.links[("0.0.4", kitchen.obj)].get(kitchen.go("SC", 0), []))


async def test_unreadable_member_not_stored(hass: HomeAssistant, ha_scenes_ready, sim: BridgeSim) -> None:  # noqa: F811
    hub = ha_scenes_ready
    hub.installation.pop("pruefung_szenen_links", None)
    sim.nack["0.0.4"] = 1
    await hub.check.check_links(force=True)
    assert "pruefung_szenen_links" not in hub.installation  # incomplete: read again next time


async def test_repair_fails(hass: HomeAssistant, ha_scenes_ready, sim: BridgeSim) -> None:  # noqa: F811
    hub = ha_scenes_ready
    kitchen = next(k for k in hub.channels_ if k.ia == "0.0.4")
    sim.links[("0.0.4", kitchen.obj)] = {}
    await hub.check.check_links(force=True)
    sim.links.pop(("0.0.4", kitchen.obj))
    sim.nack["0.0.4"] = 1
    errors = await hub.check.repair_links()
    assert errors and "Kitchen" in errors[0]


async def test_restore_actuator(hass: HomeAssistant, ha_scenes_ready, sim: BridgeSim) -> None:  # noqa: F811
    hub = ha_scenes_ready
    kitchen = next(k for k in hub.channels_ if k.ia == "0.0.4")
    sim.links[("0.0.4", kitchen.obj)] = {}
    assert await hub.check.restore_actuator("0.0.4") == []
    assert sim.links[("0.0.4", kitchen.obj)]


async def test_devices_answering(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    g = next(g for g in hub.installation["geraete"] if g["sn"] == KITCHEN_SN)
    issue_id = hub.check._id("antwortet_nicht", KITCHEN_SN)
    for k in hub.channels_:
        if k.ia == "0.0.4":
            hub.state_[k.key].known = False
    hub.check.check_devices()
    issue = _issue(hass, issue_id)
    assert issue is not None and issue.is_fixable and KITCHEN_SN not in issue_id  # no plain SN in the ID
    hub.check.answers("0.0.4")
    assert _issue(hass, issue_id) is None
    hub.check.answers("9.9.9")  # unknown address: nothing
    assert g["ia"] == "0.0.4"


async def test_unknown_transmitter(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    sim.emit({"ev": "key", "sn": "000a0000f00d", "ga": 3})
    await hass.async_block_till_done()
    hub.check.unknown_sender("000a0000f00d")  # reported once
    hub.check.unknown_sender("")
    assert _issue(hass, hub.check._id("unbekannter_sender", "000a0000f00d")) is not None


async def test_dimmer_without_load(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    """Switched on, acknowledged, but the status request says off: lamp broken – until the dimmer reports on."""
    hub = setup_integration.runtime_data
    k = next(k for k in hub.channels_ if k.ia == "0.0.6")
    issue_id = hub.check._id("keine_last", f"{k.enet_device['sn']}/{k.nr}")
    poll = {"ev": "state", "ia": "0.0.6", "ch": k.nr, "on": False, "percent": 0, "source": "poll"}
    sim.emit(poll)  # off without a switch-on before: nothing
    await hass.async_block_till_done()
    assert _issue(hass, issue_id) is None
    sim.no_load.add("0.0.6")
    await hass.services.async_call("light", "turn_on", {"entity_id": "light.dimmer", "brightness": 128}, blocking=True)
    sim.emit(poll)
    await wait_for(hass, lambda: _issue(hass, issue_id) is not None, "load issue")
    assert _issue(hass, issue_id).translation_placeholders["name"] == "Dimmer"
    assert hass.states.get("light.dimmer").state == "off"
    sim.no_load.clear()
    await hass.services.async_call("light", "turn_on", {"entity_id": "light.dimmer"}, blocking=True)
    await wait_for(hass, lambda: _issue(hass, issue_id) is None, "load issue gone")
    await hass.services.async_call("light", "turn_off", {"entity_id": "light.dimmer"}, blocking=True)
    sim.emit(poll)  # off after switching off: nothing
    await hass.async_block_till_done()
    assert _issue(hass, issue_id) is None


async def test_old_issue_ids_with_serial_removed(hass: HomeAssistant, setup_integration) -> None:
    from custom_components.enet_bridge.check import Check

    ir.async_create_issue(hass, DOMAIN, f"antwortet_nicht_{KITCHEN_SN}", is_fixable=False,
                          severity=ir.IssueSeverity.WARNING, translation_key="antwortet_nicht")
    Check(setup_integration.runtime_data)
    assert _issue(hass, f"antwortet_nicht_{KITCHEN_SN}") is None


async def test_link_tables_read_once(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    kitchen = next(k for k in hub.channels_ if k.ia == "0.0.4")
    own = (bytes([1]) + bytes.fromhex(KITCHEN_SN) + bytes([0, 1, 0, 1])).hex()
    sim.links[("0.0.4", kitchen.obj)] = {1: [own]}
    for g in hub.installation["geraete"]:
        g.pop("links", None)
    await hub.check.check_links_tables()
    g = next(g for g in hub.installation["geraete"] if g["sn"] == KITCHEN_SN)
    assert g["links"]["geprueft"] and g["links"]["auffaellig"] == []
    reads = len([c for c in sim.sent("fp_read") if c["ia"] == "0.0.4"])
    await hub.check.check_links_tables()  # already read: only the stored result is reported (others: unreadable)
    assert len([c for c in sim.sent("fp_read") if c["ia"] == "0.0.4"]) == reads


async def test_scene_links_assessed_with_the_hubs_scenes(hass: HomeAssistant, setup_integration,
                                                         sim: BridgeSim) -> None:
    """Link tables are assessed against the hub's scene objects (not only installation dicts): an entry of the
    server for a scene of this channel is a scene link, one for a scene without this channel is a leftover."""
    hub = setup_integration.runtime_data
    kitchen = next(k for k in hub.channels_ if k.ia == "0.0.4")
    dimmer = next(k for k in hub.channels_ if k.ia == "0.0.6")
    mine = await hub.scenes.create("Kitchen scene", [kitchen])
    other = await hub.scenes.create("Dimmer scene", [dimmer])
    srv = hub.installation["server"]["sn"]
    go = kitchen.go("SC", 0)

    def entry(ga: int) -> str:
        return (bytes([0]) + bytes.fromhex(srv) + ga.to_bytes(2, "big") + go.to_bytes(2, "big")).hex()

    own = (bytes([1]) + bytes.fromhex(KITCHEN_SN) + bytes([0, 1, 0, 1])).hex()
    table = {n: [own] for n in range(1, go)}  # the table is read GO by GO up to the first empty one
    table[go] = [entry(mine.ga), entry(other.ga)]
    sim.links[("0.0.4", kitchen.obj)] = table
    g = next(g for g in hub.installation["geraete"] if g["sn"] == KITCHEN_SN)
    outcome = await hub.check.read_device_links(g)
    kinds = {e["ga"]: (e["art"], e.get("szene"), e.get("grund")) for e in outcome[kitchen.nr] if e["typ"] != 1}
    assert kinds[mine.ga] == ("szene", "Kitchen scene", None)
    assert kinds[other.ga] == ("alt", "Dimmer scene", "szene_ohne_kanal")
    assert len(g["links"]["auffaellig"]) == 1


async def test_background_reads_give_way_to_operations(hass: HomeAssistant, setup_integration) -> None:
    """Link checks pause after a switch command (slow DIN-rail actuators: one read takes 2–3 s)."""
    import time
    from custom_components.enet_bridge import check as check_mod
    hub = setup_integration.runtime_data
    await hub.bridge.request("switch", ia="0.0.4", ch=1, on=True)
    assert time.monotonic() - hub.bridge.last_operation < 1
    hub.bridge.last_operation = time.monotonic() - check_mod.QUIET_AFTER_OPERATION_S + 0.5
    start = time.monotonic()
    await hub.check._await_sender()
    assert time.monotonic() - start >= 0.4
    start = time.monotonic()
    await hub.check._await_sender()  # quiet period over: no wait
    assert time.monotonic() - start < 0.2


async def test_background_check_skips_slow_devices(hass: HomeAssistant, setup_integration, sim: BridgeSim,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    from custom_components.enet_bridge import check as check_mod
    hub = setup_integration.runtime_data
    for g in hub.installation["geraete"]:
        g.pop("links", None)
    monkeypatch.setattr(check_mod, "SLOW_ENTRY_S", -1)
    k = next(k for k in hub.channels_ if k.ia == "0.0.4")
    sim.links[(k.ia, k.obj)] = {1: ["01" + k.enet_device["sn"] + "0001" + "0001"]}
    sim.commands.clear()  # reads of the start-up checks
    await hub.check.check_links_tables()
    slow = [g for g in hub.installation["geraete"] if g.get("langsam")]
    assert slow and all("links" not in g for g in slow)  # stopped after the first entry, not checked
    reads = {g["ia"]: len([c for c in sim.sent("fp_read") if c["ia"] == g["ia"]]) for g in slow}
    assert set(reads.values()) == {1}
    await hub.check.check_links_tables()  # slow devices are not read again
    assert all(len([c for c in sim.sent("fp_read") if c["ia"] == ia]) == 1 for ia in reads)
