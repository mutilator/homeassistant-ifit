"""Async session with a connected iFIT console, over any bleak-compatible client."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import logging
from typing import Any, Callable, Dict, FrozenSet, Optional, Sequence, Tuple

from .protocol import (
    CMD_DEVICE_INFO,
    CMD_READ_WRITE,
    CMD_SUPPORTED_COMMANDS,
    CMD_SUPPORTED_DEVICES,
    CMD_SYSTEM_INFO,
    CMD_VERIFY_SECURITY,
    CMD_VERSION_INFO,
    DEVICE_MAIN,
    DEVICE_TREADMILL,
    LAST_VERSION_WITHOUT_SECURITY,
    MACHINE_FIELDS,
    NOTIFY_UUID,
    STATUS_DONE,
    STATUS_SECURITY_BLOCK,
    TELEMETRY_FIELDS,
    WRITABLE,
    WRITE_UUID,
    ChunkAssembler,
    Field,
    ProtocolError,
    Reply,
    build_chunks,
    build_frame,
    compute_activation_code,
    decode_fields,
    firmware_version,
    part_number,
    read_content,
    supported_fields,
    write_content,
)

_LOGGER = logging.getLogger(__name__)

REPLY_TIMEOUT = 5.0
# When finding out which field of a failed read is to blame.
PROBE_TIMEOUT = 2.0


class IFitError(Exception):
    """The console did not answer as expected."""


class IFitTimeout(IFitError):
    """The console did not answer at all."""


class IFitRefused(IFitError):
    """The console answered that it won't do it."""


class IFitNotActivated(IFitError):
    """The console did not accept the activation code, or none is known."""


@dataclass
class ConsoleInfo:
    """What the console says about itself."""

    device: int = DEVICE_TREADMILL
    software_version: Optional[int] = None
    firmware: Optional[str] = None
    part_number: Optional[int] = None
    supported: FrozenSet[int] = frozenset()
    # Limits, timeouts and lifetime counters, by field name.
    machine: Dict[str, Any] = field(default_factory=dict)

    def limits(self, target: Field) -> Optional[Tuple[float, float]]:
        """The lowest and highest value the console allows, if it told us both."""
        low, high = (self.machine.get(f.name) for f in WRITABLE[target])
        return None if low is None or high is None or low >= high else (low, high)


