import contextlib
import io
import json
import unittest
from unittest import mock

from insta360_flow_pro2 import cli
from insta360_flow_pro2.protocol import Angles, ButtonEvent, Status
from insta360_flow_pro2.scan import ScanResult


class FakeFlow:
    instances = []

    def __init__(self, address=None, scan_timeout=15.0):
        self.address = address
        self.calls = []
        self.on_event = self.on_status = self.on_disconnect = None
        FakeFlow.instances.append(self)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        self.calls.append(("close",))

    async def get_status(self):
        return Status.from_payload(bytes([90, 3, 0x08, 0]))

    async def get_angles(self):
        return Angles(roll=0.0, pitch=10.0, yaw=-5.0)

    async def enable_events(self):
        self.calls.append(("enable_events",))
        self.on_event(ButtonEvent("shutter_button", "single_click", 161, 0))

    def __getattr__(self, name):
        async def record(*args):
            self.calls.append((name, *args))
        return record


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    FakeFlow.instances.clear()
    with mock.patch.object(cli, "Flow", FakeFlow), mock.patch.object(cli, "SETTLE_SECONDS", 0), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(argv)
    return code, out.getvalue(), err.getvalue()


class ParserTests(unittest.TestCase):
    def test_help(self):
        for argv in (["--help"], ["joystick", "--help"]):
            with self.assertRaises(SystemExit) as cm, contextlib.redirect_stdout(io.StringIO()):
                cli.build_parser().parse_args(argv)
            self.assertEqual(cm.exception.code, 0)

    def test_command_required(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            cli.build_parser().parse_args([])

    def test_joystick_accepts_negative_and_checks_range(self):
        args = cli.build_parser().parse_args(["joystick", "-40", "20", "--duration", "1"])
        self.assertEqual((args.x, args.y, args.duration), (-40, 20, 1.0))
        for bad in (["joystick", "200", "0"], ["joystick", "0", "0", "--duration", "60"],
                    ["zoom", "300"]):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                cli.build_parser().parse_args(bad)


class CommandTests(unittest.TestCase):
    def test_status(self):
        code, out, _ = run(["status", "--address", "X"])
        self.assertEqual(code, 0)
        self.assertIn("battery 90%", out)
        self.assertIn("mode FPV", out)
        self.assertIn("phone_mounted", out)
        self.assertEqual(FakeFlow.instances[0].address, "X")

    def test_status_json(self):
        code, out, _ = run(["status", "--json"])
        self.assertEqual(json.loads(out)["battery"], 90)

    def test_angles_json(self):
        code, out, _ = run(["angles", "--json"])
        self.assertEqual(json.loads(out), {"roll": 0.0, "pitch": 10.0, "yaw": -5.0})

    def test_joystick_uses_nudge(self):
        code, _, _ = run(["joystick", "-30", "15", "--duration", "0.2"])
        self.assertEqual(code, 0)
        self.assertIn(("nudge", -30, 15, 0.2), FakeFlow.instances[0].calls)

    def test_one_shot_commands(self):
        for argv, call in ((["recenter"], ("recenter",)), (["zoom", "12"], ("zoom", 12)),
                           (["vibrate"], ("vibrate",)), (["stop"], ("stop",))):
            code, _, _ = run(argv)
            self.assertEqual(code, 0)
            self.assertEqual(FakeFlow.instances[0].calls, [call, ("close",)])

    def test_events(self):
        code, out, _ = run(["events", "--seconds", "0.05", "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["control"], "shutter_button")

    def test_scan(self):
        rows = [ScanResult("addr-1", "Flow 2 Pro 123", -50)]

        async def fake_scan(timeout, all_devices=False):
            return rows

        with mock.patch.object(cli, "scan", fake_scan):
            code, out, _ = run(["scan", "--json"])
            self.assertTrue(json.loads(out)[0]["looks_like_flow"])
            code, out, _ = run(["scan"])
            self.assertIn("Flow 2 Pro 123", out)

        async def empty(timeout, all_devices=False):
            return []

        with mock.patch.object(cli, "scan", empty):
            code, out, _ = run(["scan"])
            self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
