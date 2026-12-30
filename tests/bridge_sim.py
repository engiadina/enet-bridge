"""A simulated eNet bridge for the integration tests: answers the JSON protocol of the firmware (docs/INTERFACE.md)
behind a fake serial port, so bridge.py runs unchanged with its reader thread.

Behaviour per command follows src/main.cpp: every command gets an immediate reply ("re"), radio commands later an
"ev":"result" with the same id; switching also produces the status report of the actuator ("ev":"state"). Tests
steer it through attributes (unplugged, nack/timeouts per device, stored states) and inject events with emit().
"""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import serial

FW_VERSION = (Path(__file__).parents[1] / "custom_components/enet_bridge/bridge_fw/version.txt").read_text().strip()


class BridgeSim:
    """State and behaviour of the simulated bridge."""

    def __init__(self) -> None:
        self.unplugged = False          # opening the port fails
        self.answers = True             # False: no reply at all (blank ESP / wrong device)
        self.fw = FW_VERSION
        self.radio_ok = True
        self.zwa2 = False  # behave like a Home Assistant Connect ZWA-2 (ESP32-S3 + ZG23 radio modem)
        self.modem = "0.2.0"
        self.led = {"on": True, "brightness": 255}
        self.radio_led = False  # CC1101 bridge with a radio LED (CUL32, XIAO with LED at D0): reports led {on}
        self.calibrated = True
        self.freq_offset = 0
        self.freqest, self.freqest_n = 0.0, 0  # mean frequency deviation of received telegrams (FSCTRL0 steps)
        self.server_on = True
        self.config: dict[str, Any] = {"valid": False, "crc": "0000"}
        self.states: dict[tuple[str, int], dict[str, Any]] = {}  # (ia, ch) → on/percent/kind…
        self.silent: set[str] = set()   # IAs of actuators that do not answer (result timeout)
        self.nack: dict[str, int] = {}  # IA → return code of a negative acknowledgement
        self.nack_props: set[tuple[int, int]] = set()  # (obj, PID) whose prop_write the actuators reject
        self.no_load: set[str] = set()  # IAs of dimmers without a lamp: acknowledge, stay off, report nothing
        self.airtime_ms = 4600  # transmit time of the last hour (stats)
        self.budget_used_up = False  # results "budget" (1 % transmit time used up)
        self.values: dict[tuple, str] = {}  # (ia, obj, pid, start) → hex value for prop_read / fp_read
        self.links: dict[tuple[str, int], dict[int, list[str]]] = {}  # (ia, obj) → GO → link table entries (hex)
        self.commands: list[dict[str, Any]] = []
        self.rssi = -60
        self.port: FakeSerial | None = None
        self.monitor = False
        self.devices: list[Device] = []  # devices answering raw telegrams (pairing, transmitter programming)
        self.frames: list[bytes] = []    # raw telegrams sent by the host
        self._config_parts: list[str] = []

    # --- helpers for tests -------------------------------------------------------------------------------------------
    def emit(self, msg: dict[str, Any]) -> None:
        """Send an event to the host (e.g. a button press, a state report)."""
        if self.port is not None:
            self.port.feed(msg)

    def sent(self, cmd: str) -> list[dict[str, Any]]:
        return [c for c in self.commands if c.get("cmd") == cmd]

    def set_state(self, ia: str, ch: int, **state: Any) -> None:
        self.states[(ia, ch)] = {"on": False, "percent": 0} | state

    # --- protocol ------------------------------------------------------------------------------------------------------
    def info(self) -> dict[str, Any]:
        return {
            "product": "enet-bridge", "fw": self.fw, "proto": 1, "chip": "esp32c6", "id": "a0b1c2d3e4f5",
            "radio": {"ok": self.radio_ok, "version": 0x14, "freq_offset": self.freq_offset,
                      "calibrated": self.calibrated, "freqest": self.freqest, "freqest_n": self.freqest_n}
            | ({"led": {"on": self.led["on"]}} if self.radio_led else {}),
            "server": {"on": self.server_on}, "config": dict(self.config), "queue": {"len": 0, "max": 32},
            "clock": True, "uptime_s": 1,
        } | (self._zwa2_info() if self.zwa2 else {})

    def _zwa2_info(self) -> dict[str, Any]:
        return {"chip": "esp32s3", "board": "zwa2", "id": "90706911aaa0",
                "radio": {"ok": self.radio_ok, "modem": self.modem, "modem_proto": 1, "power_dbm": 10.0,
                          "calibrated": True, "led": dict(self.led)}}

    def _cmd_led(self, cid: int, cmd: dict[str, Any]) -> list[dict[str, Any]]:
        if "on" in cmd:
            self.led["on"] = bool(cmd["on"])
        if "brightness" in cmd:
            self.led["brightness"] = int(cmd["brightness"])
        return [self._ok(cid, radio=self.info()["radio"])]

    def handle(self, cmd: dict[str, Any]) -> list[dict[str, Any]]:
        """Messages the bridge sends in response to one command."""
        self.commands.append(cmd)
        name, cid = cmd.get("cmd"), cmd.get("id", 0)
        handler = getattr(self, f"_cmd_{name}", None)
        if handler is None:
            return [{"re": cid, "ok": False, "err": "unknown_cmd", "msg": name}]
        return handler(cid, cmd)

    def _ok(self, cid: int, **extra: Any) -> dict[str, Any]:
        return {"re": cid, "ok": True, **extra}

    def _result(self, cid: int, cmd: dict[str, Any], **extra: Any) -> list[dict[str, Any]]:
        """Immediate reply plus the radio result (or nothing if the actuator is silent: the host times out)."""
        ia = cmd.get("ia", "")
        out = [self._ok(cid)]
        if ia in self.silent:
            return out
        if ia in self.nack:
            return out + [{"ev": "result", "id": cid, "ok": False, "ia": ia, "err": "nack", "rc": self.nack[ia],
                           "tries": 1}]
        if self.budget_used_up:
            return out + [{"ev": "result", "id": cid, "ok": False, "ia": ia, "err": "budget", "tries": 1}]
        return out + [{"ev": "result", "id": cid, "ok": True, "ia": ia, "tries": 1, "rssi": self.rssi, **extra}]

    def _state_event(self, ia: str, ch: int, source: str) -> dict[str, Any]:
        st = self.states.setdefault((ia, ch), {"on": False, "percent": 0})
        return {"ev": "state", "ia": ia, "ch": ch, **st, "source": source, "rssi": self.rssi}

    def _cmd_hello(self, cid: int, cmd: dict[str, Any]) -> list[dict[str, Any]]:
        return [self._ok(cid, **self.info())]

    def _cmd_time(self, cid: int, cmd: dict[str, Any]) -> list[dict[str, Any]]:
        return [self._ok(cid)]

    def _cmd_stats(self, cid: int, cmd: dict[str, Any]) -> list[dict[str, Any]]:
        return [self._ok(cid, rx_ok=10, crc_error=0, corrected=0, invalid=0, overflow=0, tx=5, tx_busy=0,
                         noise_dbm=-105.0, busy_pct=0.5, uptime_s=1, airtime_ms=self.airtime_ms)]

    def _cmd_radio(self, cid: int, cmd: dict[str, Any]) -> list[dict[str, Any]]:
        if "freq_offset" in cmd:
            self.freq_offset = cmd["freq_offset"]
        if cmd.get("save"):
            self.calibrated = True
        return [self._ok(cid, radio=self.info()["radio"])]

    def _cmd_server(self, cid: int, cmd: dict[str, Any]) -> list[dict[str, Any]]:
        if "on" in cmd:
            self.server_on = bool(cmd["on"])
        return [self._ok(cid, on=self.server_on)]

    def _cmd_monitor(self, cid: int, cmd: dict[str, Any]) -> list[dict[str, Any]]:
        self.monitor = bool(cmd.get("on"))
        return [self._ok(cid)]

    def _cmd_diag(self, cid: int, cmd: dict[str, Any]) -> list[dict[str, Any]]:
        return [self._ok(cid), {"ev": "diag", "rssi_min": -110, "rssi_max": -90, "grundrauschen": -105.0}]

    def _cmd_config(self, cid: int, cmd: dict[str, Any]) -> list[dict[str, Any]]:
        if cmd.get("part") == 0:
            self._config_parts = []
        self._config_parts.append(cmd.get("data", ""))
        out = [self._ok(cid)]
        if cmd.get("last"):
            blob = "".join(self._config_parts)
            self.config = {"valid": True, "crc": blob[-4:], "channels": 0, "scenes": 0, "keys": 0}
            out.append({"ev": "config", "ok": True, **self.config})
        return out

    def _cmd_state(self, cid: int, cmd: dict[str, Any]) -> list[dict[str, Any]]:
        known = [self._state_event(ia, ch, "cache") for (ia, ch) in self.states]
        return [self._ok(cid, count=len(known)), *known]

    def _cmd_poll(self, cid: int, cmd: dict[str, Any]) -> list[dict[str, Any]]:
        out = self._result(cid, cmd, ch=cmd.get("ch"), type="read")
        if len(out) > 1 and out[1].get("ok"):
            out.insert(1, self._state_event(cmd["ia"], cmd["ch"], "poll"))
        return out

    def _switch(self, cid: int, cmd: dict[str, Any], **state: Any) -> list[dict[str, Any]]:
        out = self._result(cid, cmd, ch=cmd.get("ch"), type="set")
        if len(out) > 1 and out[1].get("ok") and cmd["ia"] not in self.no_load:
            self.states.setdefault((cmd["ia"], cmd["ch"]), {"on": False, "percent": 0}).update(state)
            out.append(self._state_event(cmd["ia"], cmd["ch"], "status"))
        return out

    def _cmd_switch(self, cid: int, cmd: dict[str, Any]) -> list[dict[str, Any]]:
        on = bool(cmd.get("on"))
        return self._switch(cid, cmd, on=on, percent=100 if on else 0)

    def _cmd_dim(self, cid: int, cmd: dict[str, Any]) -> list[dict[str, Any]]:
        p = int(cmd.get("percent", 0))
        return self._switch(cid, cmd, on=p > 0, percent=p)

    def _cmd_cover(self, cid: int, cmd: dict[str, Any]) -> list[dict[str, Any]]:
        action = cmd.get("action")
        st = self.states.setdefault((cmd["ia"], cmd["ch"]), {"on": False, "percent": 0, "kind": "blind", "slat": 0})
        if action in ("up", "down"):
            st["percent"] = 0 if action == "up" else 100
        elif action == "position":
            st["percent"] = round(int(cmd.get("raw", 0)) * 100 / 255)
        elif action == "slat":
            st["slat"] = int(cmd.get("percent", 0))
        st["on"] = st["percent"] > 0
        return self._switch(cid, cmd, **st)

    def _cmd_scene_call(self, cid: int, cmd: dict[str, Any]) -> list[dict[str, Any]]:
        return self._result(cid, cmd, type="scene_call", ga=cmd.get("ga"))

    def _prop(self, cmd: dict[str, Any]) -> str:
        key = (cmd.get("ia"), cmd.get("obj"), cmd.get("pid"), cmd.get("start"))
        return self.values.get(key, "00" * int(cmd.get("count", 1)))

    def _cmd_prop_read(self, cid: int, cmd: dict[str, Any]) -> list[dict[str, Any]]:
        return self._result(cid, cmd, type="prop_read", obj=cmd.get("obj"), pid=cmd.get("pid"),
                            start=cmd.get("start"), value=self._prop(cmd))

    def _cmd_prop_write(self, cid: int, cmd: dict[str, Any]) -> list[dict[str, Any]]:
        if (cmd.get("obj"), cmd.get("pid")) in self.nack_props:
            return [self._ok(cid), {"ev": "result", "id": cid, "ok": False, "ia": cmd.get("ia"), "err": "nack",
                                    "rc": 1, "type": "prop_write", "tries": 1}]
        key = (cmd.get("ia"), cmd.get("obj"), cmd.get("pid"), cmd.get("start"))
        self.values[key] = cmd.get("data", "")
        return self._result(cid, cmd, type="prop_write", obj=cmd.get("obj"), pid=cmd.get("pid"),
                            start=cmd.get("start"))

    def _cmd_fp_read(self, cid: int, cmd: dict[str, Any]) -> list[dict[str, Any]]:
        if cmd.get("pid") == 63 and (cmd.get("ia"), cmd.get("obj")) in self.links:  # link table: 00 00 GO idx
            data = bytes.fromhex(cmd.get("data", ""))
            table = self.links[(cmd["ia"], cmd["obj"])]
            go, idx = data[2], data[3]
            entries = table.get(go, [])
            if idx < len(entries):
                return self._result(cid, cmd, type="fp_read", obj=cmd["obj"], pid=63, value=entries[idx])
            return [self._ok(cid), {"ev": "result", "id": cid, "ok": False, "ia": cmd["ia"], "err": "nack", "rc": 255,
                                    "type": "fp_read", "tries": 1}]
        key = (cmd.get("ia"), cmd.get("obj"), cmd.get("pid"), cmd.get("data"))
        if key in self.values:
            return self._result(cid, cmd, type="fp_read", obj=cmd.get("obj"), pid=cmd.get("pid"),
                                value=self.values[key])
        # no such entry: negative return code (e.g. end of the link table)
        return [self._ok(cid), {"ev": "result", "id": cid, "ok": False, "ia": cmd.get("ia"), "err": "nack", "rc": 1,
                                "type": "fp_read", "tries": 1}]

    def _cmd_fp_cmd(self, cid: int, cmd: dict[str, Any]) -> list[dict[str, Any]]:
        data = cmd.get("data", "")
        if cmd.get("pid") == 63 and data.startswith("02") and (cmd.get("ia"), cmd.get("obj")) in self.links:
            for entries in self.links[(cmd["ia"], cmd["obj"])].values():  # delete: 02 00 SN GA GO
                entries[:] = [e for e in entries if e[2:] != data[4:]]
        elif cmd.get("pid") == 63 and data.startswith("00") and cmd.get("ia"):  # create: 00 00 SN GA GO
            table = self.links.setdefault((cmd["ia"], cmd["obj"]), {})
            table.setdefault(int(data[-4:], 16), []).append("00" + data[4:])
        return self._result(cid, cmd, type="fp_cmd", obj=cmd.get("obj"), pid=cmd.get("pid"))

    def _cmd_np_write(self, cid: int, cmd: dict[str, Any]) -> list[dict[str, Any]]:
        return self._result(cid, cmd, type="np_write")

    def _cmd_read(self, cid: int, cmd: dict[str, Any]) -> list[dict[str, Any]]:
        value = self.values.get((cmd.get("ia"), "read", cmd.get("handle")), "00")
        return self._result(cid, cmd, type="read", handle=cmd.get("handle"), value=value)

    def _cmd_set(self, cid: int, cmd: dict[str, Any]) -> list[dict[str, Any]]:
        return self._result(cid, cmd, type="set", handle=cmd.get("handle"))

    def _cmd_send(self, cid: int, cmd: dict[str, Any]) -> list[dict[str, Any]]:
        """A raw telegram: the simulated devices on the air answer it (seen by the host in monitor mode)."""
        out: list[dict[str, Any]] = [self._ok(cid)]
        frame = bytes.fromhex(cmd.get("frame", ""))
        self.frames.append(frame)
        for device in self.devices:
            if device.offset is not None and device.offset != self.freq_offset:
                continue  # the bridge is off frequency for this device: it does not hear it
            for reply in device.receive(frame):
                if self.monitor:
                    out.append({"ev": "telegram", "dir": "rx", "data": reply.hex(), "rssi": self.rssi})
        return out

    def _cmd_reboot(self, cid: int, cmd: dict[str, Any]) -> list[dict[str, Any]]:
        return [self._ok(cid)]