class IFitSession:
    """Talk to one connected console. Call start() first."""

    def __init__(self, client: Any, activation_code: Optional[bytes] = None) -> None:
        """Wrap a connected client. Without a code, the session works it out."""
        self._client = client
        self._activation_code = activation_code
        self._assembler = ChunkAssembler()
        self._replies: asyncio.Queue[Reply] = asyncio.Queue()
        self._lock = asyncio.Lock()
        self._replies_by_command: Dict[int, Reply] = {}
        self.info = ConsoleInfo()
        self.telemetry_fields: Tuple[Field, ...] = ()
        self.activated = False

    def _on_notify(self, _sender: Any, data: bytearray) -> None:
        _LOGGER.debug("<< %s", bytes(data).hex())
        try:
            reply = self._assembler.feed(bytes(data))
        except ProtocolError as err:
            _LOGGER.debug("Ignoring bad data from the console: %s", err)
            return
        if reply is not None:
            self._replies.put_nowait(reply)

    async def _request(
        self,
        device: int,
        command: int,
        content: bytes = b"",
        *,
        accept: Callable[[Reply], bool] = lambda _reply: True,
        timeout: Optional[float] = None,
    ) -> Reply:
        """Send one command and return its reply, whatever its status."""
        async with self._lock:
            # Drop late answers to requests that already timed out.
            while not self._replies.empty():
                self._replies.get_nowait()
            for chunk in build_chunks(build_frame(device, command, content)):
                _LOGGER.debug(">> %s", chunk.hex())
                await self._client.write_gatt_char(WRITE_UUID, chunk, response=True)
            loop = asyncio.get_running_loop()
            deadline = loop.time() + (REPLY_TIMEOUT if timeout is None else timeout)
            while (remaining := deadline - loop.time()) > 0:
                try:
                    reply = await asyncio.wait_for(self._replies.get(), remaining)
                except asyncio.TimeoutError:  # an alias of TimeoutError on 3.11+
                    break
                if reply.command == command and accept(reply):
                    return reply
                _LOGGER.debug("Ignoring a reply to something else: %s", reply.frame.hex())
        raise IFitTimeout(f"The console did not answer command 0x{command:02x}")

    async def _ask(self, device: int, command: int, *contents: bytes) -> Optional[Reply]:
        """Ask for optional information, trying each form of the request."""
        for content in contents or (b"",):
            try:
                reply = await self._request(device, command, content)
            except IFitTimeout as err:
                _LOGGER.debug("%s", err)
                continue
            if reply.status == STATUS_DONE:
                self._replies_by_command[command] = reply
                return reply
            _LOGGER.debug("Command 0x%02x: %s", command, reply.status_name)
        return None

    async def start(self) -> ConsoleInfo:
        """Subscribe, introduce ourselves and find out what can be read.

        The commands and their order are those of iFIT's own app; the console
        answers reads only after them.
        """
        await self._client.start_notify(NOTIFY_UUID, self._on_notify)
        device_info = await self._request(DEVICE_MAIN, CMD_DEVICE_INFO)
        if device_info.status != STATUS_DONE:
            raise IFitRefused(f"The console refused to identify itself: {device_info.status_name}")
        self._replies_by_command[CMD_DEVICE_INFO] = device_info
        info = self.info
        # The reply carries the console's own address: 4 on treadmills, 5 on
        # incline trainers.
        if 3 <= device_info.device <= 15:
            info.device = device_info.device
        info.software_version = device_info.data[0] if device_info.data else None
        info.supported = supported_fields(device_info)

        await self._ask(info.device, CMD_SUPPORTED_DEVICES)
        await self._ask(info.device, CMD_SUPPORTED_COMMANDS)
        # Newer consoles are sent three zero bytes here, older ones two.
        if (system := await self._ask(DEVICE_MAIN, CMD_SYSTEM_INFO, bytes(3), bytes(2))) is not None:
            info.part_number = part_number(system)
        if (version := await self._ask(DEVICE_MAIN, CMD_VERSION_INFO, bytes(2))) is not None:
            info.firmware = firmware_version(version)

        self.telemetry_fields = await self._readable(TELEMETRY_FIELDS)
        if not self.telemetry_fields:
            raise IFitError("The console doesn't report any of the values this integration reads")
        machine = await self._readable(MACHINE_FIELDS)
        if machine:
            info.machine = await self.read(machine)
        return info

    async def _readable(self, wanted: Sequence[Field]) -> Tuple[Field, ...]:
        """The fields out of `wanted` that this console really answers.

        One field it doesn't like makes it refuse, or ignore, the whole read. If
        that happens, try them one at a time.
        """
        fields = tuple(f for f in wanted if not self.info.supported or f.id in self.info.supported)
        if not fields:
            return ()
        try:
            await self.read(fields)
        except (IFitRefused, IFitTimeout) as err:
            _LOGGER.debug("Reading %s together failed (%s)", [f.name for f in fields], err)
        else:
            return fields
        good = []
        for f in fields:
            try:
                await self.read((f,), timeout=PROBE_TIMEOUT)
            except (IFitRefused, IFitTimeout) as err:
                _LOGGER.debug("Skipping field %s: %s", f.name, err)
            else:
                good.append(f)
        return tuple(good)

    async def read(
        self, fields: Sequence[Field], *, timeout: Optional[float] = None
    ) -> Dict[str, Any]:
        """Read fields, activating the console first if it asks for that."""
        size = sum(f.size for f in fields)
        for attempt in range(2):
            reply = await self._request(
                self.info.device,
                CMD_READ_WRITE,
                read_content(fields),
                # Exactly the values asked for, or a bare status.
                accept=lambda r: len(r.data) in (0, size),
                timeout=timeout,
            )
            if reply.status == STATUS_DONE and len(reply.data) == size:
                return decode_fields(fields, reply.data)
            if reply.status != STATUS_SECURITY_BLOCK or attempt:
                break
            await self.activate()
        raise IFitRefused(f"The console refused a read: {reply.status_name}")

    async def activate(self, code: Optional[bytes] = None) -> None:
        """Send the activation code, after which the console accepts changes.

        Reading normally works without it. It doesn't change anything by itself:
        the console's own buttons, START included, keep working as before.
        """
        code = code or self._activation_code or self._computed_activation_code()
        if code is None:
            version = self.info.software_version
            if version is not None and version <= LAST_VERSION_WITHOUT_SECURITY:
                return
            raise IFitNotActivated("No activation code can be worked out for this console")
        try:
            reply = await self._request(self.info.device, CMD_VERIFY_SECURITY, code)
        except IFitTimeout as err:
            raise IFitNotActivated("The console did not answer the activation code") from err
        if reply.status != STATUS_DONE:
            raise IFitNotActivated(
                f"The console refused the activation code: {reply.status_name}"
            )
        self.activated = True

    def _computed_activation_code(self) -> Optional[bytes]:
        replies = [
            self._replies_by_command.get(c)
            for c in (CMD_DEVICE_INFO, CMD_SYSTEM_INFO, CMD_VERSION_INFO)
        ]
        return None if None in replies else compute_activation_code(*replies)  # type: ignore[arg-type]

    async def set_target(self, target: Field, value: float) -> None:
        """Set the speed or incline, within the console's own limits.

        Read the target back afterwards: a console can accept a change and
        still ignore it.
        """
        limits = self.info.limits(target)
        if limits is None or not limits[0] <= value <= limits[1]:
            raise IFitRefused(f"{value:g} is not within the treadmill's limits")
        for attempt in range(2):
            reply = await self._request(
                self.info.device,
                CMD_READ_WRITE,
                write_content(target, value),
                accept=lambda r: not r.data,  # a bare status
            )
            if reply.status == STATUS_DONE:
                return
            # A security block means it was not applied: activate and send it again.
            if reply.status != STATUS_SECURITY_BLOCK or attempt:
                break
            await self.activate()
        raise IFitRefused(f"The console refused the change: {reply.status_name}")

    async def read_telemetry(self) -> Dict[str, Any]:
        """Read the current speed, incline, distance and so on."""
        return await self.read(self.telemetry_fields)
