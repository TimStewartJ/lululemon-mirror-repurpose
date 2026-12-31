import hashlib
import hmac
import http.client
import io
import json
import pathlib
import re
import subprocess
import tempfile
import unittest
import urllib.error
import zipfile
from unittest import mock

import sys

TOOLS = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))

from janus_wrap import expected_apk_hash, write_guarded
import mirrorctl
from mirrorctl import (
    DeviceStateUnknownError,
    install_apk_verified,
    installed_apk_matches,
    installed_apk_path,
    installed_package_version,
    parse_adb_devices,
    verify_device,
)
from otactl import (
    EMPTY_SHA256,
    OtaClient,
    OtaClientError,
    OtaUnreachableError,
    canonical_request,
    provision,
    signed_headers,
)

REPO = TOOLS.parent
PROFILE = mirrorctl.load_profile(mirrorctl.DEFAULT_PROFILE)
FACTORY_PROPERTIES = {
    "ro.product.name": "mirror",
    "ro.product.device": "msm8916_64",
    "ro.board.platform": "msm8916",
    "ro.build.version.release": "6.0.1",
    "ro.build.id": "IFC-6309-2.0-MIR",
    "ro.build.fingerprint": "mirror/mirror/msm8916_64:6.0.1/IFC-6309-2.0-MIR/329:user/release-keys",
}
SILVERING_PROPERTIES = dict(
    FACTORY_PROPERTIES,
    **{
        "ro.product.name": "silvering",
        "ro.build.id": "MMB29M",
        "ro.build.fingerprint": "mirror/silvering/msm8916_64:6.0.1/MMB29M/eb83a1e0c2f4:userdebug/dev-keys",
    },
)


class FakeProperties:
    serial = "unit"

    def __init__(self, properties):
        self.properties = properties
        self.commands = []

    def property(self, name):
        return self.properties.get(name, "")

    def command(self, *arguments):
        self.commands.append(arguments)
        return ""

    def shell(self, *arguments):
        return self.command("shell", *arguments)


