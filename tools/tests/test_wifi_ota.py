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
import zipfile

REPO = pathlib.Path(__file__).resolve().parents[2]
TOOLS_DIR = REPO / "tools"
TESTS_DIR = pathlib.Path(__file__).resolve().parent
OTA_DIR = REPO / "silvering" / "opt-in" / "ota"

sys.path.insert(0, str(TOOLS_DIR))
sys.path.insert(0, str(TESTS_DIR))
import ext4image  # noqa: E402
import test_ext4image  # noqa: E402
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


def make_ko_elf(vermagic: str) -> bytes:
    """Build a minimal valid little-endian aarch64 ET_REL ELF .ko with .modinfo vermagic."""
    info = b"license=GPL v2\x00name=wlan\x00" + f"vermagic={vermagic}\x00".encode("ascii")
    names = b"\x00.shstrtab\x00.modinfo\x00"
    header, entry = 64, "<IIQQQQIIQQ"
    headers_at = header + len(info) + len(names)
    sections = [
        (0, 0, 0, 0),
        (1, 3, header + len(info), len(names)),
        (11, 1, header, len(info)),
    ]
    table = b"".join(
        struct.pack(entry, name, stype, 0, 0, offset, size, 0, 0, 1, 0)
        for name, stype, offset, size in sections
    )
    elf = (
        b"\x7fELF"
        + bytes([2, 1, 1])
        + bytes(9)
        + struct.pack(
            "<HHIQQQIHHHHHH",
            1,
            183,
            1,
            0,
            0,
            headers_at,
            0,
            header,
            0,
            0,
            struct.calcsize(entry),
            len(sections),
            1,
        )
    )
    return elf + info + names + table


