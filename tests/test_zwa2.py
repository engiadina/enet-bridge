"""Home Assistant Connect ZWA-2 (zwa2.py): port names in every mode, DTR, flashing both chips against fakes –
the behaviour found on the device (Linux baud rate after the command mode, USB-OTG ROM port, one esptool run)."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from custom_components.enet_bridge import bridge, zwa2

BY_ID = "/dev/serial/by-id/"
MAC = "90706911AAA0"
ORIGINAL = BY_ID + "usb-Nabu_Casa_ZWA-2_90706911AAA0-if00"
OURS = BY_ID + "usb-eNet_Bridge_eNet_Bridge_90706911AAA0-if00"
ROM_JTAG = BY_ID + "usb-Espressif_USB_JTAG_serial_debug_unit_90:70:69:11:AA:A0-if00"
ROM_OTG = BY_ID + "usb-Espressif_ESP32-S3_90:70:69:11:aa:a0-if00"


@pytest.mark.parametrize("port", [ORIGINAL, OURS, ROM_JTAG, ROM_OTG])
def test_mac_in_every_mode(port: str) -> None:
    assert zwa2.mac_of(port) == MAC


def test_other_ports_are_no_zwa2() -> None:
    assert zwa2.mac_of(BY_ID + "usb-Silicon_Labs_CP2102_0001-if00-port0") is None
    assert zwa2.is_original(ORIGINAL) and not zwa2.is_ours(ORIGINAL)
    assert zwa2.is_ours(OURS) and not zwa2.is_original(OURS)


def test_find_port_accepts_both_rom_modes() -> None:
    for rom in (ROM_JTAG, ROM_OTG):
        with patch.object(zwa2.glob, "glob", return_value=[ORIGINAL, rom]):
            assert zwa2.find_port(zwa2.ROM_NAMES, MAC, timeout=0) == rom


def test_find_port_gives_up() -> None:
    with patch.object(zwa2.glob, "glob", return_value=[ORIGINAL]), pytest.raises(RuntimeError):
        zwa2.find_port(zwa2.ROM_NAMES, MAC, timeout=0)


def test_dtr_only_for_our_zwa2() -> None:
    """TinyUSB on the ESP32-S3 sends nothing while DTR is off; other ESP32 boards must not see DTR (auto-reset)."""
    for port, dtr in ((OURS, True), (BY_ID + "usb-Espressif_USB_JTAG_serial_debug_unit_10:BD:A3:8F:43:AC-if00", False)):
        s = MagicMock()
        bridge._line_state(s, port)
        assert s.dtr is dtr and s.rts is False


def test_flash_esp_one_esptool_run_with_blank_nvs(tmp_path: Path) -> None:
    """Converting: NVS blanked in the same esptool run (the USB-OTG ROM re-enumerates after every run), watchdog reset."""
    image = (("0x0", tmp_path / "bootloader.bin"), ("0x8000", tmp_path / "partitions.bin"))
    runs: list[list[str]] = []

    def esptool_run(_esptool, argv):
        runs.append(argv)
        blank = Path(argv[argv.index("0x9000") + 1])
        assert blank.read_bytes() == b"\xff" * 0x5000

    with patch.object(zwa2, "command") as command, \
            patch.object(zwa2, "find_port", side_effect=[ROM_OTG, OURS]) as find, \
            patch.object(zwa2, "_esptool", side_effect=esptool_run), \
            patch.dict("sys.modules", {"esptool": MagicMock()}):
        assert zwa2.flash_esp(ORIGINAL, image, erase_nvs=True) == OURS
    command.assert_called_once_with(ORIGINAL, b"BE")
    assert find.call_args_list[0].args == (zwa2.ROM_NAMES, MAC)
    assert len(runs) == 1
    argv = runs[0]
    assert argv[argv.index("--after") + 1] == "watchdog-reset"
    assert argv[argv.index("--port") + 1] == ROM_OTG
    assert "0x0" in argv and "0x8000" in argv


def test_flash_esp_update_keeps_nvs(tmp_path: Path) -> None:
    runs: list[list[str]] = []
    with patch.object(zwa2, "command"), patch.object(zwa2, "find_port", side_effect=[ROM_JTAG, OURS]), \
            patch.object(zwa2, "_esptool", side_effect=lambda _e, argv: runs.append(argv)), \
            patch.dict("sys.modules", {"esptool": MagicMock()}):
        zwa2.flash_esp(OURS, (("0x10000", tmp_path / "firmware.bin"),))
    assert "0x9000" not in runs[0]


def test_flash_esp_needs_a_zwa2() -> None:
    with patch.dict("sys.modules", {"esptool": MagicMock()}), pytest.raises(RuntimeError):
        zwa2.flash_esp(BY_ID + "usb-FTDI_FT232R-if00-port0", ())


class FakeGecko:
    """The Gecko bootloader behind the USB bridge: menu on newline/"3", XMODEM upload on "1", "2" starts the
    firmware. Counts baud rate changes (Linux: the bridge only follows a change while the port is open)."""

    MENU = b"\r\nGecko Bootloader v3.00.01\r\n1. upload gbl\r\n2. run\r\n3. ebl info\r\n4. erase nvm\r\nBL > "

    def __init__(self, reject: bool = False, stays: bool = False) -> None:
        self.out = bytearray()
        self.received = bytearray()
        self.mode = "menu"
        self.reject, self.stays = reject, stays
        self.bauds: list[int] = []
        self._baudrate = zwa2.RADIO_BAUD

    @property
    def baudrate(self) -> int:
        return self._baudrate

    @baudrate.setter
    def baudrate(self, value: int) -> None:
        self.bauds.append(value)
        self._baudrate = value

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def reset_input_buffer(self) -> None:
        self.out.clear()

    def write(self, data: bytes) -> int:
        if self.mode == "xmodem":
            if data[0] == zwa2.SOH:
                self.received += data[3:3 + zwa2.BLOCK]
                self.out += bytes((zwa2.ACK,))
            elif data[0] == zwa2.EOT:
                self.out += bytes((zwa2.ACK,))
                self.out += b"\r\nSerial upload aborted\r\n" if self.reject else b"\r\nSerial upload complete\r\n"
                self.mode = "menu"
            return len(data)
        for c in data:
            if c in b"\n3":
                self.out += self.MENU
            elif c == ord("1"):
                self.mode = "xmodem"
                self.out += b"begin upload\r\nC"
            elif c == ord("2") and self.stays:
                self.out += self.MENU
        return len(data)

    def read(self, n: int = 1) -> bytes:
        chunk = bytes(self.out[:n])
        del self.out[:n]
        return chunk


@pytest.mark.parametrize("size", [0, 1, 128, 129, 5000])
def test_flash_radio(size: int) -> None:
    gbl = bytes(i & 0xFF for i in range(size))
    gecko = FakeGecko()
    with patch.object(zwa2, "command") as command, patch("serial.Serial", return_value=gecko), \
            patch.object(zwa2.time, "sleep"):
        zwa2.flash_radio(ORIGINAL, gbl)
    assert bytes(gecko.received[:size]) == gbl
    assert gecko.bauds == [zwa2.RADIO_BAUD // 2, zwa2.RADIO_BAUD]  # changed once while open (Linux)
    assert [c.args[1] for c in command.call_args_list] == [b"BZ", b"RZ"]


def test_flash_radio_rejected_or_not_starting() -> None:
    for gecko in (FakeGecko(reject=True), FakeGecko(stays=True)):
        with patch.object(zwa2, "command"), patch("serial.Serial", return_value=gecko), \
                patch.object(zwa2.time, "sleep"), pytest.raises(RuntimeError):
            zwa2.flash_radio(ORIGINAL, b"\x00" * 300)
