"""The "FitPro" protocol that iFIT treadmill consoles speak over Bluetooth.

Three layers, described with sources in ``docs/protocol.md``:

* 20-byte Bluetooth chunks: a header ``FE 02 <length> <chunks>``, then
  ``<index> <size> <data>`` with ``FF`` as the index of the last chunk.
* A message: ``02 04 02 <n>`` (to the console) or ``01 04 02 <n>`` (from it),
  followed by a frame of n bytes.
* The frame: ``<device> <length> <command> <content> <checksum>``. Replies have
  a status byte as the first byte of their content.

Only write_content() builds a request that changes anything, and only the target
speed and incline. Nothing here can start, pause or stop the belt.

Pure Python with no Home Assistant or bleak imports.
"""

from __future__ import annotations

from dataclasses import dataclass
import struct
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

SERVICE_UUID = "00001533-1412-efde-1523-785feabcd123"
WRITE_UUID = "00001534-1412-efde-1523-785feabcd123"
NOTIFY_UUID = "00001535-1412-efde-1523-785feabcd123"

# Company id the consoles advertise under. The data ends in DD and the
# four-digit code shown on the console, low byte first.
MANUFACTURER_ID = 421

# --- frame devices ---
DEVICE_MAIN = 2
DEVICE_TREADMILL = 4
DEVICE_INCLINE_TRAINER = 5

# --- commands ---
CMD_READ_WRITE = 0x02
CMD_SUPPORTED_DEVICES = 0x80
CMD_DEVICE_INFO = 0x81
CMD_SYSTEM_INFO = 0x82
CMD_VERSION_INFO = 0x84
CMD_SUPPORTED_COMMANDS = 0x88
CMD_VERIFY_SECURITY = 0x90
CMD_SERIAL_NUMBER = 0x95

# --- reply statuses ---
STATUS_DONE = 2
STATUS_SECURITY_BLOCK = 8

STATUS_NAMES = {
    0: "device not supported",
    1: "command not supported",
    2: "done",
    3: "in progress",
    4: "failed",
    5: "time left",
    7: "unknown failure",
    8: "security block",
    9: "communication failed",
}

CHUNK_SIZE = 20
CHUNK_DATA = CHUNK_SIZE - 2
CHUNK_HEADER = 0xFE
CHUNK_LAST = 0xFF

# Boards with this software version or lower need no activation code.
LAST_VERSION_WITHOUT_SECURITY = 75
ACTIVATION_CODE_SIZE = 36


class ProtocolError(ValueError):
    """Bytes from the console don't follow the protocol."""


def checksum(data: bytes) -> int:
    """The low byte of the sum of every byte."""
    return sum(data) & 0xFF


def build_frame(device: int, command: int, content: bytes = b"") -> bytes:
    """Build one command frame."""
    body = bytes([device, len(content) + 4, command]) + content
    return body + bytes([checksum(body)])


def build_chunks(frame: bytes) -> List[bytes]:
    """Wrap a frame and split it into the chunks to write, in order."""
    message = bytes([0x02, 0x04, 0x02, len(frame)]) + frame
    pieces = [message[i : i + CHUNK_DATA] for i in range(0, len(message), CHUNK_DATA)]
    chunks = [bytes([CHUNK_HEADER, 0x02, len(message), len(pieces) + 1])]
    for index, piece in enumerate(pieces):
        marker = CHUNK_LAST if index == len(pieces) - 1 else index
        # The console refuses chunks that aren't padded to 20 bytes.
        chunks.append((bytes([marker, len(piece)]) + piece).ljust(CHUNK_SIZE, b"\0"))
    return chunks


@dataclass(frozen=True)
class Reply:
    """A reply frame whose length and checksum have been checked."""

    device: int
    command: int
    status: int
    data: bytes  # everything after the status byte
    frame: bytes  # the whole frame

    @property
    def status_name(self) -> str:
        """The status in words."""
        return STATUS_NAMES.get(self.status, f"status {self.status}")


def parse_message(message: bytes) -> Reply:
    """Check a reassembled message and take it apart."""
    if len(message) < 9 or message[0] != 0x01:
        # A malformed request is answered with just 01 00 00 00.
        raise ProtocolError(f"unexpected message {message.hex()}")
    frame = message[4:]
    if message[3] != len(frame) or frame[1] != len(frame):
        raise ProtocolError(f"wrong length in {message.hex()}")
    if frame[-1] != checksum(frame[:-1]):
        raise ProtocolError(f"wrong checksum in {message.hex()}")
    return Reply(frame[0], frame[2], frame[3], frame[4:-1], frame)


