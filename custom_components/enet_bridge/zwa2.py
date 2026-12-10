"""Home Assistant Connect ZWA-2 as eNet bridge: flashing both chips over USB.

The stick has an ESP32-S3 (USB bridge, with our firmware: the eNet bridge) and an EFR32ZG23 (radio chip, with our
firmware: the radio modem). Both are reached through the command mode of the USB bridge, which the original
Nabu Casa firmware and ours share: set the baud rates 150, 300, 600 in this order, then send
  BZ  radio chip into its Gecko bootloader (XMODEM upload of a .gbl, then "2" runs it)
  BE  ESP32-S3 into its ROM bootloader (esptool; the stick re-enumerates as "USB JTAG/serial debug unit")
  RZ  reset the radio chip (our firmware: also ends the pass-through to the bootloader)

The USB serial number is the MAC of the ESP32-S3 in every mode (ROM: with colons), so the stick is found again
under /dev/serial/by-id after each re-enumeration:
  original   usb-Nabu_Casa_ZWA-2_<MAC>-if00
  ours       usb-eNet_Bridge_eNet_Bridge_<MAC>-if00
  ROM        usb-Espressif_USB_JTAG_serial_debug_unit_<MA:C>-if00

Everything here blocks (serial I/O, esptool) and runs in the executor.
"""
from __future__ import annotations

import glob
import tempfile
import logging
import time
from collections.abc import Callable
from pathlib import Path

try:
    from .texts import tr
except ImportError:  # loaded without the package (tests)
    from texts import tr  # type: ignore[no-redef]

_LOGGER = logging.getLogger(__name__)

BY_ID = "/dev/serial/by-id"
ORIGINAL_NAME = "nabu_casa_zwa-2"
OURS_NAME = "enet_bridge_enet_bridge"
# ROM bootloader of the ESP32-S3: after "BE" from our firmware the USB-Serial/JTAG unit, after "BE" from the Nabu Casa
# bridge its USB-OTG download mode (seen on the device)
ROM_NAMES = ("espressif_usb_jtag_serial_debug_unit", "espressif_esp32-s3")

TRIGGER_BAUDS = (150, 300, 600)
RADIO_BAUD = 115200
NVS_OFFSET, NVS_SIZE = 0x9000, 0x5000  # partitions_zwa2.csv

# XMODEM-CRC (Gecko bootloader)
SOH, EOT, ACK, NAK, CAN, CRC_REQ = 0x01, 0x04, 0x06, 0x15, 0x18, ord("C")
BLOCK = 128


def _name(port: str) -> str:
    return port.rsplit("/", 1)[-1].lower()


def is_original(port: str) -> bool:
    """ZWA-2 with the Nabu Casa firmware (Z-Wave)."""
    return ORIGINAL_NAME in _name(port)


def is_ours(port: str) -> bool:
    """ZWA-2 with the eNet bridge firmware."""
    return OURS_NAME in _name(port)


def mac_of(port: str) -> str | None:
    """MAC (12 hex digits, upper case) from the by-id name of a ZWA-2 in any mode."""
    name = port.rsplit("/", 1)[-1]
    for prefix in ("usb-Nabu_Casa_ZWA-2_", "usb-eNet_Bridge_eNet_Bridge_", "usb-Espressif_USB_JTAG_serial_debug_unit_",
                   "usb-Espressif_ESP32-S3_"):
        if name.startswith(prefix):
            mac = name[len(prefix):].split("-if", 1)[0].replace(":", "").upper()
            return mac if len(mac) == 12 else None
    return None


def originals() -> list[str]:
    """Attached ZWA-2 sticks that still run the Nabu Casa firmware."""
    return sorted(p for p in glob.glob(f"{BY_ID}/*") if is_original(p))


def find_port(kind: str | tuple[str, ...], mac: str, timeout: float = 15.0) -> str:
    """Wait until the ZWA-2 with this MAC appears in the given mode (ORIGINAL_NAME, OURS_NAME, ROM_NAMES)."""
    kinds = (kind,) if isinstance(kind, str) else kind
    deadline = time.monotonic() + timeout
    while True:
        for p in glob.glob(f"{BY_ID}/*"):
            if any(k in _name(p) for k in kinds) and mac_of(p) == mac:
                return p
        if time.monotonic() >= deadline:
            raise RuntimeError(tr("zwa2_nicht_gefunden", mac=mac, modus=" / ".join(kinds)))
        time.sleep(0.25)


def command(port: str, cmd: bytes) -> None:
    """Command mode of the USB bridge: the trigger baud rates, then the command (like universal-silabs-flasher)."""
    import serial

    for baud in TRIGGER_BAUDS:
        with serial.Serial(port, baud, timeout=0.2) as s:
            time.sleep(0.1)
            if baud == TRIGGER_BAUDS[-1]:
                s.write(cmd)
                s.flush()
    time.sleep(0.5)


# --- Radio chip: Gecko bootloader, XMODEM -------------------------------------------------------------------------

