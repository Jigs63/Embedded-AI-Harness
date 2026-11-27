# Code Snippet python-8
"""Linux USB device location and sysfs enumeration for serial testbench slots."""
from __future__ import annotations
import re
from pathlib import Path
from typing import Callable

_LOCATION = re.compile(r'[1-9][0-9]*-[1-9][0-9]*(?:\.[1-9][0-9]*)*\Z')


def location_from_prefix(prefix: str | None) -> str | None:
    """Backwards-compatible conversion of legacy udev-style bus:ports."""
    if not prefix or ':' not in prefix:
        return None
    bus, ports = prefix.split(':', 1)
    if not bus.isdecimal() or not re.fullmatch(r'[1-9][0-9]*(?:\.[1-9][0-9]*)*', ports):
        return None
    result = f'{int(bus) + 1}-{ports}'
    return result if _LOCATION.fullmatch(result) else None


def location_for_slot(devnode: str | None, prefix: str | None,
                      *, devnode_lookup: Callable[[str], str | None]) -> str | None:
    """Prefer actual kernel topology; fall back for legacy configured slots."""
    if devnode:
        actual = devnode_lookup(devnode)
        if actual and _LOCATION.fullmatch(actual):
            return actual
    return location_from_prefix(prefix)


def is_device_at_or_below(name: str, location: str) -> bool:
    """Do not confuse USB 8-1 with USB 8-10 or an interface 8-1:1.0."""
    return name == location or name.startswith(location + '.')


def device_instance(location: str | None,
                    *, root: str | Path = '/sys/bus/usb/devices') -> tuple[str, str] | None:
    """Read VID:PID and USB device number at an exact kernel port."""
    if not location or not _LOCATION.fullmatch(location):
        return None
    try:
        path = Path(root) / location
        vendor = (path / 'idVendor').read_text().strip()
        product = (path / 'idProduct').read_text().strip()
        number = (path / 'devnum').read_text().strip()
    except (OSError, UnicodeError):
        return None
    return f'{vendor}:{product}', number


def scan_devices(location: str | None,
                 *, root: str | Path = '/sys/bus/usb/devices') -> list[dict]:
    if not location or not _LOCATION.fullmatch(location):
        return []
    result = []
    for path in sorted(Path(root).iterdir(), key=lambda p: p.name):
        if not is_device_at_or_below(path.name, location):
            continue
        try:
            product = (path / 'product').read_text().strip()
            if 'hub' in product.lower():
                continue
            vendor = (path / 'idVendor').read_text().strip()
            device = (path / 'idProduct').read_text().strip()
        except (OSError, UnicodeError):
            continue
        result.append({'product': product, 'vid_pid': f'{vendor}:{device}'})
    return result
