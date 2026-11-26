# Code Snippet python-8
"""Small libgpiod v1/v2 GPIO controller for Embedded-AI-Harness.

Line offsets are relative to the selected gpiochip, NOT header pin numbers.
The controller retains requests to avoid releasing lines between operations.
For open-drain outputs, 1 means electrically released (external pull-up needed).
'z' intentionally retains the portal's legacy *input with pull-up* semantics.

This module does not select GPIO lines or modify the portal's HTTP allowlist.
"""

from __future__ import annotations

import threading
from typing import Any


class GPIOController:
    """Control lines on one Linux gpiochip using libgpiod 1.x or 2.x."""

    def __init__(self, chip: str = "/dev/gpiochip0", drive: str = "push_pull", *, gpiod_module=None):
        if not isinstance(chip, str) or not chip:
            raise ValueError("chip must be a nonempty path or name")
        if drive not in ("push_pull", "open_drain"):
            raise ValueError("drive must be 'push_pull' or 'open_drain'")
        if gpiod_module is None:
            import gpiod as gpiod_module
        self._gpiod = gpiod_module
        self.chip = chip
        self.drive = drive
        self._v2 = hasattr(gpiod_module, "request_lines") and hasattr(gpiod_module, "LineSettings")
        self._lock = threading.RLock()
        self._requests: dict[int, Any] = {}
        self._modes: dict[int, str] = {}
        self._closed = False
        self._chip_obj = None
        if not self._v2:
            if not hasattr(gpiod_module, "Chip"):
                raise RuntimeError("Unsupported libgpiod Python bindings")
            self._chip_obj = gpiod_module.Chip(chip)

    def _validate(self, line: int, value):
        if type(line) is not int or line < 0:
            raise ValueError("line must be a nonnegative integer gpiochip offset")
        if value not in (0, 1, "z") or isinstance(value, bool):
            raise ValueError("value must be 0, 1, or 'z'")

    def _request(self, line: int, value):
        g = self._gpiod
        if self._v2:
            from_line = g.line
            if value == "z":
                settings = g.LineSettings(direction=from_line.Direction.INPUT,
                                          bias=from_line.Bias.PULL_UP)
            else:
                settings = g.LineSettings(
                    direction=from_line.Direction.OUTPUT,
                    drive=(from_line.Drive.OPEN_DRAIN if self.drive == "open_drain"
                           else from_line.Drive.PUSH_PULL),
                    output_value=(from_line.Value.ACTIVE if value == 1
                                  else from_line.Value.INACTIVE),
                )
            return g.request_lines(self.chip, consumer="serial-portal", config={line: settings})

        physical = self._chip_obj.get_line(line)
        if value == "z":
            flag = getattr(g, "LINE_REQ_FLAG_BIAS_PULL_UP", None)
            if flag is None:
                raise RuntimeError("libgpiod v1 lacks input pull-up bias support")
            physical.request(consumer="serial-portal", type=g.LINE_REQ_DIR_IN, flags=flag)
        else:
            flag = (g.LINE_REQ_FLAG_OPEN_DRAIN if self.drive == "open_drain" else 0)
            physical.request(consumer="serial-portal", type=g.LINE_REQ_DIR_OUT,
                             flags=flag, default_val=value)
        return physical

    def set(self, line: int, value: int | str) -> None:
        """Set line low (0), high/released (1), or input with pull-up ('z')."""
        self._validate(line, value)
        mode = "input" if value == "z" else "output"
        with self._lock:
            if self._closed:
                raise RuntimeError("GPIO controller is closed")
            existing = self._requests.get(line)
            if existing is not None and self._modes[line] == mode:
                if mode == "output":
                    if self._v2:
                        gval = (self._gpiod.line.Value.ACTIVE if value == 1
                                else self._gpiod.line.Value.INACTIVE)
                        existing.set_value(line, gval)
                    else:
                        existing.set_value(value)
                return
            if existing is not None:
                existing.release()
                del self._requests[line]
                del self._modes[line]
            # Request with initial output value: no unintended low pulse on first request.
            request = self._request(line, value)
            self._requests[line] = request
            self._modes[line] = mode

    def status(self) -> dict:
        """Report retained lines without opening or changing any GPIO."""
        with self._lock:
            if self._closed:
                return {}
            result = {}
            for offset, request in self._requests.items():
                try:
                    if self._v2:
                        raw = request.get_value(offset)
                        value = 1 if raw == self._gpiod.line.Value.ACTIVE else 0
                    else:
                        value = int(request.get_value())
                except OSError:
                    value = None
                result[str(offset)] = {
                    "direction": self._modes[offset], "value": value
                }
            return result

    def close(self) -> None:
        """Release all GPIO requests. Call after releasing active-low outputs."""
        with self._lock:
            if self._closed:
                return
            errors = []
            for line, req in list(self._requests.items()):
                try:
                    if self._modes[line] == "output" and self.drive == "open_drain":
                        if self._v2:
                            req.set_value(line, self._gpiod.line.Value.ACTIVE)
                        else:
                            req.set_value(1)
                    req.release()
                except Exception as exc:
                    errors.append((line, exc))
            self._requests.clear()
            self._modes.clear()
            if self._chip_obj is not None:
                closer = getattr(self._chip_obj, "close", None)
                if closer is not None:
                    try:
                        closer()
                    except Exception as exc:
                        errors.append(("chip", exc))
            self._closed = True
            if errors:
                details = ", ".join(f"{line}: {exc}" for line, exc in errors)
                raise RuntimeError(f"GPIO cleanup failed: {details}")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
