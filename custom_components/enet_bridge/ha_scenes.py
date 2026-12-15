"""HA scenes as the original: their eNet part is kept invisibly as an eNet scene in the actuators.

When a scene is saved in the scene editor (HA reloads the scenes → "scene_reloaded") and at startup, the
integration reconciles: eNet lamps of the scene get links and their scene value (SCV1[nr]), removed lamps
and deleted scenes lose their links. When HA calls the scene (scene.turn_on), the eNet part goes out as one
scene telegram; the single commands HA then sends to the eNet lamps are suppressed for a short time
(scenes.SceneManager.suppress). The rest of the scene runs through HA as usual.
"""
from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any

from homeassistant.components.logbook import async_log_entry
from homeassistant.const import ATTR_ENTITY_ID, EVENT_CALL_SERVICE, STATE_ON
from homeassistant.core import Event, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.util.yaml import load_yaml

from .bridge import BridgeError
from .const import KIND_DIMMER, DOMAIN
from .scenes import SCV_START, SceneDef, value_equal
from .texts import tr

if TYPE_CHECKING:
    from .hub import Hub, Channel

_LOGGER = logging.getLogger(__name__)

EVENT_SCENE_RELOADED = "scene_reloaded"  # homeassistant/components/homeassistant/scene.py


def scene_value(channel: Channel, state_: dict[str, Any]) -> int:
    """State of a lamp in the HA scene → SCV1 byte (switch 00/FF, dimmer 0–255 via whole percent)."""
    if state_.get("state") != STATE_ON:
        return 0
    if channel.art != KIND_DIMMER or state_.get("brightness") is None:
        return 255
    percent_ = max(1, round(int(state_["brightness"]) * 100 / 255))
    return round(percent_ * 255 / 100)


def state_from_value(channel: Channel, value: int) -> dict[str, Any]:
    """SCV1 byte → state of a lamp in a scene (inverse of scene_value), for the action szene_als_yaml."""
    if not value:
        return {"state": "off"}
    return {"state": "on", "brightness": value} if channel.art == KIND_DIMMER else {"state": "on"}


