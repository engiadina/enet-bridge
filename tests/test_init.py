"""Setup of the integration: actions registered once, setup checks before it starts the bridge."""
from __future__ import annotations

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.enet_bridge.const import CONF_PORT, DOMAIN

ACTIONS = {"release", "reconnect", "geraet_einlernen", "geraet_entfernen", "sender_programmieren",
           "verknuepfungen_lesen", "szene_anlegen", "szene_loeschen"}


async def test_actions_registered_without_entry(hass: HomeAssistant) -> None:
    assert await async_setup_component(hass, DOMAIN, {})
    await hass.async_block_till_done()
    assert set(hass.services.async_services_for_domain(DOMAIN)) == ACTIONS


async def test_action_without_loaded_installation(hass: HomeAssistant) -> None:
    assert await async_setup_component(hass, DOMAIN, {})
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "geraet_einlernen", {}, blocking=True)
    # port actions do nothing without a loaded installation
    await hass.services.async_call(DOMAIN, "release", {}, blocking=True)
    await hass.services.async_call(DOMAIN, "reconnect", {}, blocking=True)


async def test_setup_retries_while_the_bridge_is_unplugged(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id="000a12345678",
                            data={CONF_PORT: "/dev/serial/by-id/usb-busware_CUL32_gone-if00"})
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_setup_refuses_a_foreign_radio(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id="000a12345678",
                            data={CONF_PORT: "/dev/serial/by-id/usb-Nabu_Casa_ZBT-2_1234-if00"})
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_ERROR
