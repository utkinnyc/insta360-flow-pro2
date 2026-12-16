"""Command-line interface: ``insta360-flow-pro2 --help``."""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from typing import Any, Sequence

from . import __version__
from .errors import FlowError
from .flow import Flow
from .protocol import Angles, ButtonEvent, Status
from .scan import read_gatt, scan

MAX_NUDGE_SECONDS = 10.0
SETTLE_SECONDS = 0.3  # let a one-shot write leave the radio before disconnecting


def _emit(args: argparse.Namespace, obj: Any, text: str) -> None:
    print(json.dumps(obj) if getattr(args, "json", False) else text, flush=True)


def format_status(s: Status) -> str:
    on = [name for name, value in s.flags.items() if value]
    battery = "?" if s.battery is None else f"{s.battery}%"
    return f"battery {battery}  mode {s.mode_name or '?'}  flags: {', '.join(on) or 'none'}"


def format_angles(a: Angles) -> str:
    return f"roll {a.roll:8.2f}  pitch {a.pitch:8.2f}  yaw {a.yaw:8.2f}  (degrees)"


def _angles_dict(a: Angles) -> dict[str, float]:
    return {"roll": round(a.roll, 3), "pitch": round(a.pitch, 3), "yaw": round(a.yaw, 3)}


def _event_dict(e: ButtonEvent) -> dict[str, Any]:
    return {"type": "event", "control": e.control, "action": e.action, "cmd": e.cmd,
            "frame": e.frame, "payload": e.payload.hex()}


def _range(lo: float, hi: float, kind: type = float) -> Any:
    def check(text: str) -> Any:
        value = kind(text)
        if not lo <= value <= hi:
            raise argparse.ArgumentTypeError(f"must be between {lo:g} and {hi:g}")
        return value
    return check


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="insta360-flow-pro2",
        description="Control an Insta360 Flow 2 Pro gimbal over Bluetooth LE.",
        epilog="Close the Insta360 app (or turn off the phone's Bluetooth) first: "
               "the gimbal accepts one connection at a time.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("-v", "--verbose", action="count", default=0,
                        help="log more (-vv for debug)")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND", required=True)

    conn = argparse.ArgumentParser(add_help=False)
    conn.add_argument("--address", help="BLE address or identifier (default: first 'Flow' found)")
    conn.add_argument("--scan-timeout", type=float, default=15.0, metavar="S",
                      help="seconds to scan when no --address is given (default 15)")
    js = argparse.ArgumentParser(add_help=False)
    js.add_argument("--json", action="store_true", help="print JSON lines")

    p = sub.add_parser("scan", parents=[js], help="list nearby Flow gimbals")
    p.add_argument("--timeout", type=float, default=10.0, metavar="S", help="scan time (default 10)")
    p.add_argument("--all", action="store_true", help="list every BLE device, not just Flow-like names")

    sub.add_parser("gatt", parents=[conn, js], help="list GATT services (no handshake, no commands)")
    sub.add_parser("status", parents=[conn, js], help="print battery, mode and status flags")

    p = sub.add_parser("angles", parents=[conn, js], help="print live roll/pitch/yaw")
    p.add_argument("--watch", action="store_true", help="keep printing until Ctrl-C")
    p.add_argument("--hz", type=_range(0.1, 20), default=5.0, help="rate with --watch (default 5)")

    p = sub.add_parser("events", parents=[conn, js], help="print button, joystick, touch and dial events")
    p.add_argument("--seconds", type=float, default=0.0, metavar="S",
                   help="stop after S seconds (default: until Ctrl-C)")
    p.add_argument("--status", action="store_true", help="also print status updates")

    p = sub.add_parser("joystick", parents=[conn],
                       help="hold the joystick for a moment, then stop",
                       description="Pan/tilt at a speed for --duration seconds, then send a "
                                   "stop. +X pans right, +Y tilts up. Example: joystick -40 0 --duration 1")
    p.add_argument("x", type=_range(-127, 127, int), help="pan speed -127..127 (+ = right)")
    p.add_argument("y", type=_range(-127, 127, int), help="tilt speed -127..127 (+ = up)")
    p.add_argument("--duration", type=_range(0, MAX_NUDGE_SECONDS), default=0.5, metavar="S",
                   help=f"seconds to hold (default 0.5, max {MAX_NUDGE_SECONDS:g})")

    sub.add_parser("recenter", parents=[conn], help="return the gimbal to centre")
    sub.add_parser("stop", parents=[conn], help="zero the joystick and stop run-control motion")
    sub.add_parser("vibrate", parents=[conn], help="buzz the gimbal (a harmless connection test)")
    p = sub.add_parser("zoom", parents=[conn], help="send a zoom scale")
    p.add_argument("scale", type=_range(0, 255, int), help="0..255")
    return parser


