"""Rocker → HA lamps (ha_rocker.py): Home Assistant switches and dims lamps of other integrations like an eNet
actuator – short press switches on release, holding dims in steps until released."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from homeassistant.components.light import ATTR_BRIGHTNESS, ATTR_SUPPORTED_COLOR_MODES, ColorMode
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import async_mock_service

from custom_components.enet_bridge import ha_rocker
from custom_components.enet_bridge.ha_rocker import HaRocker

from .conftest import wait_for

LEFT, RIGHT = 0x4000, 0x8000


@pytest.fixture(autouse=True)
def fast(monkeypatch) -> None:
    monkeypatch.setattr(ha_rocker, "DIM_FROM_S", 0.05)
    monkeypatch.setattr(ha_rocker, "DIM_INTERVAL_S", 0.01)
    monkeypatch.setattr(ha_rocker, "DIM_MAX_S", 0.05)


@pytest.fixture
def calls(hass: HomeAssistant) -> dict[str, list]:
    hass.states.async_set("light.dim", "on", {ATTR_SUPPORTED_COLOR_MODES: [ColorMode.BRIGHTNESS], ATTR_BRIGHTNESS: 200})
    hass.states.async_set("switch.fan", "off")
    return {"on": async_mock_service(hass, "homeassistant", "turn_on"),
            "off": async_mock_service(hass, "homeassistant", "turn_off"),
            "light": async_mock_service(hass, "light", "turn_on")}


def _key(targets: list[str], keep_on: bool = False):
    device = {"tasten": [{"nr": 1, "art": "wippe", "ha_ziele": targets}]}
    if keep_on:
        device["abdimmen_an"] = ["1"]
    return SimpleNamespace(key="000a00000009/1", nr=1, enet_device=device)


def _msg(direction: int, hold_ms: int = 0) -> dict:
    return {"cmd": f"{direction | hold_ms // 10:04x}"}


def _rocker(hass: HomeAssistant) -> HaRocker:
    return HaRocker(SimpleNamespace(hass=hass, channels_=[]))


async def test_short_press_switches_on_release(hass: HomeAssistant, calls) -> None:
    r, key = _rocker(hass), _key(["light.dim", "switch.fan"])
    r.key_press(key, _msg(LEFT))
    r.key_press(key, _msg(LEFT, 20))
    await hass.async_block_till_done()
    assert calls["on"][0].data["entity_id"] == ["light.dim", "switch.fan"] and not calls["light"]
    r.key_press(key, _msg(RIGHT))
    r.key_press(key, _msg(RIGHT, 20))
    await hass.async_block_till_done()
    assert len(calls["off"]) == 1


async def test_release_without_press(hass: HomeAssistant, calls) -> None:
    r, key = _rocker(hass), _key(["switch.fan"])
    r.key_press(key, _msg(LEFT, 30))  # the press telegram was lost
    await hass.async_block_till_done()
    assert len(calls["on"]) == 1
    r.key_press(key, _msg(LEFT, 3000))  # long hold reported, press lost: no switching
    await hass.async_block_till_done()
    assert len(calls["on"]) == 1


async def test_hold_dims_brighter(hass: HomeAssistant, calls) -> None:
    r, key = _rocker(hass), _key(["light.dim", "switch.fan"])
    r.key_press(key, _msg(LEFT))
    await wait_for(hass, lambda: len(calls["light"]) >= 2, "dimming steps")
    assert calls["light"][0].data["brightness_step_pct"] == ha_rocker.DIM_STEP
    assert calls["on"][0].data["entity_id"] == ["switch.fan"]  # the switch is switched on
    r.key_press(key, _msg(LEFT, 1500))  # release: stops, does not switch again
    await hass.async_block_till_done()
    assert len(calls["on"]) == 1 and not r._running


async def test_hold_dims_darker_and_switches_off(hass: HomeAssistant, calls) -> None:
    r, key = _rocker(hass), _key(["light.dim", "switch.fan"])
    r.key_press(key, _msg(RIGHT))
    await wait_for(hass, lambda: calls["light"], "dimming down")
    assert calls["light"][0].data["brightness_step_pct"] == -ha_rocker.DIM_STEP
    assert calls["off"][0].data["entity_id"] == ["switch.fan"]


async def test_switch_kept_on_when_dimming_down(hass: HomeAssistant, calls) -> None:
    r, key = _rocker(hass), _key(["light.dim", "switch.fan"], keep_on=True)
    r.key_press(key, _msg(RIGHT))
    await wait_for(hass, lambda: calls["light"], "dimming down")
    assert not calls["off"]


async def test_darker_stops_at_the_minimum(hass: HomeAssistant, calls) -> None:
    hass.states.async_set("light.dim", "on", {ATTR_SUPPORTED_COLOR_MODES: [ColorMode.BRIGHTNESS], ATTR_BRIGHTNESS: 5})
    r, key = _rocker(hass), _key(["light.dim"])
    r.key_press(key, _msg(RIGHT))
    await asyncio.sleep(0.1)
    await hass.async_block_till_done()
    assert not calls["light"]  # darker does not switch off (like eNet)


async def test_ignored_keys(hass: HomeAssistant, calls) -> None:
    r = _rocker(hass)
    r.key_press(_key(["light.dim"]), {"cmd": "c000"})  # both keys: only for eNet dimmers
    r.key_press(_key(["cover.x"]), _msg(LEFT))  # not a lamp
    r.key_press(_key([]), _msg(LEFT))
    await hass.async_block_till_done()
    assert not any(calls.values())


async def test_new_press_cancels_the_running_one_and_stop(hass: HomeAssistant, calls) -> None:
    r, key = _rocker(hass), _key(["light.dim"])
    r.key_press(key, _msg(LEFT))
    r.key_press(key, _msg(LEFT))  # repeated press: the first one is cancelled
    assert len(r._running) == 1
    r.stop()
    assert not r._running


async def test_dimming_errors_are_contained(hass: HomeAssistant, caplog: pytest.LogCaptureFixture) -> None:
    hass.states.async_set("light.dim", "on", {ATTR_SUPPORTED_COLOR_MODES: [ColorMode.BRIGHTNESS]})
    r, key = _rocker(hass), _key(["light.dim"])
    r.key_press(key, _msg(LEFT))  # light.turn_on does not exist here: the dimming fails
    await wait_for(hass, lambda: "Dimming" in caplog.text, "error logged")


def test_dimmable_and_dim_down_useful(hass: HomeAssistant) -> None:
    hass.states.async_set("light.dim", "on", {ATTR_SUPPORTED_COLOR_MODES: [ColorMode.BRIGHTNESS]})
    hass.states.async_set("light.onoff", "on", {ATTR_SUPPORTED_COLOR_MODES: [ColorMode.ONOFF]})
    assert ha_rocker.dimmable(hass, "light.dim") and not ha_rocker.dimmable(hass, "light.onoff")
    assert not ha_rocker.dimmable(hass, "switch.fan") and ha_rocker.dimmable(hass, "light.missing", unknown=True)
    hub = SimpleNamespace(hass=hass, channels_=[SimpleNamespace(art="dimmen", ia="0.0.6", nr=1)])
    assert ha_rocker.dim_down_useful(hub, {"ha_ziele": ["switch.fan", "light.dim"]})
    assert ha_rocker.dim_down_useful(hub, {"ha_ziele": ["switch.fan"], "ziele": [{"ia": "0.0.6", "ch": 1}]})
    assert not ha_rocker.dim_down_useful(hub, {"ha_ziele": ["switch.fan"]})  # nothing dimmable
    assert not ha_rocker.dim_down_useful(hub, {"ha_ziele": ["light.dim"]})  # no switch
    assert ha_rocker.dim_down_enabled({"abdimmen_an": ["2"]}, 2) and not ha_rocker.dim_down_enabled({}, 1)
