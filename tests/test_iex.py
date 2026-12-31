"""Reading an eNet Server project export (iex.py) – from a synthetic export (iex_builder.py), never a real one."""
from __future__ import annotations

from pathlib import Path

import pytest

from custom_components.enet_bridge import iex

from .iex_builder import Export, refs, value

P = iex.PKG
META, DEVICE, GROUP, CHANNEL = iex.REC_META, iex.REC_DEVICE, iex.REC_GROUP, iex.REC_CHANNEL
VALUE, FUNC, BOX, SCENE = iex.REC_VALUE + ".rec", iex.REC_FUNC + ".rec", iex.REC_BOX_FUNC, iex.REC_SCENE
CONJ, TERM, OP = iex.REC_CONJ + "Conjunction.rec", iex.REC_CONJ + "Term.rec", iex.REC_CONJ + "TermOperand.rec"
BOXCH, BOXCH2, BOXCH3 = 0x77 << 32 | 1, 0x77 << 32 | 2, 0x77 << 32 | 3


def _export(links: bool = True, actions: bool = True, strings: bool = True, jung: bool = False) -> Export:
    """jung: what an export of a Jung eNet Server (firmware 2.4.4) contained in addition (issue #85)."""
    e = Export()
    for name in (META, DEVICE, GROUP, CHANNEL, VALUE, FUNC, BOX, SCENE, CONJ, TERM, OP, iex.REC_ACTION):
        e.table_id(name)  # fixed table IDs, so references can be written before their table
    r = e.ref
    e.add(iex.REC_SERVER, {"address": "i32", "domain": "i64", "serialNumber": "i64", "networkKeyEncrypted": "i64"},
          [{"address": 7 << 12 | 15 << 8 | 255, "domain": 0x000A12345678, "serialNumber": 0x000A00000001,
            "networkKeyEncrypted": 0 if jung else None}])  # 0 = no key as well
    e.add(META, {"address": "i32", "deviceTypeID": "str", "serialNumber": "i64"}, [
        {"address": 4, "deviceTypeID": "DVT_DA1M", "serialNumber": 0x000A00000004},
        {"address": 9, "deviceTypeID": "DVT_WS3BG", "serialNumber": 0x000A00000009},
        {"address": None, "deviceTypeID": "DVT_SA1M", "serialNumber": 0x000A0000000F},  # placeholder
        {"address": 33, "deviceTypeID": "DVT_NEW", "serialNumber": 0x000A00000021},
        {"address": 44, "deviceTypeID": "DVT_SA1M", "serialNumber": None},  # address without serial number
        {"address": 21, "deviceTypeID": "DVT_DA1M", "serialNumber": 0x000A00000004}])  # old entry of device 0.0.4
    if strings:
        e.add(iex.REC_STRING, {"string": "str"}, [{"string": "FFFFFFFF"}, {"string": "C0FFEE01"}])
    software = e.collection(r(iex.REC_STRING, 0), r(iex.REC_STRING, 1)) if strings else None
    dev = {"metaData": "i64", "installationArea": "str", "locationUID": "i64", "softwareVersions": "i64",
           "applicationReleaseVersion": "str", "applicationRunState": "i32"}
    e.add(DEVICE, dev, [
        {"metaData": r(META, 0), "installationArea": "Kitchen light", "locationUID": 7, "softwareVersions": software,
         "applicationReleaseVersion": "1.2", "applicationRunState": 1},
        {"metaData": r(META, 1), "locationUID": 8},
        {"metaData": r(META, 2)},
        {"metaData": r(META, 3), "installationArea": "Hall motion"},
        {"metaData": r(META, 0), "_valid": False}]
        + ([{"metaData": r(META, 4), "applicationRunState": 1}, {"metaData": r(META, 5), "applicationRunState": 4}]
           if jung else []))
    e.add(GROUP, {"device": "i64"}, [{"device": r(DEVICE, 0)}, {"device": r(DEVICE, 1)}, {"device": r(DEVICE, 3)}])
    ch = {"parent": "i64", "channelType": "short", "number": "i32", "groupObjectNumberOffset": "i32",
          "interfaceObjectIndex": "i32"}
    e.add(CHANNEL, ch, [
        {"parent": r(GROUP, 0), "channelType": "CT_1F02", "number": 1, "groupObjectNumberOffset": 0,
         "interfaceObjectIndex": 3},
        {"parent": r(GROUP, 1), "channelType": "CT_1F11", "number": 1, "groupObjectNumberOffset": 0,
         "interfaceObjectIndex": 1},
        {"parent": r(GROUP, 1), "channelType": "CT_1F13", "number": 2, "groupObjectNumberOffset": 4,
         "interfaceObjectIndex": 2},
        {"parent": r(GROUP, 1), "channelType": "CT_1F15", "number": 9, "groupObjectNumberOffset": 40,
         "interfaceObjectIndex": 9},  # central channel: not a key
        {"parent": r(GROUP, 2), "channelType": "CT_1F1B", "number": 1, "groupObjectNumberOffset": 0,
         "interfaceObjectIndex": 1},
        {"parent": None, "channelType": "CT_1F01", "number": 1},
        {"parent": r(GROUP, 0), "channelType": "CT_1F01", "number": 5, "_valid": False}])
    e.add(iex.REC_LOCATION, {"uID": "i64", "name": "str", "locationType": "i32"},
          [{"uID": 7, "name": "Kitchen", "locationType": 3}, {"uID": 8, "name": "Ground floor", "locationType": 2}])
    e.add(VALUE, {"valueType": "short", "value": "i32", "parent": "i64"}, [
        {"valueType": "VT_SCENE_NUMBER", "value": 0},
        {"valueType": "VT_PERCENT", "value": 1},
        {"valueType": "VT_BOOL", "value": 2, "parent": r(FUNC, 6)},  # trigger: key 2 of the transmitter
        {"valueType": "VT_BOOL", "value": 2},
        {"valueType": "VT_BOOL", "value": 2, "parent": 0x55 << 32 | 1}])
    e.add_blb(iex.REC_VALUE + ".blb", [value("VT_SCENE_NUMBER:5"), value("VT_PERCENT:50"), value("VT_BOOL:true")])
    e.add(BOX, {"functionType": "short", "deviceChannel": "i64", "sendGroupAddress": "i32"}, [
        {"functionType": "IBOX_INScS.SC", "deviceChannel": BOXCH, "sendGroupAddress": 0x0A01},
        {"functionType": "IBOX_INScS.SSGET", "deviceChannel": BOXCH, "sendGroupAddress": 0x0A02},
        {"functionType": "IBOX_INScS.SSGO", "deviceChannel": BOXCH2, "sendGroupAddress": 0x0B05},
        {"functionType": "IBOX_INScS.SC", "deviceChannel": BOXCH3, "sendGroupAddress": 0x0C01}])
    fn = {"functionType": "short", "deviceChannel": "i64", "sendGroupAddress": "i32", "currentLinks": "i32"}
    e.add(FUNC, fn, [
        {"functionType": "FT_INDA.SSGI", "deviceChannel": r(CHANNEL, 0), "sendGroupAddress": 1 * 256 + 0 + 22},
        {"functionType": "FT_INDA.SC", "deviceChannel": r(CHANNEL, 0), "currentLinks": 0},
        {"functionType": "FT_INDA.GBR", "deviceChannel": r(CHANNEL, 0), "currentLinks": 1},
        {"functionType": "FT_INDA.ASC", "deviceChannel": r(CHANNEL, 0)},
        {"functionType": "FT_INWS.GBR", "deviceChannel": r(CHANNEL, 1)},
        {"functionType": "FT_INScS.SSGI", "deviceChannel": r(CHANNEL, 2), "currentLinks": 2},
        {"functionType": "FT_INScS.SC", "deviceChannel": r(CHANNEL, 2)},
        {"functionType": "FT_INAOOS.SSGI", "deviceChannel": r(CHANNEL, 3), "currentLinks": 3},
        {"functionType": "FT_INDA.XYZ", "deviceChannel": r(CHANNEL, 0)},
        {"functionType": "FT_INDA.SC", "deviceChannel": r(CHANNEL, 0), "currentLinks": 0, "_valid": False}])
    e.add_blb(iex.REC_FUNC + ".blb", [refs(r(BOX, 0)), refs(r(FUNC, 4)), refs(r(BOX, 2)), refs(r(FUNC, 0))])
    e.add(SCENE, {"name": "str", "values": "i64", "boxDeviceSceneChannel": "i64"}, [
        {"name": "[libenet:01]Evening", "values": e.collection(r(VALUE, 0)), "boxDeviceSceneChannel": BOXCH},
        {"name": "~LocSceneLightsOn_Kitchen", "values": e.collection(r(VALUE, 1)), "boxDeviceSceneChannel": BOXCH},
        {"name": "~LocSceneBlindsOff_Kitchen", "values": e.collection(r(VALUE, 0)), "boxDeviceSceneChannel": BOXCH3},
        {"name": "Empty", "values": None}])
    if links:
        e.add(CONJ, {"name": "str", "term": "i64", "trueActions": "i32"}, [
            {"name": "Key evening", "term": r(TERM, 0), "trueActions": 0},
            {"name": "Key evening", "term": r(TERM, 0), "trueActions": 1},  # same name: gets a mark
            {"name": "App only", "term": r(TERM, 1), "trueActions": 1},
            {"name": "Broken", "term": None, "trueActions": 1}])
        e.add_blb(iex.REC_CONJ + "Conjunction.blb", [
            refs(r(SCENE, 0), r(iex.REC_ACTION, 0), r(iex.REC_ACTION, 1), 0x55 << 32 | 1), refs(r(SCENE, 0))])
        e.add(TERM, {"termOperands": "i64"}, [{"termOperands": e.collection(r(OP, 0))},
                                              {"termOperands": e.collection(r(OP, 1), r(OP, 2))}])
        e.add(OP, {"inputValue": "i64"}, [{"inputValue": r(VALUE, 2)}, {"inputValue": r(VALUE, 3)},
                                          {"inputValue": r(VALUE, 4)}])
        if actions:
            e.add(iex.REC_ACTION, {"function": "i64", "values": "i64"}, [
                {"function": r(FUNC, 3), "values": e.collection(r(VALUE, 1))},
                {"function": r(FUNC, 8), "values": e.collection(r(VALUE, 1))}])
    return e


