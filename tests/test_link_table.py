"""Link tables of the actuators: evaluation (pure logic) and reading them with the action verknuepfungen_lesen."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir

from custom_components.enet_bridge import link_table as lt
from custom_components.enet_bridge.const import DOMAIN

from .bridge_sim import BridgeSim
from .conftest import make_installation

SERVER_SN = "000a87654321"
SENDER_SN = "000a00000009"
FOREIGN_SN = "000affffffff"


def entry_hex(typ: int, sn: str, ga: int, go: int) -> str:
    return (bytes([typ]) + bytes.fromhex(sn) + ga.to_bytes(2, "big") + go.to_bytes(2, "big")).hex()


@pytest.fixture
def installation() -> dict:
    inst = make_installation()
    sender = next(g for g in inst["geraete"] if g["sn"] == SENDER_SN)
    rocker = next(t for t in sender["tasten"] if t["art"] == "wippe")
    rocker["ziele"] = [{"ia": "0.0.4", "ch": 1}]
    return inst


SCENE = {"name": "Evening", "ga": 0x0110, "ga_status": 0x0111, "mitglieder": ["0.0.4/1"]}


@pytest.mark.parametrize(
    ("link", "kind", "detail"),
    [
        (lt.Link(1, "000a00000004", 0, 1), "werk", {}),
        (lt.Link(0, SERVER_SN, 0x0110, 6), "szene", {"szene": "Evening"}),
        (lt.Link(0, SERVER_SN, 0x0111, 19), "szene", {"szene": "Evening"}),
        (lt.Link(0, SERVER_SN, 0x0200, 6), "alt", {"grund": "keine_szene"}),
        (lt.Link(0, FOREIGN_SN, 0x0010, 1), "fremd", {"grund": "fremd"}),
        (lt.Link(0, "000a00000005", 0x0010, 1), "geraet", {}),
    ],
)
def test_evaluate(installation: dict, link: lt.Link, kind: str, detail: dict) -> None:
    art, info = lt.evaluate(installation, [SCENE], "0.0.4/1", link)
    assert art == kind
    assert detail.items() <= info.items()


def test_scene_link_in_a_channel_that_is_no_member(installation: dict) -> None:
    art, info = lt.evaluate(installation, [SimpleNamespace(**SCENE)], "0.0.5/1", lt.Link(0, SERVER_SN, 0x0110, 6))
    assert (art, info["grund"]) == ("alt", "szene_ohne_kanal")


def test_rocker_links(installation: dict) -> None:
    sender = next(g for g in installation["geraete"] if g["sn"] == SENDER_SN)
    offset = next(t["offset"] for t in sender["tasten"] if t["art"] == "wippe")
    ok = lt.evaluate(installation, [], "0.0.4/1", lt.Link(0, SENDER_SN, offset + 2, 1))
    assert ok == ("wippe", {"sender": "Wall switch", "wippe": 1})
    assert lt.evaluate(installation, [], "0.0.5/1", lt.Link(0, SENDER_SN, offset + 2, 1))[1]["grund"] == \
        "wippe_ohne_kanal"
    assert lt.evaluate(installation, [], "0.0.4/1", lt.Link(0, SENDER_SN, 48 + 3 * 4 + 2, 1))[1]["grund"] == \
        "keine_wippe"
    assert lt.evaluate(installation, [], "0.0.4/1", lt.Link(0, SENDER_SN, 0x07, 6))[1]["grund"] == \
        "kein_wippen_link"
    del sender["tasten"][0]["ziele"]  # assignment unknown: not evaluated
    assert lt.evaluate(installation, [], "0.0.4/1", lt.Link(0, SENDER_SN, offset + 2, 1))[0] == "geraet"


def test_link_parsing_and_commands() -> None:
    link = lt.Link.off_value(bytes.fromhex(entry_hex(0, SENDER_SN, 0x0135, 19)))
    assert link == lt.Link(0, SENDER_SN, 0x0135, 19) and link.id == f"{SENDER_SN}_309_19"
    assert link.command_(2).hex() == "0200" + SENDER_SN + "01350013"
    assert lt.Link.off_value(b"\x00\x01") is None
    assert lt.channel_gos({"geraete": []}, "0.0.99/1") == (6, 19, 1)


async def test_read_links_action(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    entry = setup_integration
    hub = entry.runtime_data
    kitchen = next(k for k in hub.channels_ if k.ia == "0.0.4")
    sim.links[("0.0.4", kitchen.obj)] = {
        1: [entry_hex(1, "000a00000004", 0, 1), entry_hex(0, FOREIGN_SN, 0x0010, 1)],
        6: [entry_hex(1, "000a00000004", 0, 6)],
    }
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, "000a00000004"), entry.entry_id)
    answer = await hass.services.async_call(DOMAIN, "verknuepfungen_lesen", {"device_id": [device.id]},
                                            blocking=True, return_response=True)
    assert answer["Kitchen"]["auffaellig"] == 1
    assert answer["Kitchen"]["kanaele"][1]["werkseintraege"] == 1  # GO 2 has no entry: the table ends there
    assert answer["Kitchen"]["kanaele"][1]["verknuepfungen"][0]["art"] == "fremd"
    assert any(issue_id.startswith("links_auffaellig") for (domain, issue_id) in ir.async_get(hass).issues
               if domain == DOMAIN)

    sim.links[("0.0.4", kitchen.obj)][1].pop()  # the foreign link is gone: the repair disappears
    await hass.services.async_call(DOMAIN, "verknuepfungen_lesen", {"device_id": [device.id]},
                                   blocking=True, return_response=True)
    assert not any(issue_id.startswith("links_auffaellig") for (domain, issue_id) in ir.async_get(hass).issues
                   if domain == DOMAIN)


async def test_read_links_of_all_actuators(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    answer = await hass.services.async_call(DOMAIN, "verknuepfungen_lesen", {}, blocking=True, return_response=True)
    assert set(answer) == {"Kitchen", "Living", "Dimmer"}  # actuators with lamps; the blind has no link check
    assert all("fehler" in v for v in answer.values())  # no link tables in the simulated actuators: unreadable
