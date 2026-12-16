"""Insta360 Flow 2 Pro PTZ wire protocol: pure frame builders and decoders.

Handshake, heartbeat, vibrate, recenter and run-control were acknowledged
by a Flow 2 Pro on firmware 5.75.47. See ``docs/PROTOCOL.md``.

Wire frame (written to, and notified on, the PTZ characteristic)::

    A5 | cmd | frame | len | payload[len] | crc_lo | crc_hi

The CRC-16 covers ``A5, cmd, frame, len, payload, cmd ^ 0xFF``: the inverted
command byte is folded into the CRC but is not transmitted.

This module does no I/O and has no dependencies.
"""
from __future__ import annotations

import math
import struct
import time
from dataclasses import dataclass, field

# BLE transport
SERVICE_UUID = "00003366-0000-1000-8000-00805f9b34fb"
CHARACTERISTIC_UUID = "00002726-0000-1000-8000-00805f9b34fb"  # write + notify/indicate

START = 0xA5


# ---------------------------------------------------------------------------
# CRC-16 (init 0xFFFF, reflected nibble update)
# ---------------------------------------------------------------------------
def crc_update(crc: int, data: int) -> int:
    i2 = (data ^ (crc & 0xFF)) & 0xFF
    i3 = (i2 ^ ((i2 << 4) & 0xFF)) & 0xFF
    return (((i3 >> 4) & 0x0F) ^ (((crc >> 8) & 0xFF) ^ (i3 << 8) ^ (i3 << 3))) & 0xFFFF


def crc16(buf: bytes) -> int:
    crc = 0xFFFF
    for b in buf:
        crc = crc_update(crc, b)
    return crc


# ---------------------------------------------------------------------------
# Framing (pack / verify-and-parse)
# ---------------------------------------------------------------------------
def pack(cmd: int, frame: int, payload: bytes = b"") -> bytes:
    """Build one wire frame."""
    n = len(payload)
    if n > 256:
        raise ValueError("payload must be at most 256 bytes")
    length = 254 if n == 256 else n
    head = bytes([START, cmd & 0xFF, frame & 0xFF, length]) + payload
    crc = crc16(head + bytes([(cmd & 0xFF) ^ 0xFF]))
    return head + bytes([crc & 0xFF, (crc >> 8) & 0xFF])


@dataclass(frozen=True)
class Packet:
    cmd: int
    frame: int
    payload: bytes
    crc16: int


def parse(wire: bytes) -> Packet | None:
    """Verify and decode one wire frame. Returns None if malformed or the CRC is wrong."""
    if len(wire) < 6 or wire[0] != START:
        return None
    # A 256-byte payload shares its length byte with 254-byte payloads.
    length = 256 if wire[3] == 254 and len(wire) == 262 else wire[3]
    if len(wire) != length + 6:
        return None
    cmd, frame = wire[1], wire[2]
    want = crc16(bytes(wire[: 4 + length]) + bytes([cmd ^ 0xFF]))
    got = wire[4 + length] | (wire[5 + length] << 8)
    if want != got:
        return None
    return Packet(cmd, frame, bytes(wire[4 : 4 + length]), got)


def u16le(v: int) -> bytes:
    return struct.pack("<H", v & 0xFFFF)


def i16le(v: int) -> bytes:
    return struct.pack("<h", v)


def u32le(v: int) -> bytes:
    return struct.pack("<I", v & 0xFFFFFFFF)


def f32le(v: float) -> bytes:
    return struct.pack("<f", v)


