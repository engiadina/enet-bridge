"""Device parameters: definitions (from tools/katalog.py), conversion, reading and writing over the radio.

Parameter memory of a channel = channel object PID 79 (0x4F), element = byte (NOTES.md "Gerätekatalog").
Writing as the eNet Server does (capture 2026-10-23, NOTES.md "Parameter übertragen").
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import re
import struct
from dataclasses import dataclass, field
from datetime import datetime
from collections.abc import Awaitable, Callable
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store

from .bridge import Bridge, BridgeError
from .const import DOMAIN
from .texts import german, tr

_LOGGER = logging.getLogger(__name__)

PID_PARAM = 79
MAX_BLOCK = 15  # A_PropertyValue: count is 4 bits

# Own names (app terms, German/English) and whether the entity is enabled by default. Parameters without an entry
# are named as in the catalog (English).
NAMES: dict[str, tuple[str, str, bool]] = {
    "OSV": ("Einschalthelligkeit", "Switch-on brightness", True),
    "MIN_SV": ("Minimalhelligkeit", "Minimum brightness", True),
    "MAX_SV": ("Maximalhelligkeit", "Maximum brightness", True),
    "IOND": ("Einschaltverzögerung", "Switch-on delay", True),
    "IOFFD": ("Ausschaltverzögerung", "Switch-off delay", True),
    "DTU": ("Aufdimmrampe", "Dim-up ramp", True),
    "DTD": ("Abdimmrampe", "Dim-down ramp", True),
    "RDT": ("Dimm-Verstellzeit", "Dimming time", True),
    "ITOD": ("Nachlaufzeit", "Run-on time", True),
    "BMPU": ("Verhalten Spannungswiederkehr", "Behaviour on power return", True),
    "MPUSV": ("Helligkeit Spannungswiederkehr", "Brightness on power return", True),
    "BTMPU": ("Zeitfunktion bei Netzwiederkehr", "Time function on power return", False),
    "LAM": ("Betriebsart", "Operating mode", True),
    "DALT": ("Lastart", "Load type", True),
    "IOS": ("Ausgang invertieren", "Invert output", True),
    "MCE": ("Lokale Bedienung", "Local operation", False),
    "LME": ("Manuelle Inbetriebnahme", "Manual commissioning", False),
    "BUL": ("Verhalten nach Ende Sperrfunktion", "Behaviour after lock", False),
    "SLME": ("Manuelles Speichern der Szenenwerte", "Store scene values manually", False),
    "BOOE": ("Ausschalten Helligkeitsüberschreitung", "Off when brightness is exceeded", False),
    "BUOE": ("Einschalten Helligkeitsunterschreitung", "On when brightness falls below", False),
    "BBE": ("Hotelfunktion", "Hotel function", False),
    "PWE": ("Abschaltvorwarnung", "Switch-off warning", False),
    "SRT": ("Blinkzeit", "Flash time", False),
    "MOE": ("Manuelles Abschalten der Nachlaufzeit", "Manual switch-off during run-on time", True),
    # energy sensor (CT_1F19; Gira 5471/5473 manuals)
    "TRANSMISSION_MODE": ("Übertragungsmodus", "Transmission mode", False),
    "EN_VOLT": ("Spannung senden", "Send voltage", False),
    "EN_CURR": ("Strom senden", "Send current", False),
    "EN_ACPW": ("Wirkleistung senden", "Send active power", False),
    "EN_REPW": ("Blindleistung senden", "Send reactive power", False),
    "EN_APPW": ("Scheinleistung senden", "Send apparent power", False),
    "EN_ABAE": ("Abs. Wirkenergie senden", "Send absolute active energy", False),
    "TM_CYCL": ("Sendeintervall", "Transmission interval", True),
    "TH_ACPW": ("Rel. Schwellwert Wirkleistung", "Relative threshold active power", True),
    "TH_ACPW_MIN": ("Abs. Schwellwert Wirkleistung", "Absolute threshold active power", True),
    "TM_SUPP": ("Unterdrückungsdauer Wirkleistung", "Suppression time active power", True),
    "TM_MEAN": ("Zeitdauer der Mittelwertbildung", "Averaging time", True),
    "INFO_ACTIVE_ENERGY_RESETABLE": ("Wirkenergie", "Active energy", True),
    # universal transmitter (5453) and operating top units (5492–5495)
    "BINARY_INPUT_RISING_FALLING_EDGE_1": ("Schaltflanke E1 fallend (Öffner)", "Input E1 falling edge (NC)", True),
    "BINARY_INPUT_RISING_FALLING_EDGE_2": ("Schaltflanke E2 fallend (Öffner)", "Input E2 falling edge (NC)", True),
    "ENABLE_EXTENSION": ("Nebenstellenbedienung zulassen", "Allow extension operation", True),
    "NIGHT_LIGHT_FUNCTION_ENABLE": ("Nachtmodus", "Night mode", True),  # operating top unit 5494/5495
    # blind actuators (CT_1F03 and variants)
    "MUDT": ("Fahrzeit", "Travel time", True),
    "RPT": ("Umschaltpause", "Reversal pause", True),
    "OPMODE": ("Betriebsart", "Operating mode", True),
    "BPMPU": ("Position bei Netzwiederkehr", "Position on power return", True),
    "EIM": ("Fahrrichtung umkehren", "Invert direction", True),
    "MSMT": ("Lamellenumsteuerzeit", "Slat reversing time", True),  # awning: fabric tensioning time (entity.py)
    "SPMPU": ("Lamellenposition bei Netzwiederkehr", "Slat position on power return", True),
    "CAPS": ("Position senden", "Send position", False),
    "BNRT": ("Umkehrsperrzeit", "No-reversal time", False),
    "SST": ("Lamellen-Schrittzeit", "Slat step time", True),
    "REPEATER_MODE_ENABLE": ("Repeatermodus", "Repeater mode", False),
    "LEARN_MODE_ENABLE": ("Manuelle Inbetriebnahme (Gerät)", "Manual commissioning (device)", False),
    "SUMSTATE_MAX_TIMEOUT": ("Quittung Wartezeit", "Acknowledgement timeout", False),
    # sun sensor (DVT_SF1S, channel type CT_1F18); channel prefix "sun protection"/"twilight" from CHANNEL_NAMES.
    # The scene numbers (48–51) are fixed by the special functions → hidden; the acknowledgement mode is shown
    # (factory state "unlinked" decides whether the sensor reports on its own – under test)
    "PT_INThScS.THV1": ("Schwelle", "Threshold", True),
    "PT_INThScS.ASNVE": ("Szene bei Überschreitung", "Scene when exceeded", False),
    "PT_INThScS.ASNVU": ("Szene bei Unterschreitung", "Scene when below", False),
    "PT_INThScS.MCE": ("Bedienung am Gerät", "Operation on the device", False),
    "PT_INThScS.LME": ("Lernmodus am Gerät", "Learn mode on the device", False),
    "CHANNEL_1_SCENE_SENSOR_MODE": ("Funktion", "Function", False),
    "CHANNEL_2_SCENE_SENSOR_MODE": ("Funktion", "Function", False),
    "CHANNEL_1_ACTUAL_SCENE_NUMBER": ("Szenennummer", "Scene number", False),
    "CHANNEL_2_ACTUAL_SCENE_NUMBER": ("Szenennummer", "Scene number", False),
    "CHANNEL_1_SUMSTATE_MODE": ("Quittung", "Acknowledgement", True),
    "CHANNEL_2_SUMSTATE_MODE": ("Quittung", "Acknowledgement", True),
    "CHARGE_VOLTAGE": ("Ladespannung", "Charging voltage", True),
    # motion detector channel (CT_1F1B, e.g. Steinel XLED PRO)
    "BSPE": ("Helligkeitsschwelle aktiv", "Brightness threshold active", True),
    "OBSP": ("Helligkeitsschwelle", "Brightness threshold", True),
    "PIR_SENS[0]": ("Empfindlichkeit", "Sensitivity", True),
}
# channel names per device type (prefix of the parameter entities for devices without their own channel devices)
CHANNEL_NAMES: dict[str, dict[int, tuple[str, str]]] = {
    "DVT_SF1S": {1: ("Sonnenschutz", "Sun protection"), 2: ("Dämmerung", "Twilight")},
    "DVT_XLEDPRO": {1: ("Bewegungsmelder", "Motion detector"), 2: ("Hauptlicht", "Main light"),
                    3: ("Grundlicht", "Base light")}}
CHOICE: dict[str, tuple[str, str]] = {
    "OFF": ("Aus", "Off"), "ON": ("Ein", "On"), "NO_CHANGE": ("Keine Änderung", "No change"),
    "VALUE_BEFORE_LOCKING": ("Letzter Wert", "Last value"),
    "LAST_VALUE_BEFORE_POWER_DOWN": ("Letzter Wert", "Last value"),
    "VALUE_ACCORDING_TO_ADDITIONAL_PARAMETER": ("Parametrierter Wert", "Value per parameter"),
    "SINGLE": ("Einfach", "Single"), "DOUBLE": ("Doppelt", "Double"),
    "T_1M": ("1 min", "1 min"), "T_3M": ("3 min", "3 min"), "T_5M": ("5 min", "5 min"), "T_10M": ("10 min", "10 min"),
    "T_15M": ("15 min", "15 min"), "T_30M": ("30 min", "30 min"), "T_60M": ("60 min", "60 min"),
    "BLINDS": ("Jalousie", "Venetian blind"), "SHUTTER": ("Rollladen", "Roller shutter"),
    "MARQUEE": ("Markise", "Awning"),
    "NORMAL_OPERATION": ("Normalbetrieb", "Normal operation"), "NON_LATCHING": ("Tastbetrieb", "Momentary"),
    "BLINKING": ("Blinken", "Flashing"), "PERMANENT_ON": ("Dauer-Ein", "Permanently on"),
    "PERMANENT_OFF": ("Dauer-Aus", "Permanently off"),
    "CAPACITIVE": ("Kapazitiv (Phasenabschnitt)", "Capacitive (trailing edge)"),
    "INDUCTIVE": ("Induktiv (Phasenanschnitt)", "Inductive (leading edge)"), "UNIVERSAL": ("Universal", "Universal"),
    "LED_CAPACITIVE": ("LED Phasenabschnitt", "LED trailing edge"), "LED_INDUCTIVE": ("LED Phasenanschnitt", "LED leading edge"),
    "RESTART": ("Neu starten", "Restart"), "SP_SUNPROTECTION": ("Sonnenschutz", "Sun protection"),
    "TF_TWILIGHT_FNC": ("Dämmerung", "Twilight"), "NO_OPTIONALS": ("Keine", "None"),
    "PULSE_MODE": ("Impuls", "Pulse"), "NIGHT_GROUND": ("Nachtbetrieb", "Night operation"),
}
COUNTERS = {"SWITCH_COUNTER": ("Schaltspiele", "Switching cycles"),
           "ACTIVE_COUNTER_RESETABLE": ("Betriebsstunden (rücksetzbar)", "Operating hours (resettable)"),
           "ACTIVE_COUNTER": ("Betriebsstunden", "Operating hours")}  # order: RESETABLE before ACTIVE_COUNTER


def _language(paar: tuple[str, str]) -> str:
    return paar[0] if german() else paar[1]


def _sumstate(value: str) -> str | None:
    """Sumstate mode (PID 0xCD): ON = the device waits for an acknowledgement (SumstatusInfo, green LED on
    transmitters), OFF_n_REPETITIONS = no acknowledgement, the telegram is sent n times; 254 = the same with 3,
    factory state "unlinked"."""
    if value == "ON":
        return _language(("Mit Quittung", "With acknowledgement"))
    if m := re.fullmatch(r"OFF_(\d+)_REPETITIONS?(_UNLINKED)?", value):
        n, unlinked = int(m.group(1)), bool(m.group(2))
        if german():
            return f"Ohne Quittung, {n}× senden" + (" (Werkszustand, unverknüpft)" if unlinked else "")
        return f"No acknowledgement, send {n}×" + (" (factory state, unlinked)" if unlinked else "")
    return None


def choice(value: str, param_id: str = "") -> str:
    """Display of a choice value (catalog identifier) in the configured language."""
    if param_id.endswith("SUMSTATE_MODE") and (text := _sumstate(value)):
        return text
    if value in CHOICE:
        return _language(CHOICE[value])
    return _sumstate(value) or value


def channel_name(typ: str, channel: int | None) -> str | None:
    """Channel prefix for parameter entities (e.g. sun sensor: "sun protection"), otherwise None."""
    paar = CHANNEL_NAMES.get(typ, {}).get(channel) if channel is not None else None
    return _language(paar) if paar else None


# scene memory belongs to scene handling, not to the settings – except the special functions 42–51 (lock-out
# protection, forced operation, wind alarm, sun protection, twilight: priority and value on call/cancel, as in the
# manuals' parameter lists)
EXCLUDED = ("SCV1[", "SCV2[", "SNA[", "PSN[", "CHANNEL_CONFIG")
CHANNEL_SETTING = re.compile(r"^CHANNEL_(\d+)_(SUMSTATE_MODE|ACTUAL_SCENE_NUMBER|SCENE_SENSOR_MODE)$")
# settings that the catalogue offers for a type but which do not apply to it (manual), e.g. no load type at 1–10 V
NOT_FOR_TYPE: dict[str, set[str]] = {"DVT_SV1M": {"DALT"}, "DVT_SD1M": {"DALT"}}  # 1–10 V, DALI
SPECIAL = re.compile(r"^(SCV1|SCV2)\[(4[2-9]|5[01])\]$|^PSN\[(42|44|46|48|50)\]$")
SPECIAL_FUNCTIONS = {42: ("Aussperrschutz", "lock-out protection"), 44: ("Zwangsführung", "forced operation"),
                     46: ("Windalarm", "wind alarm"), 48: ("Sonnenschutz", "sun protection"),
                     50: ("Dämmerung", "twilight")}
SPECIAL_VALUE = {"jalousie": ("Position", "Position"), "dimmen": ("Helligkeit", "Brightness")}


def special_name(ident: str, kind: str | None) -> str | None:
    """Name of a special function parameter (SCV1/SCV2/PSN 42–51), e.g. "Windalarm aufheben: Position"."""
    m = SPECIAL.match(ident)
    if not m:
        return None
    idx = int(m.group(2) or m.group(3))
    func = _language(SPECIAL_FUNCTIONS[idx - idx % 2])
    if ident.startswith("PSN"):
        # 0 = overridden by any later command, 1 = highest, 2–4 lower (Gira eNet system manual, scene parameters)
        return f"{func}: " + ("Priorität (0 = ohne Vorrang, 1 = höchste)" if german()
                              else "priority (0 = no precedence, 1 = highest)")
    call = ("aufrufen" if german() else "call") if idx % 2 == 0 else ("aufheben" if german() else "cancel")
    value = _language(SPECIAL_VALUE.get(kind or "", ("Wert", "Value"))) if ident.startswith("SCV1") \
        else ("Lamellenstellung" if german() else "Slat position")
    return f"{func} {call}: {value}"


@dataclass
class Param:
    """A parameter of a device/channel with radio address and value description."""

    d: dict[str, Any]
    current: dict[str, Any] | None = field(default=None, compare=False)  # value type by dependency (Hub.param_active)
    kind: str | None = field(default=None, compare=False)  # channel kind (jalousie, dimmen, …) for special names

    @property
    def id(self) -> str:
        return self.d["id"]

    @property
    def key(self) -> str:
        return f"{self.d['obj']}/{self.d['pid']}/{self.d['start']}"

    @property
    def typ(self) -> dict[str, Any]:
        return self.current or self.d["typ"]

    @property
    def art(self) -> str:
        return self.typ.get("art", "")

    @property
    def read_only(self) -> bool:
        return self.d.get("schreiben", 0) == 0 or self.d.get("schreibgeschuetzt", False)

    @property
    def name(self) -> str:
        for ident, paar in COUNTERS.items():
            if ident in self.id:
                return _language(paar)
        if (own := self._own_name()) is not None:
            de, en, _ = own
            return de if german() else en
        if special := special_name(self.id, self.kind):
            return special
        if m := CHANNEL_SETTING.match(self.id):  # per channel of transmitters: same name as for channel 1
            if (base := f"CHANNEL_1_{m.group(2)}") in NAMES:
                return _language(NAMES[base][:2])
        return self.d.get("name") or self.id

    @property
    def default_active(self) -> bool:
        if self.kind == "sender" and CHANNEL_SETTING.match(self.id):
            return False  # acknowledgement mode / scene number of transmitter channels: not in the manuals
        if self.kind in ("dimmen", "schalten") and SPECIAL.match(self.id):
            return False  # special functions of dimmers/switches (lock-out, sun protection …): rarely needed
        return bool(SPECIAL.match(self.id)) or (self._own_name() or ("", "", False))[2]

    def _own_name(self) -> tuple[str, str, bool] | None:
        """Own name of the parameter: by its ID, else by the part after the channel prefix (device-specific
        parameters such as CHANNEL_2_INSAv2.ITOD are the channel type's ITOD)."""
        return NAMES.get(self.id) or NAMES.get(self.id.rsplit(".", 1)[-1]) if "." in self.id else NAMES.get(self.id)

    @property
    def length(self) -> int:
        """Bytes in the device: PID 79 = 1 byte per element, otherwise element size from the bit length."""
        if self.d["pid"] == PID_PARAM:
            return self.d["anzahl"]
        return self.d["anzahl"] * max(1, self.typ.get("bits", 8) // 8)

    @property
    def usable(self) -> bool:
        # inactive by default but switched on by another parameter (e.g. slat time with operating mode BLINDS)
        return ((self.d.get("aktiv", True) or "abhaengig" in self.d)
                and self.typ.get("kodierung") not in (None, "unbekannt")
                and (not self.id.startswith(EXCLUDED) or bool(SPECIAL.match(self.id))))

    # --- Conversion ------------------------------------------------------
    def decode(self, raw: bytes) -> Any:
        enc = self.typ.get("kodierung")
        if enc == "dpt9":
            v = dpt9_decode(raw[:2])
        elif enc == "f32":
            v = round(struct.unpack(">f", raw[:4])[0], 3)
        elif enc == "s32":
            v = int.from_bytes(raw[:4], "big", signed=True)
        elif enc == "u16_x100":
            v = int.from_bytes(raw[:2], "big") * 100  # raw in steps of 100 ms
        elif enc == "prozent255":
            v = round(raw[0] * 100 / 255)
        else:
            v = int.from_bytes(raw[: self.length], "big")
        if self.art == "bool":
            return v != 0
        if self.art == "auswahl":
            for k, n in self.typ.get("werte", {}).items():
                if n == v:
                    return k
            return None
        return v * self.typ.get("faktor", 1)

    def encode(self, value: Any) -> bytes:
        enc = self.typ.get("kodierung")
        if self.art == "bool":
            n = 1 if value else 0
        elif self.art == "auswahl":
            n = self.typ["werte"][value]
        elif enc == "dpt9":
            return dpt9_encode(float(value))
        elif enc == "f32":
            return struct.pack(">f", float(value))
        elif enc == "s32":
            return int(round(float(value))).to_bytes(4, "big", signed=True)
        elif enc == "u16_x100":
            return int(round(float(value) / 100)).to_bytes(2, "big")
        elif enc == "prozent255":
            return bytes([min(255, math.floor(float(value) * 255 / 100))])
        else:
            n = int(round(float(value) / self.typ.get("faktor", 1)))
        return n.to_bytes(self.length, "big")


def dpt9_decode(b: bytes) -> float:
    """KNX 2-byte float: value = 0.01 · M · 2^E (M 12-bit two's complement with the sign in bit 15)."""
    raw = b[0] << 8 | b[1]
    exp = (raw >> 11) & 0x0F
    mant = raw & 0x07FF
    if raw & 0x8000:
        mant -= 2048
    return round(0.01 * mant * (1 << exp), 2)


def dpt9_encode(v: float) -> bytes:
    m = int(round(v * 100))
    exp = 0
    while not -2048 <= m <= 2047:
        m = int(round(m / 2))  # like the server: rounding for large values (2000 s → 3e1a)
        exp += 1
    raw = (exp << 11) | (m & 0x07FF) | (0x8000 if m < 0 else 0)
    return raw.to_bytes(2, "big")


def load_definitions(path_: str) -> dict[str, Any]:
    """Read definitionen.json (executor); empty if missing (the integration ships one)."""
    try:
        with open(path_, encoding="utf-8") as f:
            return json.load(f).get("typen", {})
    except FileNotFoundError:
        return {}


def blocks(params: list[Param]) -> list[tuple[int, int, int, int]]:
    """Read accesses (obj, pid, start, count): PID 79 merged into blocks ≤ 15 bytes, otherwise individually."""
    out: list[tuple[int, int, int, int]] = []
    p79 = sorted((p for p in params if p.d["pid"] == PID_PARAM), key=lambda p: (p.d["obj"], p.d["start"]))
    for p in p79:
        o, s, n = p.d["obj"], p.d["start"], p.length
        if out and out[-1][0] == o and out[-1][1] == PID_PARAM and s + n - out[-1][2] <= MAX_BLOCK \
                and s >= out[-1][2]:
            lo = out[-1]
            out[-1] = (o, PID_PARAM, lo[2], max(lo[3], s + n - lo[2]))
        else:
            out.append((o, PID_PARAM, s, n))
    out += [(p.d["obj"], p.d["pid"], p.d["start"], p.d["anzahl"]) for p in params if p.d["pid"] != PID_PARAM]
    return out


async def _no_properties(ia: str) -> list[tuple[int, int, bytes]]:
    return []


class ParamStore:
    """Cache of the raw values per device (SN → {key: hex}) with reading/writing via the bridge."""

    def __init__(self, hass: HomeAssistant, entry_id: str, bridge: Bridge, signal: str) -> None:
        self.hass = hass
        self.bridge = bridge
        self.signal = signal
        self._store: Store = Store(hass, 1, f"{DOMAIN}_parameter_{entry_id}")
        self.values_: dict[str, dict[str, str]] = {}
        # sleeping sensors: changed settings are only noted (SN → {key: hex}) and written in one go after a single
        # wake-up ("Program sensor" button) – otherwise every change would need its own press on the test key
        self._pending_store: Store = Store(hass, 1, f"{DOMAIN}_parameter_vorgemerkt_{entry_id}")
        self.pending: dict[str, dict[str, str]] = {}
        self.lock = asyncio.Lock()
        self._programming: dict[str, asyncio.Lock] = {}
        # After the frame the actuator restarts and switches its outputs off (test 2026-10-30): the hub remembers
        # the states of its channels beforehand and restores them afterwards
        self.remember_states: Callable[[str], Any] = lambda ia: None
        # "being programmed" indicator and actuator activity: (ia, active, purpose, errors)
        self.frame_report: Callable[[str, bool, str, str | None], None] = lambda ia, active, purpose, errors: None
        self.restore_states: Callable[[str, Any], Awaitable[None]] | None = None
        # device properties the eNet Server writes in every parameter frame (repeater mode, manual commissioning,
        # acknowledgement timeout): (obj, PID, value) with the current setting – only those the device type has
        self.frame_properties: Callable[[str], Awaitable[list[tuple[int, int, bytes]]]] = _no_properties

    def programming(self, ia: str) -> asyncio.Lock:
        """Locked while an actuator is being programmed: in the load state it acknowledges switch commands but does
        not execute them – switch commands to this actuator therefore wait for it."""
        return self._programming.setdefault(ia, asyncio.Lock())

    async def laden(self) -> None:
        self.values_ = (await self._store.async_load()) or {}
        self.pending = (await self._pending_store.async_load()) or {}

    async def remember(self, sn: str, values: list[tuple[Param, bytes]]) -> None:
        """Values just written to the device (pairing): into the cache without reading them back."""
        cache = self.values_.setdefault(sn, {})
        for p, data in values:
            cache[p.key] = data[: p.length].hex()
        await self._store.async_save(self.values_)
        async_dispatcher_send(self.hass, self.signal, sn)

    def raw_(self, sn: str, p: Param) -> bytes | None:
        """Noted (not yet written) value first, otherwise the value read from the device."""
        h = self.pending.get(sn, {}).get(p.key) or self.values_.get(sn, {}).get(p.key)
        return bytes.fromhex(h) if h is not None else None

    def value(self, sn: str, p: Param) -> Any:
        raw = self.raw_(sn, p)
        return p.decode(raw) if raw is not None and len(raw) >= p.length else None

    async def read(self, ia: str, sn: str, params: list[Param]) -> int:
        """Read all parameters of a device; returns the number of parameters read."""
        async with self.lock:
            values_ = self.values_.setdefault(sn, {})
            n, last = 0, None
            open_items = blocks(params)
            for _ in range(3):  # retry failed blocks at the end (weak radio link)
                errors = []
                for blk in open_items:
                    try:
                        n += self._apply(values_, params, blk, await self.bridge.request(
                            "prop_read", ia=ia, obj=blk[0], pid=blk[1], start=blk[2], count=blk[3]))
                    except BridgeError as err:
                        errors.append(blk)
                        last = err
                open_items = errors
                if not open_items:
                    break
            if open_items:
                _LOGGER.warning("%s: %d of %d reads without answer (%s)", ia, len(open_items),
                                len(blocks(params)), last)
            values_["_gelesen"] = datetime.now().isoformat(timespec="seconds")
            await self._store.async_save(self.values_)
        async_dispatcher_send(self.hass, self.signal, sn)
        return n

    @staticmethod
    def _apply(values_: dict, params: list[Param], blk: tuple, r: dict) -> int:
        obj, pid, start, _ = blk
        n = 0
        data = bytes.fromhex(r.get("value", ""))
        for p in params:
            if p.d["obj"] != obj or p.d["pid"] != pid:
                continue
            if pid == PID_PARAM:
                off = p.d["start"] - start
                if 0 <= off and off + p.length <= len(data):
                    values_[p.key] = data[off: off + p.length].hex()
                    n += 1
            elif p.d["start"] == start:
                values_[p.key] = data.hex()
                n += 1
        return n

    def missing(self, sn: str, params: list[Param]) -> list[Param]:
        return [p for p in params if p.key not in self.values_.get(sn, {})]

    async def _pw(self, ia: str, obj: int, pid: int, data: bytes, start: int = 1, count: int = 1) -> None:
        await self.bridge.request("prop_write", ia=ia, obj=obj, pid=pid, start=start, count=count, data=data.hex())

    async def _pw_optional(self, ia: str, obj: int, pid: int, data: bytes) -> None:
        """Device property written in the parameter frame: a device that rejects it (e.g. a type whose catalogue
        entry lacks it) must not abort the frame – the blind control button 5491 (DVT_SJA1) has no repeater mode
        (PID 0x3A) and answered it with a nack (office 2026-12-14)."""
        try:
            await self._pw(ia, obj, pid, data)
        except BridgeError as err:
            if err.err != "nack":
                raise
            _LOGGER.debug("%s: obj %d PID 0x%02X rejected (%s) – skipped", ia, obj, pid, err)

    async def _frame(self, ia: str, device_obj: int, obj: int, steps, parameter: bool, purpose: str) -> None:
        """Programming frame like the eNet Server (load state, timestamp); the caller holds the locks.
        parameter: additionally preparation and checksum of the parameter memory (parameter capture),
        otherwise only the frame as when linking (links capture). purpose: for the actuator's activity."""
        before = self.remember_states(ia)
        self.frame_report(ia, True, purpose, None)
        errors: str | None = None
        try:
            await self._pw(ia, 1, 6, bytes([2]) + bytes(9))  # load state: loading starts
        except BridgeError as err:
            self.frame_report(ia, False, purpose, str(err))
            raise
        try:
            await self._frame_content(ia, device_obj, obj, steps, parameter)
        except BridgeError as err:
            errors = str(err)
            # close the frame anyway: otherwise the actuator stays in loading (afterwards 00 = not loaded) and no longer
            # executes switch commands (indirect lights 2026-10-30 after a nack during link reconciliation)
            with contextlib.suppress(BridgeError):
                await self._pw(ia, 1, 6, bytes([1]) + bytes(9))
            raise
        finally:
            if self.restore_states and before:
                await self.restore_states(ia, before)
            self.frame_report(ia, False, purpose, errors)

    async def _frame_content(self, ia: str, device_obj: int, obj: int, steps, parameter: bool) -> None:
        await self._pw(ia, device_obj, 0x39, bytes.fromhex("000000000003"))
        if parameter:
            for prop_obj, pid, value in await self.frame_properties(ia):
                await self._pw_optional(ia, prop_obj, pid, value)
        await steps()
        if parameter:
            await self.bridge.request("prop_read", ia=ia, obj=obj, pid=0xD1, start=1, count=1)  # checksum
            await self._pw(ia, obj, 0xD0, b"\x04")
        await self._pw(ia, obj, 0xD2, b"\x04")
        t = datetime.now()
        await self._pw(ia, device_obj, 0x39, bytes([t.year % 100, t.month, t.day, t.hour, t.minute, t.second]))
        for _ in range(3):
            await self.bridge.request("np_write", ia=ia, data="00123c00")
        await self._pw(ia, 1, 6, bytes([1]) + bytes(9))  # load state: loaded
        await asyncio.sleep(1)
        r = await self.bridge.request("prop_read", ia=ia, obj=1, pid=6, start=1, count=1)
        if not r.get("value", "").startswith("01"):
            _LOGGER.warning("%s: load state after programming %s instead of 01", ia, r.get("value"))

    async def write_image(self, ia: str, device_obj: int, image: list[tuple[Param, bytes]], purpose: str) -> list[str]:
        """Write many parameters at once (factory values or stored settings after pairing): properties directly,
        the parameter memory (PID 79) of each object in contiguous blocks inside one programming frame. Gaps
        between catalogue parameters stay untouched. Returns error texts."""
        errors: list[str] = []
        memory: dict[int, dict[int, int]] = {}
        async with self.lock, self.programming(ia):
            for p, data in image:
                if p.d["pid"] == PID_PARAM:
                    mem = memory.setdefault(p.d["obj"], {})
                    for i, b in enumerate(data):
                        mem[p.d["start"] + i] = b
                    continue
                try:
                    await self._pw(ia, p.d["obj"], p.d["pid"], data, p.d["start"], p.d["anzahl"])
                except BridgeError as err:
                    errors.append(f"{p.id}: {err}")
            for obj, mem in sorted(memory.items()):
                runs: list[tuple[int, bytearray]] = []
                for addr in sorted(mem):
                    if runs and runs[-1][0] + len(runs[-1][1]) == addr and len(runs[-1][1]) < MAX_BLOCK:
                        runs[-1][1].append(mem[addr])
                    else:
                        runs.append((addr, bytearray([mem[addr]])))

                async def steps(obj=obj, runs=runs) -> None:
                    for start, data in runs:
                        await self._pw(ia, obj, PID_PARAM, bytes(data), start, len(data))

                try:
                    await self._frame(ia, device_obj, obj, steps, parameter=True, purpose=purpose)
                except BridgeError as err:
                    errors.append(f"obj {obj}: {err}")
        return errors

    async def program(self, ia: str, device_obj: int, obj: int, steps, purpose: str | None = None) -> None:
        """Run arbitrary steps (e.g. create/delete links) inside the programming frame."""
        async with self.lock, self.programming(ia):
            await self._frame(ia, device_obj, obj, steps, parameter=False,
                               purpose=purpose or tr("zweck_verknuepfungen_kurz"))

    async def write_raw(self, ia: str, device_obj: int, obj: int, start: int, data: bytes,
                            purpose: str | None = None) -> None:
        """Write bytes to the parameter memory (PID 79) and read them back – e.g. scene values SCV1[nr], which have no
        settings entity (write test 2026-10-30, NOTES "Szenenwerte schreiben")."""
        async with self.lock, self.programming(ia):
            async def write_value() -> None:
                await self._pw(ia, obj, PID_PARAM, data, start, len(data))

            await self._frame(ia, device_obj, obj, write_value, parameter=True,
                               purpose=purpose or tr("zweck_parameterspeicher"))
            r = await self.bridge.request("prop_read", ia=ia, obj=obj, pid=PID_PARAM, start=start, count=len(data))
        read_values = bytes.fromhex(r.get("value", ""))[: len(data)]
        if read_values != data:
            raise BridgeError("verify_failed", tr("verify_fehler", name=f"{ia} obj {obj} @{start}", neu=data.hex(), gelesen=read_values.hex()))

    def is_pending(self, sn: str, p: Param | None = None) -> bool:
        noted = self.pending.get(sn, {})
        return bool(noted) if p is None else p.key in noted

    async def note(self, sn: str, p: Param, value: Any) -> None:
        """Note a changed setting of a sleeping device; written by write_pending(). Back at the value read from
        the device: the note is dropped."""
        new = p.encode(value).hex()
        noted = self.pending.setdefault(sn, {})
        if new == self.values_.get(sn, {}).get(p.key):
            noted.pop(p.key, None)
        else:
            noted[p.key] = new
        if not noted:
            del self.pending[sn]
        await self._pending_store.async_save(self.pending)
        async_dispatcher_send(self.hass, self.signal, sn)

    async def drop_pending(self, sn: str) -> None:
        if self.pending.pop(sn, None) is not None:
            await self._pending_store.async_save(self.pending)

    async def write_pending(self, ia: str, sn: str, params: list[tuple[int, Param]]) -> int:
        """Write the noted settings (device awake). params: (device_obj, param) of the device. Returns the number
        written; each one leaves the list once it is written and verified."""
        written = 0
        for device_obj, p in params:
            if (h := self.pending.get(sn, {}).get(p.key)) is not None:
                await self.write(ia, sn, device_obj, p, p.decode(bytes.fromhex(h)))
                written += 1
        return written

    async def write(self, ia: str, sn: str, device_obj: int, p: Param, value: Any) -> None:
        """Write one parameter, same sequence as the eNet Server (load state, checksum, timestamp)."""
        new = p.encode(value)
        obj = p.d["obj"]
        async with self.lock, self.programming(ia):
            if p.d["pid"] != PID_PARAM:  # device/channel property: direct
                await self._pw(ia, obj, p.d["pid"], new, p.d["start"], p.d["anzahl"])
            else:
                async def write_value() -> None:
                    await self._pw(ia, obj, PID_PARAM, new, p.d["start"], len(new))

                await self._frame(ia, device_obj, obj, write_value, parameter=True, purpose=tr("zweck_einstellung", name=p.name))
            # verify: read the value back
            r = await self.bridge.request("prop_read", ia=ia, obj=obj, pid=p.d["pid"], start=p.d["start"],
                                          count=p.d["anzahl"] if p.d["pid"] != PID_PARAM else p.length)
            read_values = bytes.fromhex(r.get("value", ""))[: p.length]
            self.values_.setdefault(sn, {})[p.key] = read_values.hex()
            await self._store.async_save(self.values_)
            if read_values == new and (noted := self.pending.get(sn)) and noted.pop(p.key, None) is not None:
                if not noted:
                    del self.pending[sn]
                await self._pending_store.async_save(self.pending)
        async_dispatcher_send(self.hass, self.signal, sn)
        if read_values != new:
            raise BridgeError("verify_failed", tr("verify_fehler", name=p.name, neu=new.hex(), gelesen=read_values.hex()))
