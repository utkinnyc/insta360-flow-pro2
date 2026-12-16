import asyncio
import struct
import unittest
from unittest import mock

from insta360_flow_pro2 import Flow, NotConnectedError
from insta360_flow_pro2 import flow as flow_module
from insta360_flow_pro2 import protocol as P


class FakeClient:
    """Stands in for bleak.BleakClient and answers like a gimbal."""

    def __init__(self, target, disconnected_callback, *, ack=True, answer=True):
        self.target = target
        self.disconnected_callback = disconnected_callback
        self.ack = ack
        self.answer = answer
        self.is_connected = False
        self.notify = None
        self.writes = []

    async def connect(self):
        self.is_connected = True

    async def disconnect(self):
        self.is_connected = False

    async def start_notify(self, uuid, callback):
        assert uuid == P.CHARACTERISTIC_UUID
        self.notify = callback

    async def write_gatt_char(self, uuid, data, response=False):
        assert uuid == P.CHARACTERISTIC_UUID
        self.writes.append(bytes(data))
        pkt = P.parse(bytes(data))
        if pkt.cmd == P.Cmd.SHAKE_HAND and pkt.frame == 1 and self.ack:
            self.push(P.pack(P.Cmd.SHAKE_HAND, P.ACK_OK))
        elif pkt.cmd == P.Cmd.RC_GET and self.answer:
            self.push(P.pack(P.Cmd.RC_GET, P.ACK_OK, struct.pack("<fff", 0.0, 0.5, -0.25)))
        elif pkt.cmd == P.Cmd.DEVICE_STATUS and self.answer:
            self.push(P.pack(P.Cmd.DEVICE_STATUS, 0, bytes([64, 1, 0x04, 0x00])))

    def push(self, wire):
        asyncio.get_running_loop().call_soon(self.notify, None, bytearray(wire))

    def cmds(self):
        return [P.parse(w).cmd for w in self.writes]


