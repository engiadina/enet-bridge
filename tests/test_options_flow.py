"""Options flow (assign sender, remove device) and the "+ Add device" subentry flow, against a stand-in hub."""
from __future__ import annotations

import asyncio
from collections.abc import Generator
from dataclasses import dataclass, field
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.enet_bridge.bridge import BridgeError
from custom_components.enet_bridge.const import CONF_PORT, DOMAIN

ACTUATOR = {"sn": "0a1b2c3d4e5f", "name": "Kitchen", "ia": "0.0.4", "typ": "FM_SA", "rolle": "aktor"}
SENDER = {"sn": "1a2b3c4d5e6f", "name": "Hall switch", "ia": "0.0.9", "typ": "WS4", "rolle": "sender"}


@dataclass
class _Channel:
    key: str
    nr: int
    enet_device: dict


@dataclass
class FakeHub:
    """What the flows read from the hub."""
    installation: dict = field(default_factory=lambda: {"geraete": [dict(ACTUATOR), dict(SENDER)]})
    all_channels: list = field(default_factory=list)
    asleep: bool = False

    def __post_init__(self) -> None:
        self.all_channels = [_Channel("0.0.4/1", 1, self.installation["geraete"][0])]

    def model(self, g: dict) -> str:
        return g["typ"]

    def sleeps(self, g: dict) -> bool:
        return self.asleep


@pytest.fixture
def no_reload() -> Generator[None]:
    with patch("homeassistant.config_entries.ConfigEntries.async_schedule_reload"):
        yield


@pytest.fixture
def entry(hass: HomeAssistant, no_reload: None) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, unique_id="000a12345678", data={CONF_PORT: "/dev/bridge"})
    entry.add_to_hass(hass)
    entry.mock_state(hass, ConfigEntryState.LOADED)
    entry.runtime_data = FakeHub()
    return entry


async def _finish_progress(hass: HomeAssistant, flow_mgr, result: dict) -> dict:
    """Progress step: HA moves on by itself once the task is done (immediately with the mocks)."""
    while result["type"] in (FlowResultType.SHOW_PROGRESS, FlowResultType.SHOW_PROGRESS_DONE):
        await hass.async_block_till_done()
        result = await flow_mgr.async_configure(result["flow_id"])
    return result


# --- "+ Add device" -----------------------------------------------------------------------------------------------

FOUND = {"name": "Lamp", "ia": "0.0.12", "typ": "FM_DA", "sn": "000a00000012"}
PAIR = "custom_components.enet_bridge.config_flow.pair."

async def _add_device(hass: HomeAssistant, entry: MockConfigEntry, user_input: dict) -> dict:
    flows = hass.config_entries.subentries
    result = await flows.async_init((entry.entry_id, "geraet"), context={"source": "user"})
    assert result["type"] is FlowResultType.FORM
    result = await flows.async_configure(result["flow_id"], user_input)
    return await _finish_progress(hass, flows, result)