def crc16_xmodem(data: bytes) -> int:
    crc = 0
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def xmodem_send(ser, data: bytes, progress: Callable[[float], None] | None = None,
                start_timeout: float = 10.0) -> None:
    """XMODEM-CRC with 128-byte blocks over an open port (read/write); raises RuntimeError on failure."""
    deadline = time.monotonic() + start_timeout
    while True:  # the receiver asks for CRC mode with "C"
        c = ser.read(1)
        if c and c[0] == CRC_REQ:
            break
        if c and c[0] == CAN:
            raise RuntimeError(tr("zwa2_xmodem_abbruch", block=0))
        if time.monotonic() >= deadline:
            raise RuntimeError(tr("zwa2_xmodem_bereit"))
    blocks = [data[i:i + BLOCK] for i in range(0, len(data), BLOCK)] or [b""]
    for n, chunk in enumerate(blocks, start=1):
        chunk = chunk.ljust(BLOCK, b"\xff")
        crc = crc16_xmodem(chunk)
        packet = bytes((SOH, n & 0xFF, 0xFF - (n & 0xFF))) + chunk + bytes((crc >> 8, crc & 0xFF))
        for _attempt in range(10):
            ser.write(packet)
            r = ser.read(1)
            if r and r[0] == ACK:
                break
            if r and r[0] == CAN:
                raise RuntimeError(tr("zwa2_xmodem_abbruch", block=n))
        else:
            raise RuntimeError(tr("zwa2_xmodem_block", block=n))
        if progress:
            progress(n / len(blocks))
    for _attempt in range(10):
        ser.write(bytes((EOT,)))
        r = ser.read(1)
        if r and r[0] == ACK:
            return
    raise RuntimeError(tr("zwa2_xmodem_block", block="EOT"))


def _read_until(ser, marker: bytes, timeout: float) -> bytes:
    buf = b""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        buf += ser.read(64)
        if marker in buf:
            return buf
    _LOGGER.debug("ZWA-2 bootloader: %r not received, got %r", marker, buf[-80:])
    raise RuntimeError(tr("zwa2_bootloader_stumm"))


def _menu(ser) -> None:
    """Bring up the bootloader menu and leave nothing behind it: a newline and "3" each print the menu, so a second
    prompt still in the buffer would later look like a firmware that does not start."""
    ser.write(b"\n")
    _read_until(ser, b"BL > ", 5)
    time.sleep(0.2)
    ser.reset_input_buffer()


def flash_radio(port: str, gbl: bytes, progress: Callable[[float], None] | None = None) -> None:
    """Write a .gbl to the radio chip: bootloader via "BZ", XMODEM upload, run it, end the pass-through ("RZ").
    Works with the original firmware of the stick and with ours (the stick stays on the same port)."""
    import serial

    command(port, b"BZ")
    with serial.Serial(port, RADIO_BAUD, timeout=1) as ser:
        # The USB bridge sets its radio UART from the host's line coding. On Linux, opening at 115200 after the
        # trigger rates left it at 300 baud (seen on the device; macOS sends the rate on open): change it once while
        # the port is open, so the bridge surely receives 115200.
        ser.baudrate = RADIO_BAUD // 2
        time.sleep(0.2)
        ser.baudrate = RADIO_BAUD
        time.sleep(0.2)
        ser.reset_input_buffer()
        # Gecko bootloader menu ("1. upload gbl / 2. run / 3. ebl info", prompt "BL > "): "ebl info" prints it
        _menu(ser)
        ser.write(b"1")
        xmodem_send(ser, gbl, progress)
        status = _read_until(ser, b"Serial upload ", 10) + ser.read(16)
        if b"Serial upload complete" not in status:
            _LOGGER.debug("ZWA-2 bootloader upload status: %r", status[-60:])
            raise RuntimeError(tr("zwa2_abgelehnt"))
        _menu(ser)
        ser.write(b"2")  # run; if the menu comes back, the firmware did not start
        if b"BL > " in ser.read(200):
            raise RuntimeError(tr("zwa2_startet_nicht"))
    command(port, b"RZ")  # our bridge firmware: back from pass-through to the modem driver


# --- ESP32-S3: ROM bootloader, esptool ----------------------------------------------------------------------------

def flash_esp(port: str, image: tuple[tuple[str, Path], ...], erase_nvs: bool = False) -> str:
    """Write the bridge firmware to the ESP32-S3: ROM bootloader via "BE", esptool on the re-enumerated port,
    reset. Returns the port of the stick with our firmware (by-id name changes when converting)."""
    import esptool

    mac = mac_of(port)
    if not mac:
        raise RuntimeError(tr("zwa2_kein_stick", port=port))
    command(port, b"BE")
    rom = find_port(ROM_NAMES, mac)
    # One esptool run only: in the USB-OTG download mode (after "BE" from the Nabu Casa bridge) the ROM re-enumerates
    # when esptool ends, a second run finds no port (seen on the device). Watchdog reset: after "BE" from our
    # firmware (forced download boot) a hard reset via RTS stays in the ROM bootloader.
    argv = ["--chip", "esp32s3", "--port", rom, "--baud", "460800", "--before", "no-reset", "--after",
            "watchdog-reset", "write-flash", "-z"]
    with tempfile.TemporaryDirectory() as tmp:
        if erase_nvs:  # converting: blank NVS (0xFF), the Nabu Casa firmware leaves its own data there
            blank = Path(tmp) / "nvs_blank.bin"
            blank.write_bytes(b"\xff" * NVS_SIZE)
            argv += [hex(NVS_OFFSET), str(blank)]
        for address, file_ in image:
            argv += [address, str(file_)]
        _esptool(esptool, argv)
    return find_port(OURS_NAME, mac, timeout=20)


def _esptool(esptool, argv: list[str]) -> None:
    _LOGGER.info("ZWA-2: esptool %s", " ".join(argv))
    try:
        esptool.main(argv)
    except SystemExit as err:
        if err.code not in (0, None):
            raise RuntimeError(tr("esptool_ende", rc=err.code)) from err
