"""Config flow: the three ways of setting up, port checks with recovery, duplicates, reconfigure."""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.enet_bridge.const import CONF_INSTALLATION, CONF_INSTALLATION_DATA, CONF_PORT, DOMAIN
from custom_components.enet_bridge.installation import new_installation

pytestmark = pytest.mark.usefixtures("port_opens", "mock_setup_entry")

FILE_ID = "0b7f3c1e2d4a4e9f8c6b5a4d3e2f1a0b"  # id of an uploaded file (FileSelector expects a UUID)


async def _menu(hass: HomeAssistant, choice: str) -> dict:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == ["export", "neu", "datei"]
    return await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": choice})


async def test_new_installation(hass: HomeAssistant, port: str) -> None:
    result = await _menu(hass, "neu")
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "neu"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_PORT: port})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    installation = result["data"][CONF_INSTALLATION_DATA]
    domain = installation["server"]["domain"]
    assert result["title"] == f"eNet {domain}"
    assert result["data"][CONF_PORT] == port
    assert result["result"].unique_id == domain
    assert installation["geraete"] == []


@pytest.mark.parametrize(
    ("bad_port", "error"),
    [
        ("/dev/serial/by-id/usb-Nabu_Casa_ZBT-2_1234-if00", "port_fremd"),  # radio of another integration
        ("/dev/serial/by-id/does-not-exist", "port_missing"),
    ],
)
async def test_port_errors_and_recovery(hass: HomeAssistant, port: str, bad_port: str, error: str) -> None:
    result = await _menu(hass, "neu")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_PORT: bad_port})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_PORT: error}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_PORT: port})
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_port_does_not_open_and_recovery(hass: HomeAssistant, port: str, port_opens: MagicMock) -> None:
    result = await _menu(hass, "neu")
    port_opens.return_value = False  # held by another program
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_PORT: port})
    assert result["errors"] == {CONF_PORT: "cannot_connect"}
    port_opens.return_value = True
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_PORT: port})
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_network_port_is_not_checked_for_a_file(hass: HomeAssistant, port_opens: MagicMock) -> None:
    result = await _menu(hass, "neu")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_PORT: "socket://raspi:3333"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    port_opens.assert_called_once_with("socket://raspi:3333")


async def test_port_in_use_by_another_installation(hass: HomeAssistant, port: str) -> None:
    MockConfigEntry(domain=DOMAIN, unique_id="000a11111111", data={CONF_PORT: port}).add_to_hass(hass)
    result = await _menu(hass, "neu")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_PORT: port})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "port_in_use"


async def test_installation_file(hass: HomeAssistant, port: str, tmp_path: Path) -> None:
    result = await _menu(hass, "datei")
    assert result["step_id"] == "datei"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PORT: port, CONF_INSTALLATION: str(tmp_path / "missing.json")})
    assert result["errors"] == {CONF_INSTALLATION: "anlage_missing"}

    invalid = tmp_path / "invalid.json"
    invalid.write_text(json.dumps({"foo": 1}))
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PORT: port, CONF_INSTALLATION: str(invalid)})
    assert result["errors"] == {CONF_INSTALLATION: "anlage_invalid"}

    not_json = tmp_path / "broken.json"
    not_json.write_text("{")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PORT: port, CONF_INSTALLATION: str(not_json)})
    assert result["errors"] == {CONF_INSTALLATION: "anlage_invalid"}

    installation = new_installation()
    good = tmp_path / "anlage.json"
    good.write_text(json.dumps(installation))
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PORT: port, CONF_INSTALLATION: str(good)})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_INSTALLATION_DATA] == installation


async def test_same_installation_twice(hass: HomeAssistant, port: str, tmp_path: Path) -> None:
    installation = new_installation()
    MockConfigEntry(domain=DOMAIN, unique_id=installation["server"]["domain"],
                    data={CONF_PORT: "/dev/other"}).add_to_hass(hass)
    good = tmp_path / "anlage.json"
    good.write_text(json.dumps(installation))
    result = await _menu(hass, "datei")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PORT: port, CONF_INSTALLATION: str(good)})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