class FakeSerial:
    """Enough of pyserial's Serial for bridge.py: open/close, read with timeout, write, in_waiting."""

    def __init__(self, sim: BridgeSim) -> None:
        self._sim = sim
        self._buf = bytearray()
        self._cond = threading.Condition()
        self._open = False
        self.baudrate, self.timeout, self.dtr, self.rts = 115200, 0.2, False, False
        self.name = self.port = "/dev/simulated-bridge"

    def open(self) -> None:
        if self._sim.unplugged:
            raise serial.SerialException("device not found")
        self._open = True
        self._sim.port = self

    def close(self) -> None:
        with self._cond:
            self._open = False
            self._cond.notify_all()

    def feed(self, msg: dict[str, Any]) -> None:
        with self._cond:
            self._buf += (json.dumps(msg) + "\n").encode()
            self._cond.notify_all()

    def feed_raw(self, data: bytes) -> None:
        with self._cond:
            self._buf += data
            self._cond.notify_all()

    @property
    def in_waiting(self) -> int:
        return len(self._buf)

    def read(self, n: int = 1) -> bytes:
        with self._cond:
            if not self._open or self._sim.unplugged:
                raise serial.SerialException("device disconnected")
            if not self._buf:
                self._cond.wait(self.timeout)
            if not self._open:  # closed while waiting (release, unload)
                raise serial.SerialException("port closed")
            data = bytes(self._buf[:n])
            del self._buf[:n]
            return data

    def write(self, data: bytes) -> int:
        if not self._open or self._sim.unplugged:
            raise serial.SerialException("write failed")
        for line in data.decode().splitlines():
            cmd = json.loads(line)
            if self._sim.answers:
                for msg in self._sim.handle(cmd):
                    self.feed(msg)
            else:
                self._sim.commands.append(cmd)
        return len(data)


