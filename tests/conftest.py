"""Fixtures for the integration tests: python -m pytest tests (see requirements_test.txt)."""
from __future__ import annotations

from collections.abc import AsyncGenerator, Generator
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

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


# --- Integration running against the simulated bridge ---------------------------------------------------------------

import asyncio  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from homeassistant.config_entries import ConfigEntryState  # noqa: E402
from homeassistant.core import HomeAssistant  # noqa: E402
from pytest_homeassistant_custom_component.common import MockConfigEntry  # noqa: E402

from custom_components.enet_bridge import hub as hub_module  # noqa: E402
from custom_components.enet_bridge import pair, sender  # noqa: E402
from custom_components.enet_bridge.const import CONF_INSTALLATION_DATA, CONF_PORT, DOMAIN  # noqa: E402
from custom_components.enet_bridge.params import load_definitions  # noqa: E402

from .bridge_sim import BridgeSim, FakeSerial  # noqa: E402

DEFINITIONS = load_definitions(str(Path(__file__).parents[1] / "custom_components/enet_bridge/definitionen.json"))

# Test installation: one device of each kind (types from the bundled catalogue, made-up serial numbers/addresses)
DEVICES = [
    ("DVT_SA1M", "0.0.4", "000a00000004", "Kitchen", "aktor"),
    ("DVT_SA2M", "0.0.5", "000a00000005", "Living", "aktor"),
    ("DVT_SD1M", "0.0.6", "000a00000006", "Dimmer", "aktor"),
    ("DVT_JA1M", "0.0.7", "000a00000007", "Blind", "aktor"),
    ("DVT_WS3BG", "0.0.9", "000a00000009", "Wall switch", "sender"),
]


def make_installation() -> dict:
    stub = SimpleNamespace(definitions=DEFINITIONS)
    geraete = []
    for typ, ia, sn, name, _ in DEVICES:
        desc, role, channels_, rockers = pair._type_data(stub, typ)
        g = {"name": name, "ia": ia, "sn": sn, "typ": typ, "beschreibung": desc, "rolle": role,
             "kanaele": channels_, "ga_basis": 0, "ga_basis_geprueft": True}
        if role == "sender":
            g["tasten"] = sender.keys_from(g, sender.default_assignment(g), sender.layout(stub, g))
            g["zentral"] = []
        geraete.append(g)
    return {"server": {"ia": "7.15.255", "domain": "000a12345678", "sn": "000a87654321", "verschluesselt": False,
                       "funktionen": True},
            "geraete": geraete, "szenen": []}


def device_entry(typ: str, ia: str, sn: str, name: str) -> dict:
    """Installation entry of a device type from the catalogue (as pairing creates it)."""
    desc, role, channels_, _ = pair._type_data(SimpleNamespace(definitions=DEFINITIONS), typ)
    return {"name": name, "ia": ia, "sn": sn, "typ": typ, "beschreibung": desc, "rolle": role, "kanaele": channels_,
            "ga_basis": 0, "ga_basis_geprueft": True}


@pytest.fixture
def sim() -> BridgeSim:
    s = BridgeSim()
    for typ, ia, _, _, role in DEVICES:
        if role == "aktor":
            for k in pair._type_data(SimpleNamespace(definitions=DEFINITIONS), typ)[2]:
                s.set_state(ia, k["nr"], **({"kind": "blind", "slat": 0} if k["art"] == "jalousie" else {}))
    return s


class _ShortPauses:
    """asyncio for one module of the integration with short pauses (≤ 1 s) skipped: they give real devices time
    (state reports, version reads) and only slow the tests down. Long waits (frequency tracking) stay."""

    def __getattr__(self, name: str):
        return getattr(asyncio, name)

    @staticmethod
    def sleep(delay: float, *args):
        return asyncio.sleep(0 if delay <= 1 else delay, *args)


@pytest.fixture
def fake_serial(sim: BridgeSim) -> Generator[None]:
    """bridge.py opens the simulated bridge instead of a serial port; no waiting before the first sync."""
    from custom_components.enet_bridge import versions as versions_module

    with patch("custom_components.enet_bridge.bridge.serial.serial_for_url",
               side_effect=lambda *a, **k: FakeSerial(sim)), \
            patch.object(hub_module, "SYNC_DELAY_S", 0.0), \
            patch.object(hub_module, "asyncio", _ShortPauses()), \
            patch.object(versions_module, "asyncio", _ShortPauses()):
        yield


@pytest.fixture
def flash(sim: BridgeSim) -> Generator[MagicMock]:
    """Flashing the bridge never runs esptool in the tests; afterwards the bridge reports the bundled version."""
    def flashed(port, *args):
        sim.fw = (Path(__file__).parents[1] / "custom_components/enet_bridge/bridge_fw/version.txt").read_text().strip()
        return port  # like firmware.flash: the port afterwards

    with patch("custom_components.enet_bridge.firmware.flash", side_effect=flashed) as m:
        yield m


async def setup_entry(hass: HomeAssistant, port: str, sim: BridgeSim, installation: dict | None = None,
                      wait_sync: bool = True) -> MockConfigEntry:
    """Set up the integration with an installation against the simulated bridge, optionally until synchronised."""
    # own config directory per test: the integration writes scenes.yaml and blueprints there (HA's shared test
    # directory would carry them into the next test)
    config_dir = Path(port).parent / "config"
    config_dir.mkdir(exist_ok=True)
    (config_dir / "configuration.yaml").touch()  # HA reloads the scene platform from it (scenes.yaml)
    hass.config.config_dir = str(config_dir)
    entry = MockConfigEntry(domain=DOMAIN, unique_id="000a12345678", title="eNet 000a12345678",
                            data={CONF_PORT: port, CONF_INSTALLATION_DATA: installation or make_installation()})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    if wait_sync:
        await wait_synced(hass, entry, sim)
    return entry


async def wait_synced(hass: HomeAssistant, entry: MockConfigEntry, sim: BridgeSim, count: int = 1) -> None:
    """Until the count-th synchronisation (hello) has finished."""
    def synced() -> bool:
        # read the hub every time: a reload (e.g. after deleting a scene) unloads the entry for a moment and
        # creates a new hub
        hub = getattr(entry, "runtime_data", None)
        return (entry.state is ConfigEntryState.LOADED and hub is not None and len(sim.sent("hello")) >= count
                and hub._sync_task is not None and hub._sync_task.done())

    await wait_for(hass, synced, "sync")
    await hass.async_block_till_done()


@pytest.fixture
async def setup_integration(hass: HomeAssistant, port: str, sim: BridgeSim, fake_serial: None, flash: MagicMock):
    """The integration set up with the test installation and synchronised with the simulated bridge."""
    entry = await setup_entry(hass, port, sim)
    yield entry
    await hass.async_block_till_done()  # a reload scheduled by the test (setting that controls others) ends first
    if entry.state.recoverable:
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


@pytest.fixture
async def unload_after(hass: HomeAssistant) -> AsyncGenerator[None]:
    """Unload every entry of the integration after the test (tests that call setup_entry themselves)."""
    yield
    await hass.async_block_till_done()  # a scheduled reload ends first
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state.recoverable:
            await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def wait_for(hass: HomeAssistant, condition, what: str, timeout: float = 5.0) -> None:
    """Let the reader thread and the background tasks run until condition() holds."""
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while not condition():
        if loop.time() > end:
            raise AssertionError(f"timed out waiting for {what}")
        await hass.async_block_till_done(wait_background_tasks=False)
        await asyncio.sleep(0.02)