# ---------------------------------------------------------------------------
# Command ids
# ---------------------------------------------------------------------------
class Cmd:
    SHAKE_HAND = 48
    DEVICE_INFO = 49
    DEVICE_STATUS = 52        # streamed ~1 Hz once the session is live
    ZOOM_SCALE = 53           # frame = scale 0..255, no payload
    BACK_CENTER = 54          # recenter
    GIMBAL_VIBRATION = 55
    SET_CAMERA_TYPE = 56      # frame 0 back camera, 1 front camera
    ENABLE_HAND_DRAG = 57
    DISABLE_HAND_DRAG = 58
    ACTION = 59               # frame = GAF_* action code
    SETTINGS_READ = 64
    SETTINGS_WRITE = 65       # frame = SF.* selector, payload = [value]
    REC_MODE = 85             # payload [1] start, [0] stop, [2] init
    ROLL_360 = 88
    RC_SET = 96               # run-control: absolute angle / speed
    RC_GET = 97               # read live angles
    GRF_ANGLE_REACH = 98      # unsolicited "target angle reached"
    VIRTUAL_RC = 102          # joystick, frame 90
    APP_HB = 176              # heartbeat
    EVENT_ENABLE = 177
    EVENT_DISABLE = 178
    # Additional command IDs for raw packet consumers
    SET_ACTIVE_TIME = 50
    GET_ACTIVE_TIME = 51
    GIMBAL_CAL = 66
    VERTICAL_TRIM = 67
    ETS = 70
    APP_IMU_INFO = 71
    TARGETS_FOLLOW = 80
    RC = 81
    AUTO_ACTION = 82
    PANO = 83
    TIME_ELAPSE = 84
    BASKETBALL_A2G = 86
    ANGLE_SEQ_SET = 99
    PANO_INDEX = 100
    APP_STATUS = 101
    GET_EVENT_STATUS = 179
    GET_UUID = 228
    GET_BLE_VERSION = 229
    MID_CAL = 226
    # notifications gimbal -> app
    MB_EVENT = 160
    SB_EVENT = 161
    HOLD_EVENT = 162
    MID_EVENT = 163
    RC_EVENT = 164
    TOUCH_EVENT = 165
    DW_EVENT = 166
    PB_EVENT = 167
    GIMBAL_EVENT = 168


class SF:
    """SETTINGS_WRITE (cmd 65) frame selectors; each takes payload [value]."""
    MODE = 1
    FOLLOW_SPEED = 2
    RC_SPEED = 3
    ZOOM_SPEED = 4
    RC_HORIZONTAL_DIR = 5
    RC_VERTICAL_DIR = 6
    SOUND_ENABLE = 8
    HV_MODE = 9
    SWITCH_MODE_WAY = 10
    LED = 11
    MOTOR_STRENGTH = 12
    ROLL_SPEED = 13
    QUICK_START_ENABLE = 14
    PITCH_LED = 15
    ENABLE_SAVE_HV = 17
    YAW_300 = 18


FRAME_VIRTUAL_RC = 90
ACK_OK = 128
ACK_SHAKE_HAND = 131

# ---------------------------------------------------------------------------
# Handshake and heartbeat
# ---------------------------------------------------------------------------
PROTOCOL_VERSION = 0x68
PHONEBRAND_OTHER = 0xF0
BPS_SHAKE_HAND = 9600


def shake_hand_payload(phone_brand: int = PHONEBRAND_OTHER) -> bytes:
    """Handshake payload: ``68 <brand> 00*6 <bps u32le>``."""
    p = bytearray(12)
    p[0] = PROTOCOL_VERSION
    p[1] = phone_brand & 0xFF
    p[8:12] = u32le(BPS_SHAKE_HAND)
    return bytes(p)


def shake_hand_frame(step: int, phone_brand: int = PHONEBRAND_OTHER) -> bytes:
    return pack(Cmd.SHAKE_HAND, step, shake_hand_payload(phone_brand))


def app_hb_frame(rec_mode: int = 0xFF, roll_angle_deci: int = 0, now_ms: int | None = None) -> bytes:
    """Heartbeat (cmd 176). Send about once per second to keep the session alive."""
    p = bytearray(16)
    t = int(time.time() * 1000) if now_ms is None else now_ms
    p[0:8] = struct.pack("<Q", t & 0xFFFFFFFFFFFFFFFF)
    p[8] = rec_mode & 0xFF
    p[12:14] = u16le(roll_angle_deci)
    return pack(Cmd.APP_HB, 0, bytes(p))


# ---------------------------------------------------------------------------
# Command builders
# ---------------------------------------------------------------------------
def virtual_rc(x: int, y: int) -> bytes:
    """Joystick speeds, each clamped to -127..127. +x pans right, +y tilts the view up.

    The gimbal reads the payload as ``[pitch, yaw]``, so the bytes are ``[y, x]``.
    Signs were checked on a device against the phone's motion sensors.
    """
    x = max(-127, min(127, int(x)))
    y = max(-127, min(127, int(y)))
    return pack(Cmd.VIRTUAL_RC, FRAME_VIRTUAL_RC, bytes([y & 0xFF, x & 0xFF]))