class FlowTests(unittest.IsolatedAsyncioTestCase):
    def make(self, **fake_kwargs):
        self.fake = None

        def factory(target, cb):
            self.fake = FakeClient(target, cb, **fake_kwargs)
            return self.fake

        patcher = mock.patch.object(flow_module, "_new_client", side_effect=factory)
        patcher.start()
        self.addCleanup(patcher.stop)
        return Flow("AA:BB", heartbeat_interval=0.05, handshake_timeout=0.2)

    async def test_construction_does_nothing(self):
        flow = self.make()
        self.assertFalse(flow.is_connected)
        self.assertIsNone(self.fake)

    async def test_connect_handshake_heartbeat_and_close(self):
        flow = self.make()
        async with flow:
            self.assertTrue(flow.handshake_acked)
            self.assertEqual(self.fake.target, "AA:BB")
            await asyncio.sleep(0.12)
        self.assertEqual(self.fake.cmds()[:2], [P.Cmd.SHAKE_HAND, P.Cmd.SHAKE_HAND])
        self.assertIn(P.Cmd.APP_HB, self.fake.cmds())
        self.assertFalse(flow.is_connected)
        count = len(self.fake.writes)
        await asyncio.sleep(0.1)
        self.assertEqual(len(self.fake.writes), count, "heartbeat must stop on close")
        await flow.close()  # idempotent

    async def test_missing_ack_is_not_fatal(self):
        flow = self.make(ack=False)
        async with flow:
            self.assertFalse(flow.handshake_acked)
            self.assertTrue(flow.is_connected)

    async def test_send_requires_connection(self):
        flow = self.make()
        with self.assertRaises(NotConnectedError):
            await flow.recenter()

    async def test_queries(self):
        async with self.make() as flow:
            angles = await flow.get_angles()
            self.assertAlmostEqual(angles.pitch, 28.6479, places=3)
            self.assertAlmostEqual(angles.yaw, -14.3239, places=3)
            status = await flow.get_status()
            self.assertEqual((status.battery, status.mode_name), (64, "FOLLOW"))
            self.assertTrue(status.flags["charging"])
            self.assertEqual(flow.status, status)

    async def test_query_timeout(self):
        async with self.make(answer=False) as flow:
            with self.assertRaises(TimeoutError):
                await flow.get_angles(timeout=0.05)

    async def test_nudge_always_ends_with_zero(self):
        async with self.make() as flow:
            flow.heartbeat_interval = 10
            await flow.nudge(30, -10, duration=0.12, rate_hz=50)
            rc = [P.parse(w) for w in self.fake.writes if P.parse(w).cmd == P.Cmd.VIRTUAL_RC]
            self.assertGreater(len(rc), 2)
            self.assertEqual(rc[0].payload, bytes([(-10) & 0xFF, 30]))
            self.assertEqual(rc[-1].payload, b"\x00\x00")

    async def test_controls_write_expected_frames(self):
        async with self.make() as flow:
            start = len(self.fake.writes)
            await flow.recenter()
            await flow.zoom(10)
            await flow.vibrate()
            await flow.enable_events()
            await flow.stop()
            sent = [w for w in self.fake.writes[start:] if P.parse(w).cmd != P.Cmd.APP_HB]
            self.assertEqual(sent, [P.back_center(), P.zoom_scale(10), P.vibration(),
                                    P.enable_events(), P.virtual_rc(0, 0), P.stop_motion()])

    async def test_absolute_angle_order_and_invalid_motion(self):
        async with self.make() as flow:
            await flow.point_at(yaw=-45, pitch=10)
            self.assertIn(P.pack(96, 1, struct.pack("<fff", 0, 10, -45)), self.fake.writes)
            with self.assertRaises(ValueError):
                await flow.point_at(float("nan"), 0)
            with self.assertRaises(ValueError):
                await flow.nudge(10, 0, duration=float("nan"))
            await flow.nudge(10, 0, duration=0)
            self.assertNotIn(P.virtual_rc(10, 0), self.fake.writes)

    async def test_callbacks(self):
        async with self.make() as flow:
            events, statuses, packets, async_events = [], [], [], []

            async def async_cb(e):
                async_events.append(e)

            flow.on_event = events.append
            flow.on_status = statuses.append
            flow.on_packet = lambda pkt, raw: packets.append((pkt, raw))
            self.fake.push(P.pack(P.Cmd.SB_EVENT, 3))
            self.fake.push(P.pack(P.Cmd.DEVICE_STATUS, 0, bytes([50, 4, 0, 0])))
            self.fake.push(b"\x01\x02")
            await asyncio.sleep(0.02)
            self.assertEqual([e.label for e in events], ["shutter_button:long_press"])
            self.assertEqual(statuses[0].mode_name, "LOCK")
            self.assertIsNone(packets[-1][0])

            flow.on_event = async_cb
            self.fake.push(P.pack(P.Cmd.MB_EVENT, 1))
            await asyncio.sleep(0.02)
            self.assertEqual(async_events[0].label, "main_button:double_click")

    async def test_bad_callback_does_not_break_session(self):
        async with self.make() as flow:
            flow.on_event = lambda e: 1 / 0
            with self.assertLogs("insta360_flow_pro2", "ERROR"):
                self.fake.push(P.pack(P.Cmd.SB_EVENT, 0))
                await asyncio.sleep(0.02)
            self.assertIsNotNone(await flow.get_angles())

    async def test_disconnect_callback_and_pending_query(self):
        async with self.make(answer=False) as flow:
            dropped = []
            flow.on_disconnect = lambda: dropped.append(True)
            query = asyncio.ensure_future(flow.get_angles(timeout=1))
            await asyncio.sleep(0.02)
            self.fake.is_connected = False
            self.fake.disconnected_callback(self.fake)
            with self.assertRaises(NotConnectedError):
                await query
            self.assertEqual(dropped, [True])


class ImportTests(unittest.TestCase):
    def test_import_does_not_load_bleak_or_connect(self):
        import subprocess
        import sys
        code = ("import sys, insta360_flow_pro2; "
                "assert 'bleak' not in sys.modules, 'bleak imported eagerly'")
        subprocess.run([sys.executable, "-B", "-c", code], check=True)


if __name__ == "__main__":
    unittest.main()
