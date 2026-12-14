"""Tests for the protocol, against bytes captured from real consoles.

Sources: zwifit's test suite (MIT) and the OpenFit project's published captures
of a NordicTrack T 6.5 (I_TL).
"""

from __future__ import annotations

import pytest

from custom_components.ifit import protocol as p

from .conftest import DEVICE_INFO, MANUFACTURER_DATA, SYSTEM_INFO, UNLOCK, VERSION_INFO

h = bytes.fromhex


# A complete DeviceInfo message of another treadmill, from zwifit's source.
MESSAGE = "0104021c041c810250010300000000000ed3fefbdbfcfb3b0ce71f00c0d3189b"


def reply(frame: bytes) -> p.Reply:
    """Parse a bare frame as if it came from the console."""
    return p.parse_message(bytes([1, 4, 2, len(frame)]) + frame)


def test_first_request_matches_the_ifit_app() -> None:
    """The first message that iFIT's app sends."""
    chunks = p.build_chunks(p.build_frame(p.DEVICE_MAIN, p.CMD_DEVICE_INFO))
    assert chunks == [h("fe020802"), h("ff08020402040204818700000000000000000000")]


def test_long_requests_are_split() -> None:
    """40 bytes of frame: numbered chunks, the last one marked FF."""
    chunks = p.build_chunks(p.build_frame(p.DEVICE_TREADMILL, 0x90, bytes(36)))
    assert chunks[0] == h("fe022c04")
    assert [c[0] for c in chunks[1:]] == [0, 1, 0xFF]
    assert [c[1] for c in chunks[1:]] == [18, 18, 8]
    assert all(len(c) == 20 for c in chunks[1:])


def test_read_request() -> None:
    """The STRIDE project's worked example: read fields 16 and 17."""
    content = p.read_content([p.ACTUAL_SPEED, p.ACTUAL_INCLINE])
    assert p.build_frame(4, 2, content) == h("04090200030000 0315")


def test_captured_idle_reply() -> None:
    """Four notifications of an idle I_TL, with stale bytes in the header's padding."""
    assembler = p.ChunkAssembler()
    assert assembler.feed(h("fe0235040000005802000000000000000000c12c")) is None
    assert assembler.feed(h("0012010402310431020200000000000000000000")) is None
    assert assembler.feed(h("011200000000010000000000000000000000002c")) is None
    got = assembler.feed(h("ff1101000000005802000000000000000000c12c"))
    assert got is not None
    assert (got.device, got.command, got.status) == (4, 2, p.STATUS_DONE)
    assert got.data[14] == 1  # workout mode: idle


def test_captured_running_values() -> None:
    """The first fields of a running I_TL: target speed 1.6, incline 1.5, 7 m."""
    values = p.decode_fields(
        [p.TARGET_SPEED, p.TARGET_INCLINE, p.WATTS, p.CURRENT_DISTANCE, p.PULSE, p.MODE],
        h("a0009600 7f00 07000000 00000000 02"),
    )
    assert values == {
        "target_speed": 1.6,
        "target_incline": 1.5,
        "watts": 127,
        "current_distance": 7,
        "pulse": p.Pulse(0, 0, 0),
        "mode": 2,
    }


def test_captured_limits() -> None:
    """Limits from zwifit's tests: incline 0 to 10 %, speed 1 to 20 km/h."""
    fields = [p.MAX_INCLINE, p.MIN_INCLINE, p.MAX_SPEED, p.MIN_SPEED]
    assert p.decode_fields(fields, h("e8030000d0076400")) == {
        "max_incline": 10,
        "min_incline": 0,
        "max_speed": 20,
        "min_speed": 1,
    }


def test_incline_is_signed() -> None:
    """A decline of 3 %."""
    assert p.ACTUAL_INCLINE.decode(h("d4fe")) == -3


def test_decode_rejects_a_different_number_of_values() -> None:
    """Never guess where values are."""
    with pytest.raises(p.ProtocolError):
        p.decode_fields([p.MODE], h("0102"))