def back_center() -> bytes:
    return pack(Cmd.BACK_CENTER, 0)


def zoom_scale(scale: int) -> bytes:
    """Zoom scale 0..255, carried in the frame byte."""
    if not 0 <= scale <= 255:
        raise ValueError("zoom scale must be 0..255")
    return pack(Cmd.ZOOM_SCALE, scale)


def vibration() -> bytes:
    return pack(Cmd.GIMBAL_VIBRATION, 0)


def enable_events() -> bytes:
    """Ask the gimbal to report physical button events as notifications."""
    return pack(Cmd.EVENT_ENABLE, 0)


def disable_events() -> bytes:
    return pack(Cmd.EVENT_DISABLE, 0)


def get_device_status() -> bytes:
    return pack(Cmd.DEVICE_STATUS, 0)


# Run-control (cmd 96): frame = state, payload = roll, pitch, yaw as f32le.
GRF_IDLE, GRF_ANGLE, GRF_SPEED = 0, 1, 2


def run_control(state: int, yaw: float = 0.0, pitch: float = 0.0, roll: float = 0.0) -> bytes:
    return pack(Cmd.RC_SET, state, f32le(roll) + f32le(pitch) + f32le(yaw))


def move_speed(yaw: float = 0.0, pitch: float = 0.0, roll: float = 0.0) -> bytes:
    """Continuous move in degrees per second."""
    return run_control(GRF_SPEED, yaw=yaw, pitch=pitch, roll=roll)


def move_angle(yaw: float = 0.0, pitch: float = 0.0, roll: float = 0.0) -> bytes:
    """Move to an absolute angle (degrees)."""
    return run_control(GRF_ANGLE, yaw=yaw, pitch=pitch, roll=roll)


def stop_motion() -> bytes:
    return run_control(GRF_IDLE)


def get_run_control(state: int = GRF_ANGLE) -> bytes:
    """Request live angles (GRF_ANGLE) or angular speed (GRF_SPEED)."""
    return pack(Cmd.RC_GET, state)


def decode_run_control(payload: bytes) -> tuple[float, float, float] | None:
    """(roll, pitch, yaw) in radians from a cmd 97 reply, or None if too short."""
    if len(payload) < 12:
        return None
    roll, pitch, yaw = struct.unpack_from("<fff", payload, 0)
    return roll, pitch, yaw


# CMD_ACTION (59) codes (GAF_*)
GAF_BACK_CENTER, GAF_VH, GAF_FLIP, GAF_RC_CLEAR = 0, 1, 2, 3


def action(code: int) -> bytes:
    return pack(Cmd.ACTION, code)


def toggle_portrait_landscape() -> bytes:
    return action(GAF_VH)


def flip_180() -> bytes:
    return action(GAF_FLIP)


def set_camera_facing(front: bool) -> bytes:
    # cmd 56; empty payload toggles facing on the gimbal.
    return pack(Cmd.SET_CAMERA_TYPE, 1 if front else 0)


def rec_mode(start: bool) -> bytes:
    return pack(Cmd.REC_MODE, 0, bytes([1 if start else 0]))


def setting(selector: int, value: int) -> bytes:
    return pack(Cmd.SETTINGS_WRITE, selector, bytes([value & 0xFF]))


def set_mode(mode: int) -> bytes:
    return setting(SF.MODE, mode)


def enable_hand_drag() -> bytes:
    return pack(Cmd.ENABLE_HAND_DRAG, 0)


def disable_hand_drag() -> bytes:
    return pack(Cmd.DISABLE_HAND_DRAG, 0)


def get_device_info() -> bytes:
    return pack(Cmd.DEVICE_INFO, 0)


def get_all_settings() -> bytes:
    return pack(Cmd.SETTINGS_READ, 0)


# ROLL_360 (cmd 88): continuous 360° spin mode. frame = ROLL_360_MODE action.
GROLL_IDLE, GROLL_INIT, GROLL_MOVE, GROLL_STOP = 0, 1, 2, 3


def roll_360(action: int) -> bytes:
    return pack(Cmd.ROLL_360, action)


