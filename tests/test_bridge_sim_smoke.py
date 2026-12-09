"""Setup against the simulated bridge: synchronisation and the entities of the test installation."""
from homeassistant.core import HomeAssistant

from .bridge_sim import BridgeSim


async def test_setup_and_sync(hass: HomeAssistant, setup_integration, sim: BridgeSim) -> None:
    for cmd in ("hello", "config", "state", "poll", "prop_read", "fp_read"):
        assert sim.sent(cmd), cmd
    assert sim.config["valid"]  # the server configuration was uploaded
    for entity_id, state in {"light.kitchen": "off", "light.living_kanal_1": "off", "light.living_kanal_2": "off",
                             "light.dimmer": "off", "cover.blind": "open", "switch.enet_bridge_server_functions": "on",
                             "binary_sensor.enet_bridge_radio_module": "on",
                             "update.enet_bridge_bridge_firmware": "off"}.items():
        assert hass.states.get(entity_id).state == state, entity_id
    assert hass.states.get("event.wall_switch_rocker_1_buttons_1_2") is not None