@pytest.mark.parametrize(
    "message",
    [
        "01000000",  # how a console refuses a malformed request
        MESSAGE[:-2] + "9c",  # checksum
        MESSAGE[:-4] + "9b",  # length
        "02" + MESSAGE[2:],  # not a reply
    ],
)
def test_bad_messages_are_rejected(message: str) -> None:
    """Damaged or unexpected messages never turn into values."""
    assert p.parse_message(h(MESSAGE)).command == p.CMD_DEVICE_INFO
    with pytest.raises(p.ProtocolError):
        p.parse_message(h(message))


@pytest.mark.parametrize(
    "chunks",
    [
        ["ff0401020304"],  # no header
        ["fe020802", "010401020304"],  # out of order
        ["fe020802", "ff08010203"],  # cut short
        ["fe022403", "ff0401020304"],  # chunk missing
        ["fe02"],
        ["fe"],
    ],
)
def test_bad_chunks_are_rejected(chunks: list[str]) -> None:
    """Lost or damaged notifications are noticed, and don't upset the next reply."""
    assembler = p.ChunkAssembler()
    with pytest.raises(p.ProtocolError):
        for chunk in chunks:
            assembler.feed(h(chunk))
    assembler.feed(h("fe022003"))
    assert assembler.feed(h("0012" + MESSAGE[:36])) is None
    assert assembler.feed(h("ff0e" + MESSAGE[36:])) is not None


def test_console_information() -> None:
    """Supported fields, part number and firmware of a real T 6.5."""
    supported = p.supported_fields(reply(DEVICE_INFO))
    assert {f.id for f in p.TELEMETRY_FIELDS} <= supported
    assert 2 not in supported  # resistance: not on a treadmill
    assert p.part_number(reply(SYSTEM_INFO)) == 406998
    assert p.firmware_version(reply(VERSION_INFO)) == "0.1.06122017.0908"


def test_activation_code_matches_the_ifit_app() -> None:
    """The computed code is the one iFIT's app sent to the same console."""
    replies = map(reply, (DEVICE_INFO, SYSTEM_INFO, VERSION_INFO))
    assert p.compute_activation_code(*replies) == UNLOCK
    assert len(UNLOCK) == p.ACTIVATION_CODE_SIZE


def test_no_activation_code_for_old_boards() -> None:
    """Software version 75 and lower has no lock."""
    body = DEVICE_INFO[:4] + bytes([75]) + DEVICE_INFO[5:-1]
    old = reply(body + bytes([sum(body) & 0xFF]))
    assert p.compute_activation_code(old, reply(SYSTEM_INFO), reply(VERSION_INFO)) is None


def test_advertisement() -> None:
    """The code on the console is the last two bytes, swapped."""
    assert p.console_code(MANUFACTURER_DATA) == "12AB"
    assert p.console_code({421: h("0102")}) is None
    assert p.console_code({76: MANUFACTURER_DATA[421]}) is None
    assert p.is_console({}, [p.SERVICE_UUID.upper()])
    assert not p.is_console({421: h("01020304")}, ["1800"])


def test_field_49_is_never_read() -> None:
    """An I_TL doesn't answer reads that include it."""
    assert 49 not in {f.id for f in p.TELEMETRY_FIELDS + p.MACHINE_FIELDS}


@pytest.mark.parametrize(
    ("target", "value", "frame"),
    [
        # The same bytes qdomyos-zwift sends for 7 km/h and 7 %.
        (p.TARGET_SPEED, 7, "040902 0101 bc02 00 cf"),
        (p.TARGET_INCLINE, 7, "040902 0102 bc02 00 d0"),
        (p.TARGET_INCLINE, -3, "040902 0102 d4fe 00 e4"),
        (p.TARGET_SPEED, 8.04672, "040902 0101 2503 00 39"),  # 5 mph
    ],
)
def test_write_request(target: p.Field, value: float, frame: str) -> None:
    """One field, its value, and an empty read section."""
    assert p.build_frame(4, 2, p.write_content(target, value)) == h(frame)


@pytest.mark.parametrize("field", p.TELEMETRY_FIELDS + p.MACHINE_FIELDS)
def test_nothing_else_can_be_written(field: p.Field) -> None:
    """The mode above all: writing that one starts the belt."""
    if field not in (p.TARGET_SPEED, p.TARGET_INCLINE):
        with pytest.raises(ValueError):
            p.write_content(field, 2)