# ---------------------------------------------------------------------------
# Decoders for notifications
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Angles:
    """Live steering angles in degrees (decoded from radians on the wire).

    +yaw = panned right, +pitch = camera looks up, +roll = clockwise seen from
    behind the phone. These are joint angles in the pan motor's frame, not
    angles to the horizon; recenter resets them to 0.
    """
    roll: float
    pitch: float
    yaw: float

    @classmethod
    def from_payload(cls, payload: bytes) -> Angles | None:
        rad = decode_run_control(payload)
        if rad is None or not all(math.isfinite(v) for v in rad):
            return None
        roll, pitch, yaw = (math.degrees(v) for v in rad)
        return cls(roll=roll, pitch=pitch, yaw=yaw)


MODES = {0: "AUTO", 1: "FOLLOW", 2: "PITCH_LOCK", 3: "FPV", 4: "LOCK"}
STATUS_FLAGS_2 = ("limit_yaw", "stall", "charging", "phone_mounted",
                  "over_temp", "imbalance", "sport_mode", "sleep")
STATUS_FLAGS_3 = ("low_temp", "limit_pitch", "landscape", "motion_type",
                  "cf_mode", "ai_online")


@dataclass(frozen=True)
class Status:
    """Device status (cmd 52). ``landscape`` set = landscape, clear = portrait."""
    battery: int | None
    mode: int | None
    flags: dict[str, bool] = field(default_factory=dict)
    raw: bytes = b""

    @property
    def mode_name(self) -> str | None:
        if self.mode is None:
            return None
        return MODES.get(self.mode, f"mode {self.mode}")

    @classmethod
    def from_payload(cls, payload: bytes) -> Status:
        flags: dict[str, bool] = {}
        for idx, names in ((2, STATUS_FLAGS_2), (3, STATUS_FLAGS_3)):
            if len(payload) > idx:
                for bit, name in enumerate(names):
                    flags[name] = bool(payload[idx] & (1 << bit))
        return cls(
            battery=payload[0] if len(payload) >= 1 else None,
            mode=payload[1] if len(payload) >= 2 else None,
            flags=flags,
            raw=bytes(payload),
        )

    def as_dict(self) -> dict[str, object]:
        return {"battery": self.battery, "mode": self.mode, "mode_name": self.mode_name,
                **self.flags}


EVENT_CONTROLS = {
    Cmd.MB_EVENT: "main_button", Cmd.SB_EVENT: "shutter_button",
    Cmd.HOLD_EVENT: "trigger", Cmd.MID_EVENT: "mid_button",
    Cmd.RC_EVENT: "joystick", Cmd.TOUCH_EVENT: "touch_bar",
    Cmd.DW_EVENT: "dial_wheel", Cmd.PB_EVENT: "pb", Cmd.GIMBAL_EVENT: "gimbal",
}

# Sub-event codes carried in the frame byte (FHE_*)
EVENT_ACTIONS = {
    0: "single_click", 1: "double_click", 2: "triple_click",
    3: "long_press", 4: "long_release",
    16: "rc_up", 17: "rc_down", 18: "rc_left", 19: "rc_right", 20: "rc_idle",
    21: "rc_src_value",
    32: "touch_cw", 33: "touch_ccw", 34: "touch_start", 35: "touch_end",
    36: "touch_left_dc", 37: "touch_right_dc",
    48: "dial_cw_single", 49: "dial_cw_start", 50: "dial_cw_stop",
    51: "dial_ccw_single", 52: "dial_ccw_start", 53: "dial_ccw_stop",
    54: "dial_src_value",
}


@dataclass(frozen=True)
class ButtonEvent:
    """A physical control on the gimbal, e.g. ``shutter_button`` / ``single_click``."""
    control: str
    action: str
    cmd: int
    frame: int
    payload: bytes = b""

    @property
    def label(self) -> str:
        return f"{self.control}:{self.action}"

    @classmethod
    def from_packet(cls, pkt: Packet) -> ButtonEvent | None:
        control = EVENT_CONTROLS.get(pkt.cmd)
        if control is None:
            return None
        act = EVENT_ACTIONS.get(pkt.frame, f"frame_{pkt.frame}")
        return cls(control, act, pkt.cmd, pkt.frame, pkt.payload)


def decode_button(pkt: Packet) -> str | None:
    """Return the control and action as a single label, or None for non-events."""
    event = ButtonEvent.from_packet(pkt)
    return event.label if event is not None else None


def decode_status(payload: bytes) -> dict[str, object]:
    """Return only fields present in the status payload."""
    return {k: v for k, v in Status.from_payload(payload).as_dict().items() if v is not None}