def make_signed_apk(pk8_path: pathlib.Path, cert_path: pathlib.Path, tmp_dir: pathlib.Path) -> bytes:
    """Build a tiny valid APK zip containing META-INF/CERT.RSA PKCS#7 signed by pk8_path/cert_path."""
    openssl = wifi_adb.openssl()
    raw_key = pk8_path.read_bytes()
    if raw_key.lstrip().startswith(b"-----BEGIN"):
        pem_key = pk8_path
    else:
        pem_key = tmp_dir / f"{pk8_path.stem}.sign.pem"
        subprocess.run(
            [openssl, "pkcs8", "-inform", "DER", "-nocrypt", "-in", str(pk8_path), "-out", str(pem_key)],
            capture_output=True,
            check=True,
            timeout=15,
        )
    sf_path = tmp_dir / "CERT.SF"
    sf_bytes = b"Signature-Version: 1.0\r\nCreated-By: SilveringTest\r\n\r\n"
    sf_path.write_bytes(sf_bytes)
    rsa_path = tmp_dir / "CERT.RSA"
    subprocess.run(
        [
            openssl,
            "cms",
            "-sign",
            "-binary",
            "-in",
            str(sf_path),
            "-signer",
            str(cert_path),
            "-inkey",
            str(pem_key),
            "-outform",
            "DER",
            "-out",
            str(rsa_path),
        ],
        capture_output=True,
        check=True,
        timeout=15,
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("AndroidManifest.xml", b"stub")
        zf.writestr("META-INF/CERT.SF", sf_bytes)
        zf.writestr("META-INF/CERT.RSA", rsa_path.read_bytes())
    return buf.getvalue()


def make_ext4_sparse_system_img(
    *,
    kernel_release: str = "3.10.49-g52cbf28",
    build_prop: bytes | None = None,
    framework_res_apk: bytes | None = None,
    blocks: int = 32,
) -> tuple[bytes, bytes, list[tuple[int, int]]]:
    """Build a valid ext4 system.img encoded as Android sparse with RAW, FILL, and DONT_CARE chunks.

    Returns (sparse_bytes, expected_zero_expanded_raw_bytes, dont_care_block_ranges).
    """
    if build_prop is None:
        build_prop = (
            b"ro.build.version.incremental=silvering-inc-99\n"
            b"ro.build.display.id=silvering-disp-99\n"
            b"ro.build.fingerprint=mirror/silvering/msm8916_64:6.0.1/MMB29M/silvering-inc-99:userdebug/release-keys\n"
        )
    ko_bytes = make_ko_elf(f"{kernel_release} SMP preempt mod_unload modversions aarch64")
    builder = test_ext4image.Builder(blocks=blocks)
    root_entries = [("build.prop", 12), ("lib", 13), ("lost+found", 11)]
    if framework_res_apk is not None:
        root_entries.append(("framework", 18))
    builder.directory(2, 2, 2, root_entries)
    builder.directory(11, 11, 2, [], mode=0o40700)
    builder.file(12, build_prop)
    builder.directory(13, 13, 2, [("modules", 14)])
    builder.directory(14, 14, 13, [("pronto", 15), ("wlan.ko", 17)])
    builder.directory(15, 15, 14, [("pronto_wlan.ko", 16)])
    builder.file(16, ko_bytes)
    wlan_target = b"/system/lib/modules/pronto/pronto_wlan.ko"
    builder.inode(17, 0o120777, len(wlan_target), wlan_target, flags=0)
    if framework_res_apk is not None:
        builder.directory(18, 18, 2, [("framework-res.apk", 19)])
        builder.file(19, framework_res_apk)

    raw_ext4 = bytearray(builder.image())
    used_blocks = builder.next_block
    assert used_blocks + 6 <= blocks, "ext4 fixture needs free blocks for FILL and DONT_CARE"

    # Layout:
    #   [0 .. used_blocks)             -> CHUNK_RAW (real ext4 metadata + files)
    #   [used_blocks .. used_blocks+3) -> CHUNK_DONT_CARE (3 blocks)
    #   [used_blocks+3 .. used_blocks+5) -> CHUNK_FILL (2 blocks of 0xCAFEBABE)
    #   [used_blocks+5 .. blocks)      -> CHUNK_DONT_CARE (remaining free blocks)
    dc1_start, dc1_count = used_blocks, 3
    fill_start, fill_count = used_blocks + 3, 2
    dc2_start, dc2_count = used_blocks + 5, blocks - (used_blocks + 5)
    fill_pat = struct.pack("<I", 0xCAFEBABE)

    chunks = [
        (wifi_ota.CHUNK_RAW, used_blocks, bytes(raw_ext4[: used_blocks * 4096])),
        (wifi_ota.CHUNK_DONT_CARE, dc1_count, b""),
        (wifi_ota.CHUNK_FILL, fill_count, fill_pat),
        (wifi_ota.CHUNK_DONT_CARE, dc2_count, b""),
    ]
    sparse_bytes, expected_raw = make_sparse_image(chunks, blk_sz=4096)
    dont_care_ranges = [(dc1_start, dc1_start + dc1_count), (dc2_start, dc2_start + dc2_count)]
    return sparse_bytes, expected_raw, dont_care_ranges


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

    def test_sparse_inspection_rejects_oversized_chunks_before_expanding(self):
        # Malformed sparse images claiming huge chunk_sz > total_blks must fail immediately
        # without attempting to hash beyond total_blks.
        for ctype, payload in (
            (wifi_ota.CHUNK_FILL, struct.pack("<I", 0x11223344)),
            (wifi_ota.CHUNK_DONT_CARE, b""),
            (wifi_ota.CHUNK_RAW, b"\x00" * (4096 * 3)),
        ):
            with self.subTest(chunk_type=hex(ctype)):
                bad_blocks = 0xFFFFFFFF if ctype != wifi_ota.CHUNK_RAW else 3
                file_hdr = struct.pack(
                    "<IHHHHIIII",
                    wifi_ota.SPARSE_MAGIC,
                    1,
                    0,
                    28,
                    12,
                    4096,
                    2,  # total_blks = 2
                    1,  # total_chunks = 1
                    0,
                )
                chunk_hdr = struct.pack("<HHII", ctype, 0, bad_blocks, 12 + len(payload))
                img_path = self.tmp / f"overflow_{ctype:x}.img"
                img_path.write_bytes(file_hdr + chunk_hdr + payload)
                with self.assertRaisesRegex(ValueError, "exceeds total_blks"):
                    wifi_ota.inspect_sparse_image(img_path)

    def test_sparse_inspection_rejects_huge_expansion_before_hashing(self):
        for blk_sz, total in ((64 << 20, 0xFFFFFFFF), (128 << 20, 1)):
            with self.subTest(blk_sz=blk_sz):
                img = self.tmp / "huge.img"
                img.write_bytes(
                    struct.pack("<IHHHHIIII", wifi_ota.SPARSE_MAGIC, 1, 0, 28, 12, blk_sz, total, 1, 0)
                    + struct.pack("<HHII", wifi_ota.CHUNK_DONT_CARE, 0, total, 12)
                )
                with self.assertRaisesRegex(ValueError, "larger than any|invalid sparse block size"):
                    wifi_ota.inspect_sparse_image(img)

    def test_sign_rejects_kernel_claim_that_the_image_contradicts(self):
        keys = self.tmp / "keys"
        generate_rsa_keypair(keys, "releasekey", bits=2048, der_pk8=True)
        plat_pk8, plat_cert = generate_rsa_keypair(keys, "platform", bits=2048, der_pk8=True)
        sparse_bytes, _, _ = make_ext4_sparse_system_img(
            kernel_release="3.10.49-g52cbf28",
            build_prop=b"ro.build.version.incremental=x\n",
            framework_res_apk=make_signed_apk(plat_pk8, plat_cert, self.tmp),
        )
        img = self.tmp / "system.img"
        img.write_bytes(sparse_bytes)
        unit_json = self.tmp / "unit.json"
        for unit, override in (({"kernel_release": "3.10.49-other"}, None), ({}, "3.10.49-other")):
            with self.subTest(unit=unit, override=override):
                unit_json.write_text(json.dumps(unit), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "is for kernel 3.10.49-g52cbf28"):
                    wifi_ota.sign_ota(img, unit_json, keys, self.tmp / "out", kernel_release=override)

        # Nor is a claim trusted for an image whose Wi-Fi module cannot be read.
        with mock.patch.object(wifi_ota, "_extract_kernel_release_from_fs", return_value=None), \
             self.assertRaisesRegex(ValueError, "no readable Wi-Fi module"):
            wifi_ota.sign_ota(img, unit_json, keys, self.tmp / "out", kernel_release="3.10.49-g52cbf28")

    def test_sign_creates_deterministic_manifest_and_valid_signature(self):
        keys = self.tmp / "keys"
        generate_rsa_keypair(keys, "releasekey", bits=2048, der_pk8=True)
        plat_pk8, plat_cert = generate_rsa_keypair(keys, "platform", bits=2048, der_pk8=True)

        apk_bytes = make_signed_apk(plat_pk8, plat_cert, self.tmp)
        build_prop = (
            b"ro.build.version.incremental=silvering-inc-42\n"
            b"ro.build.display.id=silvering-disp-42\n"
            b"ro.build.fingerprint=mirror/silvering:6.0.1/MMB29M/silvering-inc-42:userdebug/release-keys\n"
        )
        sparse_bytes, expected_raw, _ = make_ext4_sparse_system_img(
            kernel_release="3.10.49-g52cbf28",
            build_prop=build_prop,
            framework_res_apk=apk_bytes,
        )
        img_path = self.tmp / "system.img"
        img_path.write_bytes(sparse_bytes)

        # Realistic silvering-unit/2 unit.json (has NO kernel_release or build_id fields:
        # both must be extracted from the ext4 system.img via ext4image.Ext4(ext4image.Unpacked(...))).
        unit_json = self.tmp / "unit.json"
        unit_json.write_text(
            json.dumps(
                {
                    "schema": "silvering-unit/2",
                    "baseline": {"buildProp": hashlib.sha256(build_prop).hexdigest()},
                    "taken": 1,
                }
            ),
            encoding="utf-8",
        )

        # Verify _try_ext4_metadata directly extracts kernel_release and build_id.
        self.assertEqual(
            wifi_ota._try_ext4_metadata(img_path),
            ("3.10.49-g52cbf28", "silvering-inc-42"),
        )
        # And never swallows TypeError silently.
        with mock.patch.object(ext4image, "Ext4", side_effect=TypeError("bad call")):
            with self.assertRaises(TypeError):
                wifi_ota._try_ext4_metadata(img_path)

        out1 = self.tmp / "out1"
        out2 = self.tmp / "out2"
        m1, _, mp1, sp1 = wifi_ota.sign_ota(img_path, unit_json, keys, out1)
        m2, _, mp2, sp2 = wifi_ota.sign_ota(img_path, unit_json, keys, out2)

        self.assertEqual(mp1.read_bytes(), mp2.read_bytes())
        self.assertEqual(sp1.read_bytes(), sp2.read_bytes())
        self.assertEqual(len(sp1.read_bytes()), 256)
        self.assertEqual(m1["schema"], "silvering-system-ota/1")
        self.assertEqual(m1["kernel_release"], "3.10.49-g52cbf28")
        self.assertEqual(m1["build_id"], "silvering-inc-42")
        self.assertEqual(m1["sparse_sha256"], hashlib.sha256(sparse_bytes).hexdigest())
        self.assertEqual(m1["raw_sha256"], hashlib.sha256(expected_raw).hexdigest())
        self.assertEqual(m1["raw_size"], len(expected_raw))
        self.assertEqual(m1["platform_cert_sha256"], wifi_ota.pem_der_sha256(plat_cert))
        self.assertEqual(m1, m2)

    def test_ext4_metadata_build_id_fallback_order(self):
        cases = [
            (
                b"ro.build.display.id=disp-id-1\nro.build.fingerprint=fp-1\n",
                "disp-id-1",
            ),
            (
                b"ro.build.fingerprint=mirror/silvering:6.0.1/MMB29M/fp-only\n",
                "mirror/silvering:6.0.1/MMB29M/fp-only",
            ),
        ]
        for idx, (prop_bytes, expected_id) in enumerate(cases):
            with self.subTest(expected_id=expected_id):
                sparse_bytes, _, _ = make_ext4_sparse_system_img(
                    kernel_release="3.10.49-g52cbf28",
                    build_prop=prop_bytes,
                    framework_res_apk=None,
                )
                img = self.tmp / f"bp_{idx}.img"
                img.write_bytes(sparse_bytes)
                self.assertEqual(
                    wifi_ota._try_ext4_metadata(img),
                    ("3.10.49-g52cbf28", expected_id),
                )

    def test_sign_rejects_mismatched_or_missing_framework_res_cert(self):
        keys = self.tmp / "keys"
        generate_rsa_keypair(keys, "releasekey", bits=2048, der_pk8=True)
        _, expected_plat_cert = generate_rsa_keypair(keys, "platform", bits=2048, der_pk8=True)

        other_keys = self.tmp / "other_plat"
        wrong_plat_pk8, wrong_plat_cert = generate_rsa_keypair(other_keys, "platform", bits=2048, der_pk8=True)
        wrong_apk = make_signed_apk(wrong_plat_pk8, wrong_plat_cert, self.tmp)

        unit_json = self.tmp / "unit.json"
        unit_json.write_text(json.dumps({"schema": "silvering-unit/2"}), encoding="utf-8")

        # 1. framework-res.apk signed with a different platform key than keys/platform.x509.pem.
        wrong_sparse, _, _ = make_ext4_sparse_system_img(framework_res_apk=wrong_apk)
        wrong_img = self.tmp / "wrong_cert.img"
        wrong_img.write_bytes(wrong_sparse)
        with self.assertRaisesRegex(ValueError, "framework/framework-res.apk.*does not match"):
            wifi_ota.sign_ota(wrong_img, unit_json, keys, self.tmp / "out_wrong")

        # 2. ext4 system.img missing framework/framework-res.apk altogether.
        no_apk_sparse, _, _ = make_ext4_sparse_system_img(framework_res_apk=None)
        no_apk_img = self.tmp / "no_apk.img"
        no_apk_img.write_bytes(no_apk_sparse)
        with self.assertRaisesRegex(ValueError, "missing framework/framework-res.apk"):
            wifi_ota.sign_ota(no_apk_img, unit_json, keys, self.tmp / "out_no_apk")

        # 3. Non-ext4 synthetic sparse image while platform.x509.pem exists in keys_dir.
        raw_sparse_path, _, _ = self._build_fixture_sparse()
        unit_with_meta = self.tmp / "unit_meta.json"
        unit_with_meta.write_text(
            json.dumps({"kernel_release": "3.10.49-g52cbf28", "build_id": "b1"}),
            encoding="utf-8",
        )
        with self.assertRaisesRegex(ValueError, "cannot verify framework/framework-res.apk"):
            wifi_ota.sign_ota(raw_sparse_path, unit_with_meta, keys, self.tmp / "out_raw")

        # Sanity: expected_plat_cert is unused above; confirm matching APK succeeds.
        good_apk = make_signed_apk(keys / "platform.pk8", expected_plat_cert, self.tmp)
        good_sparse, _, _ = make_ext4_sparse_system_img(framework_res_apk=good_apk)
        good_img = self.tmp / "good_cert.img"
        good_img.write_bytes(good_sparse)
        manifest, _, _, _ = wifi_ota.sign_ota(good_img, unit_json, keys, self.tmp / "out_good")
        self.assertEqual(manifest["platform_cert_sha256"], wifi_ota.pem_der_sha256(expected_plat_cert))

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
            if cmd.startswith("{ [ -d /data/silvering-ota ]"):
                return 1, "mkdir: '/data/silvering-ota': Permission denied"
            if cmd.startswith("/system/xbin/su 1000,2000 sh -c "):
                return 0, ""
            return 1, f"unexpected command: {cmd}"

        with mock.patch.object(wifi_ota, "adb_shell_rc", side_effect=fake_shell_rc):
            wifi_ota.preflight_device("SER", manifest, 10_000, "/data/silvering-ota")

        su_cmds = [cmd for cmd in seen_cmds if cmd.startswith("/system/xbin/su 1000,2000 sh -c ")]
        self.assertEqual(len(su_cmds), 1)
        self.assertIn("mkdir -p /data/silvering-ota", su_cmds[0])
        self.assertIn("chgrp shell /data/silvering-ota", su_cmds[0])
        self.assertIn("chmod 0770 /data/silvering-ota", su_cmds[0])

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
            with self.assertRaisesRegex(RuntimeError, "cannot create stage directory.*prepare --serial"):
                wifi_ota.preflight_device("SER", manifest, 10_000, "/data/silvering-ota")

    def test_writable_stage_dir_needs_no_su(self):
        # A Wi-Fi ADB session cannot use su, so an existing folder must be enough.
        with mock.patch.object(wifi_ota, "adb_shell_rc", return_value=(0, "")) as shell:
            wifi_ota.ensure_stage_dir("SER", "/data/silvering-ota")
        self.assertEqual(shell.call_count, 1)
        self.assertNotIn("su", shell.call_args.args[1].split())

    def test_large_image_is_pushed_in_parts_and_joined_in_order(self):
        image = self.tmp / "big.img"
        image.write_bytes(bytes(range(256)) * 10 + b"tail")
        device: dict[str, bytes] = {}
        commands: list[str] = []

        def fake_run(serial, *args, timeout=30):
            self.assertEqual(args[0], "push")
            device[args[2]] = pathlib.Path(args[1]).read_bytes()
            return ""

        def fake_shell(serial, cmd, timeout=60):
            commands.append(cmd)
            return 0, ""

        with mock.patch.object(wifi_ota, "PART_BYTES", 1000), \
                mock.patch.object(wifi_ota, "adb_run", side_effect=fake_run), \
                mock.patch.object(wifi_ota, "adb_shell_rc", side_effect=fake_shell):
            wifi_ota.push_image("SER", image, "/d/system.img")
        self.assertEqual(b"".join(device[k] for k in sorted(device)), image.read_bytes())
        self.assertEqual(sorted(device), [f"/d/system.img.parts/000{i}" for i in range(3)])
        self.assertIn("for p in 0000 0001 0002; do cat", commands[-1])

        with mock.patch.object(wifi_ota, "PART_BYTES", 1000), \
                mock.patch.object(wifi_ota, "adb_run", side_effect=RuntimeError("link lost")), \
                mock.patch.object(wifi_ota, "adb_shell_rc", side_effect=fake_shell):
            with self.assertRaisesRegex(RuntimeError, "link lost"):
                wifi_ota.push_image("SER", image, "/d/system.img")
        self.assertEqual(commands[-1], "rm -rf /d/system.img.parts /d/system.img")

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
        self.assertTrue(any("chmod 0700 /data/silvering-ota" in cmd for cmd in shell_log))
        self.assertTrue(
            any(
                "chmod 0600 /data/silvering-ota/system.img /data/silvering-ota/manifest.json /data/silvering-ota/manifest.sig"
                in cmd
                for cmd in shell_log
            )
        )
        armed = next(i for i, cmd in enumerate(shell_log) if "pending.tmp" in cmd and "mv " in cmd)
        # A leftover "ok" must be gone before arming, or it could pass for this update's result.
        cleared = next(i for i, cmd in enumerate(shell_log)
                       if cmd.startswith("rm -f") and "/last-result.txt" in cmd and "/attempts" in cmd)
        self.assertLess(cleared, armed)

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
            (0, "11111111-2222-3333-4444-555555555555"),
        ]
        with mock.patch.object(wifi_ota, "adb_shell_rc", side_effect=replies):
            info = wifi_ota.read_device_status("SER")
        self.assertTrue(info["pending"])
        self.assertEqual(info["last_result"]["status"], "ok")
        self.assertEqual(info["last_result"]["build_id"], "silvering-m3")
        self.assertEqual(info["kernel_release"], "3.10.49-g52cbf28")
        self.assertIn("MMB29M", info["fingerprint"])
        self.assertEqual(info["boot_id"], "11111111-2222-3333-4444-555555555555")

    def test_push_reboot_rejects_alternate_stage_dir(self):
        img_path, _, _ = self._build_fixture_sparse()
        keys = self.tmp / "keys"
        generate_rsa_keypair(keys, "releasekey", bits=2048, der_pk8=True)
        unit_json = self.tmp / "unit.json"
        unit_json.write_text(
            json.dumps({"kernel_release": "3.10.49-g52cbf28", "build_id": "b1"}),
            encoding="utf-8",
        )
        with self.assertRaisesRegex(ValueError, "--reboot requires the default --stage-dir"):
            wifi_ota.push_ota(
                ip=None,
                serial="127.0.0.1:5555",
                image_path=img_path,
                unit_json_path=unit_json,
                keys_dir=keys,
                stage_dir="/data/custom-ota",
                reboot=True,
            )

    def test_push_reboot_verifies_fresh_boot_id_and_exact_ota_result(self):
        img_path, _, expected_raw = self._build_fixture_sparse()
        expected_raw_sha = hashlib.sha256(expected_raw).hexdigest()
        keys = self.tmp / "keys"
        generate_rsa_keypair(keys, "releasekey", bits=2048, der_pk8=True)
        unit_json = self.tmp / "unit.json"
        unit_json.write_text(
            json.dumps({"kernel_release": "3.10.49-g52cbf28", "build_id": "build-99"}),
            encoding="utf-8",
        )

        def run_push_reboot(
            *,
            reboot_shell_rc: int = 0,
            post_boot_ids: list[str] | None = None,
            post_pending: bool = False,
            post_last_result: str | None = None,
            reconnect_timeout: int = 10,
        ):
            pushed_files: dict[str, bytes] = {}
            shell_log: list[str] = []
            boot_reads = {"n": 0}
            boot_seq = post_boot_ids if post_boot_ids is not None else ["boot-old", "boot-new"]
            result_txt = (
                post_last_result
                if post_last_result is not None
                else f"status=ok\nbuild_id=build-99\nraw_sha256={expected_raw_sha}\nelapsed_ms=900"
            )

            def fake_adb_run(serial, *args, timeout=30):
                if args and args[0] == "push":
                    pushed_files[args[2]] = pathlib.Path(args[1]).read_bytes()
                    return "1 file pushed"
                if args and args[0] == "reboot":
                    # Simulate wifi_adb, which does not expose ADB `reboot:`.
                    raise RuntimeError("closed")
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
                if "setprop sys.powerctl reboot" in cmd:
                    return reboot_shell_rc, "" if reboot_shell_rc == 0 else "permission denied"
                if cmd == "getprop sys.boot_completed":
                    return 0, "1"
                if cmd == "getprop ro.build.fingerprint":
                    return 0, "mirror/silvering:6.0.1/MMB29M/build-99:userdebug/release-keys"
                if cmd == "cat /proc/sys/kernel/random/boot_id":
                    idx = boot_reads["n"]
                    boot_reads["n"] += 1
                    if idx == 0:
                        return 0, "boot-old"
                    return 0, boot_seq[min(idx - 1, len(boot_seq) - 1)]
                if cmd.startswith("[ -f ") and cmd.endswith("/pending ]"):
                    return (0, "") if post_pending else (1, "")
                if "last-result.txt" in cmd:
                    return 0, result_txt
                return 0, ""

            monotonic_now = {"t": 0.0}

            def fake_monotonic():
                return monotonic_now["t"]

            def fake_sleep(secs):
                monotonic_now["t"] += secs

            with mock.patch.object(wifi_ota, "adb_run", side_effect=fake_adb_run), \
                 mock.patch.object(wifi_ota, "adb_shell_rc", side_effect=fake_shell_rc), \
                 mock.patch.object(wifi_ota.time, "monotonic", side_effect=fake_monotonic), \
                 mock.patch.object(wifi_ota.time, "sleep", side_effect=fake_sleep):
                return wifi_ota.push_ota(
                    ip=None,
                    serial="127.0.0.1:5555",
                    image_path=img_path,
                    unit_json_path=unit_json,
                    keys_dir=keys,
                    reboot=True,
                    reconnect_timeout=reconnect_timeout,
                ), shell_log

        # 1. Happy path: falls back to su setprop reboot, waits past stale boot-old, verifies boot-new + exact result.
        res, log = run_push_reboot(post_boot_ids=["boot-old", "boot-new"], reconnect_timeout=30)
        self.assertTrue(res["staged"])
        self.assertEqual(res["post_reboot"]["boot_id"], "boot-new")
        self.assertFalse(res["post_reboot"]["pending"])
        self.assertTrue(
            any(cmd == "setprop sys.powerctl reboot" for cmd in log)
        )

        # 2. Reboot command failure raises RuntimeError instead of waiting on a non-rebooting device.
        with self.assertRaisesRegex(RuntimeError, "failed triggering device reboot"):
            run_push_reboot(reboot_shell_rc=1)

        # 3. Unchanged boot_id never satisfies reconnect and times out.
        with self.assertRaisesRegex(TimeoutError, "pre-reboot boot_id"):
            run_push_reboot(post_boot_ids=["boot-old"], reconnect_timeout=15)

        # 4. Pending marker still present after reboot fails.
        with self.assertRaisesRegex(RuntimeError, "pending marker is still present"):
            run_push_reboot(post_boot_ids=["boot-new"], post_pending=True, reconnect_timeout=30)

        # 5. status != ok fails.
        with self.assertRaisesRegex(RuntimeError, "OTA failed on device"):
            run_push_reboot(
                post_boot_ids=["boot-new"],
                post_last_result="status=error\nerror=invalid_signature",
                reconnect_timeout=30,
            )

        # 6. Stale last-result.txt with wrong raw_sha256 fails.
        with self.assertRaisesRegex(RuntimeError, "raw_sha256 mismatch"):
            run_push_reboot(
                post_boot_ids=["boot-new"],
                post_last_result=f"status=ok\nbuild_id=build-99\nraw_sha256={'0' * 64}\n",
                reconnect_timeout=30,
            )

        # 7. Stale last-result.txt with wrong build_id fails.
        with self.assertRaisesRegex(RuntimeError, "build_id mismatch"):
            run_push_reboot(
                post_boot_ids=["boot-new"],
                post_last_result=f"status=ok\nbuild_id=build-old\nraw_sha256={expected_raw_sha}\n",
                reconnect_timeout=30,
            )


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
        self.platform_pk8, self.platform_cert = generate_rsa_keypair(
            self.keys, "platform", bits=2048, der_pk8=True
        )

        self.modulus = gen_pubkey_header.extract_rsa2048_modulus(str(self.release_cert))
        self.modulus_file = self.tmp / "modulus.bin"
        self.modulus_file.write_bytes(self.modulus)

        self.kernel_release = "3.10.49-g52cbf28-test"
        apk_bytes = make_signed_apk(self.platform_pk8, self.platform_cert, self.tmp)
        build_prop = b"ro.build.version.incremental=silvering-m3-e2e\n"
        self.sparse_bytes, self.expected_raw, self.dont_care_ranges = make_ext4_sparse_system_img(
            kernel_release=self.kernel_release,
            build_prop=build_prop,
            framework_res_apk=apk_bytes,
        )

        self.stage_dir = self.tmp / "stage"
        self.stage_dir.mkdir()
        self.img_path = self.stage_dir / "system.img"
        self.img_path.write_bytes(self.sparse_bytes)

        unit_json = self.tmp / "unit.json"
        unit_json.write_text(
            json.dumps(
                {
                    "schema": "silvering-unit/2",
                    "baseline": {"buildProp": hashlib.sha256(build_prop).hexdigest()},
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
        # Verify DONT_CARE regions are strictly 0x00 (zero 0xAA bytes left!).
        self.assertTrue(self.dont_care_ranges)
        for start_blk, end_blk in self.dont_care_ranges:
            dc = actual[start_blk * 4096 : end_blk * 4096]
            self.assertEqual(dc, bytes(len(dc)))
            self.assertNotIn(0xAA, dc)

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

    def test_repeated_attempts_stop_before_writing(self):
        attempts = self.stage_dir / "attempts"
        args = ("--pubkey-modulus", str(self.modulus_file), "--fake-kernel", self.kernel_release)

        # Three attempts already counted: give up, disarm and leave the target alone.
        (self.stage_dir / "pending").write_text("x\n", encoding="utf-8")
        attempts.write_bytes(b"xxx")
        res = self._run_applier(*args)
        self.assertNotEqual(res.returncode, 0)
        self.assertEqual(self.target_path.read_bytes(), self.dirty_bytes)
        self.assertFalse((self.stage_dir / "pending").exists())
        self.assertFalse(attempts.exists())
        self.assertIn("error=attempt_refused", (self.stage_dir / "last-result.txt").read_text(encoding="utf-8"))

        # The attempt cannot be recorded (as when /data is read-only): nothing is written.
        (self.stage_dir / "pending").write_text("x\n", encoding="utf-8")
        attempts.mkdir()
        res = self._run_applier(*args)
        self.assertNotEqual(res.returncode, 0)
        self.assertEqual(self.target_path.read_bytes(), self.dirty_bytes)
        attempts.rmdir()

        # An interrupted earlier attempt may still finish, and clears the count.
        (self.stage_dir / "pending").write_text("x\n", encoding="utf-8")
        attempts.write_bytes(b"xx")
        res = self._run_applier(*args)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.target_path.read_bytes(), self.expected_raw)
        self.assertFalse(attempts.exists())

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

        # Production binary MUST reject test-only flags. --no-reboot also skips
        # unmounting the target, so it must never reach a real device.
        for flags in (
            ("--no-reboot",),
            ("--pubkey-modulus", str(self.modulus_file)),
            ("--fake-kernel", "x"),
            ("--selftest-early-boot",),
        ):
            refused = subprocess.run(
                [str(prod_bin), *flags], capture_output=True, text=True, check=False, timeout=30
            )
            self.assertEqual(refused.returncode, 2, flags)
            self.assertIn(f"unknown argument: {flags[0]}", refused.stderr)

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

    def test_early_boot_selftest_zombie_and_proc_holders(self):
        fake_proc = self.tmp / "fake_proc"
        # 101: exe under /system/
        (fake_proc / "101").mkdir(parents=True)
        os.symlink("/system/bin/logd", fake_proc / "101" / "exe")
        # 102: cwd under /system
        (fake_proc / "102").mkdir(parents=True)
        os.symlink("/sbin/sh", fake_proc / "102" / "exe")
        os.symlink("/system/etc", fake_proc / "102" / "cwd")
        # 103: maps referencing /system/lib64/libc.so
        (fake_proc / "103").mkdir(parents=True)
        os.symlink("/sbin/helper", fake_proc / "103" / "exe")
        (fake_proc / "103" / "maps").write_text(
            "7f00000000-7f00010000 r-xp 00000000 b3:18 123 /system/lib64/libc.so\n",
            encoding="utf-8",
        )
        # 104: open fd under /system/
        (fake_proc / "104" / "fd").mkdir(parents=True)
        os.symlink("/sbin/helper", fake_proc / "104" / "exe")
        os.symlink("/system/build.prop", fake_proc / "104" / "fd" / "3")
        # 105: unrelated /sbin process holding no /system references
        (fake_proc / "105" / "fd").mkdir(parents=True)
        os.symlink("/sbin/adbd", fake_proc / "105" / "exe")
        os.symlink("/", fake_proc / "105" / "cwd")
        (fake_proc / "105" / "maps").write_text(
            "00400000-00410000 r-xp 00000000 00:01 5 /sbin/adbd\n",
            encoding="utf-8",
        )
        os.symlink("/dev/null", fake_proc / "105" / "fd" / "0")

        res = subprocess.run(
            [str(self.test_bin), "--selftest-early-boot", "--fake-proc", str(fake_proc)],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertIn("selftest_early_boot=ok", res.stdout)


if __name__ == "__main__":
    unittest.main()