@pytest.fixture
def export_path(tmp_path: Path):
    def make(**kwargs) -> Path:
        path = tmp_path / "Installation.iex"
        _export(**kwargs).write(path)
        return path
    return make


def test_jung_export(export_path) -> None:
    """Jung eNet Server: key field 0 instead of null, an address without serial number, an old duplicate entry."""
    installation = iex.read_iex(export_path(jung=True))
    assert installation["server"]["verschluesselt"] is False
    assert [g["ia"] for g in installation["geraete"]] == ["0.0.4", "0.0.9", "0.0.33"]


def test_server_and_devices(export_path) -> None:
    installation = iex.read_iex(export_path())
    assert installation["server"] == {"ia": "7.15.255", "domain": "000a12345678", "sn": "000a00000001",
                                      "verschluesselt": False}
    dimmer, transmitter, motion = installation["geraete"]  # sorted by address, placeholder and invalid left out
    assert dimmer["ia"] == "0.0.4" and dimmer["sn"] == "000a00000004" and dimmer["rolle"] == "aktor"
    assert dimmer["name"] == "Kitchen light" and dimmer["raum"] == "Kitchen"
    assert dimmer["kanaele"] == [{"nr": 1, "art": "dimmen", "offset": 0, "obj": 3, "kanaltyp": "CT_1F02"}]
    assert dimmer["ga_basis"] == 1  # from the sum status GA
    assert dimmer["firmware"] == {"kennung": "C0FFEE01", "anwendung": "1.2"}
    assert transmitter["name"] == "DVT_WS3BG" and transmitter["rolle"] == "sender" and "raum" not in transmitter
    rocker, key = transmitter["tasten"]
    assert rocker["art"] == "wippe" and rocker["ziele"] == [{"ia": "0.0.4", "ch": 1}]
    assert key["art"] == "taste" and key["antwort_ga"] == 0x0B05
    assert transmitter["zentral"] == [{"ia": "0.0.4", "ch": 1}]
    assert motion["rolle"] == "sensor" and motion["kanaele"][0]["art"] == "bewegung"


