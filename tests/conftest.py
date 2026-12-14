"""Fixtures for iFIT Bluetooth tests.

DEVICE_INFO, SYSTEM_INFO and VERSION_INFO are replies of a real NordicTrack
T 6.5 (console I_TL), as published by the OpenFit project, with the unlock that
iFIT's own app sent in answer to them. They contain no personal data. The
Bluetooth address and the telemetry are made up.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Generator
import time
from typing import Any
from unittest.mock import patch

import pytest

from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.bluetooth import (
    generate_advertisement_data,
    generate_ble_device,
    inject_bluetooth_service_info_bleak,
)

from custom_components.ifit import protocol as p
from custom_components.ifit.const import DOMAIN

ADDRESS = "11:22:33:44:55:66"
TITLE = "Treadmill 12AB"
MANUFACTURER_DATA = {421: bytes.fromhex("02ccf9800004ddab12")}

h = bytes.fromhex
DEVICE_INFO = h("041d8102510103000000000" "00fdbfefbdbfcfbfb0ce71f38c0d31818b6")
SYSTEM_INFO = h("042182026400 01edae0a00d63506007700 33e8030024f400f401000001020000 69")
VERSION_INFO = h("041c840251d200302e312e30363132323031372e30393038012a0346")
UNLOCK = h("0701cec4b0aaa2a8949696aca8a2bad0dccefe14003a52786486a6fc18324aa088020000")

IDLE, RUNNING, PAUSE, RESULTS, KEY_OUT = 1, 2, 3, 4, 8


class FakeConsole:
    """A bleak-like client that behaves like an I_TL console.

    It refuses unpadded chunks, doesn't answer reads that include field 49,
    reports an actual speed of 0 and leaves stale bytes in chunk padding. It
    accepts a change of speed or incline only after the right activation code.
    """

    def __init__(self) -> None:
        """Start switched on and idle."""
        self.values: dict[int, bytes] = {
            0: bytes(2), 1: bytes(2), 3: bytes(2), 4: bytes(4), 10: bytes(4),
            12: bytes([IDLE]), 16: bytes(2), 17: bytes(2), 20: bytes(4), 21: bytes(4),
            27: h("b004"), 28: h("0000"), 30: h("4006"), 31: h("a000"),
            34: h("2c01"), 35: h("2c01"), 36: b"\x00",
            69: (123456).to_bytes(4, "little"), 70: (98765).to_bytes(4, "little"),
        }  # fmt: skip
        # Misbehaviour switches.
        self.locked = False
        self.silent = False
        self.silent_fields = {49}
        self.refused_fields: set[int] = set()
        self.two_byte_system_info = False
        self.device_info = DEVICE_INFO
        self.code: bytes | None = UNLOCK  # None: it needs none
        self.silent_on_wrong_code = False
        self.write_status = p.STATUS_DONE
        self.ignores_writes = False
        self.relocks = 0  # this many writes meet a console that locked itself again
        self.device = p.DEVICE_TREADMILL
        # What happened.
        self.commands: list[int] = []
        self.reads: list[set[int]] = []
        self.writes: list[tuple[int, float]] = []  # applied or not
        self.activated = False
        self.connections = 0
        self.disconnects = 0
        self.lost: Callable[[Any], None] | None = None
        self._introduced = False
        self._message = bytearray()
        self._callback: Callable[[Any, bytearray], None] | None = None

    def set(
        self, *, mode: int, speed: float = 0, incline: float = 0, distance: int = 0,
        seconds: int = 0, kcal: float = 0, bpm: int = 0, pulse_source: int = 0, watts: int = 0,
    ) -> None:  # fmt: skip
        """Set what the console shows."""
        self.values |= {
            0: round(speed * 100).to_bytes(2, "little"),
            1: round(incline * 100).to_bytes(2, "little", signed=True),
            3: watts.to_bytes(2, "little"),
            4: distance.to_bytes(4, "little"),
            10: bytes([bpm, bpm, 0, pulse_source]),
            12: bytes([mode]),
            20: seconds.to_bytes(4, "little"),
            21: round(kcal * 100_000_000 / 1024).to_bytes(4, "little"),
        }

    def drop(self) -> None:
        """Lose the connection, as when the treadmill is switched off."""
        assert self.lost is not None
        self.lost(self)

    # ---------- the parts of BleakClient that are used ----------
    async def start_notify(self, uuid: str, callback: Any) -> None:
        """Subscribe."""
        assert uuid == "00001535-1412-efde-1523-785feabcd123"
        self._callback = callback

    async def disconnect(self) -> None:
        """Disconnect."""
        self.disconnects += 1
        self._introduced = self.activated = False

    async def write_gatt_char(self, uuid: str, data: bytes, response: bool | None = None) -> None:
        """Collect the chunks of a request and answer it."""
        assert uuid == "00001534-1412-efde-1523-785feabcd123"
        assert response is True, "the characteristic only supports writes with response"
        if data[0] == 0xFE:
            assert len(data) == 4 and data[1] == 2
            self._expect, self._chunks, self._message = data[2], data[3] - 1, bytearray()
            return
        if len(data) != 20:
            self._notify(h("01000000"))
            return
        self._message += data[2 : 2 + data[1]]
        self._chunks -= 1
        assert (data[0] == 0xFF) == (self._chunks == 0)
        if data[0] != 0xFF:
            return
        message = bytes(self._message)
        assert len(message) == self._expect and message[:3] == h("020402")
        frame = message[4:]
        assert message[3] == frame[1] == len(frame) and frame[-1] == sum(frame[:-1]) & 0xFF
        if not self.silent:
            self._answer(frame[0], frame[2], frame[3:-1])

    def _notify(self, message: bytes) -> None:
        pieces = [message[i : i + 18] for i in range(0, len(message), 18)]
        chunks = [bytes([0xFE, 2, len(message), len(pieces) + 1])]
        chunks += [
            bytes([0xFF if i == len(pieces) - 1 else i, len(piece)]) + piece
            for i, piece in enumerate(pieces)
        ]
        loop = asyncio.get_running_loop()
        for chunk in chunks:
            padded = chunk + b"\x5a" * (20 - len(chunk))
            loop.call_soon(self._callback, None, bytearray(padded))

    def _frame(self, command: int, status: int, data: bytes = b"") -> None:
        body = bytes([self.device, len(data) + 5, command, status]) + data
        frame = body + bytes([sum(body) & 0xFF])
        self._notify(bytes([1, 4, 2, len(frame)]) + frame)

    def _answer(self, device: int, command: int, content: bytes) -> None:
        self.commands.append(command)
        if command in (0x81, 0x82, 0x84):
            assert device == 2, "asked on the general address"
            if command == 0x82 and len(content) != (2 if self.two_byte_system_info else 3):
                self._frame(command, 4)
                return
            reply = {0x81: self.device_info, 0x82: SYSTEM_INFO, 0x84: VERSION_INFO}[command]
            self._introduced |= command == 0x84
            self._frame(command, 2, reply[4:-1])
            return
        assert device == self.device, "asked on the console's own address"
        if command in (0x80, 0x88):
            self._frame(command, 2, h("020441"))
        elif command == 0x90:
            if content == self.code:
                self.locked, self.activated = False, True
                self._frame(command, 2, b"\x2a")
            elif not self.silent_on_wrong_code:
                self._frame(command, 4)
        elif command == 0x02 and content[0]:
            self._write(content)
        elif command == 0x02:
            self._read(content)
        else:
            raise AssertionError(f"unexpected command 0x{command:02x}")

    def _write(self, content: bytes) -> None:
        assert content[:2] in (b"\x01\x01", b"\x01\x02"), "only the speed or the incline"
        assert len(content) == 5 and content[4] == 0, "an empty read section must follow"
        field = content[1] - 1
        value = int.from_bytes(content[2:4], "little", signed=field == 1) / 100
        self.writes.append((field, value))
        if self.relocks:
            self.relocks -= 1
            self.activated = False
        if self.code is not None and not self.activated:
            self._frame(0x02, 8)
            return
        if self.write_status == p.STATUS_DONE and not self.ignores_writes:
            self.values[field] = content[2:4]
        self._frame(0x02, self.write_status)

    def _read(self, content: bytes) -> None:
        assert content[1] == len(content) - 2
        ids = {i * 8 + b for i, byte in enumerate(content[2:]) for b in range(8) if byte >> b & 1}
        self.reads.append(ids)
        if not self._introduced or ids & self.silent_fields:
            return
        if self.locked:
            self._frame(0x02, 8)
        elif ids & self.refused_fields:
            self._frame(0x02, 4)
        else:
            self._frame(0x02, 2, b"".join(self.values[i] for i in sorted(ids)))


def service_info(
    address: str = ADDRESS,
    manufacturer_data: dict[int, bytes] | None = None,
    uuids: list[str] | None = None,
) -> BluetoothServiceInfoBleak:
    """A treadmill's advertisement as seen now."""
    data = MANUFACTURER_DATA if manufacturer_data is None else manufacturer_data
    return BluetoothServiceInfoBleak(
        name="I_TL",
        address=address,
        device=generate_ble_device(address=address, name="I_TL"),
        rssi=-68,
        manufacturer_data=data,
        service_data={},
        service_uuids=[p.SERVICE_UUID] if uuids is None else uuids,
        source="local",
        advertisement=generate_advertisement_data(local_name="I_TL", manufacturer_data=data),
        connectable=True,
        time=time.monotonic(),
        tx_power=-127,
    )


