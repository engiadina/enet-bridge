"""The integration's actions (__init__.py) against the simulated bridge: release/reconnect, reading link tables,
creating and deleting eNet scenes, programming a transmitter, and the error answers of each."""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr

from custom_components.enet_bridge import async_remove_config_entry_device, pair, sender
from custom_components.enet_bridge.bridge import BridgeError
from custom_components.enet_bridge.const import DOMAIN

from .bridge_sim import BridgeSim
from .conftest import wait_synced, wait_for

KITCHEN_SN, SENDER_SN, LIVING_SN = "000a00000004", "000a00000009", "000a00000005"


def _device_id(hass: HomeAssistant, ident: str) -> str:
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    return dr.async_get(hass).async_get_device_by_identifier((DOMAIN, ident), entry.entry_id).id


async def _call(hass: HomeAssistant, service: str, data: dict | None = None, response: bool = False):
    return await hass.services.async_call(DOMAIN, service, data or {}, blocking=True, return_response=response)


async def test_release_and_reconnect(hass: HomeAssistant, setup_integration) -> None:
    hub = setup_integration.runtime_data
    with patch.object(hub.bridge, "release") as release, patch.object(hub.bridge, "reconnect") as reconnect:
        await _call(hass, "release")
        await _call(hass, "reconnect")
    release.assert_called_once()
    reconnect.assert_called_once()
    await hass.async_block_till_done()