def test_scenes(export_path) -> None:
    scenes = iex.read_iex(export_path())["szenen"]
    assert scenes == [{"name": "Evening", "art": "eigen", "nr": 5, "ga": 0x0A01, "ga_status": 0x0A02,
                       "mitglieder": [{"ia": "0.0.4", "ch": 1}]}]


def test_links_become_bridge_scenes(export_path) -> None:
    esp = iex.read_iex(export_path())["esp"]
    assert esp["szenen"]["Key evening"] == [{"ia": "0.0.0", "handle": 0x0A01, "wert": "05"},
                                           {"ia": "0.0.4", "handle": 4, "wert": "7f"}]  # 50 % brightness
    assert esp["szenen"]["Key evening'"] == [{"ia": "0.0.0", "handle": 0x0A01, "wert": "05"}]
    assert "App only" not in esp["szenen"]  # no key as trigger
    assert [(t["sender"], t["ga"], t["szene"]) for t in esp["server_tasten"]] == [
        ("000a00000009", 10, "Key evening"), ("000a00000009", 10, "Key evening'")]
    assert len(esp["nicht_uebernommen"]) == 2  # unknown function and unknown action


def test_export_without_links_actions_or_strings(export_path) -> None:
    assert iex.read_iex(export_path(links=False))["esp"] == {}
    esp = iex.read_iex(export_path(actions=False, strings=False))["esp"]
    assert esp["szenen"]["Key evening"] == [{"ia": "0.0.0", "handle": 0x0A01, "wert": "05"}]
    assert iex.read_iex(export_path(strings=False))["geraete"][0]["firmware"] == {"anwendung": "1.2"}


def test_helpers() -> None:
    assert iex.product_ident("ffff52103222") == "521032" and iex.product_ident("5210324506") == "521032"
    assert iex.scene_name("~LocSceneLightsOff_Hall") == ("Hall: Licht aus", "raum")
    assert iex.scene_name("Plain") == ("Plain", "eigen")
