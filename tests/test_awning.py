"""Awning model (hub._awning_model): the actuator overshoots by the tensioning time and runs back; the awning's
position is mapped so it shows 100 % at full extension and moves without jumps."""
from __future__ import annotations

from types import SimpleNamespace

from custom_components.enet_bridge.hub import ChannelState, Hub

TIMES = (21.0, 4.9)  # travel time, tensioning time (office test 2026-11-13)


def _model():
    hub = SimpleNamespace()
    z = ChannelState()

    def move(t: float) -> float:
        Hub._awning_model(hub, z, t, 0.0, TIMES)
        return z.h

    return z, move


def test_full_extension_shows_100() -> None:
    z, move = _model()
    assert move(0.0) == 0.0  # first report: anchor
    assert move(50.0) == 50.0
    assert move(100.0) == 100.0 and z.full
    assert move(76.0) == 100.0  # tensioning back at the end stop: stays out
    assert move(40.0) == 100.0  # still within the expected tensioning time
    assert move(20.0) == 50.0 and z.direction == -1  # retracting: mapped from (40 %, 100 %) to 0
    assert move(0.0) == 0.0


def test_partial_extension_follows_the_actuator() -> None:
    z, move = _model()
    move(0.0)
    move(60.0)
    assert not z.full
    h = move(55.0)  # tensioning back to the target: follows
    assert 0 < h <= 60.0
    z.tension_left = 0.0
    assert move(30.0) < h  # retracting
    assert move(30.0) == z.h  # no movement


def test_command_up_has_no_tensioning() -> None:
    z, move = _model()
    move(0.0)
    move(80.0)
    z.cmd_up = True
    assert move(40.0) == 40.0 and z.direction == -1


def test_no_overshoot_while_positioning() -> None:
    z, move = _model()
    move(0.0)
    z.h_target = 30.0
    assert move(50.0) == 30.0
    z.h_target = 10.0
    assert move(5.0) >= 10.0


def test_anchor_at_100_and_zero() -> None:
    z, move = _model()
    move(0.0)
    z.anchor, z.direction = (100.0, 100.0), 1
    z.t = 99.0
    assert move(100.0) == 100.0
    z.anchor, z.direction, z.tension_left, z.cmd_up = (0.0, 0.0), -1, 0.0, False
    z.t, z.h = 10.0, 10.0
    assert move(5.0) == 0.0  # anchor at 0: retracts to 0


async def test_cover_targets_and_attributes(hass, setup_integration) -> None:
    from unittest.mock import patch

    from homeassistant.helpers.entity_platform import async_get_platforms

    from custom_components.enet_bridge.const import DOMAIN

    cover = next(p.entities["cover.blind"] for p in async_get_platforms(hass, DOMAIN) if "cover.blind" in p.entities)
    hub = setup_integration.runtime_data
    z = cover._z
    z.t = z.h = None
    with patch.object(hub, "blind_times", return_value=TIMES):  # awning
        assert cover._actuator_target(50) == round(50 * 2.55)  # model not started yet
        assert cover.extra_state_attributes == {}
        z.t, z.h = 76.0, 100.0  # fully out, actuator tensioned back
        assert cover._actuator_target(100) == 255
        assert cover._actuator_target(50) == round(38.0 * 2.55)  # retracting: linear to 0
        z.t, z.h = 20.0, 20.0
        assert cover._actuator_target(60) == round(60 * 2.55)  # extending: linear to 100
        z.h = 0.0
        assert cover._actuator_target(0) == 0
        assert cover.extra_state_attributes == {"motor_markise": [20.0, 0.0]}
    with patch.object(hub, "blind_times", side_effect=lambda key, mode=None: None if mode else (21.0, 1.0)):
        z.h = 50.0
        down, up = cover._actuator_target(80), cover._actuator_target(20)
        assert down == round((0.8 * 20 + 1) / 21 * 255) and up == round(0.2 * 20 / 21 * 255)
        assert cover.extra_state_attributes is None