async def test_add_device(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    area = ar.async_get(hass).async_create("Kitchen area")
    new = {"name": "Lamp", "ia": "0.0.12", "typ": "FM_DA"}
    with patch(PAIR + "pair", AsyncMock(return_value=FOUND)) as search, \
            patch(PAIR + "finish", AsyncMock(return_value=new)) as finish:
        result = await _add_device(hass, entry, {"name": "Lamp", "raum": area.id})
    search.assert_awaited_once_with(entry.runtime_data, "Lamp")
    finish.assert_awaited_once_with(entry.runtime_data, FOUND, {"0a1b2c3d4e5f", "1a2b3c4d5e6f"}, "Kitchen area")
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "eingelernt"
    assert result["description_placeholders"] == {"name": "Lamp", "ia": "0.0.12", "typ": "FM_DA"}


async def test_add_device_without_name_and_area(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    new = {"name": "FM_DA 0.0.12", "ia": "0.0.12", "typ": "FM_DA"}
    with patch(PAIR + "pair", AsyncMock(return_value=FOUND)) as search, \
            patch(PAIR + "finish", AsyncMock(return_value=new)) as finish:
        result = await _add_device(hass, entry, {"raum": "no-such-area"})
    search.assert_awaited_once_with(entry.runtime_data, None)
    assert finish.await_args.args[3] is None
    assert result["reason"] == "eingelernt"


async def test_add_device_fails(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    with patch(PAIR + "pair", AsyncMock(side_effect=BridgeError("timeout", "no device in learning mode"))), \
            patch(PAIR + "finish", AsyncMock()) as finish:
        result = await _add_device(hass, entry, {})
    finish.assert_not_awaited()
    assert result["reason"] == "fehlgeschlagen"
    assert "no device in learning mode" in result["description_placeholders"]["fehler"]


async def test_add_device_not_loaded(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id="000a12345678", data={CONF_PORT: "/dev/bridge"})
    entry.add_to_hass(hass)  # not loaded (bridge or installation missing)
    result = await hass.config_entries.subentries.async_init((entry.entry_id, "geraet"), context={"source": "user"})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "nicht_geladen"


# --- Options: menu -------------------------------------------------------------------------------------------------

async def test_options_not_loaded(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id="000a12345678", data={CONF_PORT: "/dev/bridge"})
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "nicht_geladen"


async def _options(hass: HomeAssistant, entry: MockConfigEntry, choice: str) -> dict:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == ["sender", "entfernen"]
    return await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": choice})


# --- Options: remove a device --------------------------------------------------------------------------------------

IMPACT_NONE = {"aktoren": [], "tasten": [], "verweise": [], "esp_szenen": [], "szenen": []}
IMPACT_ALL = {"aktoren": ["Kitchen"], "tasten": ["key 1"], "verweise": ["Hall switch"], "esp_szenen": ["Evening"],
              "szenen": ["All off"]}


async def _remove(hass: HomeAssistant, entry: MockConfigEntry, sn: str, impact: dict, report: Any) -> dict:
    flows = hass.config_entries.options
    result = await _options(hass, entry, "entfernen")
    assert result["step_id"] == "entfernen"
    with patch("custom_components.enet_bridge.config_flow.pair.impact", return_value=impact):
        result = await flows.async_configure(result["flow_id"], {"geraet": sn})
        assert result["step_id"] == "bestaetigen"
        details = result["description_placeholders"]["details"]
        result = await flows.async_configure(result["flow_id"], {"verstanden": False})
        assert result["errors"] == {"verstanden": "nicht_bestaetigt"}
    remove = AsyncMock(side_effect=report) if isinstance(report, Exception) else AsyncMock(return_value=report)
    with patch("custom_components.enet_bridge.config_flow.pair.remove", remove):
        result = await flows.async_configure(result["flow_id"], {"verstanden": True})
        result = await _finish_progress(hass, flows, result)
    result["details"] = details
    return result


async def test_remove_actuator(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    reg = dr.async_get(hass)
    dev = reg.async_get_or_create(config_entry_id=entry.entry_id, identifiers={(DOMAIN, ACTUATOR["sn"])})
    channel = reg.async_get_or_create(config_entry_id=entry.entry_id, identifiers={(DOMAIN, f"{ACTUATOR['sn']}_2")})
    other = reg.async_get_or_create(config_entry_id=entry.entry_id, identifiers={(DOMAIN, SENDER["sn"])})
    entry.runtime_data.asleep = True
    result = await _remove(hass, entry, ACTUATOR["sn"], IMPACT_ALL, {"offen": []})
    assert result["reason"] == "entfernt"
    assert result["description_placeholders"]["name"] == "Kitchen"
    assert reg.async_get(dev.id) is None and reg.async_get(channel.id) is None
    assert reg.async_get(other.id) is not None
    assert "Hall switch" in result["details"] and "Evening" in result["details"] and "All off" in result["details"]


async def test_remove_sender_with_open_items(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    result = await _remove(hass, entry, SENDER["sn"], IMPACT_ALL, {"offen": ["Kitchen: link not deleted"]})
    assert result["reason"] == "entfernt_offen"
    assert result["description_placeholders"]["offen"] == "Kitchen: link not deleted"
    assert "Kitchen" in result["details"] and "key 1" in result["details"]


async def test_remove_without_consequences(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    result = await _remove(hass, entry, ACTUATOR["sn"], IMPACT_NONE, {"offen": []})
    assert result["reason"] == "entfernt"
    assert result["details"]  # "nothing else is affected"


async def test_remove_sender_without_links(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    result = await _remove(hass, entry, SENDER["sn"], IMPACT_NONE, {"offen": []})
    assert result["reason"] == "entfernt"


async def test_remove_fails(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    result = await _remove(hass, entry, ACTUATOR["sn"], IMPACT_NONE, BridgeError("timeout", "no answer"))
    assert result["reason"] == "fehlgeschlagen"
    assert "no answer" in result["description_placeholders"]["fehler"]


async def test_remove_device_gone_meanwhile(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    flows = hass.config_entries.options
    result = await _options(hass, entry, "entfernen")
    entry.runtime_data.installation["geraete"].clear()  # e.g. removed by an action at the same time
    result = await flows.async_configure(result["flow_id"], {"geraet": ACTUATOR["sn"]})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "nicht_geladen"


# --- Options: assign a sender --------------------------------------------------------------------------------------

@pytest.fixture
def sender_mocks() -> Generator[dict]:
    """sender.py with one rocker set to "rocker" (lamp) and one to "single keys"."""
    old = {1: {"art": "wippe", "ziele": [{"ia": "0.0.4", "ch": 1}], "ha_ziele": [], "antwort_ga": 5},
           2: {"art": "tasten", "tasten": {3: {"aktion": "melden"}, 4: {}}}}
    base = "custom_components.enet_bridge.config_flow.sender"
    with patch(f"{base}.assignment", return_value=old) as assignment, \
            patch(f"{base}.rocker_count", return_value=2), \
            patch(f"{base}.modes", return_value=["wippe", "tasten"]), \
            patch(f"{base}.action_options", return_value=[("melden", "Report"), ("szene:1", "Scene 1")]), \
            patch(f"{base}.key_action", return_value="melden"), \
            patch(f"{base}.needs_programming", return_value=True), \
            patch(f"{base}.change_assignment", AsyncMock(return_value=True)) as change:
        yield {"assignment": assignment, "change": change}


async def _assign(hass: HomeAssistant, entry: MockConfigEntry, kinds: dict, details: dict) -> dict:
    flows = hass.config_entries.options
    result = await _options(hass, entry, "sender")
    assert result["step_id"] == "sender"
    result = await flows.async_configure(result["flow_id"], {"geraet": SENDER["sn"]})
    assert result["step_id"] == "betriebsart"
    result = await flows.async_configure(result["flow_id"], kinds)
    assert result["step_id"] == "details"
    result = await flows.async_configure(result["flow_id"], details)
    return await _finish_progress(hass, flows, result)


async def test_assign_sender(hass: HomeAssistant, entry: MockConfigEntry, sender_mocks: dict) -> None:
    result = await _assign(hass, entry, {"wippe_1": "wippe", "wippe_2": "tasten"},
                           {"lampen_1": ["0.0.4/1"], "ha_lampen_1": ["light.garden"], "taste_3": "szene:1",
                            "taste_4": "melden"})
    assert result["reason"] == "belegt_programmiert"
    assert result["description_placeholders"] == {"name": "Hall switch"}
    _, _, assignment, actions = sender_mocks["change"].await_args.args
    assert assignment[1] == {"art": "wippe", "ziele": [{"ia": "0.0.4", "ch": 1}], "ha_ziele": ["light.garden"],
                             "antwort_ga": 5}
    assert assignment[2]["art"] == "tasten" and actions == {3: "szene:1", 4: "melden"}


async def test_assign_sender_bridge_only(hass: HomeAssistant, entry: MockConfigEntry, sender_mocks: dict) -> None:
    sender_mocks["change"].return_value = False  # only the bridge changed, no programming of the sender
    result = await _assign(hass, entry, {"wippe_1": "tasten", "wippe_2": "wippe"},
                           {"taste_1": "melden", "taste_2": "melden"})
    assert result["reason"] == "belegt"
    _, _, assignment, _ = sender_mocks["change"].await_args.args
    assert assignment[1]["art"] == "tasten"
    # rocker 2 was in use (single keys) and becomes a rocker without lamps: written empty, the old keys go
    assert assignment[2] == {"art": "wippe", "ziele": [], "ha_ziele": [], "antwort_ga": None}


async def test_assign_sender_fails(hass: HomeAssistant, entry: MockConfigEntry, sender_mocks: dict) -> None:
    sender_mocks["change"].side_effect = BridgeError("timeout", "sender did not wake up")
    result = await _assign(hass, entry, {"wippe_1": "wippe", "wippe_2": "wippe"}, {"lampen_1": []})
    assert result["reason"] == "fehlgeschlagen"
    assert "sender did not wake up" in result["description_placeholders"]["fehler"]


async def test_assign_sender_unreadable(hass: HomeAssistant, entry: MockConfigEntry, sender_mocks: dict) -> None:
    sender_mocks["assignment"].side_effect = BridgeError("format", "unknown assignment")
    flows = hass.config_entries.options
    result = await _options(hass, entry, "sender")
    result = await flows.async_configure(result["flow_id"], {"geraet": SENDER["sn"]})
    assert result["reason"] == "fehlgeschlagen"


async def test_assign_sender_none(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.runtime_data.installation["geraete"] = [dict(ACTUATOR)]
    result = await _options(hass, entry, "sender")
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "keine_sender"


async def test_assign_sender_gone_meanwhile(hass: HomeAssistant, entry: MockConfigEntry, sender_mocks: dict) -> None:
    flows = hass.config_entries.options
    result = await _options(hass, entry, "sender")
    result = await flows.async_configure(result["flow_id"], {"geraet": SENDER["sn"]})
    result = await flows.async_configure(result["flow_id"], {"wippe_1": "wippe", "wippe_2": "wippe"})
    assert result["step_id"] == "details"
    entry.runtime_data.installation["geraete"].remove(
        next(g for g in entry.runtime_data.installation["geraete"] if g["sn"] == SENDER["sn"]))
    result = await flows.async_configure(result["flow_id"], {"lampen_1": []})
    assert result["reason"] == "nicht_geladen"


async def test_assign_sender_gone_before_modes(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    flows = hass.config_entries.options
    result = await _options(hass, entry, "sender")
    entry.runtime_data.installation["geraete"] = [dict(ACTUATOR)]
    result = await flows.async_configure(result["flow_id"], {"geraet": SENDER["sn"]})
    assert result["reason"] == "nicht_geladen"


# --- Progress shown while the radio work runs ----------------------------------------------------------------------

def _waiting(value: Any) -> tuple[asyncio.Event, AsyncMock]:
    """A mock that only returns once the test sets the event – the flow shows its progress meanwhile."""
    gate = asyncio.Event()

    async def run(*args: Any) -> Any:
        await gate.wait()
        return value

    return gate, AsyncMock(side_effect=run)


async def _progress_then_done(hass: HomeAssistant, flows, result: dict, gate: asyncio.Event,
                              action: str | None) -> dict:
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    if action:
        assert result["progress_action"] == action
    result = await flows.async_configure(result["flow_id"])  # still running: progress again
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    gate.set()
    return await _finish_progress(hass, flows, result)


async def test_progress_add_device(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Two progress texts: searching, then (device found) reading its parameters."""
    gate_search, search = _waiting(FOUND)
    gate_finish, finish = _waiting(FOUND)
    flows = hass.config_entries.subentries
    with patch(PAIR + "pair", search), patch(PAIR + "finish", finish):
        result = await flows.async_init((entry.entry_id, "geraet"), context={"source": "user"})
        result = await flows.async_configure(result["flow_id"], {})
        assert result["progress_action"] == "suchen"
        gate_search.set()
        await hass.async_block_till_done()
        result = await flows.async_configure(result["flow_id"])  # HA has moved on to the second part
        result = await _progress_then_done(hass, flows, result, gate_finish, "lesen")
    assert result["reason"] == "eingelernt"


async def test_add_device_closed_while_pairing(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Closing the dialog while pairing runs stops the job and reloads: the device may already be stored."""
    gate, search = _waiting(FOUND)
    flows = hass.config_entries.subentries
    with patch(PAIR + "pair", search), \
            patch.object(hass.config_entries, "async_schedule_reload") as reload:
        result = await flows.async_init((entry.entry_id, "geraet"), context={"source": "user"})
        result = await flows.async_configure(result["flow_id"], {})
        assert result["type"] is FlowResultType.SHOW_PROGRESS
        flows.async_abort(result["flow_id"])
        await hass.async_block_till_done()
    reload.assert_called_once_with(entry.entry_id)
    assert not gate.is_set()


async def test_add_device_closed_while_reading(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    gate, finish = _waiting(FOUND)
    flows = hass.config_entries.subentries
    with patch(PAIR + "pair", AsyncMock(return_value=FOUND)), patch(PAIR + "finish", finish), \
            patch.object(hass.config_entries, "async_schedule_reload") as reload:
        result = await flows.async_init((entry.entry_id, "geraet"), context={"source": "user"})
        result = await flows.async_configure(result["flow_id"], {})
        for _ in range(5):  # the search finishes at once; not block_till_done: the second part keeps waiting
            await asyncio.sleep(0)
        while result.get("progress_action") != "lesen":
            result = await flows.async_configure(result["flow_id"])
        flows.async_abort(result["flow_id"])
        await hass.async_block_till_done()
    reload.assert_called_once_with(entry.entry_id)


async def test_add_device_closed_before_search(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    flows = hass.config_entries.subentries
    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        result = await flows.async_init((entry.entry_id, "geraet"), context={"source": "user"})
        flows.async_abort(result["flow_id"])
    reload.assert_not_called()


async def test_progress_remove(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    gate, remove = _waiting({"offen": []})
    flows = hass.config_entries.options
    result = await _options(hass, entry, "entfernen")
    with patch("custom_components.enet_bridge.config_flow.pair.impact", return_value=IMPACT_NONE), \
            patch("custom_components.enet_bridge.config_flow.pair.remove", remove):
        result = await flows.async_configure(result["flow_id"], {"geraet": ACTUATOR["sn"]})
        result = await flows.async_configure(result["flow_id"], {"verstanden": True})
        result = await _progress_then_done(hass, flows, result, gate, "laeuft")
    assert result["reason"] == "entfernt"


async def test_progress_assign_sender(hass: HomeAssistant, entry: MockConfigEntry, sender_mocks: dict) -> None:
    gate, change = _waiting(True)
    flows = hass.config_entries.options
    with patch("custom_components.enet_bridge.config_flow.sender.change_assignment", change):
        result = await _options(hass, entry, "sender")
        result = await flows.async_configure(result["flow_id"], {"geraet": SENDER["sn"]})
        result = await flows.async_configure(result["flow_id"], {"wippe_1": "wippe", "wippe_2": "wippe"})
        result = await flows.async_configure(result["flow_id"], {"lampen_1": ["0.0.4/1"]})
        result = await _progress_then_done(hass, flows, result, gate, "programmieren")
    assert result["reason"] == "belegt_programmiert"
