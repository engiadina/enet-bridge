"""bridge.py: connection with reconnect and logging, command/response, radio results, configuration upload."""
from __future__ import annotations

import logging
from collections.abc import AsyncGenerator
from unittest.mock import patch

import pytest
import serial
from homeassistant.core import HomeAssistant

from custom_components.enet_bridge import bridge as bridge_module
from custom_components.enet_bridge.bridge import Bridge, BridgeError, foreign_radio, list_ports, network_port, \
    port_opens

from .bridge_sim import BridgeSim, FakeSerial
from .conftest import wait_for


@pytest.fixture
async def bridge(hass: HomeAssistant, sim: BridgeSim, fake_serial: None) -> AsyncGenerator[Bridge]:
    b = Bridge(hass.loop, "/dev/serial/by-id/usb-test-if00")
    b.RECONNECT_S = 0.05
    events: list[dict] = []
    b.add_listener(events.append)
    b.events = events  # type: ignore[attr-defined]
    b.start()
    await wait_for(hass, lambda: b.connected, "connected")
    yield b
    await hass.async_add_executor_job(b.stop)


async def test_hello_and_history(hass: HomeAssistant, bridge: Bridge, sim: BridgeSim) -> None:
    info = await bridge.hello()
    assert info["product"] == "enet-bridge" and bridge.info is info
    assert sim.sent("hello")[0]["time"]
    assert [d for _, d, _ in bridge.history][-2:] == [">", "<"]  # after the connection event
    assert {"ev": "_connection", "connected": True} in bridge.events


async def test_command_rejected(hass: HomeAssistant, bridge: Bridge) -> None:
    with pytest.raises(BridgeError) as err:
        await bridge.command("no_such_command")
    assert err.value.err == "unknown_cmd"


async def test_command_timeout(hass: HomeAssistant, bridge: Bridge, sim: BridgeSim) -> None:
    sim.answers = False
    with pytest.raises(BridgeError) as err:
        await bridge.command("hello", timeout=0.05)
    assert err.value.err == "timeout"


async def test_request_result_nack_and_timeout(hass: HomeAssistant, bridge: Bridge, sim: BridgeSim) -> None:
    result = await bridge.request("poll", ia="0.0.4", ch=1)
    assert result["ok"] and result["tries"] == 1
    assert any(e.get("ev") == "state" and e["ia"] == "0.0.4" for e in bridge.events)

    sim.nack["0.0.4"] = 3
    with pytest.raises(BridgeError) as err:
        await bridge.request("switch", ia="0.0.4", ch=1, on=True)
    assert err.value.err == "nack" and err.value.rc == 3

    sim.silent.add("0.0.5")
    with pytest.raises(BridgeError) as err:
        await bridge.request("switch", ia="0.0.5", ch=1, on=True, timeout=0.05)
    assert err.value.err == "timeout"


async def test_request_rejected_immediately(hass: HomeAssistant, bridge: Bridge) -> None:
    with pytest.raises(BridgeError) as err:
        await bridge.request("no_such_radio_command", ia="0.0.4")
    assert err.value.err == "unknown_cmd"


async def test_reply_timeout_of_a_request(hass: HomeAssistant, bridge: Bridge, sim: BridgeSim) -> None:
    sim.answers = False
    with pytest.raises(BridgeError) as err:
        with patch("custom_components.enet_bridge.bridge.asyncio.wait_for", side_effect=TimeoutError):
            await bridge.request("poll", ia="0.0.4", ch=1)
    assert err.value.err == "timeout"


async def test_listen_only_sends_no_radio_commands(hass: HomeAssistant, bridge: Bridge, sim: BridgeSim) -> None:
    bridge.listen_only_mode = True
    with pytest.raises(BridgeError) as err:
        await bridge.request("switch", ia="0.0.4", ch=1, on=True)
    assert err.value.err == "mithoeren" and str(err.value)  # message for the user, without the code
    with pytest.raises(BridgeError):
        await bridge.command("send", frame="00")
    await bridge.command("stats")  # not a radio command
    assert not sim.sent("switch")


async def test_line_too_long(hass: HomeAssistant, bridge: Bridge) -> None:
    with pytest.raises(BridgeError) as err:
        await bridge.command("config", part=0, data="00" * 300)
    assert err.value.err == "line_too_long"


async def test_upload_config(hass: HomeAssistant, bridge: Bridge, sim: BridgeSim) -> None:
    outcome = await bridge.upload_config(["0a0b", "0c0d1234"])
    assert outcome["ok"] and outcome["crc"] == "1234"
    assert [c["part"] for c in sim.sent("config")] == [0, 1]


async def test_upload_config_rejected_and_unconfirmed(hass: HomeAssistant, bridge: Bridge, sim: BridgeSim) -> None:
    def reject(cid: int, cmd: dict) -> list[dict]:
        out = [{"re": cid, "ok": True}]
        if cmd.get("last"):
            out.append({"ev": "config", "ok": False, "err": "bad_args", "msg": "invalid"})
        return out

    sim._cmd_config = reject  # type: ignore[method-assign]
    with pytest.raises(BridgeError) as err:
        await bridge.upload_config(["00"])
    assert err.value.err == "bad_args"

    sim._cmd_config = lambda cid, cmd: [{"re": cid, "ok": True}]  # type: ignore[method-assign]
    real_wait_for = bridge_module.asyncio.wait_for

    async def no_confirmation(fut, timeout):  # the replies arrive, the config event does not
        if timeout == 3.0:
            fut.cancel()
            raise TimeoutError
        return await real_wait_for(fut, timeout)

    with patch.object(bridge_module.asyncio, "wait_for", no_confirmation):
        with pytest.raises(BridgeError) as err:
            await bridge.upload_config(["00"])
    assert err.value.err == "timeout"