class HaScenes:
    def __init__(self, hub: Hub) -> None:
        self.hub = hub
        self.hass = hub.hass
        self._lock = asyncio.Lock()
        self._unsubs: list = []
        self.cfg: list[dict[str, Any]] = []  # last read scenes.yaml (choice of key actions)
        self.in_progress: set[str] = set()  # HA scenes whose eNet part is currently being transferred
        self.per_taste: set[str] = set()  # HA scenes whose eNet part the bridge already called via a server key

    def names_(self) -> dict[str, str]:
        """All HA scenes (also without an eNet lamp): id → name."""
        return {str(s["id"]): s.get("name") or str(s["id"]) for s in self.cfg}

    def start(self) -> None:
        self._unsubs = [self.hass.bus.async_listen(EVENT_SCENE_RELOADED, self._reloaded),
                        self.hass.bus.async_listen(EVENT_CALL_SERVICE, self._service)]

    def stop(self) -> None:
        for u in self._unsubs:
            u()
        self._unsubs = []

    # --- Reconcile -----------------------------------------------------------
    @callback
    def _reloaded(self, event: Event) -> None:
        self.schedule_reconcile()

    def schedule_reconcile(self) -> None:
        async def safe() -> None:
            try:
                await self.reconcile()
            except Exception:  # noqa: BLE001 – never take the integration down with it
                _LOGGER.exception("HA scenes: sync failed")

        self.hass.async_create_background_task(safe(), "enet HA-Szenen abgleichen")

    def _lamps(self) -> dict[str, Channel]:
        """entity_id → channel of the eNet lights of this installation."""
        by_uid = {f"{k.enet_device['sn']}_{k.nr}": k for k in self.hub.channels_}
        reg = er.async_get(self.hass)
        return {e.entity_id: by_uid[e.unique_id] for e in er.async_entries_for_config_entry(reg, self.hub.entry_id)
                if e.domain == "light" and e.unique_id in by_uid}

    async def _configuration(self) -> list[dict[str, Any]]:
        path_ = self.hass.config.path("scenes.yaml")

        def read() -> Any:
            try:
                return load_yaml(path_)
            except FileNotFoundError:
                return []

        data_ = await self.hass.async_add_executor_job(read)
        self.cfg = [s for s in data_ or [] if isinstance(s, dict) and s.get("id")
                       and isinstance(s.get("entities"), dict)]
        async_dispatcher_send(self.hass, self.hub.signal("ha_szenen"))  # refresh the choice of key actions
        return self.cfg

    async def reconcile(self) -> None:
        async with self._lock:
            try:
                cfg = await self._configuration()
            except Exception as err:  # noqa: BLE001 – broken scenes.yaml: HA reports that itself
                _LOGGER.warning("scenes.yaml not readable: %s", err)
                return
            if self.hub.listen_only:  # write nothing to the actuators; reconcile when it is switched off (sync)
                return
            lamps = self._lamps()
            manager = self.hub.scenes
            errors: list[str] = []
            seen = set()
            work = []  # (ha_id, name, target): eNet part must be changed over the radio
            for sc_ in cfg:
                wanted = {lamps[e].key: scene_value(lamps[e], z if isinstance(z, dict) else {"state": z})
                        for e, z in sc_["entities"].items() if e in lamps}
                ha_id, name = str(sc_["id"]), sc_.get("name") or str(sc_["id"])
                if not wanted:
                    continue
                seen.add(ha_id)
                s = manager.ha_scene(ha_id)
                if s is None and (old := self._adoptable(name, wanted)) is not None:
                    await self._adopt(old, ha_id, name)
                    continue
                if s is None:
                    await self._adopt_bridge_scene(ha_id, name, wanted)
                if s and not s.open_items and set(s.members) == set(wanted) \
                        and all(value_equal(s.values_.get(k), w) for k, w in wanted.items()):
                    if s.name != name:
                        s.name = name
                        await manager._save()
                    continue
                work.append((ha_id, name, wanted))
            gone = [s for s in manager.scenes if s.ha_id and s.ha_id not in seen]
            # While transferring, these scenes (key as well as call from HA) run individually through HA – the half
            # written eNet part is not used (user 2026-10-30: call right after saving)
            self.in_progress = {ha_id for ha_id, _, _ in work} | {s.ha_id for s in gone}
            if self.in_progress:
                await self._refresh_keys()
            for ha_id, name, wanted in work:
                self.hub.scene_in_progress = name
                self.hub.report_programming()
                self._activity(ha_id, name, tr("akt_szene_uebertragen"))
                try:
                    f = await manager.reconcile_ha(ha_id, name, wanted)
                except BridgeError as err:
                    f = [str(err)]
                errors += [f"{name}: {x}" for x in f]
                self._activity(ha_id, name, tr("akt_szene_uebertragen_ok") if not f
                                 else tr("akt_szene_uebertragen_teil", fehler="; ".join(f)))
            for s in gone:
                open_items = await manager.delete(s)  # HA scene deleted or without an eNet lamp
                errors += [tr("links_in_nicht_geloescht", name=s.name, wo=k) for k in open_items]
                if open_items:
                    self.hub.activity(tr("akt_szene_entfernt_offen", name=s.name, geraete=", ".join(open_items)))
            self.in_progress = set()
            self.hub.scene_in_progress = None
            self.hub.report_programming()
            await self._refresh_keys()
            await self.hub.check_sensor_scenes()
            if errors:  # per scene it is in its activity; retried at the next save or start
                _LOGGER.warning("HA-Szenen: %s", "; ".join(errors))

    # --- eNet scenes as YAML, taken over by the HA scene the user creates from it ---------------------
    async def as_yaml(self, scene_ids: set[str] | None = None) -> tuple[list[dict[str, Any]], list[str]]:
        """eNet scenes (import, action szene_anlegen) and – without a selection – the bridge scenes of the import as
        HA scene configuration for the scene editor → (scenes {name, entities}, names of scenes not readable).

        The integration does not write scenes.yaml (an integration must not change the user's configuration): the user
        pastes the YAML into the scene editor. The values read stay on the eNet scene, so that saving an HA scene
        with the same name, lamps and values takes this eNet scene over as its eNet part (reconcile → _adopt) instead
        of creating a second one in the actuators."""
        async with self._lock:
            channels_ = {k.key: k for k in self.hub.channels_}
            entity = {k.key: e for e, k in self._lamps().items()}
            manager = self.hub.scenes
            out: list[dict[str, Any]] = []
            unreadable: list[str] = []
            for s in [s for s in manager.scenes if s.art != "ha" and (scene_ids is None or s.id in scene_ids)]:
                lamps = [m for m in s.members if m in entity]
                values_ = await self._read_values(s, [channels_[m] for m in lamps])
                if not lamps or len(values_) < len(lamps):
                    unreadable.append(s.name)
                    continue
                if s.values_ != values_:
                    s.values_ = values_
                    await manager._save()
                out.append({"name": s.name,
                            "entities": {entity[m]: state_from_value(channels_[m], w) for m, w in values_.items()}})
            if scene_ids is None:
                out += [{"name": name, "entities": e} for name, e in self._bridge_scenes(channels_, entity)]
            return out, unreadable

    async def _read_values(self, s: SceneDef, lamps: list[Channel]) -> dict[str, int]:
        """Scene values SCV1[nr] from the actuators; missing if a lamp does not answer (three tries)."""
        values_: dict[str, int] = {}
        for k in lamps:
            for _ in range(3):
                try:
                    r = await self.hub.bridge.request("prop_read", ia=k.ia, obj=k.obj, pid=79,
                                                      start=SCV_START + s.nr, count=1)
                    values_[k.key] = bytes.fromhex(r.get("value", ""))[0]
                    break
                except (BridgeError, IndexError) as err:
                    _LOGGER.debug("Scene %s, %s: value not read (%s)", s.name, k.key, err)
        return values_

    def _bridge_scenes(self, channels_: dict[str, Channel], entity: dict[str, str]) -> list[tuple[str, dict]]:
        """Bridge scenes (links of the eNet Server with single commands, e.g. "lights on") that only switch known
        lamps → (name, entities). Handle = channel offset + GO (2 switch 00/01, 4 dim value 0–255; 0 = off)."""
        out = []
        for name, actions in self.hub.installation.get("esp", {}).get("szenen", {}).items():
            states_: dict[str, dict] = {}
            for a in actions:
                if a["ia"] == "0.0.0":
                    break  # calls an eNet scene: stays a bridge scene
                hit = None
                for k in channels_.values():
                    off = next((x.get("offset", 0) for x in k.enet_device.get("kanaele", []) if x["nr"] == k.nr), 0)
                    if k.ia == a["ia"] and a["handle"] - off in (2, 4):
                        hit = k, a["handle"] - off
                        break
                if hit is None or hit[0].key not in entity:
                    break
                k, go = hit
                value = int(a["wert"], 16)
                states_[entity[k.key]] = state_from_value(k, 255 if go == 2 and value else value)
            else:
                if states_:
                    out.append((name, states_))
        return out

    def _adoptable(self, name: str, wanted: dict[str, int]) -> SceneDef | None:
        """Imported eNet scene the new HA scene was made from (szene_als_yaml): same name, lamps and values."""
        return next((s for s in self.hub.scenes.scenes
                     if s.art != "ha" and not s.ha_id and s.values_ and s.name.casefold() == name.casefold()
                     and set(s.members) == set(wanted)
                     and all(value_equal(s.values_.get(k), w) for k, w in wanted.items())), None)

    async def _adopt(self, s: SceneDef, ha_id: str, name: str) -> None:
        """The eNet scene becomes the eNet part of the HA scene – no radio traffic, keys linked to it keep working; its
        own scene entity and save button go."""
        reg = er.async_get(self.hass)
        for eid in (reg.async_get_entity_id("scene", DOMAIN, f"{self.hub.entry_id}_szene_{s.id}"),
                    reg.async_get_entity_id("button", DOMAIN, f"{self.hub.entry_id}_szene_{s.id}_speichern")):
            if eid:
                reg.async_remove(eid)
        s.art, s.ha_id, s.name, s.open_items = "ha", ha_id, name, []
        await self.hub.scenes._save()
        _LOGGER.info("eNet scene %s taken over as eNet part of HA scene %s", s.name, ha_id)
        self._activity(ha_id, name, tr("akt_szene_enet_uebernommen"))

    async def _adopt_bridge_scene(self, ha_id: str, name: str, wanted: dict[str, int]) -> None:
        """Bridge scene the new HA scene was made from: its server keys call the HA scene, the bridge scene goes."""
        esp = self.hub.installation.get("esp", {})
        actions = esp.get("szenen", {})
        bridge_name = next((n for n in actions if n.casefold() == name.casefold()), None)
        if bridge_name is None:
            return
        lamps = self._lamps()
        entity = {k.key: e for e, k in lamps.items()}
        states_ = dict(self._bridge_scenes({k.key: k for k in self.hub.channels_}, entity)).get(bridge_name)
        if states_ is None or {lamps[e].key for e in states_} != set(wanted) \
                or not all(value_equal(scene_value(lamps[e], z), wanted[lamps[e].key]) for e, z in states_.items()):
            return
        for t in esp.get("server_tasten", []):
            if t.get("szene") == bridge_name:
                t.pop("szene")
                t["ha"] = ha_id
        del actions[bridge_name]
        await self.hub.save_installation()
        await self.hub._sync_config(self.hub.bridge.info)
        _LOGGER.info("Bridge scene %s taken over by HA scene %s", bridge_name, ha_id)

    @callback
    def _activity(self, ha_id: str, name: str, text: str) -> None:
        """Entry in the HA scene's activity."""
        eid = next((st.entity_id for st in self.hass.states.async_all("scene")
                    if str(st.attributes.get("id")) == ha_id), None)
        async_log_entry(self.hass, name, text, DOMAIN, eid)

    # --- Call ---------------------------------------------------------------
    @callback
    def _service(self, event: Event) -> None:
        """scene.turn_on: send the eNet part right away as a scene telegram, before HA switches the lamps one by one."""
        if event.data.get("domain") != "scene" or event.data.get("service") != "turn_on" or self.hub.listen_only:
            return
        data_ = event.data.get("service_data") or {}
        ids = data_.get(ATTR_ENTITY_ID) or []
        for entity_id in [ids] if isinstance(ids, str) else ids:
            state_ = self.hass.states.get(entity_id)
            ha_id = state_.attributes.get("id") if state_ else None
            s = self.hub.scenes.ha_scene(str(ha_id)) if ha_id is not None else None
            if s is None or not s.values_ or s.ha_id in self.in_progress:
                continue  # without a (finished) eNet part: HA switches individually
            if s.ha_id in self.per_taste:
                continue  # server key: the bridge already sent the scene telegram, lock is set
            _LOGGER.debug("scene.turn_on %s → eNet scene %s (GA %s, no. %s, values %s)", entity_id, s.name, s.ga,
                          s.nr, s.values_)
            self.hub.scenes.suppress(s)
            self.hass.async_create_background_task(self._call(s), f"enet Szene {s.name}")

    async def _call(self, s) -> None:
        try:
            await self.hub.scenes.call_scene(s)
        except BridgeError as err:  # release the lock; the later correction catches lamps already suppressed
            for key in s.members:
                self.hub.scenes.lock.pop(key, None)
            _LOGGER.warning("Scene %s: eNet call failed (%s), switching lights individually", s.name, err)
            self.hub.scenes.poll_status(s)

    # --- Transmitter keys with HA scene ---------------------------------------
    async def _refresh_keys(self) -> None:
        """Re-set server keys with an HA scene: number/GA of the eNet part may have changed, a scene may have gained or
        lost an eNet part."""
        from . import sender  # sender imports hub
        esp = self.hub.installation.get("esp", {})
        before = (repr(esp.get("server_tasten")), repr(esp.get("szenen")))
        for g in self.hub.installation["geraete"]:
            if any(t.get("ha") for t in esp.get("server_tasten", []) if t["sender"] == g["sn"]) \
                    or any(t.get("szene") for t in esp.get("server_tasten", []) if t["sender"] == g["sn"]):
                try:
                    sender.set_server_keys(self.hub, g, sender.sender_actions(self.hub, g))
                except BridgeError:
                    continue  # assignment unknown
        if (repr(esp.get("server_tasten")), repr(esp.get("szenen"))) != before:
            await self.hub.save_installation()
            await self.hub._sync_config(self.hub.bridge.info)

    @callback
    def key_press(self, msg: dict[str, Any]) -> None:
        """Server key with an HA scene: the bridge already called the eNet part, HA switches the rest. On press –
        or on release if the bridge caught up on the scene there (press not received; firmware from 0.8.16 then
        reports scene ≥ 0)."""
        caught_up = not msg.get("press") and (msg.get("scene") if msg.get("scene") is not None else -1) >= 0
        if msg.get("kind") != "server" or not (msg.get("press") or caught_up):
            return
        ga = int(msg.get("ga", -1)) & 0xFF
        t = next((t for t in self.hub.installation.get("esp", {}).get("server_tasten", [])
                  if t["sender"] == msg.get("sn") and t["ga"] & 0xFF == ga and t.get("ha")), None)
        if t is not None:
            self.hass.async_create_background_task(self._switch_rest(str(t["ha"])), "enet Szene per Taste")

    async def _switch_rest(self, ha_id: str) -> None:
        sc_ = next((s for s in self.cfg if str(s["id"]) == ha_id), None)
        if sc_ is None:
            return
        s = self.hub.scenes.ha_scene(ha_id)
        if s is None or not s.values_ or ha_id in self.in_progress:  # without a (finished) eNet part: call normally
            eid = next((st.entity_id for st in self.hass.states.async_all("scene")
                        if str(st.attributes.get("id")) == ha_id), None)
            if eid:
                await self.hass.services.async_call("scene", "turn_on", {ATTR_ENTITY_ID: eid})
            return
        # Call the scene via scene.turn_on, not just the rest via scene.apply: otherwise the scene entity stays
        # "never activated" (HA only sets the timestamp on turn_on). The bridge already sent the scene telegram:
        # _service skips it (per_taste), the lock catches the single commands to the eNet lamps.
        eid = next((st.entity_id for st in self.hass.states.async_all("scene")
                    if str(st.attributes.get("id")) == ha_id), None)
        if eid is None:
            lamps = self._lamps()
            rest = {e: z for e, z in sc_["entities"].items() if not (e in lamps and lamps[e].key in s.values_)}
            if rest:
                await self.hass.services.async_call("scene", "apply", {"entities": rest})
            return
        self.hub.scenes.suppress(s)
        self.per_taste.add(ha_id)
        try:
            await self.hass.services.async_call("scene", "turn_on", {ATTR_ENTITY_ID: eid}, blocking=True)
        finally:
            self.per_taste.discard(ha_id)
