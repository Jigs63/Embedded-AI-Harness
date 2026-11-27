"""Exercise the GPIO-test handler with a simulated USB port and clock."""
import subprocess
import unittest
from collections import deque
from unittest.mock import Mock, call, patch

# Import the HTTP handlers without initializing unrelated hardware backends.
with patch("signal_generator.SignalGenerator"), patch("sdr_controller.SdrReceiver"):
    import portal


class GpioWiringTests(unittest.TestCase):
    def setUp(self):
        self.slot = portal._make_slot("kernel-path", label="SLOT1")
        self.slot.update(gpio_en=17, gpio_boot=18, present=True, running=True,
                         devnode="/dev/ttyACM0")
        self.slot["_devnodes"]["kernel-path"] = self.slot["devnode"]
        self.node = self.slot["devnode"]
        self.instance = ("303a:1001", "4")
        self.nodes_on_release = deque(["/dev/ttyACM1", "/dev/ttyACM2", "/dev/ttyACM3"])
        self.number = 4
        self.now = 0.0
        self.lines = {}
        self.boot_at_reset = []
        self.boot_strapped = False
        self.console_open = self.mock(portal.os, "open", return_value=42)
        self.console_close = self.mock(portal.os, "close")
        self.console_read = self.mock(portal.os, "read", side_effect=[
            b"ESP-ROM:esp32s3\r\nI (100) main_task: Calling app_", b"main()\r\n",
        ])
        self.console_ioctl = self.mock(portal.fcntl, "ioctl")
        self.console_raw = self.mock(portal.tty, "setraw")
        self.mock(portal.select, "select", return_value=([42], [], []))

        self.gpio = self.mock(portal, "_gpio_set", side_effect=self.set_gpio)
        self.lookup = self.mock(portal, "_usb_device_from_devnode", return_value="8-2.3")
        self.mock(portal.usb_topology, "device_instance", side_effect=self.read_instance)
        self.mock(portal, "_current_usb_devnode", side_effect=self.read_node)
        self.mock(portal.time, "monotonic", side_effect=lambda: self.now)
        self.mock(portal.time, "sleep", side_effect=self.advance)
        self.probe = self.mock(portal, "_download_mode_reached", side_effect=self.probe_rom)
        self.banner = self.mock(portal, "_saw_rom_banner", return_value=False)
        self.stop = self.mock(portal, "stop_proxy", side_effect=self.stop_proxy)
        self.start = self.mock(portal, "start_proxy", side_effect=self.start_proxy)
        self.save = self.mock(portal, "_save_gpio_wiring")
        self.mock(portal, "log_activity")
        self.mock(portal.debug_controller, "is_debugging", return_value=False)

    def mock(self, target, name, **kwargs):
        patcher = patch.object(target, name, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def advance(self, seconds):
        self.now += seconds

    def read_instance(self, location):
        if location is None:
            return None
        self.assertEqual(location, "8-2.3")
        return self.instance

    def read_node(self, location):
        self.assertEqual(location, "8-2.3")
        return self.node

    def set_gpio(self, pin, value):
        self.lines[pin] = value
        if (pin, value) == (17, 1):
            self.boot_strapped = self.lines.get(18) == 0
            self.boot_at_reset.append(self.boot_strapped)
        if not self.nodes_on_release:
            return
        if pin == 17 and value == 0:
            self.instance = self.node = None
        elif pin == 17 and value == 1:
            self.node = self.nodes_on_release.popleft()
            self.number += 1
            self.instance = ("303a:1001", str(self.number)) if self.node else None

    def probe_rom(self, node, **options):
        self.assertEqual(node, self.node)
        if self.instance[0] == "303a:1001":
            self.assertTrue(options.get("rom_only"))
            self.assertEqual(self.lines[18], "z")
        if self.boot_strapped:
            return True, "MAC"
        if self.instance[0] == "303a:1001":
            return False, "esptool timed out talking to the device"
        return False, "Failed to connect: No serial data received."

    def stop_proxy(self, slot):
        slot["running"] = False

    def start_proxy(self, slot):
        self.assertEqual(self.lines[17], "z")
        self.assertEqual(slot["devnode"], self.node)
        slot["running"] = True
        return True

    def request(self):
        handler = Mock()
        handler._read_json.return_value = {"slot": "SLOT1"}
        with patch.object(portal, "_find_slot_by_label", return_value=self.slot):
            portal.Handler._handle_gpio_test(handler)
        return handler._send_json.call_args.args[0]

    def test_native_ab_succeeds_when_rom_probe_would_time_out_in_application(self):
        result = self.request()
        self.assertTrue(result["ok"])
        self.assertTrue(result["en_wired"])
        self.assertTrue(result["boot_wired"])
        self.assertIn("application startup observed with BOOT released", result["detail"])
        self.assertIn("ROM download mode verified", result["detail"])
        self.banner.assert_not_called()
        self.probe.assert_called_once_with("/dev/ttyACM2", timeout_s=5.0, rom_only=True)
        self.console_open.assert_called_once_with(
            "/dev/ttyACM1", portal.os.O_RDONLY | portal.os.O_NOCTTY | portal.os.O_NONBLOCK)
        self.console_ioctl.assert_called_once_with(
            42, portal.termios.TIOCMBIC,
            portal.struct.pack("i", portal.termios.TIOCM_DTR | portal.termios.TIOCM_RTS))
        self.console_raw.assert_called_once_with(42, portal.termios.TCSANOW)
        self.console_close.assert_called_once_with(42)
        self.assertEqual(self.boot_at_reset, [False, True, False])
        self.assertFalse(self.boot_strapped)
        self.assertEqual(self.slot["_devnodes"], {"kernel-path": "/dev/ttyACM3"})
        self.assertEqual(self.lines, {17: "z", 18: "z"})
        self.stop.assert_called_once()
        self.start.assert_called_once()
        self.assertTrue(self.save.call_args.args[1]["gpio_wired"])

    def test_reconnect_timeout_releases_en_and_skips_rom_probe(self):
        self.nodes_on_release = deque([None])
        result = self.request()
        self.assertTrue(result["ok"])
        self.assertFalse(result["en_wired"])
        self.assertFalse(result["boot_wired"])
        self.assertIn("reconnection timed out", result["detail"])
        self.assertLess(self.now, 6)
        self.assertEqual(self.lines, {17: "z", 18: "z"})
        self.assertFalse(self.slot["present"])
        self.probe.assert_not_called()
        self.start.assert_not_called()

    def test_expected_hotplug_does_not_trigger_flap_recovery(self):
        handler = Mock()
        handler._read_json.return_value = {
            "action": "remove", "id_path": "kernel-path", "devnode": self.node,
        }

        def gpio_with_hotplug(pin, value):
            self.set_gpio(pin, value)
            if (pin, value) == (17, 0):
                portal.Handler._handle_hotplug(handler)

        self.gpio.side_effect = gpio_with_hotplug
        with patch.dict(portal.slots, {"kernel-path": self.slot}), \
                patch.object(portal, "seq_counter", 0), \
                patch.object(portal, "_start_flap_recovery") as recover:
            self.assertTrue(self.request()["boot_wired"])

        self.assertEqual(handler._send_json.call_count, 3)
        self.assertTrue(handler._send_json.call_args.args[0]["gpio_testing"])
        self.assertEqual(self.slot["_event_times"], [])
        recover.assert_not_called()

    def test_boot_reconnect_timeout_skips_probe_and_restores_normal_boot(self):
        self.nodes_on_release = deque(["/dev/ttyACM1", None, "/dev/ttyACM3"])
        result = self.request()
        self.assertTrue(result["en_wired"])
        self.assertFalse(result["boot_wired"])
        self.assertIn("BOOT reset: USB device disconnected but reconnection timed out", result["detail"])
        self.assertEqual(self.lines, {17: "z", 18: "z"})
        self.probe.assert_not_called()
        self.assertEqual(self.boot_at_reset, [False, True, False])
        self.start.assert_called_once()

    def test_unchanged_usb_instance_does_not_validate_en(self):
        self.nodes_on_release.clear()
        result = self.request()
        self.assertFalse(result["en_wired"])
        self.assertIn("did not disconnect", result["detail"])
        self.assertLess(self.now, 4)
        self.probe.assert_not_called()
        self.start.assert_called_once()

    def test_rom_probe_failure_is_distinct_from_reconnection_failure(self):
        self.probe.side_effect = [(False, "esptool timed out talking to the device")]
        result = self.request()
        self.assertTrue(result["en_wired"])
        self.assertFalse(result["boot_wired"])
        self.assertIn("BOOT reset: USB device disconnected and re-enumerated", result["detail"])
        self.assertIn("ROM download-mode verification failed", result["detail"])
        self.assertEqual(self.lines, {17: "z", 18: "z"})
        self.start.assert_called_once()

    def test_gpio_error_releases_en(self):
        def fail_to_deassert(pin, value):
            if (pin, value) == (17, 1):
                raise OSError("EN drive failure")
            self.set_gpio(pin, value)

        self.gpio.side_effect = fail_to_deassert
        result = self.request()
        self.assertFalse(result["ok"])
        self.assertIn("EN drive failure", result["error"])
        self.assertEqual(self.lines, {17: "z", 18: "z"})
        self.probe.assert_not_called()
        self.assertFalse(self.slot["_gpio_testing"])

    def test_boot_release_error_still_releases_en(self):
        def fail_boot_release(pin, value):
            if (pin, value) == (18, "z") and self.lines.get(18) == 0:
                raise OSError("BOOT release failure")
            self.set_gpio(pin, value)

        self.gpio.side_effect = fail_boot_release
        result = self.request()
        self.assertFalse(result["ok"])
        self.assertIn("BOOT release failure", result["error"])
        self.assertEqual(self.lines[17], "z")

    def test_external_cdc_uart_uses_existing_rom_banner_and_probe(self):
        # Some external bridges use ttyACM too.
        self.instance = ("1a86", "55d4")
        self.nodes_on_release.clear()
        self.banner.return_value = True
        result = self.request()
        self.assertTrue(result["en_wired"])
        self.assertTrue(result["boot_wired"])
        self.banner.assert_called_once()
        self.assertEqual(self.probe.call_args_list, [
            call("/dev/ttyACM0", timeout_s=5.0, rom_only=True),
            call("/dev/ttyACM0", rom_only=True),
        ])
        self.assertEqual(self.lines, {17: "z", 18: "z"})
        self.start.assert_called_once()

    def test_already_in_rom_baseline_is_inconclusive(self):
        self.console_read.side_effect = [b"boot:0x0 (DOWNLOAD(USB/UART0))\r\nwaiting for download\r\n"]
        result = self.request()
        self.assertFalse(result["ok"])
        self.assertFalse(result["boot_wired"])
        self.assertIn("ROM download mode was observed with BOOT released", result["error"])
        self.assertEqual(self.boot_at_reset, [False])
        self.assertEqual(self.lines, {17: "z", 18: "z"})
        self.probe.assert_not_called()
        self.save.assert_not_called()
        self.start.assert_called_once()

    def test_reenumerated_but_unreachable_console_is_inconclusive(self):
        self.console_open.side_effect = OSError("device disconnected")
        result = self.request()
        self.assertFalse(result["ok"])
        self.assertTrue(result["en_wired"])
        self.assertFalse(result["boot_wired"])
        self.assertIn("Could not read the native USB application console", result["error"])
        self.assertEqual(self.boot_at_reset, [False])
        self.probe.assert_not_called()
        self.save.assert_not_called()

    def test_silent_or_bootloader_only_console_is_inconclusive(self):
        def read(fd, size):
            self.advance(0.1)
            return b"boot:0x8 (SPI_FAST_FLASH_BOOT)\r\n"

        self.console_read.side_effect = read
        result = self.request()
        self.assertFalse(result["ok"])
        self.assertFalse(result["boot_wired"])
        self.assertIn("No ESP-IDF application startup", result["error"])
        self.assertLess(self.now, 4)
        self.assertEqual(self.boot_at_reset, [False])
        self.probe.assert_not_called()
        self.save.assert_not_called()

    def test_missing_transport_does_not_fall_back_to_uart(self):
        for location in (None, "8-2.3"):
            with self.subTest(location=location):
                self.lookup.return_value = location
                self.instance = None
                result = self.request()
                self.assertFalse(result["ok"])
                self.assertIn("transport unavailable", result["error"])
                self.banner.assert_not_called()
                self.gpio.assert_not_called()
                self.save.assert_not_called()

    def test_uart_release_failure_invalidates_saved_wiring(self):
        self.instance = ("10c4", "ea60")
        self.nodes_on_release.clear()
        self.banner.return_value = True
        self.slot["gpio_wired"] = True

        def fail_release(pin, value):
            if (pin, value) == (18, "z") and self.lines.get(18) == 0:
                raise OSError("BOOT release failure")
            self.set_gpio(pin, value)

        self.gpio.side_effect = fail_release
        result = self.request()
        self.assertFalse(result["ok"])
        self.assertFalse(result["boot_wired"])
        self.assertIn("BOOT release failure", result["error"])
        self.assertEqual(self.lines[17], "z")
        self.assertFalse(self.slot["gpio_wired"])
        self.assertFalse(self.save.call_args.args[1]["gpio_wired"])

    def test_uart_en_release_failure_after_rom_success_invalidates_wiring(self):
        self.instance = ("10c4", "ea60")
        self.nodes_on_release.clear()
        self.banner.return_value = True

        def fail_release(pin, value):
            if (pin, value) == (17, "z") and len(self.boot_at_reset) == 3:
                raise OSError("EN release failure")
            self.set_gpio(pin, value)

        self.gpio.side_effect = fail_release
        result = self.request()
        self.assertFalse(result["ok"])
        self.assertFalse(result["boot_wired"])
        self.assertIn("EN release failure", result["error"])
        self.assertFalse(self.save.call_args.args[1]["gpio_wired"])
        self.assertEqual(self.lines[18], "z")
        self.start.assert_not_called()

    def test_native_device_disappears_after_transport_detection(self):
        def stop_then_disconnect(slot):
            self.stop_proxy(slot)
            self.instance = self.node = None

        self.stop.side_effect = stop_then_disconnect
        result = self.request()
        self.assertFalse(result["ok"])
        self.assertIn("unavailable before the EN test", result["error"])
        self.gpio.assert_not_called()
        self.banner.assert_not_called()
        self.save.assert_not_called()

    def test_other_interface_changes_are_preserved_during_native_test(self):
        self.slot["_devnodes"]["other-port"] = "/dev/ttyUSB0"

        def gpio_with_hotplug(pin, value):
            self.set_gpio(pin, value)
            if (pin, value) == (17, 0) and not self.boot_at_reset:
                for action, key, node in (("remove", "other-port", "/dev/ttyUSB0"),
                                          ("add", "third-port", "/dev/ttyUSB1")):
                    handler = Mock()
                    handler._read_json.return_value = {
                        "action": action, "id_path": key, "devnode": node,
                    }
                    portal.Handler._handle_hotplug(handler)
                    self.assertTrue(handler._send_json.call_args.args[0]["accepted"])

        self.gpio.side_effect = gpio_with_hotplug
        with patch.object(portal, "_find_fixed_slot_for_key", return_value=self.slot), \
                patch.object(portal, "seq_counter", 0):
            self.assertTrue(self.request()["boot_wired"])

        self.assertEqual(self.slot["_devnodes"], {
            "kernel-path": "/dev/ttyACM3", "third-port": "/dev/ttyUSB1",
        })

    def test_usb_generation_change_during_baseline_is_inconclusive(self):
        def change_instance(fd, size):
            self.instance = ("303a:1001", "99")
            return b"I (100) main_task: Calling app_main()\r\n"

        self.console_read.side_effect = change_instance
        result = self.request()
        self.assertFalse(result["ok"])
        self.assertIn("changed during the application baseline", result["error"])
        self.assertEqual(self.boot_at_reset, [False])

    def test_delayed_native_events_do_not_replace_live_tty(self):
        self.assertTrue(self.request()["boot_wired"])
        with patch.dict(portal.slots, {"kernel-path": self.slot}), patch.object(portal, "seq_counter", 0):
            for action, node in (("remove", "/dev/ttyACM0"), ("remove", self.node),
                                 ("add", "/dev/ttyACM0")):
                with self.subTest(action=action, node=node):
                    handler = Mock()
                    handler._read_json.return_value = {
                        "action": action, "id_path": "kernel-path", "devnode": node,
                    }
                    portal.Handler._handle_hotplug(handler)
                    self.assertTrue(handler._send_json.call_args.args[0]["stale"])
                    self.assertEqual(self.slot["_devnodes"], {"kernel-path": self.node})


class RomProbeTests(unittest.TestCase):
    def test_native_probe_is_bounded_read_only_and_uses_no_reset(self):
        node = "/dev/ttyACM2"
        with patch.object(portal.os.path, "exists", return_value=True), \
                patch.object(portal.subprocess, "run") as run:
            run.side_effect = subprocess.TimeoutExpired("esptool", 5)
            ok, detail = portal._download_mode_reached(node, timeout_s=5, rom_only=True)

        self.assertFalse(ok)
        self.assertIn("timed out", detail)
        run.assert_called_once_with(
            portal.ESPTOOL + ["--port", node, "--before", "no-reset", "--after", "no-reset",
                              "--connect-attempts", "1", "--no-stub", "read-mac"],
            capture_output=True, text=True, timeout=5,
        )