def switch_on(hass: HomeAssistant) -> None:
    """Make the treadmill advertise."""
    inject_bluetooth_service_info_bleak(hass, service_info())


async def wait_for(condition: Callable[[], Any], timeout: float = 5) -> None:
    """Wait until something is true."""
    async with asyncio.timeout(timeout):
        while not condition():
            await asyncio.sleep(0.005)


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Load custom_components/ in every test."""


@pytest.fixture(autouse=True)
def fast(monkeypatch: pytest.MonkeyPatch) -> None:
    """Shorten every wait."""
    from custom_components.ifit import coordinator, session

    monkeypatch.setattr(session, "REPLY_TIMEOUT", 0.1)
    monkeypatch.setattr(session, "PROBE_TIMEOUT", 0.05)
    for name in ("POLL_IN_WORKOUT", "POLL_IDLE", "POLL_SLEEPING", "LOOK_INTERVAL", "RETRY_MIN"):
        monkeypatch.setattr(coordinator, name, 0.01)
    monkeypatch.setattr(coordinator, "CONFIRM_INTERVAL", 0.01)
    monkeypatch.setattr(coordinator, "SAFETY_KEY_HOLD", 0.15)
    monkeypatch.setattr(coordinator, "WORKOUT_GRACE", 0.3)


@pytest.fixture
def console(request: pytest.FixtureRequest) -> Generator[FakeConsole]:
    """A fresh fake console. Nothing may be changed on it except in tests marked `control`."""
    fake = FakeConsole()
    yield fake
    if request.node.get_closest_marker("control") is None:
        assert fake.writes == []


@pytest.fixture
def mock_connect(console: FakeConsole) -> Generator[Any]:
    """Make the coordinator connect to the fake console."""

    async def connect(_cls: Any, _device: Any, _name: str, **kwargs: Any) -> FakeConsole:
        console.connections += 1
        console.lost = kwargs["disconnected_callback"]
        return console

    with patch(
        "custom_components.ifit.coordinator.establish_connection", side_effect=connect
    ) as mock:
        yield mock


@pytest.fixture
def config_entry(hass: HomeAssistant) -> MockConfigEntry:
    """A config entry for the treadmill."""
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=ADDRESS, title=TITLE, data={CONF_ADDRESS: ADDRESS}
    )
    entry.add_to_hass(hass)
    return entry
