import sys
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch

from keris_control import HID_INTERFACE, Keris, OMNI_MOUSE, WIRED, connect


def channels_reply(endpoint):
    reply = bytes((endpoint.report_id, 0x12, 0x07, 0, 0, 10, 2, 20, 0, 0, 0, 0, 1))
    return reply.ljust(endpoint.report_size, b"\0")


class ConnectionTests(unittest.TestCase):
    def test_battery_query_uses_the_selected_transport(self):
        for endpoint in (WIRED, OMNI_MOUSE):
            with self.subTest(endpoint=endpoint):
                channel = Mock()
                channel.read.return_value = channels_reply(endpoint)
                power = Keris(channel, endpoint).power()
                packet, = channel.write.call_args.args
                self.assertEqual(bytes((endpoint.report_id, 0x12, 0x07)), packet[:3])
                self.assertEqual(endpoint.report_size, len(packet))
                self.assertEqual(10, power.battery)
                self.assertEqual(endpoint == OMNI_MOUSE, power.is_low)

    @unittest.skipUnless(sys.platform == "win32", "Windows HID discovery")
    def test_wired_connection_takes_priority_over_receiver(self):
        wired = rf"\\?\hid#vid_0b05&pid_1b16&mi_00#device&0000#{HID_INTERFACE}"
        receiver = rf"\\?\hid#vid_0b05&pid_1ace&mi_02&col01#receiver&0000#{HID_INTERFACE}"
        channel = MagicMock()
        channel.__enter__.return_value = channel
        channel.descriptor.return_value = (
            SimpleNamespace(vendor=0x0B05, product=0x1B16, version=0x0317),
            SimpleNamespace(usage_page=0xFF01, usage=1, input_length=65, output_length=65),
        )
        with patch("windows_hid.device_paths", return_value=[receiver, wired]), \
                patch("windows_hid.HidChannel", return_value=channel) as open_channel:
            with connect() as mouse:
                self.assertEqual("USB cable", mouse.connection_name())
                self.assertFalse(mouse.booster_present())
            open_channel.assert_called_once_with(wired)

    @unittest.skipUnless(sys.platform == "win32", "Windows HID discovery")
    def test_receiver_is_used_without_a_wired_connection(self):
        pairing = rf"\\?\hid#vid_0b05&pid_1ace&mi_02&col01#receiver&0000#{HID_INTERFACE}"
        mouse_path = rf"\\?\hid#vid_0b05&pid_1ace&mi_02&col03#receiver&0002#{HID_INTERFACE}"
        attributes = SimpleNamespace(vendor=0x0B05, product=0x1ACE, version=0x0623)
        pair_channel, mouse_channel = MagicMock(), MagicMock()
        pair_channel.__enter__.return_value = pair_channel
        mouse_channel.__enter__.return_value = mouse_channel
        pair_channel.descriptor.return_value = (
            attributes, SimpleNamespace(usage_page=0xFF02, usage=1, input_length=64, output_length=64),
        )
        mouse_channel.descriptor.return_value = (
            attributes, SimpleNamespace(usage_page=0xFF01, usage=1, input_length=64, output_length=64),
        )
        pair_channel.read.return_value = bytes.fromhex("01 a0 00 01 00 18 1b 03 05").ljust(64, b"\0")
        mouse_channel.read.return_value = bytes.fromhex("03 7d 20 02 00 01").ljust(64, b"\0")
        with patch("windows_hid.device_paths", return_value=[mouse_path, pairing]), \
                patch("windows_hid.HidChannel", side_effect=[pair_channel, mouse_channel]) as open_channel:
            with connect() as mouse:
                self.assertEqual("Omni receiver + Polling Rate Booster", mouse.connection_name())
            self.assertEqual([pairing, mouse_path], [call.args[0] for call in open_channel.call_args_list])