class ChunkAssembler:
    """Put notifications back together into replies."""

    def __init__(self) -> None:
        """Start with nothing received."""
        self._length = 0
        self._count = 0
        self._parts: Optional[List[bytes]] = None

    def feed(self, chunk: bytes) -> Optional[Reply]:
        """Add one notification; return the reply if this completes it.

        Padding after the declared size is ignored: real consoles leave stale
        bytes there.
        """
        if len(chunk) < 2:
            self._parts = None
            raise ProtocolError(f"chunk too short: {chunk.hex()}")
        if chunk[0] == CHUNK_HEADER:
            if len(chunk) < 4:
                self._parts = None
                raise ProtocolError(f"header too short: {chunk.hex()}")
            self._length, self._count, self._parts = chunk[2], chunk[3] - 1, []
            return None
        if self._parts is None:
            raise ProtocolError(f"chunk without a header: {chunk.hex()}")
        parts = self._parts
        last = chunk[0] == CHUNK_LAST
        data = chunk[2 : 2 + chunk[1]]
        if len(data) != chunk[1] or (not last and chunk[0] != len(parts)):
            self._parts = None
            raise ProtocolError(f"chunk out of order or cut short: {chunk.hex()}")
        parts.append(data)
        if not last:
            return None
        self._parts = None
        message = b"".join(parts)
        if len(parts) != self._count or len(message) != self._length:
            raise ProtocolError(f"incomplete message {message.hex()}")
        return parse_message(message)


# ---------- fields ----------
def _u8(b: bytes) -> int:
    return b[0]


def _u16(b: bytes) -> int:
    return int.from_bytes(b, "little")


def _u32(b: bytes) -> int:
    return int.from_bytes(b, "little")


def _speed(b: bytes) -> float:
    return _u16(b) / 100


def _incline(b: bytes) -> float:
    # Signed: treadmills with a decline report negative values.
    return struct.unpack("<h", b)[0] / 100


def _calories(b: bytes) -> float:
    return _u32(b) * 1024 / 100_000_000


@dataclass(frozen=True)
class Pulse:
    """The console's heart-rate reading."""

    bpm: int
    average: int
    source: int


def _pulse(b: bytes) -> Pulse:
    return Pulse(bpm=b[0], average=b[1], source=b[3])


@dataclass(frozen=True)
class Field:
    """One value the console can report."""

    id: int
    name: str
    size: int
    decode: Callable[[bytes], Any]


TARGET_SPEED = Field(0, "target_speed", 2, _speed)
TARGET_INCLINE = Field(1, "target_incline", 2, _incline)
WATTS = Field(3, "watts", 2, _u16)
CURRENT_DISTANCE = Field(4, "current_distance", 4, _u32)
PULSE = Field(10, "pulse", 4, _pulse)
MODE = Field(12, "mode", 1, _u8)
ACTUAL_SPEED = Field(16, "actual_speed", 2, _speed)
ACTUAL_INCLINE = Field(17, "actual_incline", 2, _incline)
CURRENT_TIME = Field(20, "current_time", 4, _u32)
CURRENT_CALORIES = Field(21, "current_calories", 4, _calories)
MAX_INCLINE = Field(27, "max_incline", 2, _incline)
MIN_INCLINE = Field(28, "min_incline", 2, _incline)
MAX_SPEED = Field(30, "max_speed", 2, _speed)
MIN_SPEED = Field(31, "min_speed", 2, _speed)
IDLE_TIMEOUT = Field(34, "idle_timeout", 2, _u16)
PAUSE_TIMEOUT = Field(35, "pause_timeout", 2, _u16)
METRIC = Field(36, "system_units", 1, _u8)
MOTOR_TOTAL_DISTANCE = Field(69, "motor_total_distance", 4, _u32)
TOTAL_TIME = Field(70, "total_time", 4, _u32)

# Never ask for field 49 (maximum pulse): an I_TL console lists it as supported
# but then doesn't answer a read that includes it.
TELEMETRY_FIELDS: Tuple[Field, ...] = (
    TARGET_SPEED,
    TARGET_INCLINE,
    WATTS,
    CURRENT_DISTANCE,
    PULSE,
    MODE,
    ACTUAL_SPEED,
    ACTUAL_INCLINE,
    CURRENT_TIME,
    CURRENT_CALORIES,
)
# Read once per connection, for diagnostics.
MACHINE_FIELDS: Tuple[Field, ...] = (
    MAX_INCLINE,
    MIN_INCLINE,
    MAX_SPEED,
    MIN_SPEED,
    IDLE_TIMEOUT,
    PAUSE_TIMEOUT,
    METRIC,
    MOTOR_TOTAL_DISTANCE,
    TOTAL_TIME,
)


