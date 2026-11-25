# Code Snippet python-9
"""GPIOController unit tests with fake libgpiod v1 and v2 backends."""
import importlib.util
from pathlib import Path
import sys
import types
import unittest

MODULE_FILE = Path(__file__).resolve().parents[1] / "pi" / "gpio_controller.py"
spec = importlib.util.spec_from_file_location("gpio_controller", MODULE_FILE)
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)
GPIOController = module.GPIOController


class FakeLine:
    def __init__(self):
        self.events = []
    def request(self, **kwargs):
        self.events.append(("request", kwargs))
    def set_value(self, *args):
        self.events.append(("set", args))
    def release(self):
        self.events.append(("release",))


class FakeV1:
    LINE_REQ_DIR_IN = "input"
    LINE_REQ_DIR_OUT = "output"
    LINE_REQ_FLAG_OPEN_DRAIN = 4
    LINE_REQ_FLAG_BIAS_PULL_UP = 16
    def __init__(self):
        self.lines = {}
        self.chip_name = None
        owner = self
        class Chip:
            def __init__(self, name):
                owner.chip_name = name
            def get_line(self, offset):
                return owner.lines.setdefault(offset, FakeLine())
            def close(self):
                owner.closed = True
        self.Chip = Chip


class FakeV2:
    def __init__(self):
        self.requests = []
        self.line = types.SimpleNamespace(
            Direction=types.SimpleNamespace(INPUT="input", OUTPUT="output"),
            Bias=types.SimpleNamespace(PULL_UP="pullup"),
            Drive=types.SimpleNamespace(OPEN_DRAIN="od", PUSH_PULL="pp"),
            Value=types.SimpleNamespace(ACTIVE=1, INACTIVE=0),
        )
        self.LineSettings = lambda **kwargs: kwargs
    def request_lines(self, chip, consumer, config):
        req = FakeLine()
        self.requests.append((chip, consumer, config, req))
        return req


class ControllerTests(unittest.TestCase):
    def test_v1_open_drain_and_release(self):
        g = FakeV1()
        with GPIOController("gpiochip0", "open_drain", gpiod_module=g) as ctrl:
            ctrl.set(259, 1)
            ctrl.set(259, 0)
            ctrl.set(259, 1)
        events = g.lines[259].events
        self.assertEqual(events[0][1]["default_val"], 1)
        self.assertEqual(events[0][1]["flags"], 4)
        self.assertIn(("set", (0,)), events)
        self.assertIn(("set", (1,)), events)
        self.assertEqual(events[-1], ("release",))
        self.assertTrue(g.closed)

    def test_v1_input_pullup_and_reconfigure(self):
        g = FakeV1()
        with GPIOController(gpiod_module=g) as ctrl:
            ctrl.set(260, "z")
            ctrl.set(260, 0)
        events = g.lines[260].events
        self.assertEqual(events[0][1]["type"], "input")
        self.assertEqual(events[0][1]["flags"], 16)
        self.assertIn(("release",), events)
        self.assertEqual(events[2][1]["default_val"], 0)

    def test_v2_open_drain(self):
        g = FakeV2()
        with GPIOController("/dev/gpiochip0", "open_drain", gpiod_module=g) as ctrl:
            ctrl.set(259, 1)
            ctrl.set(259, 0)
        chip, _, config, req = g.requests[0]
        self.assertEqual(chip, "/dev/gpiochip0")
        self.assertEqual(config[259]["drive"], "od")
        self.assertEqual(config[259]["output_value"], 1)
        self.assertIn(("set", (259, 0)), req.events)
        self.assertEqual(req.events[-1], ("release",))

    def test_v2_input_pullup(self):
        g = FakeV2()
        with GPIOController(gpiod_module=g) as ctrl:
            ctrl.set(260, "z")
        self.assertEqual(g.requests[0][2][260]["bias"], "pullup")

    def test_v1_default_push_pull(self):
        g = FakeV1()
        with GPIOController(gpiod_module=g) as ctrl:
            ctrl.set(18, 1)
        self.assertEqual(g.lines[18].events[0][1]["flags"], 0)

    def test_reject_invalid_inputs(self):
        g = FakeV1()
        ctrl = GPIOController(gpiod_module=g)
        for line, value in [(-1, 0), (True, 1), (259, "high"), (259, 2), (259, True)]:
            with self.subTest(line=line, value=value), self.assertRaises(ValueError):
                ctrl.set(line, value)
        ctrl.close()

    def test_closed_controller(self):
        ctrl = GPIOController(gpiod_module=FakeV1())
        ctrl.close()
        ctrl.close()
        with self.assertRaises(RuntimeError):
            ctrl.set(259, 1)


if __name__ == "__main__":
    unittest.main()
