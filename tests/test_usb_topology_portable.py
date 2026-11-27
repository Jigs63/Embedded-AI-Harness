# Code Snippet python-9
"""Run with: python3 -m unittest discover -s tests -p test_usb_topology_portable.py -v"""
import sys
from pathlib import Path
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'pi'))
import usb_topology as usb  # noqa: E402


class LocationTests(unittest.TestCase):
    def test_walnut_bus_eight(self):
        self.assertEqual(usb.location_for_slot('/dev/ttyACM0', None,
                         devnode_lookup=lambda _: '8-1'), '8-1')

    def test_fixed_legacy_prefix(self):
        self.assertEqual(usb.location_for_slot(None, '0:1.1.2',
                         devnode_lookup=lambda _: None), '1-1.1.2')

    def test_actual_topology_overrides_wrong_prefix(self):
        self.assertEqual(usb.location_for_slot('/dev/ttyACM0', '0:1',
                         devnode_lookup=lambda _: '8-1'), '8-1')

    def test_invalid_location(self):
        for location in ('', '8-1;shutdown', '8-1:1.0', '../../tmp'):
            self.assertEqual(usb.scan_devices(location), [])

    def test_no_match(self):
        self.assertIsNone(usb.location_for_slot('/dev/ttyACM0', None,
                          devnode_lookup=lambda _: None))


class ScanTests(unittest.TestCase):
    def test_instance_uses_exact_port_and_tracks_reenumeration(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sibling = root / '8-1.2'
            sibling.mkdir()
            for field, data in (('idVendor', '303a'), ('idProduct', '1001'), ('devnum', '4')):
                (sibling / field).write_text(data)
            self.assertIsNone(usb.device_instance('8-1', root=root))
            self.assertEqual(usb.device_instance('8-1.2', root=root), ('303a:1001', '4'))
            (sibling / 'devnum').write_text('7')
            self.assertEqual(usb.device_instance('8-1.2', root=root), ('303a:1001', '7'))

    def test_only_target_and_descendants(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, product in (
                ('8-1', 'USB JTAG/serial debug unit'),
                ('8-1.2', 'Another device'),
                ('8-10', 'Wrong port'),
                ('8-1:1.0', 'Interface'),
                ('8-1.3', 'USB hub'),
                ('7-1', 'Wrong bus'),
            ):
                path = root / name
                path.mkdir()
                for field, data in (('product', product), ('idVendor', '303a'),
                                    ('idProduct', '1001')):
                    (path / field).write_text(data)
            self.assertEqual(
                usb.scan_devices('8-1', root=root),
                [{'product': 'USB JTAG/serial debug unit', 'vid_pid': '303a:1001'},
                 {'product': 'Another device', 'vid_pid': '303a:1001'}]
            )

    def test_disappearing_device_is_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / '8-1').mkdir()
            self.assertEqual(usb.scan_devices('8-1', root=tmp), [])


if __name__ == '__main__':
    unittest.main()