async def test_read_links(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    hub = setup_integration.runtime_data
    kitchen = next(k for k in hub.channels_ if k.ia == "0.0.4")
    own = (bytes([1]) + bytes.fromhex(KITCHEN_SN) + bytes([0, 1, 0, 1])).hex()
    sim.links[("0.0.4", kitchen.obj)] = {1: [own]}
    answer = await _call(hass, "verknuepfungen_lesen", {"device_id": [_device_id(hass, KITCHEN_SN)]}, True)
    assert answer["Kitchen"]["kanaele"][1]["werkseintraege"] == 1 and answer["Kitchen"]["auffaellig"] == 0
    answer = await _call(hass, "verknuepfungen_lesen", {}, True)  # all actuators; unreadable ones with the error
    assert "fehler" in answer["Living"] and "Wall switch" not in answer
    with pytest.raises(ServiceValidationError):  # a transmitter has no link table to read
        await _call(hass, "verknuepfungen_lesen", {"device_id": [_device_id(hass, SENDER_SN)]}, True)
    with pytest.raises(ServiceValidationError):
        await _call(hass, "verknuepfungen_lesen", {"device_id": ["no-such-device"]}, True)
    hub.installation["server"]["mithoeren"] = True
    with pytest.raises(ServiceValidationError):  # listen only: nothing is sent
        await _call(hass, "verknuepfungen_lesen", {}, True)


async def test_program_sender_action(hass: HomeAssistant, setup_integration) -> None:
    hub = setup_integration.runtime_data
    with pytest.raises(ServiceValidationError):
        await _call(hass, "sender_programmieren", {"device_id": _device_id(hass, KITCHEN_SN)})
    with patch.object(sender, "program", AsyncMock()) as program, patch.object(hub, "reload_after_radio"):
        await _call(hass, "sender_programmieren", {"device_id": _device_id(hass, SENDER_SN)})
    program.assert_awaited_once()
    with patch.object(sender, "program", AsyncMock(side_effect=BridgeError("timeout", "x"))), \
            pytest.raises(HomeAssistantError):
        await _call(hass, "sender_programmieren", {"device_id": _device_id(hass, SENDER_SN)})


async def test_remove_action_errors(hass: HomeAssistant, setup_integration) -> None:
    with patch.object(pair, "remove", AsyncMock(side_effect=BridgeError("timeout", "x"))), \
            pytest.raises(HomeAssistantError):
        await _call(hass, "geraet_entfernen", {"device_id": _device_id(hass, KITCHEN_SN)})
    with pytest.raises(ServiceValidationError):
        await _call(hass, "geraet_entfernen", {"device_id": "no-such-device"})


async def test_scene_actions(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    hellos = len(sim.sent("hello"))
    await _call(hass, "szene_anlegen", {"name": "Evening", ATTR_ENTITY_ID: ["light.kitchen"], "lernen": False})
    await wait_synced(hass, setup_integration, sim, count=hellos + 1)  # reloaded
    hub = setup_integration.runtime_data
    await wait_for(hass, lambda: _scene_entity(hass, hub) is not None, "scene entity")
    s = next(s for s in hub.scenes.scenes if s.name == "Evening")
    with pytest.raises(ServiceValidationError):  # not a light of the bridge
        await _call(hass, "szene_anlegen", {"name": "x", ATTR_ENTITY_ID: ["light.nowhere"]})
    with patch.object(hub.scenes, "create", AsyncMock(side_effect=BridgeError("timeout", "x"))), \
            pytest.raises(HomeAssistantError):
        await _call(hass, "szene_anlegen", {"name": "y", ATTR_ENTITY_ID: ["light.kitchen"]})
    with pytest.raises(ServiceValidationError):  # a light, not a scene
        await _call(hass, "szene_loeschen", {ATTR_ENTITY_ID: "light.kitchen"})
    with patch.object(hub.scenes, "delete", AsyncMock(side_effect=BridgeError("timeout", "x"))), \
            patch.object(hub.scenes, "get", return_value=s), pytest.raises(HomeAssistantError):
        await _hub_scene_delete(hass, hub)
    with patch.object(hub.scenes, "get", return_value=None), pytest.raises(ServiceValidationError):
        await _hub_scene_delete(hass, hub)


def _scene_entity(hass: HomeAssistant, hub) -> str | None:
    """The scene entity: a Home Assistant scene (scenes.yaml) with an eNet part, not an entity of the entry."""
    from homeassistant.helpers import entity_registry as er

    return next((e.entity_id for e in er.async_get(hass).entities.values() if e.domain == "scene"), None)


async def _hub_scene_delete(hass: HomeAssistant, hub) -> None:
    await _call(hass, "szene_loeschen", {ATTR_ENTITY_ID: _scene_entity(hass, hub)})


async def test_delete_device_refusals(hass: HomeAssistant, setup_integration) -> None:
    entry = setup_integration
    hub = entry.runtime_data
    reg = dr.async_get(hass)
    living_channel = next((d for d in dr.async_entries_for_config_entry(reg, entry.entry_id)
                           if any(i[0] == DOMAIN and i[1].startswith(f"{LIVING_SN}_") for i in d.identifiers)), None)
    if living_channel is not None:
        with pytest.raises(HomeAssistantError):  # a channel of a 2-channel actuator: delete the actuator
            await async_remove_config_entry_device(hass, entry, living_channel)
    kitchen = reg.async_get(_device_id(hass, KITCHEN_SN))
    with patch.object(pair, "remove", AsyncMock(side_effect=BridgeError("timeout", "x"))), \
            pytest.raises(HomeAssistantError):
        await async_remove_config_entry_device(hass, entry, kitchen)
    hub.bridge.connected = False
    with pytest.raises(HomeAssistantError):
        await async_remove_config_entry_device(hass, entry, kitchen)
    hub.bridge.connected = True
    orphan = reg.async_get_or_create(config_entry_id=entry.entry_id, identifiers={(DOMAIN, "000a0000dead")})
    assert await async_remove_config_entry_device(hass, entry, orphan)


@pytest.mark.parametrize(("service", "data"), [
    ("release", {}), ("reconnect", {}), ("geraet_einlernen", {}), ("geraet_entfernen", {"device_id": "x"}),
    ("sender_programmieren", {"device_id": "x"}), ("szene_anlegen", {"name": "x", "entity_id": ["light.x"]}),
    ("szene_loeschen", {"entity_id": "scene.x"})])
async def test_changing_actions_need_an_admin(hass: HomeAssistant, setup_integration, hass_read_only_user,
                                              service: str, data: dict) -> None:
    """A non-admin account must not reset, pair or reprogram devices or take the serial port (HACS review)."""
    from homeassistant.core import Context
    from homeassistant.exceptions import Unauthorized
    with pytest.raises(Unauthorized):
        await hass.services.async_call(DOMAIN, service, data, blocking=True,
                                       context=Context(user_id=hass_read_only_user.id))


async def test_reading_links_open_to_everybody(hass: HomeAssistant, setup_integration, hass_read_only_user) -> None:
    from homeassistant.core import Context
    await hass.services.async_call(DOMAIN, "verknuepfungen_lesen", {}, blocking=True,
                                   context=Context(user_id=hass_read_only_user.id))