class FirmwareTest(unittest.TestCase):
    def test_factory_and_silvering_are_told_apart(self):
        self.assertEqual("factory", verify_device(FakeProperties(FACTORY_PROPERTIES), PROFILE))
        self.assertEqual("silvering", verify_device(FakeProperties(SILVERING_PROPERTIES), PROFILE))

    def test_silvering_must_be_built_for_the_profiles_board(self):
        for name, value in (
            ("ro.product.name", "mirror"),
            ("ro.product.device", "msm8909"),
            ("ro.board.platform", "msm8909"),
            ("ro.build.version.release", "6.0"),
            ("ro.build.id", "IFC-6309-2.0-MIR"),
            ("ro.build.fingerprint", "mirror/silvering/msm8916_64:6.0.1/MMB29M/1:eng/dev-keys"),
            ("ro.build.fingerprint", "mirror/silvering/msm8916_64:6.0.1/MMB29M/1:userdebug/dev-keys\n"),
            ("ro.build.fingerprint", FACTORY_PROPERTIES["ro.build.fingerprint"]),
        ):
            with self.subTest(name=name, value=value):
                unit = FakeProperties(dict(SILVERING_PROPERTIES, **{name: value}))
                with self.assertRaisesRegex(RuntimeError, "Silvering, but not a build for this profile's board"):
                    verify_device(unit, PROFILE)

    def test_no_profile_makes_an_unaccepted_silvering_build_pass(self):
        eng = dict(SILVERING_PROPERTIES, **{"ro.build.fingerprint": "mirror/silvering/msm8916_64:6.0.1/MMB29M/1:eng/dev-keys"})
        other_board = dict(SILVERING_PROPERTIES, **{"ro.product.device": "msm8909", "ro.board.platform": "msm8909"})
        for unit_properties, profile in (
            (eng, dict(PROFILE, product="silvering", buildId="MMB29M", fingerprint=eng["ro.build.fingerprint"])),
            (other_board, dict(PROFILE, device="msm8909", boardPlatform="msm8909")),
            (SILVERING_PROPERTIES, dict(PROFILE, device="msm8909", boardPlatform="msm8909")),
        ):
            with self.subTest(unit=unit_properties["ro.product.device"], profile=profile["device"]):
                with self.assertRaisesRegex(RuntimeError, "Silvering, but not"):
                    verify_device(FakeProperties(unit_properties), profile)

    def test_silvering_stays_silvering_under_a_profile_naming_it(self):
        profile = dict(
            PROFILE,
            product="silvering",
            buildId="MMB29M",
            fingerprint=SILVERING_PROPERTIES["ro.build.fingerprint"],
        )
        self.assertEqual("silvering", verify_device(FakeProperties(SILVERING_PROPERTIES), profile))

    def test_pattern_is_the_supervisors(self):
        java = (
            REPO / "android" / "ota-updater" / "src" / "main" / "java" / "dev" / "mirror" / "repurpose"
            / "updater" / "SupportedFirmware.java"
        ).read_text(encoding="utf-8")
        def declared(name):
            return java.split(f"{name} =", 1)[1].split(";", 1)[0]

        # The build's part of the pattern is shared with another firmware's.
        declaration = declared("SILVERING_PATTERN").replace("MMB29M_MSM8916_PATTERN", declared("MMB29M_MSM8916_PATTERN"))
        literals = re.findall(r'"((?:[^"\\]|\\.)*)"', declaration)
        self.assertEqual(mirrorctl.SILVERING_FINGERPRINT, "".join(literals).replace("\\\\", "\\"))

    def run_main(self, unit, *arguments):
        output = io.StringIO()
        with mock.patch("mirrorctl.Device", return_value=unit), mock.patch(
            "sys.argv", ["mirrorctl.py", *arguments]
        ), mock.patch("sys.stdout", output):
            mirrorctl.main()
        return output.getvalue()

    def test_status_and_forward_accept_silvering(self):
        unit = FakeProperties(SILVERING_PROPERTIES)
        self.assertEqual("silvering", json.loads(self.run_main(unit, "status"))["firmware"])
        self.assertEqual("http://127.0.0.1:18787\n", self.run_main(unit, "forward"))
        self.assertEqual([("forward", "tcp:18787", "tcp:8787")], unit.commands)

    def test_factory_commands_refuse_silvering_before_sending_anything(self):
        for command in mirrorctl.FACTORY_ONLY:
            with self.subTest(command=command):
                unit = FakeProperties(SILVERING_PROPERTIES)
                with self.assertRaisesRegex(RuntimeError, "this unit runs Silvering"):
                    self.run_main(unit, command)
                self.assertEqual([], unit.commands)

    def test_a_profile_naming_silvering_does_not_unlock_factory_commands(self):
        profile = dict(PROFILE, product="silvering", buildId="MMB29M",
                       fingerprint=SILVERING_PROPERTIES["ro.build.fingerprint"])
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / "profile.json"
            path.write_text(json.dumps(profile), encoding="utf-8")
            unit = FakeProperties(SILVERING_PROPERTIES)
            with self.assertRaisesRegex(RuntimeError, "this unit runs Silvering"):
                self.run_main(unit, "--profile", str(path), "install-home")
        self.assertEqual([], unit.commands)


