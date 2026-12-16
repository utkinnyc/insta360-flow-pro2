"""Exceptions raised by this package."""
from __future__ import annotations


class FlowError(RuntimeError):
    """Base error for this package."""


class FlowNotFoundError(FlowError):
    """No Flow gimbal was seen during a scan."""


class NotConnectedError(FlowError):
    """A command was sent while the BLE link is down."""
