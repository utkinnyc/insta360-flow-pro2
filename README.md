# insta360-flow-pro2

An async Python library and command-line tool for controlling the **Insta360 Flow 2 Pro**
gimbal over Bluetooth LE: scan, read status and angles, listen to the physical buttons,
and drive joystick, recenter and zoom.

It is not affiliated with or endorsed by Insta360. The Bluetooth protocol is documented in
[docs/PROTOCOL.md](https://github.com/utkinnyc/insta360-flow-pro2/blob/main/docs/PROTOCOL.md).

- Python 3.10 or newer, one dependency: [bleak](https://github.com/hbldh/bleak)
- Importing the package never scans, connects or moves the gimbal
- Tested offline with simulated Bluetooth devices. Earlier protocol measurements used firmware 5.75.47.

## Install

```sh
pip install insta360-flow-pro2
```

For just the command-line tool, `pipx install insta360-flow-pro2` or run it without
installing: `uvx insta360-flow-pro2 scan`.

On a Mac, the command-line tool is also on Homebrew (`brew trust` is Homebrew's one-time
opt-in for formulae outside homebrew-core):

```sh
brew tap utkinnyc/insta360-flow-pro2 https://github.com/utkinnyc/insta360-flow-pro2
brew trust --formula utkinnyc/insta360-flow-pro2/insta360-flow-pro2
brew install insta360-flow-pro2
```

Before connecting, **close the Insta360 app or turn off Bluetooth on the phone**: the gimbal
accepts one connection at a time. No pairing is needed. On macOS, the terminal app needs
Bluetooth permission the first time.

## Command line

```sh
insta360-flow-pro2 --help
insta360-flow-pro2 scan                      # nearby Flow gimbals, strongest first
insta360-flow-pro2 scan --all --json         # every BLE device, as JSON
insta360-flow-pro2 status                    # battery 87%  mode FPV  flags: phone_mounted
insta360-flow-pro2 angles --watch --hz 5     # live roll / pitch / yaw in degrees
insta360-flow-pro2 events --status           # buttons, joystick, touch ring, dial
insta360-flow-pro2 vibrate                   # harmless connection test
insta360-flow-pro2 joystick 40 0 --duration 1    # pan right for 1 s, then stop
insta360-flow-pro2 joystick -40 20               # pan left and tilt up for 0.5 s
insta360-flow-pro2 recenter
insta360-flow-pro2 stop
insta360-flow-pro2 zoom 100
insta360-flow-pro2 gatt                      # list GATT services; sends no commands
```

Every command that connects takes `--address ADDRESS` (skip the scan) and
`--scan-timeout S`. `status`, `angles`, `events`, `scan` and `gatt` take `--json` and print
one JSON document per line. `-v` / `-vv` turns on logging. `python -m insta360_flow_pro2`
works too.

`joystick` always sends a stop at the end, even on Ctrl-C, and is capped at 10 seconds.

## Library

```python
import asyncio
from insta360_flow_pro2 import Flow


async def main() -> None:
    async with Flow() as flow:              # scans for the first "Flow" device
        status = await flow.get_status()
        print(status.battery, status.mode_name, status.flags.get("landscape"))

        angles = await flow.get_angles()    # degrees
        print(f"pitch {angles.pitch:.1f}  yaw {angles.yaw:.1f}")

        await flow.nudge(40, 0, duration=0.5)   # pan right, then stop
        await flow.recenter()


asyncio.run(main())
```

Listening to the gimbal's buttons:

```python
import asyncio
from insta360_flow_pro2 import ButtonEvent, Flow


async def main() -> None:
    async with Flow(address="YOUR-DEVICE-ADDRESS") as flow:
        def on_event(event: ButtonEvent) -> None:
            print(event.control, event.action)      # e.g. shutter_button single_click
            if event.label == "shutter_button:double_click":
                asyncio.ensure_future(flow.recenter())

        flow.on_event = on_event
        flow.on_disconnect = lambda: print("link dropped")
        await flow.enable_events()
        await asyncio.sleep(30)


asyncio.run(main())
```

Use the address printed by `insta360-flow-pro2 scan`. On macOS it is a per-computer
UUID, not a MAC address.

### API summary

| API | Behaviour |
|---|---|
| `Flow(address=None, *, scan_timeout=15, handshake_timeout=4, heartbeat_interval=1)` | Does nothing until `connect()` |
| `await flow.connect()` / `await flow.close()` | Or `async with Flow() as flow:`; `close()` is safe to repeat |
| `flow.is_connected`, `flow.handshake_acked`, `flow.status` | Last streamed `Status` |
| `await flow.get_status(timeout=3)` | `Status`: `battery`, `mode`, `mode_name`, `flags`, `as_dict()` |
| `await flow.get_angles(timeout=1)` | `Angles`: `roll`, `pitch`, `yaw` in degrees |
| `await flow.joystick(x, y)` | One frame, -127..127; +x pans right, +y tilts up |
| `await flow.nudge(x, y, duration=0.5)` | Repeats the joystick, then always sends (0, 0) |
| `await flow.point_at(yaw, pitch, roll=0)` | Request joint angles in degrees. Check the result with `get_angles()`. |
| `await flow.stop()` | Zero joystick and idle run-control |
| `await flow.recenter()`, `zoom(scale)`, `vibrate()` | One-shot commands |
| `await flow.enable_events()` / `disable_events()` | Turn button reports on or off |
| `flow.on_event`, `on_status`, `on_packet`, `on_disconnect` | Callbacks, plain or `async` |
| `await flow.send(frame)` | Any raw frame from `insta360_flow_pro2.protocol` |
| `await scan(timeout=10, all_devices=False)`, `await find_flow()` | Discovery |

Callback errors are logged and never break the session. `get_angles` and `get_status`
raise `TimeoutError` when the gimbal does not answer; sending while disconnected raises
`NotConnectedError`. Bluetooth backend errors and invalid input can also raise their own exceptions.

`insta360_flow_pro2.protocol` has no dependencies and no I/O: frame builders (`pack`,
`virtual_rc`, `move_speed`, `setting`, `flip_180`, ...), `parse`, and the `Angles`,
`Status` and `ButtonEvent` decoders.

### What the angles mean

`get_angles()` returns how far the gimbal has been steered from centre, as joint angles in
the pan motor's frame: +yaw = panned right, +pitch = camera looks up, +roll = clockwise seen
from behind the phone. They are not angles to the horizon. Recenter resets them to 0, and the
first replies after connecting can be all zero.

## Development

```sh
git clone https://github.com/utkinnyc/insta360-flow-pro2 && cd insta360-flow-pro2
pip install -e .
python -B -m unittest discover -s tests -v
```

The tests use a fake BLE client and never touch Bluetooth.

## Limitations

- Only the commands above are wrapped. Other commands (portrait /
  landscape, 360 roll, settings) are in `protocol` but have not all been checked on hardware;
  send them with `flow.send()` at your own risk.
- `zoom(scale)` sends the zoom-scale command; what the gimbal does with it depends on
  firmware.
- This standalone package still needs a live gimbal test. Earlier measurements are in [the protocol notes](https://github.com/utkinnyc/insta360-flow-pro2/blob/main/docs/PROTOCOL.md).

## Releasing

1. Bump `__version__` in `src/insta360_flow_pro2/__init__.py` and commit.
2. Tag and push: `git tag v0.1.1 && git push origin v0.1.1`.

The [publish workflow](https://github.com/utkinnyc/insta360-flow-pro2/blob/main/.github/workflows/publish.yml) runs the tests, builds the wheel and
sdist, uploads them to PyPI, attaches them to a GitHub release and points the
[Homebrew formula](https://github.com/utkinnyc/insta360-flow-pro2/blob/main/Formula/insta360-flow-pro2.rb)
at the new version.

## License

MIT. See [LICENSE](https://github.com/utkinnyc/insta360-flow-pro2/blob/main/LICENSE). Not affiliated with or endorsed by Insta360.
