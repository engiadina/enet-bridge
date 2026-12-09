"""Download diagnostics (anonymised) and the repair dialogs of the installation check."""
from __future__ import annotations

import json

from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from custom_components.enet_bridge import repairs
from custom_components.enet_bridge.const import DOMAIN
from custom_components.enet_bridge.diagnostics import async_get_config_entry_diagnostics

from .bridge_sim import BridgeSim, Device
from .conftest import wait_synced

KITCHEN_SN = "000a00000004"


async def test_diagnostics_are_anonymised(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    entry = setup_integration
    hub = entry.runtime_data
    hub.unknown_devices["000a0000beef"] = {"produkt": "ffff99999901"}
    data = await async_get_config_entry_diagnostics(hass, entry)
    text = json.dumps(data, ensure_ascii=False)
    for secret in ("000a12345678", "000a87654321", KITCHEN_SN, "000a0000beef", "Kitchen", "Wall switch"):
        assert secret not in text, secret
    assert data["rauschen"]["grundrauschen"] == -105.0  # noise measurement of the bridge
    assert data["bridge"]["verbunden"] and data["bridge_verlauf"]
    assert len(data["anlage"]["geraete"]) == 5


async def test_diagnostics_without_bridge(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    sim._cmd_diag = lambda cid, cmd: [{"re": cid, "ok": False, "err": "no_radio", "msg": "x"}]
    data = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert "fehler" in data["rauschen"]
    await hass.async_add_executor_job(hub.bridge.release)
    hub.bridge.connected = False
    data = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert data["rauschen"] is None
    hub.bridge.reconnect()


async def _flow(hass: HomeAssistant, issue_id: str, data: dict):
    flow = await repairs.async_create_fix_flow(hass, issue_id, data)
    flow.hass, flow.flow_id, flow.handler = hass, "test", DOMAIN
    return flow


async def test_not_answering_query_again(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    entry = setup_integration
    issue_id = f"antwortet_nicht_{KITCHEN_SN}"
    ir.async_create_issue(hass, DOMAIN, issue_id, is_fixable=True, severity=ir.IssueSeverity.WARNING,
                          translation_key="antwortet_nicht", data={"entry_id": entry.entry_id, "sn": KITCHEN_SN})
    flow = await _flow(hass, issue_id, {"entry_id": entry.entry_id, "sn": KITCHEN_SN})
    menu = await flow.async_step_init()
    assert menu["menu_options"] == ["erneut", "entfernen"]
    assert menu["description_placeholders"] == {"name": "Kitchen", "ia": "0.0.4", "sn": KITCHEN_SN}
    sim.nack["0.0.4"] = 1
    assert (await flow.async_step_erneut())["reason"] == "antwortet_weiter_nicht"
    del sim.nack["0.0.4"]
    assert (await flow.async_step_erneut())["type"] == "create_entry"
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


async def test_not_answering_remove(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    entry = setup_integration
    sim.devices.append(Device.paired(KITCHEN_SN, "ffff52113245", "000a12345678", "0.0.4"))
    flow = await _flow(hass, f"antwortet_nicht_{KITCHEN_SN}", {"entry_id": entry.entry_id, "sn": KITCHEN_SN})
    await flow.async_step_init()
    assert (await flow.async_step_entfernen())["step_id"] == "entfernen"
    hellos = len(sim.sent("hello"))
    assert (await flow.async_step_entfernen({}))["type"] == "create_entry"
    await wait_synced(hass, entry, sim, count=hellos + 1)
    assert all(g["sn"] != KITCHEN_SN for g in entry.runtime_data.installation["geraete"])


async def test_device_gone_meanwhile(hass: HomeAssistant, setup_integration) -> None:
    data = {"entry_id": setup_integration.entry_id, "sn": "000a0000dead"}
    for issue_id in ("antwortet_nicht_000a0000dead", "links_auffaellig_000a0000dead"):
        assert (await (await _flow(hass, issue_id, data)).async_step_init())["reason"] == "erledigt"


async def test_suspicious_links_remove_and_keep(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    entry = setup_integration
    hub = entry.runtime_data
    g = next(g for g in hub.installation["geraete"] if g["sn"] == KITCHEN_SN)
    kitchen = next(k for k in hub.channels_ if k.ia == "0.0.4")
    own = (bytes([1]) + bytes.fromhex(KITCHEN_SN) + bytes([0, 1, 0, 1])).hex()
    foreign = (bytes([0]) + bytes.fromhex("000affffffff") + bytes([0, 0x20, 0, 1])).hex()
    sim.links[("0.0.4", kitchen.obj)] = {1: [own, foreign]}
    await hub.check.read_device_links(g)
    data = {"entry_id": entry.entry_id, "sn": KITCHEN_SN}

    flow = await _flow(hass, hub.check._id("links_auffaellig", KITCHEN_SN), data)
    menu = await flow.async_step_init()
    assert menu["menu_options"] == ["entfernen", "behalten"]
    placeholders = menu["description_placeholders"]
    assert placeholders["name"] == "Kitchen" and placeholders["eintraege"].startswith("- ")  # the entries are shown
    assert (await flow.async_step_behalten())["step_id"] == "behalten"
    assert (await flow.async_step_behalten({}))["type"] == "create_entry"
    assert g.get("links_behalten")  # kept: not reported again

    g.pop("links_behalten")
    await hub.check.read_device_links(g)
    flow = await _flow(hass, f"links_auffaellig_{KITCHEN_SN}", data)
    await flow.async_step_init()
    assert (await flow.async_step_entfernen())["step_id"] == "entfernen"
    links = len(sim.sent("fp_cmd"))
    assert (await flow.async_step_entfernen({}))["type"] == "create_entry"
    deleted = sim.sent("fp_cmd")[links:]
    assert len(deleted) == 1 and deleted[0]["data"].startswith("02") and "000affffffff" in deleted[0]["data"]


async def test_suspicious_links_not_removed(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    entry = setup_integration
    hub = entry.runtime_data
    g = next(g for g in hub.installation["geraete"] if g["sn"] == KITCHEN_SN)
    kitchen = next(k for k in hub.channels_ if k.ia == "0.0.4")
    own = (bytes([1]) + bytes.fromhex(KITCHEN_SN) + bytes([0, 1, 0, 1])).hex()
    foreign = (bytes([0]) + bytes.fromhex("000affffffff") + bytes([0, 0x20, 0, 1])).hex()
    sim.links[("0.0.4", kitchen.obj)] = {1: [own, foreign]}
    await hub.check.read_device_links(g)
    sim.nack["0.0.4"] = 1
    flow = await _flow(hass, f"links_auffaellig_{KITCHEN_SN}", {"entry_id": entry.entry_id, "sn": KITCHEN_SN})
    await flow.async_step_init()
    assert (await flow.async_step_entfernen({}))["reason"] == "nicht_entfernt"


async def test_missing_links_repair(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    entry = setup_integration
    flow = await _flow(hass, "links_fehlen", {"entry_id": entry.entry_id})
    form = await flow.async_step_init()
    assert form["step_id"] == "init" and set(form["description_placeholders"]) == {"kanaele", "szenen"}
    assert (await flow.async_step_init({}))["type"] == "create_entry"  # nothing missing: done
    flow = await _flow(hass, "links_fehlen", {"entry_id": "gone"})
    assert (await flow.async_step_init({}))["reason"] == "erledigt"
