"""Setup: port of the bridge and origin of the installation.

Three ways: upload an eNet Server export (migration), a new installation (without server, own domain and
server identity) or an existing anlage.json (tools/iex.py). Afterwards the installation lives in HA's store.

Home Assistant Connect ZWA-2: a stick with the Nabu Casa firmware (Z-Wave) can be converted into an eNet bridge
(menu item or USB discovery; both chips are flashed, zwa2.py). Afterwards it is found again as "eNet Bridge" and
offered as port. A discovery the user ignores is remembered per stick (unique ID from the USB serial number).

"+ Add device" (subentry dialog): name/room, search with progress indicator, result as a message.
No subentry is left behind – the installation manages the devices.
"""
from __future__ import annotations

import asyncio
import os
from typing import Any

import voluptuous as vol

from homeassistant.components.file_upload import process_uploaded_file
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.core import callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.service_info.usb import UsbServiceInfo
from homeassistant.helpers.selector import (
    AreaSelector,
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    FileSelector,
    FileSelectorConfig,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from . import firmware, pair, iex, sender, zwa2
from .installation import load_file, new_installation
from .bridge import BridgeError, foreign_radio, list_ports, network_port, port_opens
from .const import CONF_BRIDGE_ID, CONF_INSTALLATION, CONF_INSTALLATION_DATA, CONF_PORT, DEFAULT_INSTALLATION, DOMAIN
from . import texts
from .texts import tr

CONF_EXPORT = "export"
CONF_SERVER_OFF = "server_aus"
CONF_CONFIRM = "bestaetigt"


class EnetConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @classmethod
    @callback
    def async_get_supported_subentry_types(cls, config_entry: ConfigEntry) -> dict[str, type[ConfigSubentryFlow]]:
        return {"geraet": AddDevice}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return EnetOptionsFlow()

    def __init__(self) -> None:
        self._preset_port: str | None = None  # port from the USB discovery: preselected
        self._zwa2_port: str | None = None    # ZWA-2 to convert
        self._job: asyncio.Task | None = None
        self._error: str | None = None
        self._new_port: str | None = None

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        texts.set_language(self.hass.config.language)  # initial setup runs before async_setup_entry
        options = ["export", "neu", "datei"]
        if await self.hass.async_add_executor_job(zwa2.originals):
            options.append("zwa2")
        return self.async_show_menu(step_id="user", menu_options=options)

    async def async_step_usb(self, discovery_info: UsbServiceInfo) -> ConfigFlowResult:
        """USB discovery of a ZWA-2: with the Nabu Casa firmware → offer the conversion, with ours → set up."""
        from homeassistant.components import usb

        texts.set_language(self.hass.config.language)
        port = await self.hass.async_add_executor_job(usb.get_serial_by_id, discovery_info.device)
        await self.async_set_unique_id(f"zwa2_{discovery_info.serial_number}")
        self._abort_if_unique_id_configured()
        if any(e.data.get(CONF_PORT) == port for e in self._async_current_entries(include_ignore=False)):
            return self.async_abort(reason="already_configured")
        self.context["title_placeholders"] = {"name": "Home Assistant Connect ZWA-2"}
        if zwa2.is_original(port):
            self._zwa2_port = port
            return await self.async_step_zwa2()
        if zwa2.is_ours(port):
            # A known bridge on a new port (e.g. after converting or another USB socket): follow it. The bridge
            # reports its MAC as "id" in the hello; the USB serial number of the stick is the same MAC.
            mac = (zwa2.mac_of(port) or "").lower()
            for entry in self._async_current_entries(include_ignore=False):
                if mac and entry.data.get(CONF_BRIDGE_ID) == mac:
                    return self.async_update_reload_and_abort(entry, data_updates={CONF_PORT: port},
                                                              reason="already_configured")
            if not self._async_current_entries(include_ignore=False):
                self._preset_port = port
                return await self.async_step_user()
        return self.async_abort(reason="not_supported")

    async def async_step_zwa2(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Convert a ZWA-2 from Z-Wave to eNet bridge: choose the stick, confirm that Z-Wave is lost."""
        errors: dict[str, str] = {}
        sticks = await self.hass.async_add_executor_job(zwa2.originals)
        if self._zwa2_port and self._zwa2_port not in sticks:
            sticks.insert(0, self._zwa2_port)
        if not sticks:
            return self.async_abort(reason="zwa2_none")
        if not await self.hass.async_add_executor_job(firmware.zwa2_bundled):
            return self.async_abort(reason="zwa2_no_firmware")
        if user_input is not None:
            if not user_input.get(CONF_CONFIRM):
                errors[CONF_CONFIRM] = "zwa2_confirm"
            else:
                self._zwa2_port = user_input[CONF_PORT]
                return await self.async_step_zwa2_flash()
        schema = vol.Schema({
            vol.Required(CONF_PORT, default=self._zwa2_port or sticks[0]): SelectSelector(
                SelectSelectorConfig(options=sticks, mode=SelectSelectorMode.DROPDOWN)),
            vol.Required(CONF_CONFIRM, default=False): BooleanSelector(),
        })
        return self.async_show_form(step_id="zwa2", data_schema=schema, errors=errors)

    async def _convert(self) -> None:
        """Radio chip first (the original USB bridge passes the bootloader through), then the ESP32-S3."""
        try:
            await self.hass.async_add_executor_job(firmware.flash_modem, self._zwa2_port)
            self._new_port = await self.hass.async_add_executor_job(
                lambda: firmware.flash(self._zwa2_port, firmware.ZWA2, convert=True))
        except Exception as err:  # noqa: BLE001 – serial, XMODEM and esptool errors are shown in the dialog
            self._error = str(err)

    async def async_step_zwa2_flash(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self._job is None:
            self._job = self.hass.async_create_task(self._convert(), "enet ZWA-2 umrüsten")
        if not self._job.done():
            return self.async_show_progress(step_id="zwa2_flash", progress_action="zwa2_flash",
                                            progress_task=self._job)
        return self.async_show_progress_done(next_step_id="zwa2_done")

    async def async_step_zwa2_done(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self._error or not self._new_port:
            return self.async_abort(reason="zwa2_failed",
                                    description_placeholders={"fehler": self._error or tr("unbekannt")})
        if entries := self._async_current_entries(include_ignore=False):  # running installation: via Reconfigure
            for entry in entries:  # already on this stick (converted back and forth): connect again right away
                if entry.data.get(CONF_PORT) == self._new_port:
                    self.hass.config_entries.async_schedule_reload(entry.entry_id)
            return self.async_abort(reason="zwa2_converted", description_placeholders={"port": self._new_port})
        self._preset_port = self._new_port
        return await self.async_step_user()

    async def _port_schema(self) -> dict:
        ports = await self.hass.async_add_executor_job(list_ports)
        if self._preset_port and self._preset_port not in ports:
            ports.insert(0, self._preset_port)
        default = self._preset_port or (ports[0] if ports else "")
        return {vol.Required(CONF_PORT, default=default): SelectSelector(
            SelectSelectorConfig(options=ports, custom_value=True, mode=SelectSelectorMode.DROPDOWN))}

    async def _port_ok(self, port: str, errors: dict[str, str], current: str | None = None) -> bool:
        """Port usable: not a foreign radio, present, and it opens (test before configure). current: the port the
        entry uses right now – it is held by the running bridge and is not opened again."""
        if foreign_radio(port):
            errors[CONF_PORT] = "port_fremd"
        elif not network_port(port) and not await self.hass.async_add_executor_job(os.path.exists, port):
            errors[CONF_PORT] = "port_missing"
        elif port != current and not await self.hass.async_add_executor_job(port_opens, port):
            errors[CONF_PORT] = "cannot_connect"
        return not errors

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Change the bridge port (e.g. after replugging); the installation stays unchanged."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None and await self._port_ok(user_input[CONF_PORT], errors, entry.data[CONF_PORT]):
            port = user_input[CONF_PORT]
            if any(e.data.get(CONF_PORT) == port for e in self._async_current_entries() if e.entry_id != entry.entry_id):
                return self.async_abort(reason="port_in_use")
            return self.async_update_reload_and_abort(entry, data_updates={CONF_PORT: port})
        schema = await self._port_schema()
        if not foreign_radio(entry.data[CONF_PORT]):
            schema = {vol.Required(CONF_PORT, default=entry.data[CONF_PORT]): schema[next(iter(schema))]}
        return self.async_show_form(step_id="reconfigure", data_schema=vol.Schema(schema), errors=errors)

    async def _create(self, port: str, installation: dict[str, Any], **data_: Any) -> ConfigFlowResult:
        srv = installation["server"]
        if any(e.data.get(CONF_PORT) == port for e in self._async_current_entries()):
            return self.async_abort(reason="port_in_use")
        await self.async_set_unique_id(srv["domain"])
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title=f"eNet {srv['domain']}", data={CONF_PORT: port, **data_})

    async def async_step_export(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Migration: take over the eNet Server project export (.iex) (domain, server identity, devices, scenes)."""
        errors: dict[str, str] = {}
        if user_input is not None and await self._port_ok(user_input[CONF_PORT], errors):
            def read() -> dict[str, Any]:
                with process_uploaded_file(self.hass, user_input[CONF_EXPORT]) as path_:
                    return iex.read_iex(path_)

            try:
                installation = await self.hass.async_add_executor_job(read)
            except Exception:  # noqa: BLE001 – arbitrary file format; the cause is shown in the form
                errors[CONF_EXPORT] = "export_invalid"
            else:
                if installation["server"].get("verschluesselt"):
                    errors[CONF_EXPORT] = "export_encrypted"
                else:
                    # If the real server is still running: "listen only" – the bridge sends nothing (otherwise both
                    # answer); switch it off once the server is off, then the server functions are active too
                    installation["server"]["funktionen"] = True
                    installation["server"]["mithoeren"] = not user_input[CONF_SERVER_OFF]
                    return await self._create(user_input[CONF_PORT], installation, **{CONF_INSTALLATION_DATA: installation})
        schema = vol.Schema({
            vol.Required(CONF_EXPORT): FileSelector(FileSelectorConfig(accept=".iex")),
            **await self._port_schema(),
            vol.Required(CONF_SERVER_OFF, default=False): BooleanSelector(),
        })
        return self.async_show_form(step_id="export", data_schema=schema, errors=errors)

    async def async_step_neu(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """New installation without eNet Server: domain and server identity are generated, devices are paired later."""
        errors: dict[str, str] = {}
        if user_input is not None and await self._port_ok(user_input[CONF_PORT], errors):
            installation = new_installation()
            return await self._create(user_input[CONF_PORT], installation, **{CONF_INSTALLATION_DATA: installation})
        return self.async_show_form(step_id="neu", data_schema=vol.Schema(await self._port_schema()),
                                    errors=errors)

    async def async_step_datei(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Take over an existing anlage.json (tools/iex.py) once."""
        errors: dict[str, str] = {}
        if user_input is not None and await self._port_ok(user_input[CONF_PORT], errors):
            try:
                installation = await self.hass.async_add_executor_job(load_file, user_input[CONF_INSTALLATION])
            except FileNotFoundError:
                errors[CONF_INSTALLATION] = "anlage_missing"
            except (ValueError, KeyError):
                errors[CONF_INSTALLATION] = "anlage_invalid"
            else:
                return await self._create(user_input[CONF_PORT], installation, **{CONF_INSTALLATION_DATA: installation})
        schema = vol.Schema({**await self._port_schema(),
                             vol.Required(CONF_INSTALLATION, default=DEFAULT_INSTALLATION): str})
        return self.async_show_form(step_id="datei", data_schema=schema, errors=errors)


class AddDevice(ConfigSubentryFlow):
    """"+ Add device": put an actuator or transmitter into learning mode, HA searches and pairs it."""

    def __init__(self) -> None:
        self._input: dict[str, Any] = {}
        self._job: asyncio.Task | None = None
        self._device: dict[str, Any] | None = None
        self._errors: str | None = None
        self._reloaded = False
        self._found: dict[str, Any] | None = None
        self._known: set[str] = set()

    @callback
    def async_remove(self) -> None:
        """Dialog closed while pairing ran: the device may already be stored in the installation (pairing saves it
        before writing its settings) – stop the job and reload, otherwise its HA devices only appear after a manual
        reload (office 2026-12-14, slow DIN-rail dimmer)."""
        if (self._job is None and self._found is None) or self._reloaded:
            return
        if self._job is not None:
            self._job.cancel()
        self.hass.config_entries.async_schedule_reload(self._get_entry().entry_id)

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        if self._get_entry().state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="nicht_geladen")
        if user_input is not None:
            self._input = user_input
            return await self.async_step_suchen()
        schema = vol.Schema({vol.Optional("name"): str, vol.Optional("raum"): AreaSelector()})
        return self.async_show_form(step_id="user", data_schema=schema)

    async def _search(self) -> None:
        """Search for the device in learning mode and take it over (first part of pairing)."""
        hub = self._get_entry().runtime_data
        self._known = {x["sn"] for x in hub.installation["geraete"]}
        try:
            self._found = await pair.pair(hub, self._input.get("name") or None)
        except BridgeError as err:
            self._errors = str(err)

    async def _finish(self) -> None:
        """Settings, scenes, room (second part): own progress text, the device was already found."""
        hub = self._get_entry().runtime_data
        room = None
        if area_id := self._input.get("raum"):
            area = ar.async_get(self.hass).async_get_area(area_id)
            room = area.name if area else None
        try:
            self._device = await pair.finish(hub, self._found, self._known, room)
        except BridgeError as err:
            self._errors = str(err)

    async def async_step_suchen(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        if self._job is None:
            self._job = self.hass.async_create_task(self._search(), "enet Gerät suchen")
        if not self._job.done():
            return self.async_show_progress(step_id="suchen", progress_action="suchen", progress_task=self._job)
        if self._found is None:
            return self.async_show_progress_done(next_step_id="fertig")
        self._job = None
        return self.async_show_progress_done(next_step_id="lesen")

    async def async_step_lesen(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        if self._job is None:
            self._job = self.hass.async_create_task(self._finish(), "enet Gerät einrichten")
        if not self._job.done():
            return self.async_show_progress(step_id="lesen", progress_action="lesen", progress_task=self._job)
        return self.async_show_progress_done(next_step_id="fertig")

    async def async_step_fertig(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        self._reloaded = True
        self.hass.config_entries.async_schedule_reload(self._get_entry().entry_id)
        if self._device is None:
            return self.async_abort(reason="fehlgeschlagen",
                                    description_placeholders={"fehler": self._errors or tr("unbekannt")})
        g = self._device
        return self.async_abort(reason="eingelernt", description_placeholders={
            "name": g["name"], "ia": g["ia"], "typ": self._get_entry().runtime_data.model(g)})


class EnetOptionsFlow(OptionsFlow):
    """"Configure" on the eNet installation: menu – assign transmitter, remove device (with overview and confirm)."""

    def __init__(self) -> None:
        self._sn: str | None = None
        self._kinds: dict[int, str] = {}
        self._assignment: dict[int, dict[str, Any]] = {}
        self._actions: dict[int, str] = {}
        self._programmed = False
        self._name = ""
        self._job: asyncio.Task | None = None
        self._report: dict[str, Any] | None = None
        self._errors: str | None = None

    def _hub(self):
        return self.config_entry.runtime_data if self.config_entry.state is ConfigEntryState.LOADED else None

    def _device(self) -> dict[str, Any] | None:
        hub = self._hub()
        return next((g for g in hub.installation["geraete"] if g["sn"] == self._sn), None) if hub else None

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self._hub() is None:
            return self.async_abort(reason="nicht_geladen")
        return self.async_show_menu(step_id="init", menu_options=["sender", "entfernen"])

    # --- Assign transmitter -------------------------------------------------
    async def async_step_sender(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        hub = self._hub()
        if user_input is not None:
            self._sn = user_input["geraet"]
            return await self.async_step_betriebsart()
        options_ = [SelectOptionDict(value=g["sn"], label=f"{g['name']} ({g['ia']}, {hub.model(g)})")
                    for g in sorted(hub.installation["geraete"], key=lambda g: pair.ia_int(g["ia"]))
                    if g.get("rolle") == "sender"]
        if not options_:
            return self.async_abort(reason="keine_sender")
        schema = vol.Schema({vol.Required("geraet"): SelectSelector(SelectSelectorConfig(options=options_))})
        return self.async_show_form(step_id="sender", data_schema=schema)

    async def async_step_betriebsart(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        hub, g = self._hub(), self._device()
        if g is None:
            return self.async_abort(reason="nicht_geladen")
        try:
            old = sender.assignment(g)
        except BridgeError as err:
            return self.async_abort(reason="fehlgeschlagen", description_placeholders={"fehler": str(err)})
        n_rockers = sender.rocker_count(hub, g)
        if user_input is not None:
            self._kinds = {n: user_input[f"wippe_{n}"] for n in range(1, n_rockers + 1)}
            return await self.async_step_details()
        options_ = sender.modes(hub, g)  # labels: strings.json `selector.wippen_art`
        fields_ = {}
        for n in range(1, n_rockers + 1):
            a = old.get(n)
            now_ = "tasten" if a is not None and a["art"] == "tasten" else "wippe"  # without lamps = not used
            fields_[vol.Required(f"wippe_{n}", default=now_)] = SelectSelector(SelectSelectorConfig(
                options=options_, translation_key="wippen_art"))
        return self.async_show_form(step_id="betriebsart", data_schema=vol.Schema(fields_),
                                    description_placeholders={"name": g["name"]})

    async def async_step_details(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        hub, g = self._hub(), self._device()
        if g is None:
            return self.async_abort(reason="nicht_geladen")
        old = sender.assignment(g)
        if user_input is not None:
            self._assignment, self._actions = {}, {}
            for n, art in self._kinds.items():
                if art == "wippe":
                    targets = [{"ia": k.split("/")[0], "ch": int(k.split("/")[1])} for k in user_input.get(f"lampen_{n}", [])]
                    ha = list(user_input.get(f"ha_lampen_{n}", []))
                    if targets or ha or n in old:  # unassigned rocker without lamps: nothing to write
                        before = old.get(n, {}) if old.get(n, {}).get("art") == "wippe" else {}
                        self._assignment[n] = {"art": "wippe", "ziele": targets, "ha_ziele": ha,
                                        "antwort_ga": before.get("antwort_ga")}
                elif art == "tasten":
                    before = old.get(n, {}).get("tasten", {}) if old.get(n, {}).get("art") == "tasten" else {}
                    self._assignment[n] = {"art": "tasten", "tasten": {k: dict(before.get(k, {})) for k in (2 * n - 1, 2 * n)}}
                    for k in (2 * n - 1, 2 * n):
                        self._actions[k] = user_input.get(f"taste_{k}", sender.REPORT)
            self._programmed = sender.needs_programming(g, self._assignment)
            return await self.async_step_uebernehmen()
        # eNet targets: lamps and blinds – the blind actuator takes the rocker's key value (GBR) like a lamp
        lamps = [SelectOptionDict(value=k.key, label=f"{k.enet_device['name']} K{k.nr} ({k.key})") for k in hub.all_channels]
        actions = [SelectOptionDict(value=w, label=t) for w, t in sender.action_options(hub)]
        own = [e.entity_id for e in er.async_entries_for_config_entry(er.async_get(self.hass), self.config_entry.entry_id)]
        fields_ = {}
        for n, art in self._kinds.items():
            if art == "wippe":
                now_ = [f"{z['ia']}/{z['ch']}" for z in old.get(n, {}).get("ziele", [])]
                fields_[vol.Optional(f"lampen_{n}", default=now_)] = SelectSelector(
                    SelectSelectorConfig(options=lamps, multiple=True))
                # lamps of other integrations: HA switches/dims them, the bridge acknowledges the rocker
                fields_[vol.Optional(f"ha_lampen_{n}", default=old.get(n, {}).get("ha_ziele", []))] = EntitySelector(
                    EntitySelectorConfig(domain=["light", "switch"], multiple=True, exclude_entities=own))
            elif art == "tasten":
                for k in (2 * n - 1, 2 * n):
                    fields_[vol.Required(f"taste_{k}", default=sender.key_action(hub, g, k))] = SelectSelector(
                        SelectSelectorConfig(options=actions))
        return self.async_show_form(step_id="details", data_schema=vol.Schema(fields_),
                                    description_placeholders={"name": g["name"]})

    async def _assign(self) -> None:
        try:
            self._programmed = await sender.change_assignment(self._hub(), self._device(), self._assignment, self._actions)
        except BridgeError as err:
            self._errors = str(err)

    async def async_step_uebernehmen(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self._job is None:
            self._job = self.hass.async_create_task(self._assign(), "enet Sender belegen")
        if not self._job.done():
            return self.async_show_progress(step_id="uebernehmen", progress_task=self._job,
                                            progress_action="programmieren" if self._programmed else "uebertragen")
        return self.async_show_progress_done(next_step_id="belegt")

    async def async_step_belegt(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        self.hass.config_entries.async_schedule_reload(self.config_entry.entry_id)  # recreate key entities
        g = self._device()
        if self._errors:
            return self.async_abort(reason="fehlgeschlagen", description_placeholders={"fehler": self._errors})
        return self.async_abort(reason="belegt_programmiert" if self._programmed else "belegt",
                                description_placeholders={"name": g["name"] if g else ""})

    async def async_step_entfernen(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        hub = self._hub()
        if user_input is not None:
            self._sn = user_input["geraet"]
            return await self.async_step_bestaetigen()
        options_ = [SelectOptionDict(value=g["sn"], label=f"{g['name']} ({g['ia']}, {hub.model(g)})")
                    for g in sorted(hub.installation["geraete"], key=lambda g: pair.ia_int(g["ia"]))]
        schema = vol.Schema({vol.Required("geraet"): SelectSelector(SelectSelectorConfig(options=options_))})
        return self.async_show_form(step_id="entfernen", data_schema=schema)

    async def async_step_bestaetigen(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        g = self._device()
        if g is None:
            return self.async_abort(reason="nicht_geladen")
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get("verstanden"):
                return await self.async_step_laeuft()
            errors["verstanden"] = "nicht_bestaetigt"
        a = pair.impact(self._hub(), g)
        rows = []
        if g.get("rolle") == "sender":
            rows.append(tr("folge_sender_wecken"))
            if a["aktoren"]:
                rows.append(tr("folge_links_geloescht", liste=", ".join(a["aktoren"])))
            if a["tasten"]:
                rows.append(tr("folge_tasten_entfallen", liste=", ".join(a["tasten"])))
        else:
            if self._hub().sleeps(g):
                rows.append(tr("folge_geraet_wecken"))
            if a["verweise"]:
                rows.append(tr("folge_verweise", liste=", ".join(a["verweise"])))
            if a["esp_szenen"]:
                rows.append(tr("folge_esp_szenen", liste=", ".join(a["esp_szenen"])))
        if a["szenen"]:
            rows.append(tr("folge_szenen", liste=", ".join(a["szenen"])))
        self._name = g["name"]
        schema = vol.Schema({vol.Required("verstanden", default=False): BooleanSelector()})
        return self.async_show_form(step_id="bestaetigen", data_schema=schema, errors=errors,
                                    description_placeholders={
                                        "name": g["name"], "ia": g["ia"], "typ": self._hub().model(g),
                                        "details": "\n".join(rows) or tr("folge_nichts")})

    async def _remove(self) -> None:
        try:
            self._report = await pair.remove(self._hub(), self._device())
        except BridgeError as err:
            self._errors = str(err)

    async def async_step_laeuft(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self._job is None:
            self._job = self.hass.async_create_task(self._remove(), "enet Gerät entfernen")
        if not self._job.done():
            return self.async_show_progress(step_id="laeuft", progress_action="laeuft", progress_task=self._job)
        return self.async_show_progress_done(next_step_id="fertig")

    async def async_step_fertig(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self._report is None:
            return self.async_abort(reason="fehlgeschlagen", description_placeholders={"fehler": self._errors or "?"})
        reg = dr.async_get(self.hass)
        for dev in dr.async_entries_for_config_entry(reg, self.config_entry.entry_id):
            if any(i[0] == DOMAIN and i[1].split("_")[0] == self._sn for i in dev.identifiers):
                reg.async_remove_device(dev.id)  # the device and, if any, its channel devices
        self.hass.config_entries.async_schedule_reload(self.config_entry.entry_id)
        open_items = self._report["offen"]
        return self.async_abort(reason="entfernt_offen" if open_items else "entfernt",
                                description_placeholders={"name": self._name, "offen": "; ".join(open_items)})

