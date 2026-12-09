"""Bundled bridge firmware (firmware.py): bundle version, chip detection and flashing via esptool (mocked)."""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from custom_components.enet_bridge import firmware


@pytest.fixture
def bundle(tmp_path: Path):
    for chip, files in firmware.IMAGE.items():
        (tmp_path / chip).mkdir()
        for _, f in files:
            (tmp_path / chip / f).write_bytes(b"\0")
    (tmp_path / "version.txt").write_text("1.2.3\n")
    with patch.object(firmware, "FW_DIR", tmp_path):
        yield tmp_path


def test_bundled_version(bundle: Path) -> None:
    assert firmware.bundled() == "1.2.3"
    (bundle / "esp32" / "firmware.bin").unlink()
    assert firmware.bundled() is None  # incomplete
    (bundle / "version.txt").unlink()
    assert firmware.bundled() is None


def test_version_tuple() -> None:
    assert firmware.version_tuple("0.16.13") == (0, 16, 13)
    assert firmware.version_tuple("x.1") == () and firmware.version_tuple(None) == ()


def test_detect_chip() -> None:
    port = MagicMock()
    esp = SimpleNamespace(CHIP_NAME="ESP32-C6", _port=port)
    with patch.dict(sys.modules, {"esptool.cmds": SimpleNamespace(detect_chip=lambda p: esp)}):
        assert firmware.detect_chip("/dev/ttyUSB0") == "esp32c6"
    port.close.assert_called_once()


@pytest.mark.parametrize(("code", "fails"), [(None, False), (0, False), (2, True)])
def test_flash(bundle: Path, code, fails: bool) -> None:
    def main(argv):
        assert argv[:4] == ["--chip", "esp32c6", "--port", "/dev/x"]
        assert str(bundle / "esp32c6" / "bootloader.bin") in argv
        if code is not None:
            raise SystemExit(code)

    with patch.dict(sys.modules, {"esptool": SimpleNamespace(main=main)}), \
            patch.object(firmware, "detect_chip", return_value="esp32c6"):
        if fails:
            with pytest.raises(RuntimeError):
                firmware.flash("/dev/x")
        else:
            firmware.flash("/dev/x")


def test_flash_unknown_chip(bundle: Path) -> None:
    with patch.dict(sys.modules, {"esptool": SimpleNamespace(main=None)}), pytest.raises(RuntimeError):
        firmware.flash("/dev/x", "esp32s3")