class MirrorCtlTest(unittest.TestCase):
    def test_parse_adb_devices_keeps_only_authorized_devices(self):
        output = """List of devices attached
mirror-one device product:mirror model:mirror
offline-one offline
pending unauthorized
"""
        self.assertEqual(["mirror-one"], parse_adb_devices(output))

    def test_profile_requires_known_package(self):
        profile = {"systemApks": {"known": {"sha256": "abc"}}}
        self.assertEqual("abc", expected_apk_hash(profile, "known"))
        with self.assertRaises(ValueError):
            expected_apk_hash(profile, "unknown")

    def test_installed_apk_path_prefers_base_apk(self):
        class FakeDevice:
            @staticmethod
            def shell(*_arguments):
                return "\n".join(
                    [
                        "package:/data/app/pkg/split_config.apk",
                        "package:/data/app/pkg/base.apk",
                    ]
                )

        self.assertEqual(
            "/data/app/pkg/base.apk",
            installed_apk_path(FakeDevice(), "pkg"),
        )

    def test_installed_apk_path_returns_none_when_absent(self):
        class FakeDevice:
            @staticmethod
            def shell(*_arguments):
                return ""

        self.assertIsNone(installed_apk_path(FakeDevice(), "pkg"))

    def test_installed_package_version_parses_dumpsys(self):
        class FakeDevice:
            @staticmethod
            def shell(*_arguments):
                return "versionCode=9 targetSdk=35\n    versionName=0.9.0\n"

        self.assertEqual(
            "0.9.0",
            installed_package_version(FakeDevice(), "pkg"),
        )

    def test_installed_apk_matches_pulled_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            expected = pathlib.Path(directory) / "expected.apk"
            expected.write_bytes(b"signed apk")

            class FakeDevice:
                @staticmethod
                def shell(*_arguments):
                    return "package:/data/app/pkg/base.apk"

                @staticmethod
                def command(*arguments):
                    self.assertEqual("pull", arguments[0])
                    pathlib.Path(arguments[2]).write_bytes(b"signed apk")
                    return ""

            self.assertTrue(installed_apk_matches(FakeDevice(), "pkg", expected))

    def test_installed_apk_matches_rejects_different_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            expected = pathlib.Path(directory) / "expected.apk"
            expected.write_bytes(b"new apk")

            class FakeDevice:
                @staticmethod
                def shell(*_arguments):
                    return "package:/data/app/pkg/base.apk"

                @staticmethod
                def command(*arguments):
                    pathlib.Path(arguments[2]).write_bytes(b"old apk")
                    return ""

            self.assertFalse(installed_apk_matches(FakeDevice(), "pkg", expected))

    def test_verified_install_accepts_committed_apk_after_adb_error(self):
        with tempfile.TemporaryDirectory() as directory:
            expected = pathlib.Path(directory) / "expected.apk"
            expected.write_bytes(b"committed apk")

            class FakeDevice:
                @staticmethod
                def shell(*_arguments):
                    return "package:/data/app/pkg/base.apk"

                @staticmethod
                def command(*arguments):
                    if arguments[0] == "install":
                        raise subprocess.CalledProcessError(1, arguments)
                    pathlib.Path(arguments[2]).write_bytes(b"committed apk")
                    return ""

            install_apk_verified(FakeDevice(), "pkg", expected, "-r")

    def test_verified_install_stops_when_device_state_is_unknown(self):
        with tempfile.TemporaryDirectory() as directory:
            expected = pathlib.Path(directory) / "expected.apk"
            expected.write_bytes(b"candidate")

            class FakeDevice:
                @staticmethod
                def shell(*arguments):
                    raise subprocess.CalledProcessError(1, arguments)

                @staticmethod
                def command(*arguments):
                    raise subprocess.CalledProcessError(1, arguments)

            with self.assertRaisesRegex(
                DeviceStateUnknownError,
                "no rollback was attempted",
            ):
                install_apk_verified(FakeDevice(), "pkg", expected, "-r")

    def test_ota_hmac_matches_android_vector(self):
        canonical = canonical_request(
            "GET",
            "/api/v1/status",
            "1787600000",
            "00112233445566778899aabbccddeeff",
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        )
        signature = hmac.new(
            b"test-token-0123456789",
            canonical.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        self.assertEqual(
            "b9a4973b26871e37e55088196c48d4c80c618f7b1e235ba4812aba0696e121e9",
            signature,
        )

    @mock.patch("otactl.time.time_ns", return_value=1787600000000000000)
    @mock.patch("otactl.secrets.randbits", side_effect=[1, 2])
    def test_ota_headers_are_unique_on_coarse_windows_clock(
        self,
        _randbits,
        _time_ns,
    ):
        first = signed_headers("token", "GET", "/api/v1/status", EMPTY_SHA256)
        second = signed_headers("token", "GET", "/api/v1/status", EMPTY_SHA256)
        self.assertNotEqual(first["X-Ota-Counter"], second["X-Ota-Counter"])

    def test_ota_permissions_is_read_only(self):
        client = OtaClient("127.0.0.1", "token")
        with mock.patch.object(client, "request", return_value={}) as request:
            client.permissions()
        request.assert_called_once_with("GET", "/api/v1/permissions")

    def test_ota_permission_change_is_explicit_and_home_only(self):
        client = OtaClient("127.0.0.1", "token")
        for granted in (True, False):
            with mock.patch.object(client, "request", return_value={}) as request:
                client.change_permission("microphone", granted)
            arguments = request.call_args
            self.assertEqual(("POST", "/api/v1/permissions"), arguments.args[:2])
            self.assertEqual(
                {
                    "packageName": "dev.mirror.repurpose",
                    "permission": "android.permission.RECORD_AUDIO",
                    "granted": granted,
                    "confirm": "CHANGE_RUNTIME_PERMISSION",
                },
                json.loads(arguments.args[2]),
            )
            self.assertEqual("application/json", arguments.kwargs["content_type"])

    def test_ota_permission_client_rejects_unrelated_permissions_and_nonbooleans(self):
        client = OtaClient("127.0.0.1", "token")
        with mock.patch.object(client, "request") as request:
            for permission, granted in (("contacts", True), ("microphone", "true")):
                with self.assertRaises(OtaClientError):
                    client.change_permission(permission, granted)
        request.assert_not_called()

    def test_ota_permission_cli_requires_confirmation(self):
        tool = TOOLS / "otactl.py"
        result = subprocess.run(
            [sys.executable, str(tool), "grant-permission", "microphone"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(2, result.returncode)
        self.assertIn("--confirm", result.stderr)

    def test_ota_push_fails_when_supervisor_rolls_back(self):
        client = OtaClient("127.0.0.1", "token")
        with mock.patch.object(
            client,
            "request",
            return_value={"transactionId": "transaction"},
        ), mock.patch.object(
            client,
            "wait",
            return_value={
                "state": "rolled_back",
                "message": "health check failed",
            },
        ):
            with self.assertRaisesRegex(OtaClientError, "rolled_back"):
                client.push(pathlib.Path(__file__))

    def test_ota_push_waits_while_the_supervisor_restarts_mid_update(self):
        # Android may stop the supervisor's process during an install; it
        # resumes from saved state, so the update must not be reported failed.
        client = OtaClient("127.0.0.1", "token")
        lines = []
        client.progress = lines.append
        done = {"transactionId": "transaction", "state": "succeeded", "active": False}
        answers = [
            {"transactionId": "transaction", "state": "installing", "active": True, "message": "Installing"},
            OtaUnreachableError("Lost the connection to the OTA supervisor: reset"),
            OtaUnreachableError("Unable to reach OTA supervisor: refused"),
            {"transactionId": "transaction", "state": "health_check", "active": True, "message": ""},
            done,
        ]
        with mock.patch.object(client, "status", side_effect=answers), \
                mock.patch("otactl.time.sleep"):
            self.assertEqual(done, client.wait("transaction"))
        self.assertEqual(
            [
                "installing: Installing",
                "The supervisor is not answering; still waiting "
                "(Lost the connection to the OTA supervisor: reset)",
                "The supervisor is answering again",
                "health_check",
            ],
            lines,
        )

    def test_ota_wait_says_so_when_the_supervisor_never_answers_again(self):
        client = OtaClient("127.0.0.1", "token")
        ticks = iter([0, 1, 2, 500])
        with mock.patch.object(
            client, "status", side_effect=OtaUnreachableError("Unable to reach OTA supervisor: timed out")
        ), mock.patch("otactl.time.sleep"), mock.patch(
            "otactl.time.monotonic", side_effect=lambda: next(ticks, 500)
        ):
            with self.assertRaisesRegex(
                OtaClientError, "Lost contact with the OTA supervisor before the transaction ended"
            ) as raised:
                client.wait("transaction")
        self.assertNotIsInstance(raised.exception, OtaUnreachableError)
        self.assertIn("do not push again", str(raised.exception))

    def test_ota_wait_stops_at_once_when_the_supervisor_refuses_the_request(self):
        client = OtaClient("127.0.0.1", "token")
        with mock.patch.object(
            client, "status", side_effect=OtaClientError("OTA request failed (401): Unauthorized")
        ) as status, mock.patch("otactl.time.sleep"):
            with self.assertRaisesRegex(OtaClientError, "401"):
                client.wait("transaction")
        self.assertEqual(1, status.call_count)

    def test_ota_request_tells_an_unreachable_supervisor_from_a_refusal(self):
        client = OtaClient("127.0.0.1", "token")
        unreachable = (
            ConnectionResetError(10054, "An existing connection was forcibly closed"),
            http.client.RemoteDisconnected("Remote end closed connection without response"),
            http.client.IncompleteRead(b"{"),
            TimeoutError("timed out"),
            urllib.error.URLError(ConnectionRefusedError(10061, "refused")),
        )
        for error in unreachable:
            with mock.patch("otactl.urllib.request.urlopen", side_effect=error):
                with self.assertRaises(OtaUnreachableError, msg=repr(error)):
                    client.status()
        refusal = urllib.error.HTTPError(
            "http://127.0.0.1:8791/api/v1/status", 401, "Unauthorized", {},
            io.BytesIO(b'{"error": "Invalid signature"}'),
        )
        with mock.patch("otactl.urllib.request.urlopen", side_effect=refusal):
            with self.assertRaisesRegex(OtaClientError, r"\(401\): Invalid signature") as raised:
                client.status()
        self.assertNotIsInstance(raised.exception, OtaUnreachableError)

    def test_ota_provision_sends_bootstrap_secret_not_status_object(self):
        fake_device = mock.Mock()
        fake_device.property.return_value = "fingerprint"
        with tempfile.TemporaryDirectory() as directory, mock.patch(
            "otactl.Device",
            return_value=fake_device,
        ), mock.patch(
            "otactl.free_tcp_port",
            return_value=43123,
        ), mock.patch(
            "otactl.bootstrap_token",
            return_value="bootstrap-secret",
        ), mock.patch(
            "otactl.verify_device",
            return_value="silvering",
        ), mock.patch(
            "otactl.raw_request",
            side_effect=[
                {"deviceOwner": True},
                {"token": "t" * 43, "port": 8791},
                {"provisioned": True},
            ],
        ) as raw:
            result = provision(
                "serial",
                pathlib.Path(directory) / "token.json",
                pathlib.Path(directory) / "bootstrap.txt",
                "10.0.0.196",
            )

        self.assertTrue(result["provisioned"])
        self.assertEqual(
            "bootstrap-secret",
            raw.call_args_list[1].kwargs["headers"]["X-Ota-Bootstrap-Token"],
        )

    def test_ota_provision_changes_nothing_on_other_firmware(self):
        fake_device = FakeProperties(dict(FACTORY_PROPERTIES, **{"ro.build.fingerprint": "generic/sdk:6.0/MASTER/1:userdebug/test-keys"}))
        with tempfile.TemporaryDirectory() as directory, mock.patch(
            "otactl.Device",
            return_value=fake_device,
        ), mock.patch("otactl.raw_request") as raw:
            with self.assertRaisesRegex(OtaClientError, "Nothing was changed: .*fingerprint"):
                provision(
                    "serial",
                    pathlib.Path(directory) / "token.json",
                    pathlib.Path(directory) / "bootstrap.txt",
                    "10.0.0.196",
                )
            self.assertFalse((pathlib.Path(directory) / "bootstrap.txt").exists())
        raw.assert_not_called()
        self.assertEqual([], fake_device.commands)

    def test_verified_install_stops_when_success_marker_and_state_are_unknown(self):
        with tempfile.TemporaryDirectory() as directory:
            expected = pathlib.Path(directory) / "expected.apk"
            expected.write_bytes(b"candidate")

            class FakeDevice:
                @staticmethod
                def shell(*arguments):
                    raise subprocess.CalledProcessError(1, arguments)

                @staticmethod
                def command(*arguments):
                    return "Performing Push Install"

            with self.assertRaisesRegex(
                DeviceStateUnknownError,
                "no rollback was attempted",
            ):
                install_apk_verified(FakeDevice(), "pkg", expected, "-r")

    def test_hash_guard_rejects_wrong_source_apk(self):
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            dex = root / "classes.dex"
            dex.write_bytes(b"dex\n035\x00" + b"\x00" * 104)
            apk = root / "source.apk"
            with zipfile.ZipFile(apk, "w") as archive:
                archive.writestr("AndroidManifest.xml", b"manifest")
            profile = root / "profile.json"
            profile.write_text(
                json.dumps(
                    {"systemApks": {"pkg": {"sha256": "0" * 64}}}
                ),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "hash does not match"):
                write_guarded(dex, apk, root / "out.apk", profile, "pkg")


if __name__ == "__main__":
    unittest.main()
