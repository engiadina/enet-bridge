"""Further pairing and removal paths (pair.py): channel variants read from the device, a sensor that has to report
itself, devices that do not take over domain or address, what a removal affects, removing a transmitter."""
from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant

from custom_components.enet_bridge import pair
from custom_components.enet_bridge.bridge import BridgeError

from .bridge_sim import BridgeSim, Device

NEW_SN = "000a00000010"
DA4R = "ffff52102245"  # 4-gang DIN-rail dimmer: channel 2 can be switched off by a device parameter
BS1BP = "ffff52164345"  # motion detector
SA1M = "ffff52113245"
DOMAIN_ID = "000a12345678"


class _NoDomain(Device):
    def receive(self, f: bytes) -> list[bytes]:
        if (f[16] & 3) << 8 | f[17] == 0x3EE:
            return []  # ignores the domain
        return super().receive(f)


class _NoAddress(Device):
    def receive(self, f: bytes) -> list[bytes]:
        if (f[16] & 3) << 8 | f[17] == 0x3DE:
            return []  # ignores the address
        return super().receive(f)


def _device(hub, sn: str) -> dict:
    return next(g for g in hub.installation["geraete"] if g["sn"] == sn)


async def test_channel_variant_read_from_the_device(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    ia = pair._free_ia(hub)
    sim.values[(ia, 8, 58, 1)] = "01"  # channel 2: disabled
    sim.devices.append(Device(NEW_SN, DA4R))
    g = await pair.add(hub, "DIN dimmer", room="Basement")
    assert g["typ"] == "DVT_DA4R" and g["raum"] == "Basement"
    assert 2 not in [k["nr"] for k in g["kanaele"]]


async def test_channel_variant_unreadable(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    ia = pair._free_ia(hub)
    sim.nack[ia] = 1
    assert await pair._channel_variants(hub, "DVT_DA4R", ia) == {}


async def test_sensor_reports_itself(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    sim.devices.append(Device(NEW_SN, BS1BP))
    writes = len(sim.sent("prop_write"))
    g = await pair.add(hub, "Hall motion")
    assert g["rolle"] in ("sensor", "aktor") and hub.collects(g)
    assert len(sim.sent("prop_write")) > writes  # acknowledgement mode set: reports without a link


async def test_sensor_report_mode_not_written(hass: HomeAssistant, setup_integration, sim: BridgeSim,
                                              caplog: pytest.LogCaptureFixture) -> None:
    hub = setup_integration.runtime_data
    g = {"name": "Motion", "ia": "0.0.40", "sn": NEW_SN, "typ": "DVT_BS1BP"}
    sim.nack["0.0.40"] = 1
    await pair._report_itself(hub, g)
    assert "not set" in caplog.text


@pytest.mark.parametrize(("cls", "text"), [(_NoDomain, "domain|Domäne"), (_NoAddress, "address|Adresse")])
async def test_device_does_not_take_over(hass: HomeAssistant, setup_integration, sim: BridgeSim, cls, text) -> None:
    hub = setup_integration.runtime_data
    sim.devices.append(cls(NEW_SN, SA1M))
    with pytest.raises(BridgeError, match=f"(?i){text}"):
        await pair.pair(hub)
    assert all(g["sn"] != NEW_SN for g in hub.installation["geraete"])


async def test_impact_of_a_removal(hass: HomeAssistant, setup_integration) -> None:
    hub = setup_integration.runtime_data
    kitchen, sender = _device(hub, "000a00000004"), _device(hub, "000a00000009")
    sender.setdefault("tasten", [{"nr": 1, "art": "wippe"}])[0]["ziele"] = [{"ia": "0.0.4", "ch": 1},
                                                                           {"ia": "9.9.9", "ch": 1}]
    sender["zentral"] = [{"ia": "0.0.4", "ch": 1}]
    hub.installation["esp"] = {"szenen": {"All off": [{"ia": "0.0.4", "handle": 2, "wert": "00"}]},
                               "server_tasten": [{"sender": sender["sn"], "ga": 7, "szene": "All off"},
                                                 {"sender": sender["sn"], "ga": 8}]}
    await hub.scenes.create("Evening", [next(k for k in hub.channels_ if k.ia == "0.0.4")])
    actuator = pair.impact(hub, kitchen)
    assert actuator["szenen"] == ["Evening"] and actuator["esp_szenen"] == ["All off"]
    assert len(actuator["verweise"]) == 2  # rocker and central function of the transmitter
    transmitter = pair.impact(hub, sender)
    assert len(transmitter["aktoren"]) == 2 and len(transmitter["tasten"]) == 2


async def test_remove_transmitter(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    sender = _device(hub, "000a00000009")
    sim.devices.append(Device.paired(sender["sn"], "ffff52130245", DOMAIN_ID, sender["ia"]))
    hub.installation["esp"] = {"server_tasten": [{"sender": sender["sn"], "ga": 7, "szene": "x"}], "szenen": {}}
    report = await pair.remove(hub, sender)
    assert report["bestaetigt"]
    assert hub.installation["esp"]["server_tasten"] == []
    assert sender["sn"] in hub.installation["entfernt"]


async def test_remove_actuator_cleans_references(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    kitchen, sender = _device(hub, "000a00000004"), _device(hub, "000a00000009")
    sender["zentral"] = [{"ia": "0.0.4", "ch": 1}]
    hub.installation["esp"] = {"szenen": {"All off": [{"ia": "0.0.4", "handle": 2, "wert": "00"}]}}
    sim.devices.append(Device.paired(kitchen["sn"], SA1M, DOMAIN_ID, "0.0.4"))
    sim._cmd_config = lambda cid, cmd: [{"re": cid, "ok": False, "err": "busy", "msg": "x"}]
    report = await pair.remove(hub, kitchen)
    assert sender["zentral"] == [] and hub.installation["esp"]["szenen"]["All off"] == []
    assert report["offen"]  # configuration not transferred


async def test_initialize_with_errors(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    g = {"name": "New", "ia": "0.0.40", "sn": NEW_SN, "typ": "DVT_SA1M",
         "kanaele": pair._type_data(hub, "DVT_SA1M")[2]}
    sim.nack["0.0.40"] = 1
    errors = await pair._initialize(hub, g, known=False)
    assert errors  # parameters and link table not reachable
    assert await pair._delete_foreign_links(hub, g)


SJAR = "ffff52118320"  # Jung 8-gang switching / 4-gang blind actuator (DIN rail), as it reports itself


def _own_objects(g: dict) -> list[tuple[int, int]]:
    return [(k["obj"], k["offset"]) for k in g["kanaele"]]


async def test_switching_mode_channels_keep_their_objects(hass: HomeAssistant, setup_integration,
                                                          sim: BridgeSim) -> None:
    """Issue #43: in switching mode, channels 5–8 have their own objects and GO offsets, not those of channel 1."""
    hub = setup_integration.runtime_data
    ia = pair._free_ia(hub)
    for k in hub.definitions["DVT_SJAR"]["kanaele"]:
        for rule in k.get("varianten", []):
            p = rule["parameter"]
            sim.values[(ia, p["obj"], p["pid"], p["start"])] = "00"  # SWITCHING_ACTUATOR
    sim.devices.append(Device(NEW_SN, SJAR))
    g = await pair.add(hub, "DIN switch")
    assert [k["nr"] for k in g["kanaele"]] == list(range(1, 9)) and {k["art"] for k in g["kanaele"]} == {"schalten"}
    objects = _own_objects(g)
    assert len(set(objects)) == 8, objects  # every channel its own group objects


async def test_dimmer_channels_keep_their_objects(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    sim.devices.append(Device(NEW_SN, DA4R))  # combination mode 0: four channels
    g = await pair.add(hub, "DIN dimmer")
    catalogue = {k["nr"]: (k["obj"], k["go_offset"]) for k in hub.definitions["DVT_DA4R"]["kanaele"]}
    assert _own_objects(g) == [catalogue[k["nr"]] for k in g["kanaele"]] and len(g["kanaele"]) == 4


SJA1 = "ffff52120245"  # blind control button 5491 (System 2000 insert)


async def test_frame_preparation_rejected(hass: HomeAssistant, setup_integration, sim: BridgeSim,
                                          caplog: pytest.LogCaptureFixture) -> None:
    """The 5491 (firmware 4.0.3) rejects obj 4 PID 0x3A: settings and travel time are written anyway (office
    2026-12-14; before, the whole parameter frame was aborted)."""
    hub = setup_integration.runtime_data
    sim.nack_props.add((4, 0x3A))
    sim.devices.append(Device(NEW_SN, SJA1))
    g = await pair.add(hub, "Blind button")
    assert g["typ"] == "DVT_SJA1"
    assert (g["ia"], 3, 79, 280) in sim.values  # travel time (MUDT)
    assert (g["ia"], 4, 0x41, 1) in sim.values  # the steps after the rejected one
    assert "travel time channel 1 not written" not in caplog.text and "obj 4" not in caplog.text
    assert not [c for c in sim.sent("prop_write") if c["ia"] == g["ia"] and c["pid"] == 0x3A]  # no repeater mode


async def test_frame_keeps_the_device_properties(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    """The parameter frame writes repeater mode, manual commissioning and acknowledgement timeout with their
    current setting, not with the factory values (a changed setting switched the repeater off again)."""
    hub = setup_integration.runtime_data
    g = _device(hub, "000a00000004")  # DVT_SA1M
    props = {x["id"]: pair.Param(x) for x in hub.definitions["DVT_SA1M"]["geraet"]}
    hub.params.values_[g["sn"]] = {props["REPEATER_MODE_ENABLE"].key: "01", props["SUMSTATE_MAX_TIMEOUT"].key: "05",
                                   props["LEARN_MODE_ENABLE"].key: "01"}
    await hub.params.write_raw(g["ia"], hub.device_obj(g), 3, 2, b"\x01")
    written = {c["pid"]: c["data"] for c in sim.sent("prop_write") if c["ia"] == g["ia"] and c["pid"] in (0x3A, 0x41, 0x42)}
    assert written == {0x3A: "01", 0x41: "01", 0x42: "05"}




async def test_frame_preparation_other_errors_abort(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    sim.silent.add("0.0.4")
    with pytest.raises(BridgeError):
        await hub.params._pw_optional("0.0.4", 4, 0x3A, b"\x00")


def test_installations_paired_before_are_corrected() -> None:
    """Channels as stored by 0.16.13 (diagnostics of issue #43) get their objects back from the catalogue."""
    from .conftest import DEFINITIONS

    broken = [{"nr": n, "art": "schalten", "kanaltyp": "CT_1F05", "obj": o, "offset": off}
              for n, o, off in ((1, 3, 0), (2, 4, 21), (3, 5, 42), (4, 6, 63),
                                (5, 0, 0), (6, 0, 0), (7, 0, 0), (8, 0, 0))]
    dimmer = [{"nr": 1, "art": "dimmen", "kanaltyp": "CT_1F02", "obj": 3, "offset": 0}] + \
        [{"nr": n, "art": "dimmen", "kanaltyp": "CT_1F02", "obj": 0, "offset": 0} for n in (2, 3, 4)]
    installation = {"geraete": [{"name": "Rail 8", "typ": "DVT_SJAR", "kanaele": broken},
                                {"name": "Rail dimmer", "typ": "DVT_DA4R", "kanaele": dimmer},
                                {"name": "Unknown", "typ": "DVT_NONE", "kanaele": [{"nr": 1, "obj": 0, "offset": 0}]}]}
    fixed = pair.fix_variant_channels(DEFINITIONS, installation)
    assert fixed == [f"Rail 8 K{n}" for n in (5, 6, 7, 8)] + [f"Rail dimmer K{n}" for n in (2, 3, 4)]
    assert len(set(_own_objects(installation["geraete"][0]))) == 8
    assert _own_objects(installation["geraete"][1]) == [(3, 0), (4, 26), (5, 52), (6, 78)]
    assert pair.fix_variant_channels(DEFINITIONS, installation) == []  # nothing left to do


async def test_paired_device_counts_as_checked(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    """After deleting foreign links only factory entries are left: no second complete read after the reload."""
    hub = setup_integration.runtime_data
    g = {"name": "New", "ia": "0.0.40", "sn": NEW_SN, "typ": "DVT_SA1M",
         "kanaele": pair._type_data(hub, "DVT_SA1M")[2]}
    hub.installation["geraete"].append(g)
    obj = g["kanaele"][0]["obj"]
    sim.links[("0.0.40", obj)] = {1: ["01" + NEW_SN + "0001" + "0001"]}
    assert await pair._delete_foreign_links(hub, g) == []
    assert g["links"]["geprueft"] and g["links"]["auffaellig"] == []


async def test_not_checked_when_tables_unreadable(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    g = {"name": "New", "ia": "0.0.40", "sn": NEW_SN, "typ": "DVT_SA1M",
         "kanaele": pair._type_data(hub, "DVT_SA1M")[2]}
    assert await pair._delete_foreign_links(hub, g)  # no link table in the simulator: not readable
    assert "links" not in g


async def test_slow_device_skips_foreign_links(hass: HomeAssistant, setup_integration, sim: BridgeSim,
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    """DIN-rail actuator behind a receiver module (2–3 s per link entry): pairing does not read all tables."""
    from custom_components.enet_bridge import check
    monkeypatch.setattr(check, "SLOW_ENTRY_S", -1)  # every answer counts as slow
    hub = setup_integration.runtime_data
    g = {"name": "New", "ia": "0.0.40", "sn": NEW_SN, "typ": "DVT_SA1M",
         "kanaele": pair._type_data(hub, "DVT_SA1M")[2]}
    obj = g["kanaele"][0]["obj"]
    sim.links[("0.0.40", obj)] = {1: ["01" + NEW_SN + "0001" + "0001"]}
    assert await pair._delete_foreign_links(hub, g) == []
    assert g["langsam"] is True and "links" not in g
    assert len([c for c in sim.sent("fp_read") if c["ia"] == "0.0.40"]) == 1


async def test_din_rail_pairing_saves_answers(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    """DIN-rail actuator (behind a receiver module, 1 % transmit time): no link tables, settings not read back."""
    hub = setup_integration.runtime_data
    sim.devices.append(Device(NEW_SN, DA4R))
    g = await pair.add(hub, "DIN dimmer")
    assert hub.din_rail(g) and g["langsam"] is True and "links" not in g
    assert not [c for c in sim.sent("fp_read") if c["ia"] == g["ia"] and c.get("pid") == 63]
    written = {(c["obj"], c["start"]) for c in sim.sent("prop_write") if c["ia"] == g["ia"] and c["pid"] == 79}
    read_back = {(c["obj"], c["start"]) for c in sim.sent("prop_read") if c["ia"] == g["ia"] and c["pid"] == 79}
    assert written and not (written & read_back)
    assert hub.params.values_[NEW_SN]  # cache filled from the written values


async def test_frame_reads_missing_properties(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    """A device property not in the cache is read from the device first; if that fails it stays out of the frame –
    no factory value that would switch a configured repeater off (HACS review)."""
    hub = setup_integration.runtime_data
    g = _device(hub, "000a00000004")  # DVT_SA1M
    props = {x["id"]: pair.Param(x) for x in hub.definitions["DVT_SA1M"]["geraet"]}
    rep = props["REPEATER_MODE_ENABLE"]
    hub.params.values_[g["sn"]] = {props["SUMSTATE_MAX_TIMEOUT"].key: "05", props["LEARN_MODE_ENABLE"].key: "01"}
    sim.values[(g["ia"], rep.d["obj"], rep.d["pid"], rep.d["start"])] = "01"  # repeater on in the device
    await hub.params.write_raw(g["ia"], hub.device_obj(g), 3, 2, b"\x01")
    written = {c["pid"]: c["data"] for c in sim.sent("prop_write") if c["ia"] == g["ia"] and c["pid"] == 0x3A}
    assert written == {0x3A: "01"} and hub.params.values_[g["sn"]][rep.key] == "01"


async def test_frame_leaves_out_unreadable_properties(hass: HomeAssistant, setup_integration, sim: BridgeSim,
                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    hub = setup_integration.runtime_data
    g = _device(hub, "000a00000004")
    hub.params.values_[g["sn"]] = {}
    real = hub.bridge.request

    async def request(cmd, **fields):
        if cmd == "prop_read" and fields.get("obj") == 4 and fields.get("pid") in (0x3A, 0x41, 0x42):
            raise BridgeError("timeout", "no answer")
        return await real(cmd, **fields)

    monkeypatch.setattr(hub.bridge, "request", request)
    await hub.params.write_raw(g["ia"], hub.device_obj(g), 3, 2, b"\x01")
    assert not [c for c in sim.sent("prop_write") if c["ia"] == g["ia"] and c["pid"] in (0x3A, 0x41, 0x42)]
