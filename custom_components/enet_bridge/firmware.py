"""Bundled bridge firmware (bridge_fw/<chip>/, built by tools/fw_bundle.sh) and flashing via esptool.

One bundle per chip (ESP32-DevKit, XIAO ESP32-C6), shared version in bridge_fw/version.txt. Image as in
tools/flash_raspi.sh: bootloader, partitions, boot_app0, app. The NVS area (configuration, frequency correction,
server switch) is not written and is preserved.

Home Assistant Connect ZWA-2 (package "zwa2", board "zwa2" in the hello): image for the ESP32-S3 plus the radio
modem firmware for the EFR32ZG23 (modem.gbl, version in modem_version.txt); flashing in zwa2.py.
"""
from __future__ import annotations

import logging
from pathlib import Path

from .texts import tr

_LOGGER = logging.getLogger(__name__)

FW_DIR = Path(__file__).parent / "bridge_fw"
_REST = (("0x8000", "partitions.bin"), ("0xe000", "boot_app0.bin"), ("0x10000", "firmware.bin"))
IMAGE: dict[str, tuple[tuple[str, str], ...]] = {
    "esp32": (("0x1000", "bootloader.bin"), *_REST),
    "esp32c6": (("0x0", "bootloader.bin"), *_REST),
    # no OTA, so no boot_app0 (partitions_zwa2.csv)
    "zwa2": (("0x0", "bootloader.bin"), ("0x8000", "partitions.bin"), ("0x10000", "firmware.bin")),
}
ZWA2 = "zwa2"
MODEM_GBL = "modem.gbl"
MODEM_VERSION = "modem_version.txt"
DEFAULT_CHIP = "esp32"  # firmware before 0.8.14 reports no chip – those were ESP32-DevKits only


def _complete(chip: str) -> bool:
    return chip in IMAGE and all((FW_DIR / chip / f).is_file() for _, f in IMAGE[chip])


def bundled() -> str | None:
    """Version of the bundle, or None (no bundle; runs in the executor)."""
    try:
        version = (FW_DIR / "version.txt").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return version if _complete(DEFAULT_CHIP) else None


def package(info: dict) -> str:
    """Firmware package for a bridge from its hello: the board where it needs its own image, otherwise the chip."""
    return ZWA2 if info.get("board") == ZWA2 else info.get("chip", DEFAULT_CHIP)


def bundled_modem() -> str | None:
    """Version of the bundled ZWA-2 radio modem firmware, or None (runs in the executor)."""
    try:
        version = (FW_DIR / ZWA2 / MODEM_VERSION).read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return version if (FW_DIR / ZWA2 / MODEM_GBL).is_file() else None


def zwa2_bundled() -> bool:
    """Both ZWA-2 images are bundled: bridge firmware for the ESP32-S3 and radio modem firmware (in the executor)."""
    return _complete(ZWA2) and bundled_modem() is not None


def flash_modem(port: str, progress=None) -> None:
    """Write the bundled radio modem firmware to the EFR32ZG23 of a ZWA-2 (in the executor; port released)."""
    from . import zwa2

    zwa2.flash_radio(port, (FW_DIR / ZWA2 / MODEM_GBL).read_bytes(), progress)


def version_tuple(version: str | None) -> tuple[int, ...]:
    try:
        return tuple(int(x) for x in (version or "").split("."))
    except ValueError:
        return ()


def detect_chip(port: str) -> str:
    """Detect the chip of an ESP without bridge firmware via esptool ("esp32", "esp32c6", …; in the executor)."""
    from esptool.cmds import detect_chip

    esp = detect_chip(port)
    try:
        return esp.CHIP_NAME.lower().replace("-", "")
    finally:
        esp._port.close()  # noqa: SLF001 – esptool has no public close


def flash(port: str, chip: str | None = None, convert: bool = False) -> str:
    """Write the bundle to the bridge (blocks ~15 s, in the executor; the port must be released).
    chip: package from package() (hello); None = detect via esptool (blank ESP). Returns the port afterwards –
    a ZWA-2 re-enumerates (convert: from the Nabu Casa firmware, also clears its NVS data)."""
    import esptool  # imported only here: installed by HA from the requirements

    chip = chip or detect_chip(port)
    if not _complete(chip):
        raise RuntimeError(tr("chip_nicht_unterstuetzt", chip=chip, chips=", ".join(IMAGE)))
    if chip == ZWA2:
        from . import zwa2

        return zwa2.flash_esp(port, tuple((a, FW_DIR / ZWA2 / f) for a, f in IMAGE[ZWA2]), erase_nvs=convert)
    argv = ["--chip", chip, "--port", port, "--baud", "460800", "write-flash", "-z"]
    for adresse, file_ in IMAGE[chip]:
        argv += [adresse, str(FW_DIR / chip / file_)]
    _LOGGER.info("Flashing bridge firmware: esptool %s", " ".join(argv))
    try:
        esptool.main(argv)
    except SystemExit as err:  # esptool exits via sys.exit on argument and connection errors
        if err.code not in (0, None):
            raise RuntimeError(tr("esptool_ende", rc=err.code)) from err
    return port
