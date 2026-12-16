"""BLE discovery helpers. Nothing here runs on import."""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .errors import FlowNotFoundError

if TYPE_CHECKING:
    from bleak.backends.device import BLEDevice

NAME_HINT = "Flow"
KEYWORDS = ("flow", "insta", "360")


@dataclass(frozen=True)
class ScanResult:
    address: str
    name: str | None
    rssi: int | None
    service_uuids: tuple[str, ...] = ()

    @property
    def looks_like_flow(self) -> bool:
        return is_flow_name(self.name)

    def as_dict(self) -> dict[str, Any]:
        return {"address": self.address, "name": self.name, "rssi": self.rssi,
                "service_uuids": list(self.service_uuids), "looks_like_flow": self.looks_like_flow}


def is_flow_name(name: str | None) -> bool:
    return name is not None and any(k in name.lower() for k in KEYWORDS)


async def scan(timeout: float = 10.0, *, all_devices: bool = False) -> list[ScanResult]:
    """Scan for BLE devices, strongest signal first. By default only likely Flow gimbals."""
    from bleak import BleakScanner

    found = await BleakScanner.discover(timeout=timeout, return_adv=True)
    rows = [
        ScanResult(address=addr, name=dev.name or adv.local_name, rssi=adv.rssi,
                   service_uuids=tuple(adv.service_uuids or ()))
        for addr, (dev, adv) in found.items()
    ]
    if not all_devices:
        rows = [r for r in rows if r.looks_like_flow]
    rows.sort(key=lambda r: r.rssi if r.rssi is not None else -999, reverse=True)
    return rows


async def find_flow(timeout: float = 15.0, name_hint: str = NAME_HINT) -> BLEDevice:
    """Return the first advertising device whose name contains ``name_hint``."""
    from bleak import BleakScanner

    dev = await BleakScanner.find_device_by_filter(
        lambda d, adv: name_hint in (d.name or adv.local_name or ""),
        timeout=timeout,
    )
    if dev is None:
        raise FlowNotFoundError(
            "No Flow gimbal found. Power it on and disconnect it from the Insta360 app.")
    return dev


async def read_gatt(target: str | BLEDevice) -> list[dict[str, Any]]:
    """Connect without a handshake and list services and characteristics.

    Readable characteristic values are included as hex. Useful for checking that the
    PTZ service is present; it sends no commands.
    """
    from bleak import BleakClient

    services: list[dict[str, Any]] = []
    async with BleakClient(target, timeout=20.0) as client:
        for svc in client.services:
            chars = []
            for ch in svc.characteristics:
                value: str | None = None
                if "read" in ch.properties:
                    try:
                        value = (await client.read_gatt_char(ch)).hex()
                    except Exception as e:  # some characteristics refuse reads
                        value = f"<read error: {e}>"
                chars.append({"uuid": ch.uuid, "properties": list(ch.properties), "value": value})
            services.append({"uuid": svc.uuid, "description": svc.description,
                             "characteristics": chars})
    return services
