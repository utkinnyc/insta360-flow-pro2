# Insta360 Flow 2 Pro BLE protocol

How to control an Insta360 Flow 2 Pro over Bluetooth LE. The reference implementation is
`src/insta360_flow_pro2/protocol.py`.

Checked on a physical Flow 2 Pro, firmware 5.75.47: handshake, heartbeat, vibrate, recenter
and run-control were acknowledged with `ACK_OK`; the status stream, live angles, joystick
signs and button events were decoded live.

## 1. Transport

- Advertised name starts with `Flow 2 Pro`. No pairing or bonding.
- PTZ service `00003366-0000-1000-8000-00805f9b34fb`
- PTZ characteristic `00002726-0000-1000-8000-00805f9b34fb`: write / write-without-response
  for commands, notify / indicate for replies and events.
- Request MTU 256. Control frames fit in one write.

## 2. Frame

```
A5 | cmd | frame | len | payload[len] | crc_lo | crc_hi
```

`len` is the payload length (256 is encoded as 254). The CRC-16 (init `0xFFFF`, reflected
nibble update) covers `A5, cmd, frame, len, payload, cmd ^ 0xFF`: the inverted command byte
is part of the CRC but is not sent.

## 3. Session

1. Subscribe to the characteristic and wait about 0.3 s.
2. Send two shake-hand frames (cmd 48, frame 0 then 1). Payload:
   `68 F0 00 00 00 00 00 00 80 25 00 00` (protocol 0x68, phone brand OTHER, 9600 bps).
   ```
   A5 30 00 0C 68 F0 00 00 00 00 00 00 80 25 00 00 B2 AE
   A5 30 01 0C 68 F0 00 00 00 00 00 00 80 25 00 00 98 E6
   ```
   The gimbal answers cmd 48 with frame 128 (`ACK_OK`) or 131.
3. Send a heartbeat (cmd 176, frame 0) about once a second. Payload, 16 bytes:
   unix time in ms (u64le), record mode at byte 8, roll ×10 (u16le) at bytes 12–13.

## 4. Commands

| action | cmd | frame | payload |
|---|---|---|---|
| Joystick (virtual RC) | 102 | 90 | `[pitch, yaw]` signed bytes. +pitch tilts the view up, +yaw pans right |
| Run-control | 96 | 0 idle / 1 angle / 2 speed | roll, pitch, yaw as f32le |
| Recenter | 54 | 0 | |
| Zoom scale | 53 | scale 0–255 | |
| Action | 59 | 0 recenter / 1 portrait↔landscape / 2 flip 180 / 3 RC clear | |
| Vibrate | 55 | 0 | |
| Camera facing | 56 | 0 back / 1 front | |
| Record mode | 85 | 0 | `[1]` start / `[0]` stop / `[2]` init |
| 360 roll | 88 | 1 init / 2 move / 3 stop | |
| Settings write | 65 | selector | `[value]` |
| Enable / disable events | 177 / 178 | 0 | |

Settings selectors: 1 mode, 2 follow speed, 3 RC speed, 4 zoom speed, 5/6 RC horizontal /
vertical direction, 8 sound, 9 HV mode, 10 switch-mode way, 11 LED, 12 motor strength,
13 roll speed, 14 quick start, 15 pitch LED, 17 save HV, 18 yaw 300.

Queries answer on the same cmd: 49 device info, 52 device status, 64 all settings,
97 live angles, 228 UUID, 229 BLE version.

## 5. Live angles (cmd 97)

Request: cmd 97, frame 1, no payload (`A5 61 01 00 6C 5E`). Reply: cmd 97, frame 128, roll,
pitch and yaw as f32le **radians**.

```
reply payload: 6d 06 bd bb  2a 3a 1d bf  32 0b 4b be   -> roll -0.3°, pitch -35.2°, yaw -11.4°
```

These are steering angles in the pan motor's frame, not orientation against gravity:
recenter resets them to 0, they stay exactly constant while idle, and the frame re-bases on a
portrait / landscape switch (use the `landscape` status flag). Measured: +yaw = panned right,
+pitch = camera looks up, +roll = clockwise seen from behind the phone. Polled at 20 Hz with one
request in flight, the median round trip was 28 ms. Cmd 98 frame 5 arrives unasked after a
trigger double or triple click (most likely "target angle reached").

## 6. Device status (cmd 52, about 1 Hz)

| byte | meaning |
|---|---|
| 0 | battery % |
| 1 | mode: 0 AUTO, 1 FOLLOW, 2 PITCH_LOCK, 3 FPV, 4 LOCK |
| 2 | bits from 0x01: yaw at limit, stall, charging, phone mounted, over-temperature, imbalance, sport mode, sleep |
| 3 | bits from 0x01: low temperature, pitch at limit, landscape, motion type, CF ("roll") mode, AI tracker online |

## 7. Button events

After cmd 177, physical controls arrive as notifications. The cmd names the control and the
frame the sub-event.

| cmd | control |
|---|---|
| 160 | main button |
| 161 | shutter |
| 162 | trigger |
| 163 | mid (C) button |
| 164 | joystick |
| 165 | touch ring |
| 166 | dial |
| 167 / 168 | PB / gimbal |

| frame | sub-event |
|---|---|
| 0 / 1 / 2 | single / double / triple click |
| 3 / 4 | long press / release |
| 16–20 | joystick up / down / left / right / idle |
| 21 | joystick raw value, payload `[x, y]` |
| 32 / 33 | touch ring clockwise / counter-clockwise |
| 34 / 35 | touch start / end |
| 48–53 | dial cw single, start, stop; ccw single, start, stop |

Seen live: the joystick sends 164/21 about 10 times a second while held and 164/20 on
release; touch-ring start/end often accompanies other button presses because the ring
surrounds them.

## 8. Command ids

```
48 SHAKE_HAND  49 DEVICE_INFO  50 SET_ACTIVE_TIME  51 GET_ACTIVE_TIME  52 DEVICE_STATUS
53 ZOOM_SCALE  54 BACK_CENTER  55 GIMBAL_VIBRATION 56 SET_CAMERA_TYPE
57 ENABLE_HAND_DRAG 58 DISABLE_HAND_DRAG 59 ACTION 64 SETTINGS_READ 65 SETTINGS_WRITE
66 GIMBAL_CAL  67 VERTICAL_TRIM 68 GIMBAL_CAL_STATUS 69 RESET_DEFAULT_SETTINGS 70 ETS
71 APP_IMU_INFO 80 TARGETS_FOLLOW 81 RC 82 AUTO_ACTION 83 PANO 84 TIME_ELAPSE 85 REC_MODE
86/87 BASKETBALL 88 ROLL_360 96 RC_SET 97 RC_GET 98 GRF_ANGLE_REACH 99 ANGLE_SEQ_SET
100 PANO_INDEX 101 APP_STATUS 102 VIRTUAL_RC 160-168 *_EVENT 176 APP_HB
177 EVENT_ENABLE 178 EVENT_DISABLE 179 GET_EVENT_STATUS 180 DW_DATA
224 ERROR 225 TEST 226 MID_CAL 227 UPDATE_SN 228 GET_UUID 229 GET_BLE_VERSION
240-245 firmware update
```

ACK frames: 128 OK, 129/130 no / need update, 131 shake-hand, 176–238 errors (225 CRC,
238 invalid command).
