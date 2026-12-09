"""Fixtures for the integration tests: python -m pytest tests (see requirements_test.txt)."""
from __future__ import annotations

from collections.abc import Generator
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

pytest_plugins = "pytest_homeassistant_custom_component"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(recorder_mock, enable_custom_integrations: None) -> Generator[None]:
    """The integration depends on logbook, which needs the recorder (mocked) – requested before hass."""
    yield


@pytest.fixture
def port(tmp_path: Path) -> str:
    """A serial port that exists (a plain file stands in for the device node)."""
    p = tmp_path / "usb-busware_CUL32_0123-if00"
    p.write_text("")
    return str(p)


@pytest.fixture
def port_opens() -> Generator[None]:
    """Opening the port works (no real serial device in the tests)."""
    with patch("custom_components.enet_bridge.config_flow.port_opens", return_value=True) as m:
        yield m


@pytest.fixture
def mock_setup_entry() -> Generator[AsyncMock]:
    """Creating the entry does not start the integration (no bridge)."""
    with patch("custom_components.enet_bridge.async_setup_entry", return_value=True) as m:
        yield m
