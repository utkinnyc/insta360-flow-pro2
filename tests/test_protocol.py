import math
import struct
import unittest

from insta360_flow_pro2 import protocol as P


class FramingTests(unittest.TestCase):
    def test_handshake_frames_match_capture(self):
        self.assertEqual(P.shake_hand_frame(0).hex(" "),
                         "a5 30 00 0c 68 f0 00 00 00 00 00 00 80 25 00 00 b2 ae")
        self.assertEqual(P.shake_hand_frame(1).hex(" "),
                         "a5 30 01 0c 68 f0 00 00 00 00 00 00 80 25 00 00 98 e6")

    def test_angle_request_matches_capture(self):
        self.assertEqual(P.get_run_control(P.GRF_ANGLE).hex(" "), "a5 61 01 00 6c 5e")

    def test_parse_round_trip(self):
        wire = P.pack(P.Cmd.SETTINGS_WRITE, P.SF.LED, b"\x03")
        pkt = P.parse(wire)
        self.assertEqual((pkt.cmd, pkt.frame, pkt.payload), (65, 11, b"\x03"))

    def test_parse_rejects_bad_input(self):
        wire = bytearray(P.back_center())
        self.assertIsNone(P.parse(bytes(wire[:-1])))
        bad_crc = bytes(wire[:-1]) + bytes([wire[-1] ^ 0xFF])
        self.assertIsNone(P.parse(bad_crc))
        self.assertIsNone(P.parse(b"\x00" + bytes(wire[1:])))
        self.assertIsNone(P.parse(b""))

    def test_256_byte_payload_length_encoding(self):
        for length in (254, 255, 256):
            wire = P.pack(1, 0, bytes(length))
            self.assertEqual(wire[3], 254 if length == 256 else length)
            self.assertEqual(P.parse(wire).payload, bytes(length))
        with self.assertRaises(ValueError):
            P.pack(1, 0, bytes(257))

    def test_heartbeat_layout(self):
        pkt = P.parse(P.app_hb_frame(rec_mode=1, roll_angle_deci=900, now_ms=1234))
        self.assertEqual((pkt.cmd, pkt.frame, len(pkt.payload)), (P.Cmd.APP_HB, 0, 16))
        self.assertEqual(struct.unpack_from("<Q", pkt.payload)[0], 1234)
        self.assertEqual(pkt.payload[8], 1)
        self.assertEqual(struct.unpack_from("<H", pkt.payload, 12)[0], 900)


class CommandTests(unittest.TestCase):
    def test_joystick_sends_pitch_then_yaw(self):
        pkt = P.parse(P.virtual_rc(40, -20))
        self.assertEqual((pkt.cmd, pkt.frame), (102, 90))
        self.assertEqual(struct.unpack("<bb", pkt.payload), (-20, 40))

    def test_joystick_clamps(self):
        pkt = P.parse(P.virtual_rc(500, -500))
        self.assertEqual(struct.unpack("<bb", pkt.payload), (-127, 127))

    def test_simple_commands(self):
        cases = {
            P.back_center(): (54, 0, b""),
            P.vibration(): (55, 0, b""),
            P.enable_events(): (177, 0, b""),
            P.zoom_scale(200): (53, 200, b""),
            P.set_camera_facing(True): (56, 1, b""),
            P.rec_mode(True): (85, 0, bytes([1])),
            P.set_mode(3): (65, 1, bytes([3])),
            P.enable_hand_drag(): (57, 0, b""),
            P.disable_hand_drag(): (58, 0, b""),
            P.get_device_info(): (49, 0, b""),
            P.get_all_settings(): (64, 0, b""),
            P.roll_360(P.GROLL_STOP): (88, 3, b""),
            P.flip_180(): (59, 2, b""),
            P.get_device_status(): (52, 0, b""),
        }
        for wire, want in cases.items():
            pkt = P.parse(wire)
            self.assertEqual((pkt.cmd, pkt.frame, pkt.payload), want)

    def test_zoom_range(self):
        with self.assertRaises(ValueError):
            P.zoom_scale(256)

    def test_run_control_payload_order_is_roll_pitch_yaw(self):
        pkt = P.parse(P.move_speed(yaw=3.0, pitch=2.0, roll=1.0))
        self.assertEqual(pkt.frame, P.GRF_SPEED)
        self.assertEqual(struct.unpack("<fff", pkt.payload), (1.0, 2.0, 3.0))
        self.assertEqual(P.parse(P.stop_motion()).frame, P.GRF_IDLE)


class DecoderTests(unittest.TestCase):
    def test_angles_from_captured_reply(self):
        payload = bytes.fromhex("6d06bdbb2a3a1dbf320b4bbe")
        a = P.Angles.from_payload(payload)
        self.assertAlmostEqual(a.roll, -0.3, places=1)
        self.assertAlmostEqual(a.pitch, -35.2, places=1)
        self.assertAlmostEqual(a.yaw, -11.4, places=1)

    def test_angles_reject_short_or_nan(self):
        self.assertIsNone(P.Angles.from_payload(b"\x00" * 8))
        self.assertIsNone(P.Angles.from_payload(struct.pack("<fff", math.nan, 0, 0)))

    def test_status_decode(self):
        s = P.Status.from_payload(bytes([87, 3, 0x08, 0x04]))
        self.assertEqual((s.battery, s.mode, s.mode_name), (87, 3, "FPV"))
        self.assertTrue(s.flags["phone_mounted"])
        self.assertTrue(s.flags["landscape"])
        self.assertFalse(s.flags["charging"])
        self.assertEqual(s.as_dict()["mode_name"], "FPV")

    def test_status_short_payload(self):
        s = P.Status.from_payload(b"\x50")
        self.assertEqual((s.battery, s.mode, s.mode_name, s.flags), (80, None, None, {}))

    def test_button_event(self):
        e = P.ButtonEvent.from_packet(P.parse(P.pack(161, 0)))
        self.assertEqual(e.label, "shutter_button:single_click")
        e = P.ButtonEvent.from_packet(P.parse(P.pack(164, 99, b"\x01\x02")))
        self.assertEqual((e.control, e.action, e.payload), ("joystick", "frame_99", b"\x01\x02"))
        self.assertIsNone(P.ButtonEvent.from_packet(P.parse(P.pack(52, 0))))


if __name__ == "__main__":
    unittest.main()