# --- eNet devices on the air (raw telegrams) ---------------------------------------------------------------------

SRV_IA = 0x7FFF


def telegram(addr: bytes, doa: bool, group: bool, src: int, dst: int, apci: int, data: bytes) -> bytes:
    """KNX RF telegram without CRCs (layout as knxrf.h)."""
    b = bytearray([0, 0x44, 0xFF, 0x02]) + addr
    b += bytes([0x00, src >> 8, src & 255, dst >> 8, dst & 255, (0x80 if group else 0) | 6 << 4 | (1 if doa else 0),
                (apci >> 8) & 3, apci & 255]) + data
    b[0] = len(b) - 1
    return bytes(b)


class Device:
    """An eNet device in factory state that can be paired: answers the server's search while in learning mode, takes
    over domain and address, reports its product number and GA base."""

    @classmethod
    def paired(cls, sn: str, product: str, domain: str, ia: str) -> Device:
        """A device that belongs to the installation already."""
        d = cls(sn, product, learning=False)
        a, b, c = (int(x) for x in ia.split("."))
        d.domain, d.ia = bytes.fromhex(domain), a << 12 | b << 8 | c
        return d

    def __init__(self, sn: str, product: str, ga_base: int = 1, learning: bool = True) -> None:
        self.sn = bytes.fromhex(sn)
        self.product = bytes.fromhex(product)  # as the device reports it: ffff + 4 bytes
        self.domain = bytes(6)
        self.ia = 0
        self.ga_base = ga_base
        self.learning = learning
        self.awake_on_request = True  # transmitter: someone presses a key when asked
        self.offset: int | None = None  # frequency correction the bridge needs to hear this device (None: any)
        self.lost_domain_answers = 0  # domain reads (0x3EC) that get no answer, e.g. a lost telegram

    def _reply(self, apci: int, data: bytes) -> bytes:
        return telegram(self.sn, False, False, self.ia, SRV_IA, apci, data)

    def receive(self, f: bytes) -> list[bytes]:
        if len(f) < 18:
            return []
        apci = (f[16] & 3) << 8 | f[17]
        data = f[18:]
        if apci == 0x3E3:  # search
            return [self._reply(0x3E2, self.domain)] if self.learning else []
        if apci == 0x3DA and data[3:9] == self.sn:  # read product number
            return [self._reply(0x3DB, data[:3] + self.product)]
        if apci == 0x3E4 and data[:3] == bytes.fromhex("c35147") and data[3:9] == self.sn:  # select
            return [self._reply(0x3DB, data[:3] + b"\x00")]
        if apci == 0x3EE and data[:6] == self.sn:  # domain write
            self.domain = data[6:12]
            return []
        if apci == 0x3EC and data[:6] == self.sn:  # domain read
            if self.lost_domain_answers:
                self.lost_domain_answers -= 1
                return []
            return [self._reply(0x3ED, self.sn + self.domain)]
        if apci == 0x3DE and data[:6] == self.sn:  # address write
            self.ia = int.from_bytes(data[6:8], "big")
            return []
        if apci == 0x3DC and data[:6] == self.sn:  # address read
            return [telegram(self.domain, True, False, self.ia, SRV_IA, 0x3DD, self.sn)]
        dst = f[13] << 8 | f[14]
        if apci == 0x381 and dst == self.ia and self.ia:  # A_Restart: 02 = factory reset, 06 c = links of channel c
            reply = telegram(self.domain, True, False, self.ia, SRV_IA, 0x3A1, b"")
            if data[:1] == b"\x02":
                self.domain, self.ia = bytes(6), 0
            return [reply]
        if apci == 0x3E4 and data[:3] == bytes.fromhex("c35148") and data[3:9] == self.sn:  # wake a transmitter
            return [self._reply(0x3DB, data[:3] + b"\x00")] if self.awake_on_request else []
        if apci == 0x2C8 and dst == self.ia and self.ia:  # FuncProp state read: factory entry of GO 1
            entry = bytes([1]) + self.sn + bytes([self.ga_base, 1]) + (1).to_bytes(2, "big")
            return [telegram(self.domain, True, False, self.ia, SRV_IA, 0x2C9, bytes([3, 0x3F, 0]) + entry)]
        return []