def _uploaded(path: Path):
    """process_uploaded_file as a context manager that yields the path of the "uploaded" file."""
    cm = MagicMock()
    cm.__enter__.return_value = path
    cm.__exit__.return_value = False
    return cm


async def test_export(hass: HomeAssistant, port: str, tmp_path: Path) -> None:
    installation = new_installation()
    upload = tmp_path / "Anlage.iex"
    upload.write_bytes(b"")
    with patch("custom_components.enet_bridge.config_flow.process_uploaded_file", return_value=_uploaded(upload)), \
            patch("custom_components.enet_bridge.config_flow.iex.read_iex", return_value=installation) as read:
        result = await _menu(hass, "export")
        assert result["step_id"] == "export"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"export": FILE_ID, CONF_PORT: port, "server_aus": False})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    read.assert_called_once_with(upload)
    server = result["data"][CONF_INSTALLATION_DATA]["server"]
    assert server["funktionen"] is True
    assert server["mithoeren"] is True  # the real server may still be running: listen only


async def test_export_server_off(hass: HomeAssistant, port: str, tmp_path: Path) -> None:
    with patch("custom_components.enet_bridge.config_flow.process_uploaded_file", return_value=_uploaded(tmp_path)), \
            patch("custom_components.enet_bridge.config_flow.iex.read_iex", return_value=new_installation()):
        result = await _menu(hass, "export")
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"export": FILE_ID, CONF_PORT: port, "server_aus": True})
    assert result["data"][CONF_INSTALLATION_DATA]["server"]["mithoeren"] is False


async def test_export_invalid_encrypted_and_recovery(hass: HomeAssistant, port: str, tmp_path: Path) -> None:
    encrypted = new_installation()
    encrypted["server"]["verschluesselt"] = True
    with patch("custom_components.enet_bridge.config_flow.process_uploaded_file", return_value=_uploaded(tmp_path)), \
            patch("custom_components.enet_bridge.config_flow.iex.read_iex",
                  side_effect=[ValueError("not a zip"), encrypted, new_installation()]):
        result = await _menu(hass, "export")
        user_input = {"export": FILE_ID, CONF_PORT: port, "server_aus": False}
        result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input)
        assert result["errors"] == {"export": "export_invalid"}
        result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input)
        assert result["errors"] == {"export": "export_encrypted"}
        result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input)
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_export_port_error_keeps_the_form(hass: HomeAssistant) -> None:
    result = await _menu(hass, "export")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"export": FILE_ID, CONF_PORT: "/dev/does-not-exist", "server_aus": False})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_PORT: "port_missing"}


async def test_reconfigure(hass: HomeAssistant, port: str, tmp_path: Path, port_opens: MagicMock) -> None:
    old = tmp_path / "old-port"
    old.write_text("")
    entry = MockConfigEntry(domain=DOMAIN, unique_id="000a12345678", data={CONF_PORT: str(old)})
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_PORT: "/dev/nope"})
    assert result["errors"] == {CONF_PORT: "port_missing"}

    with patch("custom_components.enet_bridge.async_setup_entry", AsyncMock(return_value=True)):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_PORT: port})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_PORT] == port


async def test_reconfigure_keeps_the_current_port_without_opening_it(
        hass: HomeAssistant, port: str, port_opens: MagicMock) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id="000a12345678", data={CONF_PORT: port})
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    port_opens.return_value = False  # held by the running bridge
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_PORT: port})
    assert result["reason"] == "reconfigure_successful"
    port_opens.assert_not_called()


async def test_reconfigure_to_a_port_of_another_installation(hass: HomeAssistant, port: str) -> None:
    MockConfigEntry(domain=DOMAIN, unique_id="000a11111111", data={CONF_PORT: port}).add_to_hass(hass)
    entry = MockConfigEntry(domain=DOMAIN, unique_id="000a22222222", data={CONF_PORT: "/dev/other"})
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_PORT: port})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "port_in_use"


async def test_reconfigure_from_a_foreign_port_offers_no_default(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id="000a12345678",
                            data={CONF_PORT: "/dev/serial/by-id/usb-Nabu_Casa_ZBT-2_1-if00"})
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.FORM
    port_field = next(iter(result["data_schema"].schema))
    assert port_field.default() != entry.data[CONF_PORT]
