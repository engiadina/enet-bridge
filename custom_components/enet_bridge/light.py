"""Actuator channels (switching, dimming) as lights."""
from __future__ import annotations

import logging
import time
from typing import Any

from homeassistant.components.light import ATTR_BRIGHTNESS, ColorMode, LightEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from homeassistant.const import EntityCategory

from . import EnetConfigEntry, bridge_info, channel_info
from .bridge import BridgeError
from .const import KIND_DIMMER
from .entity import EnetEntity
from .hub import Hub, Channel
from .visibility import filtered

_LOGGER = logging.getLogger(__name__)

# Commands go through the bridge, which queues and repeats them itself: no limit here (like before)
PARALLEL_UPDATES = 0


@filtered
async def async_setup_entry(hass: HomeAssistant, entry: EnetConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    hub = entry.runtime_data
    async_add_entities([EnetLight(hub, k) for k in hub.channels_])

    # Status LED of bridges that report one (firmware 0.8.38+; ZWA-2 since 0.8.34) – known after the first hello,
    # which may come after the platform setup
    @callback
    def add_led() -> None:
        if "led" in hub.bridge.info.get("radio", {}) and not added:
            added.append(True)
            async_add_entities([StatusLed(hub)])

    added: list[bool] = []
    entry.async_on_unload(async_dispatcher_connect(hass, hub.signal("bridge"), add_led))
    add_led()


class StatusLed(EnetEntity, LightEntity):
    """LED of the bridge. ZWA-2: status LED (green = ready, red = no configuration, flash per telegram) with
    brightness; the colours are set by the bridge. CC1101 bridges (CUL32, XIAO with LED at D0): radio LED that
    flashes on radio traffic, on/off only."""

    _attr_translation_key = "status_led"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:led-on"

    def __init__(self, hub: Hub) -> None:
        super().__init__(hub)
        self._attr_unique_id = f"{hub.entry_id}_status_led"
        self._attr_device_info = bridge_info(hub)
        mode = ColorMode.BRIGHTNESS if "brightness" in self._led else ColorMode.ONOFF
        self._attr_color_mode = mode
        self._attr_supported_color_modes = {mode}

    @property
    def _led(self) -> dict[str, Any]:
        return self.hub.bridge.info.get("radio", {}).get("led", {})

    @property
    def available(self) -> bool:
        return super().available and bool(self._led)

    @property
    def is_on(self) -> bool | None:
        return self._led.get("on")

    @property
    def brightness(self) -> int | None:
        return self._led.get("brightness") if self._attr_color_mode == ColorMode.BRIGHTNESS else None

    async def _set(self, **fields: Any) -> None:
        try:
            reply = await self.hub.bridge.command("led", **fields)
        except BridgeError as err:
            raise HomeAssistantError(str(err)) from err
        if "radio" in reply:
            self.hub.bridge.info["radio"] = reply["radio"]
        self.async_write_ha_state()

    async def async_turn_on(self, **kwargs: Any) -> None:
        fields: dict[str, Any] = {"on": True}
        if ATTR_BRIGHTNESS in kwargs and self._attr_color_mode == ColorMode.BRIGHTNESS:
            fields["brightness"] = max(1, int(kwargs[ATTR_BRIGHTNESS]))
        await self._set(**fields)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set(on=False)


class EnetLight(EnetEntity, LightEntity):
    def __init__(self, hub: Hub, channel: Channel) -> None:
        super().__init__(hub)
        self.channel = channel
        g = channel.enet_device
        self._attr_unique_id = f"{g['sn']}_{channel.nr}"
        self._attr_device_info = channel_info(hub, channel)
        self._attr_name = None  # main function of the (channel) device
        mode = ColorMode.BRIGHTNESS if channel.art == KIND_DIMMER else ColorMode.ONOFF
        self._attr_color_mode = mode
        self._attr_supported_color_modes = {mode}

    @property
    def _z(self):
        return self.hub.state_[self.channel.key]

    @property
    def icon(self) -> str | None:
        """While the actuator is being programmed (briefly off, then restored): tool icon instead of light bulb."""
        return "mdi:progress-wrench" if self.channel.ia in self.hub.programmed else None

    @property
    def is_on(self) -> bool | None:
        return self._z.on if self._z.known else None

    @property
    def brightness(self) -> int | None:
        if self.channel.art != KIND_DIMMER or not self._z.known:
            return None
        return round(self._z.percent * 255 / 100)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._listen(f"state_{self.channel.key}")

    async def _send(self, cmd: str, **fields: Any) -> None:
        try:
            async with self.hub.params.programming(self.channel.ia):  # not in the middle of a parameter download
                result = await self.hub.bridge.request(cmd, ia=self.channel.ia, ch=self.channel.nr, **fields)
        except BridgeError as err:
            raise HomeAssistantError(f"{self.channel.enet_device['name']}: {err}") from err
        self._z.reported = time.monotonic()  # switched deliberately: no follow-up correction by a scene
        if result.get("tries", 1) > 1:
            _LOGGER.log(logging.WARNING if result["tries"] >= 3 else logging.INFO, "%s: %s acknowledged only after %d tries",
                        self.channel.enet_device["name"], cmd, result["tries"])

    async def async_turn_on(self, **kwargs: Any) -> None:
        dim = self.channel.art == KIND_DIMMER and ATTR_BRIGHTNESS in kwargs
        percent = max(1, round(kwargs[ATTR_BRIGHTNESS] * 100 / 255)) if dim else None
        if self.hub.scenes.suppressed(self.channel.key, True, percent):  # already switched by an eNet scene telegram
            self._z.on, self._z.known = True, True
            if percent is not None:
                self._z.percent = percent
            self.async_write_ha_state()
            return
        if dim:
            await self._send("dim", percent=percent)
            self._z.on, self._z.percent = True, percent
        else:
            await self._send("switch", on=True)
            self._z.on = True
            if self.channel.art != KIND_DIMMER:
                self._z.percent = 100
        if self.channel.art == KIND_DIMMER:
            self._z.switched_on = time.monotonic()  # load check (check.load)
        # provisional; the actuator reports its state itself, or the bridge polls after 8 s
        self._z.known = True
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        if not self.hub.scenes.suppressed(self.channel.key, False, None):  # otherwise already off via the eNet scene
            await self._send("switch", on=False)
        self._z.on, self._z.known, self._z.switched_on = False, True, 0.0
        self.async_write_ha_state()