def read_content(fields: Iterable[Field]) -> bytes:
    """Content of a CMD_READ_WRITE command that writes nothing and reads `fields`."""
    ids = [f.id for f in fields]
    if not ids:
        raise ValueError("nothing to read")
    bitmap = bytearray(max(ids) // 8 + 1)
    for i in ids:
        bitmap[i // 8] |= 1 << (i % 8)
    # The leading 0 is the write section: an empty list of fields.
    return bytes([0, len(bitmap)]) + bytes(bitmap)


# The only fields that can be written, with the fields that hold their limits.
WRITABLE: Dict[Field, Tuple[Field, Field]] = {
    TARGET_SPEED: (MIN_SPEED, MAX_SPEED),
    TARGET_INCLINE: (MIN_INCLINE, MAX_INCLINE),
}


def write_content(target: Field, value: float) -> bytes:
    """Content of a CMD_READ_WRITE command that sets one target and reads nothing."""
    if target not in WRITABLE:
        raise ValueError(f"{target.name} must not be written")
    bitmap = bytearray(target.id // 8 + 1)
    bitmap[target.id // 8] = 1 << (target.id % 8)
    data = struct.pack("<h" if target == TARGET_INCLINE else "<H", round(value * 100))
    # The final 0 is the read section. Without it the console drops the connection.
    return bytes([len(bitmap)]) + bytes(bitmap) + data + b"\0"


def decode_fields(fields: Sequence[Field], data: bytes) -> Dict[str, Any]:
    """Decode the values of a read. They come in ascending field order."""
    if len(data) != sum(f.size for f in fields):
        raise ProtocolError(f"expected {len(fields)} values, got {data.hex()}")
    values: Dict[str, Any] = {}
    pos = 0
    for f in sorted(fields, key=lambda f: f.id):
        values[f.name] = f.decode(data[pos : pos + f.size])
        pos += f.size
    return values


# ---------- what the console says about itself ----------
def supported_fields(device_info: Reply) -> "frozenset[int]":
    """Field ids the console lists in its DeviceInfo reply."""
    data = device_info.data
    if len(data) < 9:
        return frozenset()
    bitmap = data[9 : 9 + data[8]]
    return frozenset(i * 8 + bit for i, byte in enumerate(bitmap) for bit in range(8) if byte >> bit & 1)


def firmware_version(version_info: Reply) -> Optional[str]:
    """The firmware version text, e.g. "0.1.06122017.0908"."""
    text = version_info.data[3:].split(b"\x01")[0].split(b"\0")[0]
    return text.decode("ascii", "ignore").strip() or None


def part_number(system_info: Reply) -> Optional[int]:
    """The console's part number, which is also how its serial number starts."""
    return _u32(system_info.data[7:11]) if len(system_info.data) >= 11 else None


def _signed(byte: int) -> int:
    return byte - 256 if byte > 127 else byte


def compute_activation_code(
    device_info: Reply, system_info: Reply, version_info: Reply
) -> Optional[bytes]:
    """The activation code iFIT's app would send, from the console's own replies.

    Returns None if the console needs none or a reply is too short. Sending it
    only makes the console accept commands; it doesn't change anything.
    """
    info, system, version = device_info.data, system_info.data, version_info.data
    if len(info) < 6 or len(system) < 11 or not version:
        return None
    if info[0] <= LAST_VERSION_WITHOUT_SECURITY:
        return None
    # The four bytes are added up as signed numbers.
    serial = sum(_signed(b) << (8 * i) for i, b in enumerate(info[2:6]))
    model, part = _u32(system[3:7]), _u32(system[7:11])
    if (part, model) == (370357, 39915):
        # One production run reports a part number that doesn't match its lock.
        part = 374677
    out = bytearray()
    for i in range(32):
        if not serial >> i & 1:
            mixed = (i + 1) * (i + model)
        elif i < 16:
            mixed = (part << 16 | part >> 16) >> i
        else:
            mixed = part >> i
        out.append((i + 1 ^ mixed) & 0xFF)
    return bytes(out) + struct.pack("<i", _signed(version[0]) * 8)


# ---------- advertisements ----------
def console_code(manufacturer_data: Mapping[int, bytes]) -> Optional[str]:
    """The four-digit code the console shows when pairing, from its advertisement."""
    data = manufacturer_data.get(MANUFACTURER_ID)
    if data is None or len(data) < 3 or data[-3] != 0xDD:
        return None
    return data[:-3:-1].hex().upper()


def is_console(manufacturer_data: Mapping[int, bytes], service_uuids: Iterable[str]) -> bool:
    """Whether an advertisement comes from an iFIT console."""
    return console_code(manufacturer_data) is not None or SERVICE_UUID in {
        u.lower() for u in service_uuids
    }
