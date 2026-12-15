import contextlib
import hashlib
import importlib.util
import io
import json
import os
import pathlib
import platform
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO = pathlib.Path(__file__).resolve().parents[2]
TOOLS_DIR = REPO / "tools"
OTA_DIR = REPO / "silvering" / "opt-in" / "ota"

sys.path.insert(0, str(TOOLS_DIR))
import wifi_adb  # noqa: E402
import wifi_ota  # noqa: E402


def _load_gen_pubkey_module():
    spec = importlib.util.spec_from_file_location(
        "gen_pubkey_header", OTA_DIR / "gen_pubkey_header.py"
    )
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


gen_pubkey_header = _load_gen_pubkey_module()


def make_sparse_image(chunks: list[tuple[int, int, bytes]], blk_sz: int = 4096) -> tuple[bytes, bytes]:
    """Build an Android sparse image and its exact zero-expanded raw image.

    Each chunk is (chunk_type, num_blocks, payload_bytes).
    """
    total_blocks = sum(blocks for _, blocks, _ in chunks)
    file_hdr = struct.pack(
        "<IHHHHIIII",
        wifi_ota.SPARSE_MAGIC,
        1,
        0,
        28,
        12,
        blk_sz,
        total_blocks,
        len(chunks),
        0,
    )
    sparse = bytearray(file_hdr)
    raw = bytearray()
    for ctype, blocks, payload in chunks:
        total_sz = 12 + len(payload)
        sparse.extend(struct.pack("<HHII", ctype, 0, blocks, total_sz))
        sparse.extend(payload)
        if ctype == wifi_ota.CHUNK_RAW:
            assert len(payload) == blocks * blk_sz
            raw.extend(payload)
        elif ctype == wifi_ota.CHUNK_FILL:
            assert len(payload) == 4
            raw.extend(payload * ((blocks * blk_sz) // 4))
        elif ctype == wifi_ota.CHUNK_DONT_CARE:
            assert len(payload) == 0
            raw.extend(bytes(blocks * blk_sz))
        elif ctype == wifi_ota.CHUNK_CRC32:
            assert blocks == 0 and len(payload) == 4
        else:
            raise ValueError(f"unsupported chunk type {ctype:#x}")
    return bytes(sparse), bytes(raw)


def generate_rsa_keypair(
    keys_dir: pathlib.Path,
    name: str = "releasekey",
    bits: int = 2048,
    der_pk8: bool = True,
) -> tuple[pathlib.Path, pathlib.Path]:
    """Generate a throwaway RSA keypair (matching Silvering build.sh format)."""
    openssl = wifi_adb.openssl()
    keys_dir.mkdir(parents=True, exist_ok=True)
    raw_pem = keys_dir / f"{name}.tmp.pem"
    cert_path = keys_dir / f"{name}.x509.pem"
    pk8_path = keys_dir / f"{name}.pk8"

    with raw_pem.open("wb") as key_f:
        subprocess.run(
            [openssl, "genrsa", "-f4", str(bits)],
            stdout=key_f,
            stderr=subprocess.PIPE,
            check=True,
            timeout=30,
        )
    subprocess.run(
        [
            openssl, "req", "-new", "-x509", "-sha256", "-days", "30",
            "-key", str(raw_pem),
            "-subj", f"/O=SilveringTest/CN={name}",
            "-out", str(cert_path),
        ],
        capture_output=True,
        check=True,
        timeout=30,
    )
    if der_pk8:
        subprocess.run(
            [
                openssl, "pkcs8", "-in", str(raw_pem),
                "-topk8", "-outform", "DER", "-nocrypt",
                "-out", str(pk8_path),
            ],
            capture_output=True,
            check=True,
            timeout=30,
        )
    else:
        shutil.copyfile(raw_pem, pk8_path)
    raw_pem.unlink()
    return pk8_path, cert_path


class GenPubkeyHeaderTest(unittest.TestCase):
    def setUp(self):
        try:
            wifi_adb.openssl()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        self.tmp = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_generates_valid_rsa2048_header_and_platform_cert_sha256(self):
        keys = self.tmp / "keys"
        _, release_cert = generate_rsa_keypair(keys, "releasekey", bits=2048)
        _, platform_cert = generate_rsa_keypair(keys, "platform", bits=2048)
        out_hdr = self.tmp / "silvering_ota_pubkey.h"

        rc = gen_pubkey_header.main(
            [str(release_cert), str(out_hdr), "--platform-cert", str(platform_cert)]
        )
        self.assertEqual(rc, 0)
        text = out_hdr.read_text(encoding="ascii")
        self.assertIn("SILVERING_OTA_PUBKEY_MODULUS[256]", text)
        expected_plat = wifi_ota.pem_der_sha256(platform_cert)
        self.assertIn(f'SILVERING_OTA_EXPECTED_PLATFORM_CERT_SHA256 "{expected_plat}"', text)

        modulus = gen_pubkey_header.extract_rsa2048_modulus(str(release_cert))
        self.assertEqual(len(modulus), 256)
        self.assertTrue(modulus[0] & 0x80)
        self.assertTrue(modulus[-1] & 0x01)
        self.assertIn(f"0x{modulus[0]:02x}", text)
        self.assertIn(f"0x{modulus[-1]:02x}", text)

    def test_rejects_non_2048_bit_rsa_certificate(self):
        keys = self.tmp / "keys"
        _, cert_1024 = generate_rsa_keypair(keys, "smallkey", bits=1024)
        with self.assertRaisesRegex(ValueError, "2048-bit"):
            gen_pubkey_header.extract_rsa2048_modulus(str(cert_1024))


class WifiOtaHostTest(unittest.TestCase):
    def setUp(self):
        try:
            wifi_adb.openssl()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        self.tmp = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))

    def _build_fixture_sparse(self) -> tuple[pathlib.Path, bytes, bytes]:
        raw_a = bytes((i * 13 + 7) & 0xFF for i in range(4096 * 2))
        raw_b = bytes((i * 29 + 3) & 0xFF for i in range(4096))
        fill_pattern = struct.pack("<I", 0xDEADBEEF)
        chunks = [
            (wifi_ota.CHUNK_RAW, 2, raw_a),
            (wifi_ota.CHUNK_DONT_CARE, 3, b""),
            (wifi_ota.CHUNK_FILL, 2, fill_pattern),
            (wifi_ota.CHUNK_DONT_CARE, 1, b""),
            (wifi_ota.CHUNK_CRC32, 0, struct.pack("<I", 0x12345678)),
            (wifi_ota.CHUNK_RAW, 1, raw_b),
        ]
        sparse_bytes, expected_raw = make_sparse_image(chunks)
        img_path = self.tmp / "system.img"
        img_path.write_bytes(sparse_bytes)
        return img_path, sparse_bytes, expected_raw

    def test_sparse_inspection_matches_zero_expanded_raw_sha256(self):
        img_path, sparse_bytes, expected_raw = self._build_fixture_sparse()
        info = wifi_ota.inspect_sparse_image(img_path)
        self.assertEqual(info.sparse_size, len(sparse_bytes))
        self.assertEqual(info.sparse_sha256, hashlib.sha256(sparse_bytes).hexdigest())
        self.assertEqual(info.raw_size, len(expected_raw))
        self.assertEqual(info.raw_sha256, hashlib.sha256(expected_raw).hexdigest())
        self.assertEqual(info.total_blocks, 9)
        self.assertEqual(info.total_chunks, 6)

    def test_sparse_inspection_rejects_trailing_bytes_and_bad_magic(self):
        img_path, sparse_bytes, _ = self._build_fixture_sparse()
        trailing = self.tmp / "trailing.img"
        trailing.write_bytes(sparse_bytes + b"\x00")
        with self.assertRaisesRegex(ValueError, "trailing"):
            wifi_ota.inspect_sparse_image(trailing)

        bad_magic = self.tmp / "bad.img"
        bad_magic.write_bytes(b"\x00" * 64)
        with self.assertRaisesRegex(ValueError, "not an Android sparse"):
            wifi_ota.inspect_sparse_image(bad_magic)

    def test_sign_creates_deterministic_manifest_and_valid_signature(self):
        img_path, sparse_bytes, expected_raw = self._build_fixture_sparse()
        keys = self.tmp / "keys"
        generate_rsa_keypair(keys, "releasekey", bits=2048, der_pk8=True)
        _, plat_cert = generate_rsa_keypair(keys, "platform", bits=2048, der_pk8=True)

        unit_json = self.tmp / "unit.json"
        unit_json.write_text(
            json.dumps(
                {
                    "schema": "silvering-unit/2",
                    "kernel_release": "3.10.49-g52cbf28",
                    "build_id": "silvering-abc123def456",
                }
            ),
            encoding="utf-8",
        )

        out1 = self.tmp / "out1"
        out2 = self.tmp / "out2"
        m1, _, mp1, sp1 = wifi_ota.sign_ota(img_path, unit_json, keys, out1)
        m2, _, mp2, sp2 = wifi_ota.sign_ota(img_path, unit_json, keys, out2)

        self.assertEqual(mp1.read_bytes(), mp2.read_bytes())
        self.assertEqual(sp1.read_bytes(), sp2.read_bytes())
        self.assertEqual(len(sp1.read_bytes()), 256)
        self.assertEqual(m1["schema"], "silvering-system-ota/1")
        self.assertEqual(m1["kernel_release"], "3.10.49-g52cbf28")
        self.assertEqual(m1["build_id"], "silvering-abc123def456")
        self.assertEqual(m1["sparse_sha256"], hashlib.sha256(sparse_bytes).hexdigest())
        self.assertEqual(m1["raw_sha256"], hashlib.sha256(expected_raw).hexdigest())
        self.assertEqual(m1["raw_size"], len(expected_raw))
        self.assertEqual(m1["platform_cert_sha256"], wifi_ota.pem_der_sha256(plat_cert))
        self.assertEqual(m1, m2)

    def test_sign_rejects_mismatched_key_and_cert(self):
        img_path, _, _ = self._build_fixture_sparse()
        keys = self.tmp / "keys"
        generate_rsa_keypair(keys, "releasekey", bits=2048, der_pk8=True)
        other_keys = self.tmp / "other"
        _, other_cert = generate_rsa_keypair(other_keys, "releasekey", bits=2048, der_pk8=True)
        shutil.copyfile(other_cert, keys / "releasekey.x509.pem")

        unit_json = self.tmp / "unit.json"
        unit_json.write_text(
            json.dumps({"kernel_release": "3.10.49-g52cbf28", "build_id": "b1"}),
            encoding="utf-8",
        )
        with self.assertRaisesRegex(RuntimeError, "does not verify"):
            wifi_ota.sign_ota(img_path, unit_json, keys, self.tmp / "out")

    def test_parse_df_free_bytes_handles_posix_and_android6_toolbox(self):
        posix_df = (
            "Filesystem     1K-blocks    Used Available Use% Mounted on\n"
            "/dev/block/dm-0 12345678 1234567  11111111  10% /data\n"
        )
        self.assertEqual(wifi_ota.parse_df_free_bytes(posix_df), 11111111 * 1024)

        android6_df = (
            "Filesystem               Size     Used     Free   Blksize\n"
            "/data                    5.2G     1.1G     4.1G   4096\n"
        )
        self.assertEqual(wifi_ota.parse_df_free_bytes(android6_df), int(4.1 * (1024**3)))

    def test_preflight_checks_kernel_applier_and_free_space(self):
        manifest = {"kernel_release": "3.10.49-g52cbf28"}
        with mock.patch.object(wifi_ota, "adb_shell_rc", side_effect=[(0, "3.10.49-wrong")]):
            with self.assertRaisesRegex(RuntimeError, "kernel release mismatch"):
                wifi_ota.preflight_device("SER", manifest, 1000, "/data/silvering-ota")

        with mock.patch.object(
            wifi_ota, "adb_shell_rc", side_effect=[(0, "3.10.49-g52cbf28"), (1, "")]
        ):
            with self.assertRaisesRegex(RuntimeError, "silvering-ota-apply"):
                wifi_ota.preflight_device("SER", manifest, 1000, "/data/silvering-ota")

        tiny_df = "Filesystem 1K-blocks Used Available Use% Mounted on\n/dev/x 100 99 1 99% /data\n"
        with mock.patch.object(
            wifi_ota,
            "adb_shell_rc",
            side_effect=[(0, "3.10.49-g52cbf28"), (0, ""), (0, tiny_df)],
        ):
            with self.assertRaisesRegex(RuntimeError, "insufficient /data free space"):
                wifi_ota.preflight_device("SER", manifest, 10_000, "/data/silvering-ota")

    def test_preflight_uses_su_fallback_when_shell_mkdir_fails(self):
        manifest = {"kernel_release": "3.10.49-g52cbf28"}
        good_df = "Filesystem 1K-blocks Used Available Use% Mounted on\n/dev/x 999999 1000 998999 1% /data\n"
        seen_cmds: list[str] = []

        def fake_shell_rc(serial, cmd, timeout=60):
            seen_cmds.append(cmd)
            if cmd == "uname -r":
                return 0, "3.10.49-g52cbf28"
            if cmd.startswith("[ -x "):
                return 0, ""
            if cmd.startswith("df -k"):
                return 0, good_df
            if cmd == "mkdir -p /data/silvering-ota":
                return 1, "mkdir: '/data/silvering-ota': Permission denied"
            if cmd.startswith("/system/xbin/su 0 sh -c "):
                return 0, ""
            return 1, f"unexpected command: {cmd}"

        with mock.patch.object(wifi_ota, "adb_shell_rc", side_effect=fake_shell_rc):
            wifi_ota.preflight_device("SER", manifest, 10_000, "/data/silvering-ota")

        su_cmds = [cmd for cmd in seen_cmds if cmd.startswith("/system/xbin/su 0 sh -c ")]
        self.assertEqual(len(su_cmds), 1)
        self.assertIn("mkdir -p /data/silvering-ota", su_cmds[0])
        self.assertIn("chown shell:shell /data/silvering-ota", su_cmds[0])
        self.assertIn("chmod 0700 /data/silvering-ota", su_cmds[0])

        # Both shell mkdir and su fallback failing raises a clear error.
        with mock.patch.object(
            wifi_ota,
            "adb_shell_rc",
            side_effect=[
                (0, "3.10.49-g52cbf28"),
                (0, ""),
                (0, good_df),
                (1, "Permission denied"),
                (1, "su: not found"),
            ],
        ):
            with self.assertRaisesRegex(RuntimeError, "cannot create stage directory"):
                wifi_ota.preflight_device("SER", manifest, 10_000, "/data/silvering-ota")

    def test_push_stages_and_verifies_all_three_hashes_before_arming_pending(self):
        img_path, sparse_bytes, _ = self._build_fixture_sparse()
        keys = self.tmp / "keys"
        generate_rsa_keypair(keys, "releasekey", bits=2048, der_pk8=True)
        unit_json = self.tmp / "unit.json"
        unit_json.write_text(
            json.dumps({"kernel_release": "3.10.49-g52cbf28", "build_id": "build-42"}),
            encoding="utf-8",
        )

        pushed_files: dict[str, bytes] = {}
        shell_log: list[str] = []

        def fake_adb_run(serial, *args, timeout=30):
            if args and args[0] == "push":
                local_path, remote_path = pathlib.Path(args[1]), args[2]
                pushed_files[remote_path] = local_path.read_bytes()
                return "1 file pushed"
            return ""

        def fake_shell_rc(serial, cmd, timeout=60):
            shell_log.append(cmd)
            if cmd == "uname -r":
                return 0, "3.10.49-g52cbf28"
            if cmd.startswith("[ -x "):
                return 0, ""
            if cmd.startswith("df -k"):
                return 0, "Filesystem 1K-blocks Used Available Use% Mounted on\n/dev/x 999999 1000 998999 1% /data\n"
            if cmd.startswith("mkdir -p") or cmd.startswith("rm -f") or "pending.tmp" in cmd:
                return 0, ""
            if "sha256sum" in cmd:
                for rpath, data in pushed_files.items():
                    if rpath in cmd:
                        return 0, f"{hashlib.sha256(data).hexdigest()}  {rpath}"
                return 1, "not found"
            return 0, ""

        with mock.patch.object(wifi_ota, "adb_run", side_effect=fake_adb_run), \
             mock.patch.object(wifi_ota, "adb_shell_rc", side_effect=fake_shell_rc):
            res = wifi_ota.push_ota(
                ip=None,
                serial="127.0.0.1:5555",
                image_path=img_path,
                unit_json_path=unit_json,
                keys_dir=keys,
                stage_only=True,
            )

        self.assertTrue(res["staged"])
        self.assertEqual(
            set(pushed_files.keys()),
            {
                "/data/silvering-ota/system.img",
                "/data/silvering-ota/manifest.json",
                "/data/silvering-ota/manifest.sig",
            },
        )
        self.assertEqual(pushed_files["/data/silvering-ota/system.img"], sparse_bytes)
        self.assertTrue(any("pending.tmp" in cmd and "mv " in cmd for cmd in shell_log))

    def test_push_aborts_before_pending_if_remote_hash_mismatches(self):
        img_path, _, _ = self._build_fixture_sparse()
        keys = self.tmp / "keys"
        generate_rsa_keypair(keys, "releasekey", bits=2048, der_pk8=True)
        unit_json = self.tmp / "unit.json"
        unit_json.write_text(
            json.dumps({"kernel_release": "3.10.49-g52cbf28", "build_id": "build-42"}),
            encoding="utf-8",
        )
        shell_log: list[str] = []

        def fake_shell_rc(serial, cmd, timeout=60):
            shell_log.append(cmd)
            if cmd == "uname -r":
                return 0, "3.10.49-g52cbf28"
            if cmd.startswith("[ -x ") or cmd.startswith("mkdir -p") or cmd.startswith("rm -f"):
                return 0, ""
            if cmd.startswith("df -k"):
                return 0, "Filesystem 1K-blocks Used Available Use% Mounted on\n/dev/x 999999 1000 998999 1% /data\n"
            if "sha256sum" in cmd:
                return 0, "0" * 64 + "  /data/silvering-ota/system.img"
            return 0, ""

        with mock.patch.object(wifi_ota, "adb_run", return_value=""), \
             mock.patch.object(wifi_ota, "adb_shell_rc", side_effect=fake_shell_rc):
            with self.assertRaisesRegex(RuntimeError, "remote SHA-256 mismatch"):
                wifi_ota.push_ota(
                    ip=None,
                    serial="127.0.0.1:5555",
                    image_path=img_path,
                    unit_json_path=unit_json,
                    keys_dir=keys,
                    stage_only=True,
                )
        self.assertFalse(any("mv " in cmd and "pending" in cmd for cmd in shell_log))

    def test_private_ip_gate_on_cli(self):
        parser = wifi_ota.build_parser()
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parser.parse_args(["status", "--ip", "8.8.8.8"])

    def test_read_device_status_parses_last_result_and_pending(self):
        replies = [
            (0, ""),
            (0, "status=ok\nbuild_id=silvering-m3\nraw_sha256=abc\nelapsed_ms=1234"),
            (0, "mirror/silvering/msm8916_64:6.0.1/MMB29M/abcdef123456:userdebug/dev-keys"),
            (0, "3.10.49-g52cbf28"),
        ]
        with mock.patch.object(wifi_ota, "adb_shell_rc", side_effect=replies):
            info = wifi_ota.read_device_status("SER")
        self.assertTrue(info["pending"])
        self.assertEqual(info["last_result"]["status"], "ok")
        self.assertEqual(info["last_result"]["build_id"], "silvering-m3")
        self.assertEqual(info["kernel_release"], "3.10.49-g52cbf28")
        self.assertIn("MMB29M", info["fingerprint"])