async def test_listener_error_does_not_stop_dispatch(hass: HomeAssistant, bridge: Bridge, sim: BridgeSim,
                                                     caplog: pytest.LogCaptureFixture) -> None:
    def broken(msg: dict) -> None:
        raise RuntimeError("listener bug")

    unsubscribe = bridge.add_listener(broken)
    sim.emit({"ev": "key", "sn": "000a00000009", "ga": 1})
    await wait_for(hass, lambda: any(e.get("ev") == "key" for e in bridge.events), "key event")
    assert "Error while processing" in caplog.text
    unsubscribe()


async def test_noise_and_boot_messages_are_ignored(hass: HomeAssistant, bridge: Bridge, sim: BridgeSim) -> None:
    sim.port.feed_raw(b"ets Jun  8 2016 00:22:57\r\n{not json\n")  # type: ignore[union-attr]
    sim.emit({"ev": "stats_marker"})
    await wait_for(hass, lambda: any(e.get("ev") == "stats_marker" for e in bridge.events), "marker")


async def test_connection_lost_and_restored_logged_once(hass: HomeAssistant, bridge: Bridge, sim: BridgeSim,
                                                        caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="custom_components.enet_bridge.bridge")
    sim.silent.add("0.0.4")  # the request stays open until the connection drops
    pending = hass.async_create_task(bridge.request("poll", ia="0.0.4", ch=1, timeout=5))
    await wait_for(hass, lambda: bridge._results, "request sent")
    sim.unplugged = True
    await wait_for(hass, lambda: not bridge.connected, "disconnected")
    with pytest.raises(BridgeError) as err:
        await pending
    assert err.value.err in ("disconnected", "timeout")
    await hass.async_add_executor_job(bridge._stop.wait, 0.2)  # several failed reconnect attempts
    assert caplog.text.count("Connection to the bridge lost") == 1
    assert "not reachable" not in caplog.text  # the loss was logged; the retries only at debug level
    sim.unplugged = False
    await wait_for(hass, lambda: bridge.connected, "reconnected")
    assert "restored" in caplog.text


async def test_unreachable_at_start_is_logged_once(hass: HomeAssistant, sim: BridgeSim, fake_serial: None,
                                                   caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="custom_components.enet_bridge.bridge")
    sim.unplugged = True
    b = Bridge(hass.loop, "/dev/ttyACM9")
    b.RECONNECT_S = 0.02
    b.start()
    await wait_for(hass, lambda: "not reachable" in caplog.text, "warning")
    await hass.async_add_executor_job(b._stop.wait, 0.15)
    assert caplog.text.count("not reachable") == 1
    sim.unplugged = False
    await wait_for(hass, lambda: b.connected, "connected")
    assert "restored" in caplog.text
    await hass.async_add_executor_job(b.stop)


async def test_release_and_reconnect(hass: HomeAssistant, bridge: Bridge, sim: BridgeSim,
                                     caplog: pytest.LogCaptureFixture) -> None:
    await hass.async_add_executor_job(bridge.release)
    await wait_for(hass, lambda: not bridge.connected, "released")
    with pytest.raises(BridgeError) as err:
        await bridge.command("hello")
    assert err.value.err == "disconnected"
    assert "lost" not in caplog.text  # released on purpose
    bridge.reconnect()
    await wait_for(hass, lambda: bridge.connected, "reconnected")


async def test_close_errors_are_ignored(hass: HomeAssistant, bridge: Bridge) -> None:
    with patch.object(FakeSerial, "close", side_effect=serial.SerialException("gone")):
        bridge._close_port()
    assert bridge._ser is None


def test_port_helpers(tmp_path) -> None:
    assert network_port("socket://raspi:3333") and not network_port("/dev/ttyACM0")
    assert foreign_radio("/dev/serial/by-id/usb-Nabu_Casa_SkyConnect-if00")
    assert not foreign_radio("/dev/serial/by-id/usb-busware_CUL32-if00")
    assert not port_opens(str(tmp_path / "missing"))
    with patch("custom_components.enet_bridge.bridge.serial.serial_for_url") as url:
        assert port_opens("/dev/ttyACM0")
        url.return_value.open.assert_called_once()
    with patch("glob.glob", side_effect=lambda p: ["/dev/serial/by-id/usb-busware-if00",
                                                    "/dev/serial/by-id/usb-Nabu_Casa_ZBT-2-if00"]
               if "by-id" in p else []):
        assert list_ports() == ["/dev/serial/by-id/usb-busware-if00"]
    with patch("glob.glob", side_effect=lambda p: ["/dev/ttyACM0"] if "ACM" in p else []):
        assert list_ports() == ["/dev/ttyACM0"]


async def test_unplugged_while_writing(hass: HomeAssistant, bridge: Bridge, sim: BridgeSim) -> None:
    """The stick is pulled out between sending and writing: the caller gets BridgeError, not the serial error."""
    sim.unplugged = True  # the reader has not noticed yet: the port object still exists
    with pytest.raises(BridgeError) as err:
        await bridge.request("poll", ia="0.0.4", ch=1)
    assert err.value.err == "disconnected"
    with pytest.raises(BridgeError):
        await bridge.command("state")
    sim.unplugged = False
    await wait_for(hass, lambda: bridge.connected, "reconnected")


async def test_request_budget_used_up(hass: HomeAssistant, bridge: Bridge, sim: BridgeSim) -> None:
    """Firmware 0.8.43: the 1 % transmit time of the last hour is used up – readable message."""
    sim.budget_used_up = True
    with pytest.raises(BridgeError) as err:
        await bridge.request("prop_read", ia="0.0.4", obj=3, pid=79, start=1, count=1)
    assert err.value.err == "budget" and "1 %" in str(err.value)