async def _scan(args: argparse.Namespace) -> int:
    rows = await scan(args.timeout, all_devices=args.all)
    if args.json:
        print(json.dumps([r.as_dict() for r in rows]))
        return 0
    if not rows:
        print("No Flow found. Is it powered on and disconnected from the Insta360 app?")
        return 1
    for r in rows:
        rssi = "?" if r.rssi is None else f"{r.rssi}"
        print(f"{rssi:>5} dBm  {r.address}  {r.name or '-'}")
    return 0


async def _gatt(args: argparse.Namespace) -> int:
    from .scan import find_flow

    target = args.address or await find_flow(args.scan_timeout)
    services = await read_gatt(target)
    if args.json:
        print(json.dumps(services))
        return 0
    for svc in services:
        print(f"[service] {svc['uuid']}  {svc['description']}")
        for ch in svc["characteristics"]:
            value = f" = {ch['value']}" if ch["value"] else ""
            print(f"    {ch['uuid']}  {','.join(ch['properties'])}{value}")
    return 0


async def _with_flow(args: argparse.Namespace) -> int:
    async with Flow(args.address, scan_timeout=args.scan_timeout) as flow:
        return await COMMANDS[args.command](flow, args)


async def _status(flow: Flow, args: argparse.Namespace) -> int:
    s = await flow.get_status()
    _emit(args, s.as_dict(), format_status(s))
    return 0


async def _angles(flow: Flow, args: argparse.Namespace) -> int:
    while True:
        a = await flow.get_angles()
        _emit(args, _angles_dict(a), format_angles(a))
        if not args.watch:
            return 0
        await asyncio.sleep(1.0 / args.hz)


async def _events(flow: Flow, args: argparse.Namespace) -> int:
    def on_event(e: ButtonEvent) -> None:
        _emit(args, _event_dict(e), f"{e.control:15} {e.action}")

    def on_status(s: Status) -> None:
        _emit(args, {"type": "status", **s.as_dict()}, f"status          {format_status(s)}")

    done = asyncio.Event()
    flow.on_event = on_event
    flow.on_disconnect = done.set
    if args.status:
        flow.on_status = on_status
    await flow.enable_events()
    if not args.json:
        print("Listening for gimbal events (Ctrl-C to stop)...", file=sys.stderr, flush=True)
    try:
        await asyncio.wait_for(done.wait(), args.seconds or None)
        return 1  # the link dropped
    except asyncio.TimeoutError:
        return 0


async def _joystick(flow: Flow, args: argparse.Namespace) -> int:
    await flow.nudge(args.x, args.y, args.duration)
    await asyncio.sleep(SETTLE_SECONDS)
    return 0


def _one_shot(method: str, *arg_names: str) -> Any:
    async def run(flow: Flow, args: argparse.Namespace) -> int:
        await getattr(flow, method)(*(getattr(args, n) for n in arg_names))
        await asyncio.sleep(SETTLE_SECONDS)
        return 0
    return run


COMMANDS = {
    "status": _status,
    "angles": _angles,
    "events": _events,
    "joystick": _joystick,
    "recenter": _one_shot("recenter"),
    "stop": _one_shot("stop"),
    "vibrate": _one_shot("vibrate"),
    "zoom": _one_shot("zoom", "scale"),
}


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    level = logging.WARNING if args.verbose == 0 else logging.INFO if args.verbose == 1 else logging.DEBUG
    logging.basicConfig(level=level, format="%(levelname)s %(name)s: %(message)s")
    runner = {"scan": _scan, "gatt": _gatt}.get(args.command, _with_flow)
    try:
        return asyncio.run(runner(args))
    except KeyboardInterrupt:
        return 130
    except (FlowError, TimeoutError, asyncio.TimeoutError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except ImportError as e:
        print(f"error: {e}. Install the 'bleak' package.", file=sys.stderr)
        return 1
    except Exception as e:
        if not type(e).__module__.startswith("bleak"):
            raise
        print(f"bluetooth error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
