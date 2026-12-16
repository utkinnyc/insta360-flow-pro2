"""High-level async client for the Insta360 Flow 2 Pro.

Creating a :class:`Flow` does nothing. The BLE link opens only in
:meth:`Flow.connect` (or ``async with Flow() as flow``), and the gimbal moves only
when you call a motion method.
"""
from __future__ import annotations

import asyncio
import inspect
import logging
import math
from typing import TYPE_CHECKING, Any, Callable, Union

from . import protocol as P
from .errors import FlowError, NotConnectedError
from .protocol import Angles, ButtonEvent, Packet, Status
from .scan import find_flow

if TYPE_CHECKING:
    from bleak.backends.device import BLEDevice

log = logging.getLogger("insta360_flow_pro2")

Target = Union[str, "BLEDevice", None]
EventCallback = Callable[[ButtonEvent], Any]
StatusCallback = Callable[[Status], Any]
PacketCallback = Callable[["Packet | None", bytes], Any]
DisconnectCallback = Callable[[], Any]


def _new_client(target: Any, disconnected_callback: Callable[[Any], None]) -> Any:
    """Create the BLE client. Patched in tests."""
    from bleak import BleakClient

    return BleakClient(target, timeout=20.0, disconnected_callback=disconnected_callback)


class Flow:
    """One BLE session with a Flow 2 Pro.

    Callbacks may be plain functions or coroutine functions; exceptions in them are
    logged and never break the BLE session:

    - ``on_event(ButtonEvent)``: a physical control was used (call
      :meth:`enable_events` first).
    - ``on_status(Status)``: device status, streamed about once per second.
    - ``on_packet(Packet | None, raw)``: every notification (None if it did not parse).
    - ``on_disconnect()``: the BLE link dropped.
    """

    def __init__(
        self,
        address: Target = None,
        *,
        scan_timeout: float = 15.0,
        handshake_timeout: float = 4.0,
        heartbeat_interval: float = 1.0,
    ) -> None:
        self.address = address
        self.scan_timeout = scan_timeout
        self.handshake_timeout = handshake_timeout
        self.heartbeat_interval = heartbeat_interval

        self.on_event: EventCallback | None = None
        self.on_status: StatusCallback | None = None
        self.on_packet: PacketCallback | None = None
        self.on_disconnect: DisconnectCallback | None = None

        self.status: Status | None = None
        self.handshake_acked = False

        self._client: Any = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._hb_task: asyncio.Task[None] | None = None
        self._write_lock = asyncio.Lock()
        self._query_lock = asyncio.Lock()
        self._handshake = asyncio.Event()
        self._waiters: list[tuple[Callable[[Packet], bool], asyncio.Future[Packet]]] = []
        self._tasks: set[asyncio.Task[Any]] = set()

    # -- lifecycle ---------------------------------------------------------
    @property
    def is_connected(self) -> bool:
        return bool(self._client is not None and self._client.is_connected)

    async def __aenter__(self) -> Flow:
        await self.connect()
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()

    async def connect(self) -> None:
        """Find (if no address was given), connect, subscribe and run the handshake."""
        if self.is_connected:
            return
        await self.close()  # retire any heartbeat left over after an unexpected drop
        self.status = None
        self._loop = asyncio.get_running_loop()
        target = self.address if self.address is not None else await find_flow(self.scan_timeout)
        self._handshake.clear()
        self.handshake_acked = False
        self._client = _new_client(target, self._on_ble_disconnect)
        try:
            await self._client.connect()
            await self._client.start_notify(P.CHARACTERISTIC_UUID, self._on_notify)
            await asyncio.sleep(0.3)  # the gimbal needs a moment after subscribing
            await self.send(P.shake_hand_frame(0))
            await asyncio.sleep(0.15)
            await self.send(P.shake_hand_frame(1))
            try:
                await asyncio.wait_for(self._handshake.wait(), self.handshake_timeout)
            except asyncio.TimeoutError:
                log.warning("no handshake ACK; continuing (some firmware is silent here)")
            self._hb_task = asyncio.create_task(self._heartbeat())
        except BaseException:
            await self.close()
            raise
        log.info("connected")

    async def close(self) -> None:
        """Stop the heartbeat and disconnect. Safe to call more than once."""
        task, self._hb_task = self._hb_task, None
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        client, self._client = self._client, None
        if client is not None:
            try:
                if client.is_connected:
                    await client.disconnect()
            except Exception as e:  # the link may already be gone
                log.debug("disconnect failed: %r", e)
        self._fail_waiters(NotConnectedError("disconnected"))

    # -- sending -----------------------------------------------------------
    async def send(self, frame: bytes, *, response: bool = False) -> None:
        """Write one raw protocol frame (see :mod:`insta360_flow_pro2.protocol`)."""
        async with self._write_lock:
            if not self.is_connected:
                raise NotConnectedError("not connected")
            await self._client.write_gatt_char(P.CHARACTERISTIC_UUID, frame, response=response)

    async def joystick(self, x: int, y: int) -> None:
        """Send one joystick frame. x/y are -127..127; +x pans right, +y tilts up.

        Repeat it to keep moving and send ``joystick(0, 0)`` to stop; :meth:`nudge`
        does both for you.
        """
        await self.send(P.virtual_rc(x, y))

    async def nudge(self, x: int, y: int, duration: float = 0.5, rate_hz: float = 10.0) -> None:
        """Hold the joystick at (x, y) for ``duration`` seconds, then always send (0, 0)."""
        if not math.isfinite(duration) or not math.isfinite(rate_hz) or duration < 0 or rate_hz <= 0:
            raise ValueError("duration must be >= 0 and rate_hz > 0")
        loop = asyncio.get_running_loop()
        end = loop.time() + duration
        try:
            while loop.time() < end:
                await self.joystick(x, y)
                await asyncio.sleep(min(1.0 / rate_hz, max(0.0, end - loop.time())))
        finally:
            if self.is_connected:
                await self.joystick(0, 0)

    async def stop(self) -> None:
        """Zero the joystick and put run-control in its idle state."""
        await self.joystick(0, 0)
        await self.send(P.stop_motion())

    async def point_at(self, yaw: float, pitch: float, roll: float = 0.0) -> None:
        """Request absolute joint angles in degrees. Use get_angles() to check the result."""
        if not all(math.isfinite(v) for v in (yaw, pitch, roll)):
            raise ValueError("angles must be finite")
        await self.send(P.move_angle(yaw, pitch, roll))

    async def recenter(self) -> None:
        await self.send(P.back_center())

    async def zoom(self, scale: int) -> None:
        """Send a zoom scale 0..255."""
        await self.send(P.zoom_scale(scale))

    async def vibrate(self) -> None:
        await self.send(P.vibration())

    async def enable_events(self) -> None:
        """Ask the gimbal to report button, joystick, touch and dial events."""
        await self.send(P.enable_events())

    async def disable_events(self) -> None:
        await self.send(P.disable_events())

    # -- queries -----------------------------------------------------------
    async def get_angles(self, timeout: float = 1.0) -> Angles:
        """Read the live steering angles (degrees). Raises TimeoutError if no reply."""
        pkt = await self._query(
            P.get_run_control(P.GRF_ANGLE),
            lambda p: p.cmd == P.Cmd.RC_GET and p.frame == P.ACK_OK,
            timeout,
        )
        angles = Angles.from_payload(pkt.payload)
        if angles is None:
            raise FlowError(f"unexpected angle reply: {pkt.payload.hex(' ')}")
        return angles

    async def get_status(self, timeout: float = 3.0) -> Status:
        """Request and wait for the next device status."""
        pkt = await self._query(P.get_device_status(), lambda p: p.cmd == P.Cmd.DEVICE_STATUS,
                                timeout)
        return Status.from_payload(pkt.payload)

    async def _query(self, frame: bytes, match: Callable[[Packet], bool], timeout: float) -> Packet:
        async with self._query_lock:  # one request in flight at a time
            fut: asyncio.Future[Packet] = asyncio.get_running_loop().create_future()
            entry = (match, fut)
            self._waiters.append(entry)
            try:
                await self.send(frame)
                return await asyncio.wait_for(fut, timeout)
            except asyncio.TimeoutError:
                raise TimeoutError(f"no reply within {timeout:g}s") from None
            finally:
                if entry in self._waiters:
                    self._waiters.remove(entry)

    # -- incoming ----------------------------------------------------------
    def _on_notify(self, _char: Any, data: bytearray) -> None:
        # Some bleak backends call this off the event loop thread.
        raw = bytes(data)
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._handle_notification, raw)
        else:
            self._handle_notification(raw)

    def _handle_notification(self, raw: bytes) -> None:
        pkt = P.parse(raw)
        self._call(self.on_packet, pkt, raw)
        if pkt is None:
            log.debug("unparsed notification %s", raw.hex(" "))
            return
        if pkt.cmd == P.Cmd.SHAKE_HAND and pkt.frame in (P.ACK_OK, P.ACK_SHAKE_HAND):
            self.handshake_acked = True
            self._handshake.set()
        for match, fut in list(self._waiters):
            if not fut.done() and match(pkt):
                fut.set_result(pkt)
        if pkt.cmd == P.Cmd.DEVICE_STATUS:
            self.status = Status.from_payload(pkt.payload)
            self._call(self.on_status, self.status)
            return
        event = ButtonEvent.from_packet(pkt)
        if event is not None:
            self._call(self.on_event, event)

    def _on_ble_disconnect(self, _client: Any) -> None:
        if self._loop is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._handle_disconnect, _client)

    def _handle_disconnect(self, client: Any) -> None:
        if client is not self._client:
            return  # closed or replaced session
        log.info("BLE link dropped")
        self._fail_waiters(NotConnectedError("link dropped"))
        self._call(self.on_disconnect)

    def _fail_waiters(self, exc: Exception) -> None:
        for _, fut in self._waiters:
            if not fut.done():
                fut.set_exception(exc)

    def _call(self, cb: Callable[..., Any] | None, *args: Any) -> None:
        if cb is None:
            return
        try:
            result = cb(*args)
            if inspect.isawaitable(result):
                task = asyncio.ensure_future(result)
                self._tasks.add(task)
                task.add_done_callback(self._task_done)
        except Exception:
            log.exception("callback %r failed", cb)

    def _task_done(self, task: asyncio.Task[Any]) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            log.error("async callback failed", exc_info=task.exception())

    async def _heartbeat(self) -> None:
        try:
            while self.is_connected:
                await self.send(P.app_hb_frame())
                await asyncio.sleep(self.heartbeat_interval)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # write failed: the link is going away
            log.debug("heartbeat stopped: %r", e)
