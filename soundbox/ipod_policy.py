"""Shared pacing policy for the physically accepted classic-iPod writers."""
import time

from .operation_control import measure_io


CLASSIC_USB_SETTLE_SECONDS = 0.15


def pace_classic_usb() -> None:
    """Give validated classic hardware a short breath between media writes."""
    with measure_io('classic_usb_settle'):
        time.sleep(CLASSIC_USB_SETTLE_SECONDS)
