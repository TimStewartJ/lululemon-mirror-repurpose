import asyncio
import base64
import pathlib
import ssl
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import wifi_adb as wifi


class WifiTest(unittest.TestCase):
    def test_only_private_ipv4_literals(self):
        for address in ('10.0.0.1', '172.31.0.1', '192.168.1.1'):
            self.assertEqual(wifi.private_ip(address), address)
        for address in ('mirror.local', '172.32.1.5', '127.0.0.1', '169.254.0.1', '::1', '1.2.3.4'):
            with self.assertRaises(ValueError):
                wifi.private_ip(address)

    def test_require_the_same_authorized_usb_connection_and_private_silvering(self):
        fingerprint = 'mirror/silvering/msm8916_64:6.0.1/MMB29M/0123456789ab:userdebug/dev-keys'
        devices = 'List of devices attached\nABC device product:silvering transport_id:5'
        for replies in (['other'], ['ABC', devices.replace(' device product:', ' unauthorized product:')],
                        ['ABC', devices, 'other'], ['ABC', devices, 'ABC', 'factory'],
                        ['ABC', devices, 'ABC', fingerprint.replace('dev-keys', 'test-keys')]):
            with mock.patch.object(wifi, 'adb', side_effect=replies), self.assertRaises((RuntimeError, ValueError)):
                wifi.usb_target('ABC')
        with mock.patch.object(wifi, 'adb', side_effect=['ABC', devices, 'ABC', fingerprint]):
            self.assertEqual(wifi.usb_target('ABC'), ['-t', '5'])

    def test_android_shell_exit_zero_does_not_prove_enrollment(self):
        with mock.patch.object(wifi, 'adb', return_value='Error while accessing provider'):
            with self.assertRaisesRegex(RuntimeError, 'did not confirm'):
                wifi.provider(['-t', '5'], 'enroll')

    def test_no_bridge_before_device_identity_and_acceptance(self):
        async def run(cert, reply):
            reader = mock.Mock(read=mock.AsyncMock(return_value=reply))
            writer = mock.Mock(drain=mock.AsyncMock())
            writer.get_extra_info.return_value.getpeercert.return_value = cert
            with mock.patch.object(wifi, 'credentials', return_value=(None, b'expected')), \
                    mock.patch.object(asyncio, 'open_connection', return_value=(reader, writer)), \
                    mock.patch.object(wifi, 'bridge') as bridge:
                with self.assertRaises((ValueError, RuntimeError)):
                    await wifi.connect('192.168.1.5', 60, None)
                bridge.assert_not_called()
                writer.transport.abort.assert_called_once()
                if cert != b'expected':
                    writer.write.assert_not_called()
        asyncio.run(run(b'other', b'\x01'))
        asyncio.run(run(b'expected', b''))

    def test_retry_reuses_identity_and_never_replaces_trust(self):
        try:
            wifi.openssl()
        except RuntimeError as error:
            self.skipTest(str(error))
        with tempfile.TemporaryDirectory() as tmp:
            folder = pathlib.Path(tmp) / 'host'
            pin = wifi.prepare(folder)
            self.assertEqual(wifi.prepare(folder), pin)
            cert = ssl.PEM_cert_to_DER_cert((folder / 'owner.pem').read_text('ascii'))
            before = 'previous pin\n'
            (folder / 'mirror.pem').write_text(before, 'ascii')
            with mock.patch.object(wifi.install, 'adb_key_line', return_value=(None, b'AAAA test')), \
                    mock.patch.object(wifi, 'provider', return_value=base64.b64encode(cert)):
                with self.assertRaisesRegex(RuntimeError, 'identity changed'):
                    wifi.enroll(['-t', '5'], folder, None)
            self.assertEqual((folder / 'mirror.pem').read_text('ascii'), before)