class SilveringOtaApplyCBinaryTest(unittest.TestCase):
    """End-to-end compilation and execution tests of silvering_ota_apply.c."""

    @classmethod
    def setUpClass(cls):
        cls.cc = shutil.which("gcc") or shutil.which("clang")
        if not cls.cc or os.name != "posix":
            raise unittest.SkipTest("POSIX C compiler (gcc/clang) not available on this host")
        try:
            wifi_adb.openssl()
        except RuntimeError as exc:
            raise unittest.SkipTest(str(exc))

        cls.build_dir = pathlib.Path(tempfile.mkdtemp(prefix="silvering-ota-c-test-"))
        cls.test_bin = cls.build_dir / "silvering-ota-apply-test"
        cmd = [
            cls.cc,
            "-std=c99",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-DSILVERING_OTA_TEST_MODE",
            str(OTA_DIR / "silvering_ota_apply.c"),
            "-o",
            str(cls.test_bin),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode != 0:
            raise AssertionError(f"Failed compiling silvering_ota_apply.c:\n{res.stderr}")

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "build_dir") and cls.build_dir.exists():
            shutil.rmtree(cls.build_dir, ignore_errors=True)

    def setUp(self):
        self.tmp = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.keys = self.tmp / "keys"
        _, self.release_cert = generate_rsa_keypair(self.keys, "releasekey", bits=2048, der_pk8=True)
        _, self.platform_cert = generate_rsa_keypair(self.keys, "platform", bits=2048, der_pk8=True)

        self.modulus = gen_pubkey_header.extract_rsa2048_modulus(str(self.release_cert))
        self.modulus_file = self.tmp / "modulus.bin"
        self.modulus_file.write_bytes(self.modulus)

        raw_a = bytes((i * 17 + 1) & 0xFF for i in range(4096 * 2))
        raw_b = bytes((i * 31 + 5) & 0xFF for i in range(4096))
        fill_pat = struct.pack("<I", 0xCAFEBABE)
        chunks = [
            (wifi_ota.CHUNK_RAW, 2, raw_a),
            (wifi_ota.CHUNK_DONT_CARE, 3, b""),
            (wifi_ota.CHUNK_FILL, 2, fill_pat),
            (wifi_ota.CHUNK_DONT_CARE, 1, b""),
            (wifi_ota.CHUNK_CRC32, 0, struct.pack("<I", 0x89ABCDEF)),
            (wifi_ota.CHUNK_RAW, 1, raw_b),
        ]
        self.sparse_bytes, self.expected_raw = make_sparse_image(chunks)
        self.kernel_release = "3.10.49-g52cbf28-test"

        self.stage_dir = self.tmp / "stage"
        self.stage_dir.mkdir()
        self.img_path = self.stage_dir / "system.img"
        self.img_path.write_bytes(self.sparse_bytes)

        unit_json = self.tmp / "unit.json"
        unit_json.write_text(
            json.dumps(
                {
                    "schema": "silvering-unit/2",
                    "kernel_release": self.kernel_release,
                    "build_id": "silvering-m3-e2e",
                }
            ),
            encoding="utf-8",
        )
        self.manifest, _, _, _ = wifi_ota.sign_ota(
            self.img_path, unit_json, self.keys, self.stage_dir
        )

        # Pre-dirty target file with 0xAA bytes.
        self.target_path = self.tmp / "target_system.bin"
        self.dirty_bytes = b"\xAA" * len(self.expected_raw)
        self.target_path.write_bytes(self.dirty_bytes)

    def _run_applier(self, *extra_args: str, binary: pathlib.Path | None = None) -> subprocess.CompletedProcess:
        exe = binary or self.test_bin
        cmd = [
            str(exe),
            "--stage-dir",
            str(self.stage_dir),
            "--target",
            str(self.target_path),
            "--no-reboot",
            *extra_args,
        ]
        return subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=30)

    def test_noop_without_pending_marker(self):
        res = self._run_applier(
            "--pubkey-modulus", str(self.modulus_file),
            "--fake-kernel", self.kernel_release,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.target_path.read_bytes(), self.dirty_bytes)
        self.assertFalse((self.stage_dir / "last-result.txt").exists())

    def test_sha256_flag_hashes_files_and_rejects_missing_path(self):
        # Small/sparse image file
        res = subprocess.run(
            [str(self.test_bin), "--sha256", str(self.img_path)],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        expected_sparse = hashlib.sha256(self.sparse_bytes).hexdigest()
        self.assertEqual(wifi_ota.parse_sha256sum_output(res.stdout), expected_sparse)
        self.assertEqual(res.stdout.strip(), f"{expected_sparse}  {self.img_path}")

        # Multi-chunk file larger than IO_BUF_SIZE (256 KiB) + empty file
        big_data = bytes((i * 37 + 11) & 0xFF for i in range(300 * 1024 + 13))
        big_file = self.tmp / "big.bin"
        big_file.write_bytes(big_data)
        res_big = subprocess.run(
            [str(self.test_bin), "--sha256", str(big_file)],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        self.assertEqual(res_big.returncode, 0, res_big.stderr)
        self.assertEqual(
            wifi_ota.parse_sha256sum_output(res_big.stdout),
            hashlib.sha256(big_data).hexdigest(),
        )

        empty_file = self.tmp / "empty.bin"
        empty_file.write_bytes(b"")
        res_empty = subprocess.run(
            [str(self.test_bin), "--sha256", str(empty_file)],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        self.assertEqual(res_empty.returncode, 0, res_empty.stderr)
        self.assertEqual(
            wifi_ota.parse_sha256sum_output(res_empty.stdout),
            hashlib.sha256(b"").hexdigest(),
        )

        # Missing file returns non-zero with error on stderr
        missing = self.tmp / "does-not-exist.bin"
        res_missing = subprocess.run(
            [str(self.test_bin), "--sha256", str(missing)],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        self.assertNotEqual(res_missing.returncode, 0)
        self.assertIn("cannot open", res_missing.stderr)

    def test_valid_signed_sparse_apply_zeroes_dont_care_and_verifies_readback(self):
        (self.stage_dir / "pending").write_text("silvering-m3-e2e\n", encoding="utf-8")
        res = self._run_applier(
            "--pubkey-modulus", str(self.modulus_file),
            "--fake-kernel", self.kernel_release,
            "--expected-platform-cert", wifi_ota.pem_der_sha256(self.platform_cert),
        )
        self.assertEqual(res.returncode, 0, res.stderr)

        actual = self.target_path.read_bytes()
        self.assertEqual(len(actual), len(self.expected_raw))
        # Verify DONT_CARE regions (blocks 2..4 and block 7) are strictly 0x00 (zero 0xAA bytes left!).
        dc1 = actual[2 * 4096 : 5 * 4096]
        dc2 = actual[7 * 4096 : 8 * 4096]
        self.assertEqual(dc1, bytes(len(dc1)))
        self.assertEqual(dc2, bytes(len(dc2)))
        self.assertNotIn(0xAA, dc1)
        self.assertNotIn(0xAA, dc2)

        # Full byte-for-byte & SHA-256 verification.
        self.assertEqual(actual, self.expected_raw)
        self.assertEqual(hashlib.sha256(actual).hexdigest(), self.manifest["raw_sha256"])

        # Cleanup & last-result.txt checks.
        self.assertFalse((self.stage_dir / "pending").exists())
        self.assertFalse((self.stage_dir / "system.img").exists())
        result_text = (self.stage_dir / "last-result.txt").read_text(encoding="utf-8")
        self.assertIn("status=ok", result_text)
        self.assertIn("build_id=silvering-m3-e2e", result_text)
        self.assertIn(f"raw_sha256={self.manifest['raw_sha256']}", result_text)
        self.assertIn("elapsed_ms=", result_text)

    def test_corrupted_signature_fails_and_leaves_target_untouched(self):
        (self.stage_dir / "pending").write_text("silvering-m3-e2e\n", encoding="utf-8")
        sig_path = self.stage_dir / "manifest.sig"
        sig = bytearray(sig_path.read_bytes())
        sig[128] ^= 0x01
        sig_path.write_bytes(bytes(sig))

        res = self._run_applier(
            "--pubkey-modulus", str(self.modulus_file),
            "--fake-kernel", self.kernel_release,
        )
        self.assertNotEqual(res.returncode, 0)
        self.assertEqual(self.target_path.read_bytes(), self.dirty_bytes)
        self.assertFalse((self.stage_dir / "pending").exists())
        result_text = (self.stage_dir / "last-result.txt").read_text(encoding="utf-8")
        self.assertIn("status=error", result_text)
        self.assertIn("error=invalid_signature", result_text)

    def test_wrong_kernel_release_fails_and_leaves_target_untouched(self):
        (self.stage_dir / "pending").write_text("silvering-m3-e2e\n", encoding="utf-8")
        res = self._run_applier(
            "--pubkey-modulus", str(self.modulus_file),
            "--fake-kernel", "3.10.49-different-kernel",
        )
        self.assertNotEqual(res.returncode, 0)
        self.assertEqual(self.target_path.read_bytes(), self.dirty_bytes)
        self.assertFalse((self.stage_dir / "pending").exists())
        result_text = (self.stage_dir / "last-result.txt").read_text(encoding="utf-8")
        self.assertIn("status=error", result_text)
        self.assertIn("error=kernel_mismatch", result_text)

    def test_corrupted_system_img_fails_precheck_and_leaves_target_untouched(self):
        (self.stage_dir / "pending").write_text("silvering-m3-e2e\n", encoding="utf-8")
        img = bytearray(self.img_path.read_bytes())
        img[-1] ^= 0xFF
        self.img_path.write_bytes(bytes(img))

        res = self._run_applier(
            "--pubkey-modulus", str(self.modulus_file),
            "--fake-kernel", self.kernel_release,
        )
        self.assertNotEqual(res.returncode, 0)
        self.assertEqual(self.target_path.read_bytes(), self.dirty_bytes)
        self.assertFalse((self.stage_dir / "pending").exists())
        result_text = (self.stage_dir / "last-result.txt").read_text(encoding="utf-8")
        self.assertIn("status=error", result_text)
        self.assertIn("error=sparse_precheck_failed", result_text)

    def test_target_too_small_fails_without_touching_target(self):
        small_dirty = b"\xAA" * (len(self.expected_raw) - 4096)
        self.target_path.write_bytes(small_dirty)
        (self.stage_dir / "pending").write_text("silvering-m3-e2e\n", encoding="utf-8")

        res = self._run_applier(
            "--pubkey-modulus", str(self.modulus_file),
            "--fake-kernel", self.kernel_release,
        )
        self.assertNotEqual(res.returncode, 0)
        self.assertEqual(self.target_path.read_bytes(), small_dirty)
        self.assertFalse((self.stage_dir / "pending").exists())
        result_text = (self.stage_dir / "last-result.txt").read_text(encoding="utf-8")
        self.assertIn("status=error", result_text)
        self.assertIn("error=target_too_small", result_text)

    def test_platform_cert_mismatch_fails_without_touching_target(self):
        (self.stage_dir / "pending").write_text("silvering-m3-e2e\n", encoding="utf-8")
        res = self._run_applier(
            "--pubkey-modulus", str(self.modulus_file),
            "--fake-kernel", self.kernel_release,
            "--expected-platform-cert", "0" * 64,
        )
        self.assertNotEqual(res.returncode, 0)
        self.assertEqual(self.target_path.read_bytes(), self.dirty_bytes)
        self.assertFalse((self.stage_dir / "pending").exists())
        result_text = (self.stage_dir / "last-result.txt").read_text(encoding="utf-8")
        self.assertIn("status=error", result_text)
        self.assertIn("error=platform_cert_mismatch", result_text)

    def test_production_build_compiles_with_generated_header_and_rejects_test_flags(self):
        gen_dir = self.tmp / "prod_build"
        gen_dir.mkdir()
        hdr_path = gen_dir / "silvering_ota_pubkey.h"
        rc = gen_pubkey_header.main(
            [str(self.release_cert), str(hdr_path), "--platform-cert", str(self.platform_cert)]
        )
        self.assertEqual(rc, 0)

        prod_bin = gen_dir / "silvering-ota-apply-prod"
        compile_res = subprocess.run(
            [
                self.cc,
                "-std=c99",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                f"-I{gen_dir}",
                str(OTA_DIR / "silvering_ota_apply.c"),
                "-o",
                str(prod_bin),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(compile_res.returncode, 0, compile_res.stderr)

        # Production binary MUST reject test-only flags.
        bad_flag = self._run_applier(
            "--pubkey-modulus", str(self.modulus_file), binary=prod_bin
        )
        self.assertEqual(bad_flag.returncode, 2)
        bad_kernel_flag = self._run_applier(
            "--fake-kernel", "x", binary=prod_bin
        )
        self.assertEqual(bad_kernel_flag.returncode, 2)

        # Production binary supports --sha256 cleanly without test mode.
        prod_sha = subprocess.run(
            [str(prod_bin), "--sha256", str(self.img_path)],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        self.assertEqual(prod_sha.returncode, 0, prod_sha.stderr)
        self.assertEqual(
            wifi_ota.parse_sha256sum_output(prod_sha.stdout),
            hashlib.sha256(self.sparse_bytes).hexdigest(),
        )

        # Re-sign manifest for host's real uname().release and prove production binary succeeds!
        real_kernel = platform.uname().release
        unit_json = self.tmp / "unit_real.json"
        unit_json.write_text(
            json.dumps({"kernel_release": real_kernel, "build_id": "silvering-prod-build"}),
            encoding="utf-8",
        )
        wifi_ota.sign_ota(self.img_path, unit_json, self.keys, self.stage_dir)
        (self.stage_dir / "pending").write_text("silvering-prod-build\n", encoding="utf-8")

        prod_res = self._run_applier(binary=prod_bin)
        self.assertEqual(prod_res.returncode, 0, prod_res.stderr)
        self.assertEqual(self.target_path.read_bytes(), self.expected_raw)
        result_text = (self.stage_dir / "last-result.txt").read_text(encoding="utf-8")
        self.assertIn("status=ok", result_text)
        self.assertIn("build_id=silvering-prod-build", result_text)


if __name__ == "__main__":
    unittest.main()
