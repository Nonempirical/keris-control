from dataclasses import replace
import os
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from keris_control import BatteryLighting, Keris, LIGHT_MODES, Lighting, LightingJournal, Power, validate_channel


class PreviewRecoveryTests(unittest.TestCase):
    def setUp(self):
        scratch = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"LOCALAPPDATA": scratch}))
        self.original = Lighting(LIGHT_MODES["cycle"], 50, bytes(3))
        self.power = Power(15, False, 2, 20, 0, 1)
        self.device = SimpleNamespace(light=self.original, power=self.power, saved_lighting=None)

    def mouse(self):
        mouse = Keris(None)
        mouse.identity = lambda: "a" * 64
        mouse.profile = lambda: 1
        mouse.lighting = lambda: self.device.light
        mouse.power = lambda: self.device.power

        def command(*report, match_length=2):
            if report[:2] == (0x51, 0x37):
                self.device.power = replace(self.device.power, sleep_code=report[4])
            elif report[:2] == (0x51, 0x28):
                self.device.light = Lighting(report[4], report[5], bytes(report[6:9]))
            elif report == (0x50, 0x03):
                self.device.saved_lighting = self.device.light
            else:
                self.fail(f"Unexpected mouse command {report}")

        mouse.command = command
        return mouse

    def test_save_restores_another_instances_preview(self):
        preview = BatteryLighting()
        preview.update(self.mouse(), self.power)
        self.assertEqual(LIGHT_MODES["breathing"], self.device.light.mode)

        second = self.mouse()
        self.assertEqual(self.original, second.normal_lighting())
        self.assertTrue(second.configure(sleep=2))
        self.assertEqual(self.original, self.device.saved_lighting)
        self.assertIsNone(LightingJournal(second).original())

    def test_restore_keeps_an_independent_lighting_change(self):
        preview = BatteryLighting()
        mouse = self.mouse()
        preview.update(mouse, self.power)
        independent = Lighting(LIGHT_MODES["static"], 10, b"\x00\xff\x00")
        self.device.light = independent
        preview.restore(mouse)
        self.assertEqual(independent, self.device.light)
        self.assertIsNone(LightingJournal(mouse).original())


class DescriptorTests(unittest.TestCase):
    def test_requires_expected_vendor_collection_and_report_size(self):
        attributes = SimpleNamespace(vendor=0x0B05, product=0x1ACE, version=0x0623)
        caps = SimpleNamespace(usage_page=0xFF01, usage=1, input_length=64, output_length=64)
        channel = SimpleNamespace(descriptor=lambda: (attributes, caps))
        self.assertEqual(attributes.version, validate_channel(channel, 0xFF01))

        caps.usage_page = 1
        with self.assertRaisesRegex(OSError, "unsupported"):
            validate_channel(channel, 0xFF01)


@unittest.skipUnless(sys.platform == "win32", "Windows HID transport")
class CancellationTests(unittest.TestCase):
    def test_stalled_cancellation_defers_buffer_cleanup(self):
        import ctypes
        import windows_hid as hid

        def pending(*_):
            ctypes.set_last_error(997)
            return False

        def time_out(*_):
            ctypes.set_last_error(258)
            return False

        close = Mock()
        release = Mock(wraps=hid.virtual_free)
        with patch.multiple(hid, pending_cleanup=None, create_event=Mock(return_value=25),
                            wait_io=time_out, cancel_io=Mock(), close_handle=close,
                            virtual_free=release, wait_handle=Mock(side_effect=(258, 258, 0))):
            channel = hid.HidChannel("unused")
            channel.handle = 42
            with self.assertRaises(TimeoutError):
                channel.transfer(pending, 64, 1)
            self.assertIsNone(channel.handle)
            close.assert_not_called()
            release.assert_not_called()

            with self.assertRaises(TimeoutError):
                hid.reap_transfer()
            hid.reap_transfer()
            self.assertIsNone(hid.pending_cleanup)
            self.assertEqual(2, close.call_count)
            release.assert_called_once()
