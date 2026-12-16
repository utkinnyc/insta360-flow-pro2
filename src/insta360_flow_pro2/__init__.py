"""Control the Insta360 Flow 2 Pro gimbal over Bluetooth LE.

Importing this package never scans, connects or moves anything.

    import asyncio
    from insta360_flow_pro2 import Flow

    async def main():
        async with Flow() as flow:
            print(await flow.get_status())
            await flow.nudge(40, 0, duration=0.5)
            await flow.recenter()

    asyncio.run(main())
"""
from __future__ import annotations

__version__ = "0.1.0"

from .errors import FlowError, FlowNotFoundError, NotConnectedError
from .flow import Flow
from .protocol import Angles, ButtonEvent, Packet, Status
from .scan import ScanResult, find_flow, scan

__all__ = [
    "Angles", "ButtonEvent", "Flow", "FlowError", "FlowNotFoundError", "NotConnectedError",
    "Packet", "ScanResult", "Status", "__version__", "find_flow", "scan",
]
