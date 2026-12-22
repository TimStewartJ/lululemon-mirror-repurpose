#!/usr/bin/env python3
"""Host-side wireless system.img OTA signer and pusher for Silvering.

Subcommands:
  sign    Compute sparse + zero-expanded raw SHA-256, emit manifest.json, and
          sign with releasekey.pk8 (RSA-2048 PKCS#1 v1.5 SHA-256).
  push    Sign, pre-flight check device, push system.img + manifest.json +
          manifest.sig over Wi-Fi ADB (or --serial), verify remote SHA-256 of
          all three files, atomically write /data/silvering-ota/pending, and
          optionally reboot and read back last-result.txt.
  status  Read /data/silvering-ota/last-result.txt, pending state, and running
          ro.build.fingerprint / kernel release over Wi-Fi ADB (or --serial).
"""
from __future__ import annotations

import argparse
import asyncio
import base64
from dataclasses import dataclass
import hashlib
import io
import json
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import re
import shlex
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import zipfile

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import ext4image
import install
import mirrorctl
import wifi_adb

SCHEMA = "silvering-system-ota/1"
DEFAULT_STAGE_DIR = "/data/silvering-ota"
APPLY_BIN = "/system/bin/silvering-ota-apply"
PART_BYTES = 16 * 1024 * 1024
PARALLEL_PARTS = 16
SPARSE_MAGIC = 0xED26FF3A
CHUNK_RAW = 0xCAC1
CHUNK_FILL = 0xCAC2
CHUNK_DONT_CARE = 0xCAC3
CHUNK_CRC32 = 0xCAC4
IO_CHUNK = 256 * 1024
# The device applier refuses larger blocks; the size bound stops a malformed header from
# making the hashing below run without end.
MAX_SPARSE_BLOCK = 64 << 20
MAX_RAW_BYTES = 8 << 30
RSA2048_SIG_BYTES = 256
MAX_FRAMEWORK_RES_BYTES = 128 << 20
RC_MARKER = "__SILVERING_RC="
_PEM_CERT_RE = re.compile(
    r"-----BEGIN CERTIFICATE-----(.+?)-----END CERTIFICATE-----",
    re.S,
)


@dataclass(frozen=True)
class SparseInfo:
    sparse_sha256: str
    sparse_size: int
    raw_sha256: str
    raw_size: int
    block_size: int
    total_blocks: int
    total_chunks: int


def _read_exact(stream, count: int, sparse_hash) -> bytes:
    out = bytearray()
    while len(out) < count:
        chunk = stream.read(count - len(out))
        if not chunk:
            raise ValueError(f"unexpected EOF while reading {count} bytes from sparse image")
        out.extend(chunk)
        sparse_hash.update(chunk)
    return bytes(out)


def inspect_sparse_image(image_path: Path) -> SparseInfo:
    """Validate an Android sparse image and compute both sparse_sha256 and raw_sha256.

    CHUNK_TYPE_DONT_CARE is expanded as all-zero bytes, matching
    silvering-ota-apply byte-for-byte.
    """
    if not image_path.is_file():
        raise ValueError(f"sparse image does not exist: {image_path}")

    sparse_size = image_path.stat().st_size
    if sparse_size < 28:
        raise ValueError("image is smaller than the 28-byte Android sparse header")

    sparse_hash = hashlib.sha256()
    raw_hash = hashlib.sha256()
    zero_buf = bytes(IO_CHUNK)

    with image_path.open("rb") as stream:
        head = _read_exact(stream, 28, sparse_hash)
        magic = int.from_bytes(head[0:4], "little")
        if magic != SPARSE_MAGIC:
            raise ValueError(f"not an Android sparse image (magic 0x{magic:08x}, expected 0x{SPARSE_MAGIC:08x})")
        major = int.from_bytes(head[4:6], "little")
        file_hdr_sz = int.from_bytes(head[8:10], "little")
        chunk_hdr_sz = int.from_bytes(head[10:12], "little")
        blk_sz = int.from_bytes(head[12:16], "little")
        total_blks = int.from_bytes(head[16:20], "little")
        total_chunks = int.from_bytes(head[20:24], "little")

        if major != 1:
            raise ValueError(f"unsupported sparse major version: {major}")
        if file_hdr_sz < 28 or chunk_hdr_sz < 12:
            raise ValueError(f"invalid sparse header sizes ({file_hdr_sz}, {chunk_hdr_sz})")
        if blk_sz == 0 or (blk_sz % 4) != 0 or blk_sz > MAX_SPARSE_BLOCK:
            raise ValueError(f"invalid sparse block size: {blk_sz}")
        if total_blks == 0 or total_chunks == 0:
            raise ValueError(f"empty sparse image (blocks={total_blks}, chunks={total_chunks})")

        raw_size = total_blks * blk_sz
        if (raw_size % 4096) != 0:
            raise ValueError(f"expanded raw_size {raw_size} is not a multiple of 4096")
        if raw_size > MAX_RAW_BYTES:
            raise ValueError(f"expanded raw_size {raw_size} is larger than any supported system partition")

        if file_hdr_sz > 28:
            _read_exact(stream, file_hdr_sz - 28, sparse_hash)

        blocks_seen = 0
        for idx in range(total_chunks):
            ch = _read_exact(stream, 12, sparse_hash)
            if chunk_hdr_sz > 12:
                _read_exact(stream, chunk_hdr_sz - 12, sparse_hash)

            chunk_type = int.from_bytes(ch[0:2], "little")
            chunk_sz = int.from_bytes(ch[4:8], "little")
            total_sz = int.from_bytes(ch[8:12], "little")
            if total_sz < chunk_hdr_sz:
                raise ValueError(f"chunk {idx}: total_sz {total_sz} < chunk_hdr_sz {chunk_hdr_sz}")
            payload_sz = total_sz - chunk_hdr_sz

            if chunk_type in (CHUNK_RAW, CHUNK_FILL, CHUNK_DONT_CARE):
                if blocks_seen + chunk_sz > total_blks:
                    raise ValueError(
                        f"chunk {idx}: block count {blocks_seen + chunk_sz} exceeds total_blks ({total_blks})"
                    )

            if chunk_type == CHUNK_RAW:
                if chunk_sz == 0 or payload_sz != chunk_sz * blk_sz:
                    raise ValueError(
                        f"chunk {idx}: invalid RAW chunk (blocks={chunk_sz}, payload={payload_sz})"
                    )
                remaining = payload_sz
                while remaining > 0:
                    piece = _read_exact(stream, min(remaining, IO_CHUNK), sparse_hash)
                    raw_hash.update(piece)
                    remaining -= len(piece)
                blocks_seen += chunk_sz
            elif chunk_type == CHUNK_FILL:
                if chunk_sz == 0 or payload_sz != 4:
                    raise ValueError(
                        f"chunk {idx}: invalid FILL chunk (blocks={chunk_sz}, payload={payload_sz})"
                    )
                pattern = _read_exact(stream, 4, sparse_hash)
                chunk_bytes = chunk_sz * blk_sz
                buf_len = min(chunk_bytes, (IO_CHUNK // 4) * 4)
                fill_buf = pattern * (buf_len // 4)
                remaining = chunk_bytes
                while remaining > 0:
                    step = min(remaining, len(fill_buf))
                    raw_hash.update(fill_buf[:step])
                    remaining -= step
                blocks_seen += chunk_sz
            elif chunk_type == CHUNK_DONT_CARE:
                if chunk_sz == 0 or payload_sz != 0:
                    raise ValueError(
                        f"chunk {idx}: invalid DONT_CARE chunk (blocks={chunk_sz}, payload={payload_sz})"
                    )
                remaining = chunk_sz * blk_sz
                while remaining > 0:
                    step = min(remaining, len(zero_buf))
                    raw_hash.update(zero_buf[:step])
                    remaining -= step
                blocks_seen += chunk_sz
            elif chunk_type == CHUNK_CRC32:
                if chunk_sz != 0 or payload_sz != 4:
                    raise ValueError(
                        f"chunk {idx}: invalid CRC32 chunk (blocks={chunk_sz}, payload={payload_sz})"
                    )
                _read_exact(stream, 4, sparse_hash)
            else:
                raise ValueError(f"chunk {idx}: unknown sparse chunk type 0x{chunk_type:04x}")

            if blocks_seen > total_blks:
                raise ValueError(f"chunk {idx}: exceeds total_blks ({total_blks})")

        if blocks_seen != total_blks:
            raise ValueError(f"sparse chunks sum to {blocks_seen} blocks, header says {total_blks}")

        if stream.read(1):
            raise ValueError("sparse image has trailing bytes after its final chunk")

    return SparseInfo(
        sparse_sha256=sparse_hash.hexdigest(),
        sparse_size=sparse_size,
        raw_sha256=raw_hash.hexdigest(),
        raw_size=raw_size,
        block_size=blk_sz,
        total_blocks=total_blks,
        total_chunks=total_chunks,
    )


def _pem_certs_der_sha256(pem_text: str) -> list[str]:
    hashes: list[str] = []
    for match in _PEM_CERT_RE.finditer(pem_text):
        der = base64.b64decode("".join(match.group(1).split()))
        hashes.append(hashlib.sha256(der).hexdigest())
    return hashes


def pem_der_sha256(cert_path: Path) -> str:
    hashes = _pem_certs_der_sha256(cert_path.read_text(encoding="ascii"))
    if not hashes:
        raise ValueError(f"{cert_path} does not contain a PEM certificate")
    return hashes[0]


def extract_apk_cert_sha256(apk_bytes: bytes) -> str:
    """Extract the signing certificate DER SHA-256 from an APK's META-INF signature block."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(apk_bytes))
    except zipfile.BadZipFile as exc:
        raise ValueError(f"framework/framework-res.apk is not a valid ZIP archive: {exc}") from None

    with zf:
        sig_members = [
            name
            for name in zf.namelist()
            if name.startswith("META-INF/")
            and "/" not in name[len("META-INF/"):]
            and name.upper().endswith((".RSA", ".DSA", ".EC"))
        ]
        if not sig_members:
            raise ValueError(
                "framework/framework-res.apk has no META-INF/*.RSA|.DSA|.EC signature block"
            )

        openssl_bin = wifi_adb.openssl()
        cert_hashes: set[str] = set()
        for member in sorted(sig_members):
            pkcs7_der = zf.read(member)
            proc = subprocess.run(
                [openssl_bin, "pkcs7", "-inform", "DER", "-print_certs"],
                input=pkcs7_der,
                capture_output=True,
                timeout=15,
                check=False,
            )
            if proc.returncode != 0:
                err = proc.stderr.decode("utf-8", "replace").strip()
                raise ValueError(
                    f"failed parsing PKCS#7 certificate in framework-res.apk ({member}): {err}"
                )
            pem_out = proc.stdout.decode("ascii", "replace")
            found = _pem_certs_der_sha256(pem_out)
            if not found:
                raise ValueError(
                    f"no X.509 certificates found in framework-res.apk ({member})"
                )
            cert_hashes.update(found)

    if len(cert_hashes) != 1:
        raise ValueError(
            f"expected exactly 1 signing certificate in framework/framework-res.apk, "
            f"found {len(cert_hashes)}: {sorted(cert_hashes)}"
        )
    return next(iter(cert_hashes))


def _extract_kernel_release_from_fs(fs: ext4image.Ext4) -> str | None:
    try:
        return install.image_kernel(fs)["kernelRelease"]
    except ValueError:
        pass
    try:
        inode, _ = install.image_entry(fs, "lib/modules/pronto/pronto_wlan.ko")
        if not stat.S_ISREG(inode["mode"]) or inode["size"] > install.MAX_MODULE:
            return None
        vermagic = install.module_vermagic(b"".join(fs.data(inode)))["vermagic"]
        release = vermagic.split(" ")[0]
        if install.KERNEL_RELEASE.fullmatch(release):
            return release
    except ValueError:
        pass
    return None


def _extract_build_id_from_fs(fs: ext4image.Ext4) -> str | None:
    try:
        inode, _ = install.image_entry(fs, "build.prop")
    except ValueError:
        return None
    if not stat.S_ISREG(inode["mode"]):
        return None
    prop_text = b"".join(fs.data(inode)).decode("utf-8", "replace")
    props: dict[str, str] = {}
    for line in prop_text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        props[k.strip()] = v.strip()
    return (
        props.get("ro.build.version.incremental")
        or props.get("ro.build.display.id")
        or props.get("ro.build.fingerprint")
        or props.get("ro.build.id")
    )


def _extract_framework_cert_from_fs(fs: ext4image.Ext4) -> str:
    try:
        inode, _ = install.image_entry(fs, "framework/framework-res.apk")
    except ValueError as exc:
        raise ValueError(f"system.img is missing framework/framework-res.apk: {exc}") from None
    if not stat.S_ISREG(inode["mode"]):
        raise ValueError("framework/framework-res.apk in system.img is not a regular file")
    if inode["size"] > MAX_FRAMEWORK_RES_BYTES:
        raise ValueError(
            f"framework/framework-res.apk is unexpectedly large ({inode['size']} bytes)"
        )
    apk_bytes = b"".join(fs.data(inode))
    return extract_apk_cert_sha256(apk_bytes)


def _try_ext4_metadata(image_path: Path) -> tuple[str | None, str | None]:
    """Read (kernel_release, build_id) from an ext4 system.img, or (None, None) if not ext4."""
    with image_path.open("rb") as stream:
        size = os.fstat(stream.fileno()).st_size
        try:
            fs = ext4image.Ext4(ext4image.Unpacked(stream, size))
        except ValueError:
            return None, None
        return _extract_kernel_release_from_fs(fs), _extract_build_id_from_fs(fs)


def extract_manifest_metadata(
    image_path: Path,
    unit_json_path: Path,
    keys_dir: Path,
    *,
    kernel_release: str | None = None,
    build_id: str | None = None,
) -> tuple[str, str, str | None]:
    if not unit_json_path.is_file():
        raise ValueError(f"unit.json does not exist: {unit_json_path}")
    unit = json.loads(unit_json_path.read_text(encoding="utf-8"))
    if not isinstance(unit, dict):
        raise ValueError("unit.json must contain a JSON object")

    resolved_kernel = (
        kernel_release
        or unit.get("kernel_release")
        or unit.get("kernelRelease")
        or (unit.get("kernel") or {}).get("release")
        or (unit.get("match") or {}).get("kernelRelease")
    )
    resolved_build = (
        build_id
        or unit.get("build_id")
        or unit.get("buildId")
        or (unit.get("baseline") or {}).get("buildId")
    )

    platform_cert = keys_dir / "platform.x509.pem"
    expected_platform_sha = pem_der_sha256(platform_cert) if platform_cert.is_file() else None
    image_platform_sha: str | None = None

    with image_path.open("rb") as stream:
        size = os.fstat(stream.fileno()).st_size
        fs: ext4image.Ext4 | None
        try:
            fs = ext4image.Ext4(ext4image.Unpacked(stream, size))
        except ValueError as exc:
            if expected_platform_sha is not None:
                raise ValueError(
                    f"cannot verify framework/framework-res.apk against {platform_cert}: {exc}"
                ) from None
            fs = None

        if fs is not None:
            # The image's own modules decide which kernel it needs. The device checks only
            # the signed claim, so a wrong one would pass there and break Wi-Fi.
            image_kernel = _extract_kernel_release_from_fs(fs)
            if not image_kernel:
                raise ValueError("system.img has no readable Wi-Fi module, so its kernel cannot be checked")
            if resolved_kernel and resolved_kernel != image_kernel:
                raise ValueError(
                    f"system.img is for kernel {image_kernel}, not {resolved_kernel}"
                )
            resolved_kernel = image_kernel
            if not resolved_build:
                resolved_build = _extract_build_id_from_fs(fs)
            image_platform_sha = _extract_framework_cert_from_fs(fs)

    if not resolved_build:
        build_prop_hash = (unit.get("baseline") or {}).get("buildProp")
        if isinstance(build_prop_hash, str) and build_prop_hash:
            resolved_build = f"silvering-{build_prop_hash[:12]}"

    if not resolved_kernel or not isinstance(resolved_kernel, str):
        raise ValueError(
            "cannot determine kernel_release from unit.json or system.img; pass --kernel-release"
        )
    if not resolved_build or not isinstance(resolved_build, str):
        raise ValueError(
            "cannot determine build_id from unit.json or system.img; pass --build-id"
        )

    platform_sha: str | None = None
    if expected_platform_sha is not None:
        if image_platform_sha != expected_platform_sha:
            raise ValueError(
                f"framework/framework-res.apk certificate SHA-256 ({image_platform_sha}) "
                f"does not match {platform_cert} ({expected_platform_sha})"
            )
        platform_sha = image_platform_sha
    elif image_platform_sha is not None:
        unit_plat = unit.get("platform_cert_sha256") or unit.get("platformCertSha256")
        if isinstance(unit_plat, str) and unit_plat and unit_plat.lower() != image_platform_sha:
            raise ValueError(
                f"framework/framework-res.apk certificate SHA-256 ({image_platform_sha}) "
                f"does not match unit.json platform_cert_sha256 ({unit_plat})"
            )
        platform_sha = image_platform_sha
    else:
        raw_sha = unit.get("platform_cert_sha256") or unit.get("platformCertSha256")
        if isinstance(raw_sha, str) and raw_sha:
            platform_sha = raw_sha

    return resolved_kernel, resolved_build, platform_sha


def _sign_bytes_with_pk8(manifest_path: Path, pk8_path: Path, sig_path: Path, cert_path: Path | None) -> None:
    if not pk8_path.is_file():
        raise ValueError(f"signing key does not exist: {pk8_path}")
    openssl_bin = wifi_adb.openssl()
    raw_key = pk8_path.read_bytes()

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        if raw_key.lstrip().startswith(b"-----BEGIN"):
            pem_key = pk8_path
        else:
            pem_key = tmp_dir / "releasekey.pem"
            conv = subprocess.run(
                [openssl_bin, "pkcs8", "-inform", "DER", "-nocrypt", "-in", str(pk8_path), "-out", str(pem_key)],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if conv.returncode != 0:
                raise RuntimeError(f"openssl pkcs8 conversion failed: {conv.stderr.strip()}")
            if os.name != "nt":
                pem_key.chmod(0o600)

        sign_proc = subprocess.run(
            [openssl_bin, "dgst", "-sha256", "-sign", str(pem_key), "-out", str(sig_path), str(manifest_path)],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if sign_proc.returncode != 0:
            raise RuntimeError(f"openssl dgst -sign failed: {sign_proc.stderr.strip()}")

        sig_size = sig_path.stat().st_size
        if sig_size != RSA2048_SIG_BYTES:
            raise RuntimeError(
                f"expected 256-byte RSA-2048 signature, got {sig_size} bytes (check releasekey.pk8)"
            )

        if cert_path is not None and cert_path.is_file():
            pub_pem = tmp_dir / "releasekey.pub.pem"
            pub_proc = subprocess.run(
                [openssl_bin, "x509", "-in", str(cert_path), "-pubkey", "-noout", "-out", str(pub_pem)],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if pub_proc.returncode != 0:
                raise RuntimeError(f"openssl x509 -pubkey failed: {pub_proc.stderr.strip()}")
            verify_proc = subprocess.run(
                [openssl_bin, "dgst", "-sha256", "-verify", str(pub_pem), "-signature", str(sig_path), str(manifest_path)],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if verify_proc.returncode != 0:
                raise RuntimeError(
                    "releasekey.pk8 signature does not verify against releasekey.x509.pem: "
                    + (verify_proc.stderr.strip() or verify_proc.stdout.strip())
                )


def sign_ota(
    image_path: Path,
    unit_json_path: Path,
    keys_dir: Path,
    out_dir: Path,
    *,
    kernel_release: str | None = None,
    build_id: str | None = None,
) -> tuple[dict, SparseInfo, Path, Path]:
    """Compute sparse/raw hashes, write deterministic manifest.json, and sign manifest.sig."""
    sparse = inspect_sparse_image(image_path)
    resolved_kernel, resolved_build, platform_sha = extract_manifest_metadata(
        image_path,
        unit_json_path,
        keys_dir,
        kernel_release=kernel_release,
        build_id=build_id,
    )

    manifest: dict[str, object] = {
        "build_id": resolved_build,
        "kernel_release": resolved_kernel,
        "raw_sha256": sparse.raw_sha256,
        "raw_size": sparse.raw_size,
        "schema": SCHEMA,
        "sparse_sha256": sparse.sparse_sha256,
    }
    if platform_sha:
        manifest["platform_cert_sha256"] = platform_sha

    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = out_dir / "manifest.json"
    sig_path = out_dir / "manifest.sig"

    manifest_bytes = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8")
    manifest_path.write_bytes(manifest_bytes)

    pk8_path = keys_dir / "releasekey.pk8"
    cert_path = keys_dir / "releasekey.x509.pem"
    _sign_bytes_with_pk8(manifest_path, pk8_path, sig_path, cert_path if cert_path.is_file() else None)

    return manifest, sparse, manifest_path, sig_path


def _check_local_adb_env() -> None:
    if any(os.environ.get(key) for key in ("ADB_SERVER_SOCKET", "ANDROID_ADB_SERVER_ADDRESS")):
        raise ValueError("Use the local ADB server on the enrolled computer")


def adb_run(serial: str, *args: str, timeout: int = 30) -> str:
    _check_local_adb_env()
    done = subprocess.run(
        [str(mirrorctl.executable("adb")), "-s", serial, *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if done.returncode != 0:
        raise RuntimeError(done.stderr.strip() or done.stdout.strip() or f"adb {' '.join(args)} failed")
    return done.stdout.strip()


def adb_shell_rc(serial: str, shell_cmd: str, timeout: int = 60) -> tuple[int, str]:
    """Run a shell command on Android 6.0.1 and recover its exit code reliably."""
    wrapped = f"({shell_cmd}); echo {RC_MARKER}$?"
    out = adb_run(serial, "shell", wrapped, timeout=timeout)
    lines = out.replace("\r\n", "\n").splitlines()
    for idx in range(len(lines) - 1, -1, -1):
        if lines[idx].startswith(RC_MARKER):
            rc = int(lines[idx][len(RC_MARKER):].strip())
            body = "\n".join(lines[:idx]).strip()
            return rc, body
    raise RuntimeError(f"Android shell did not return exit code marker for: {shell_cmd}")


class WifiAdbSession:
    """Context manager yielding an ADB serial over wifi_adb's pinned TLS bridge or an existing --serial."""

    def __init__(
        self,
        *,
        ip: str | None = None,
        serial: str | None = None,
        identity: Path = wifi_adb.IDENTITY,
        seconds: int = 900,
    ):
        if not serial and not ip:
            raise ValueError("Provide either --ip or --serial")
        self.ip = wifi_adb.private_ip(ip) if (ip and not serial) else None
        self.explicit_serial = serial
        self.identity = identity
        self.seconds = seconds
        self._ready = threading.Event()
        self._stop_loop: asyncio.AbstractEventLoop | None = None
        self._stop_event: asyncio.Event | None = None
        self._thread: threading.Thread | None = None
        self._serial: str | None = None
        self._error: BaseException | None = None

    def __enter__(self) -> str:
        if self.explicit_serial:
            return self.explicit_serial

        self._thread = threading.Thread(target=self._run_thread, daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout=25):
            self._signal_stop()
            raise TimeoutError(f"Timed out opening Wi-Fi ADB session to {self.ip}")
        if self._error is not None:
            self._thread.join(timeout=5)
            raise self._error
        assert self._serial is not None
        return self._serial

    def __exit__(self, exc_type, exc, tb) -> None:
        if self.explicit_serial:
            return
        self._signal_stop()
        if self._thread is not None:
            self._thread.join(timeout=10)

    def _signal_stop(self) -> None:
        if self._stop_loop is not None and self._stop_event is not None:
            try:
                self._stop_loop.call_soon_threadsafe(self._stop_event.set)
            except RuntimeError:
                pass

    def _run_thread(self) -> None:
        try:
            asyncio.run(self._bridge_main())
        except BaseException as exc:
            if not self._ready.is_set():
                self._error = exc
                self._ready.set()

    async def _bridge_main(self) -> None:
        assert self.ip is not None
        self._stop_loop = asyncio.get_running_loop()
        self._stop_event = asyncio.Event()
        tls, expected = wifi_adb.credentials(self.identity)
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(self.ip, wifi_adb.PORT, ssl=tls),
            10,
        )
        serial: str | None = None
        local = None
        tasks: list[asyncio.Task] = []
        try:
            if writer.get_extra_info("ssl_object").getpeercert(binary_form=True) != expected:
                raise ValueError("This is not the Mirror enrolled over USB")
            writer.write(b"SDB1" + self.seconds.to_bytes(2, "big"))
            await writer.drain()
            if await asyncio.wait_for(reader.read(1), 10) != b"\x01":
                raise RuntimeError("Session refused; Android must still trust this computer")

            with socket.socket() as listener:
                if os.name == "nt":
                    listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                listener.bind(("127.0.0.1", 0))
                listener.listen(1)
                listener.setblocking(False)
                serial = "127.0.0.1:%d" % listener.getsockname()[1]
                connect_task = asyncio.create_task(asyncio.to_thread(wifi_adb.adb, "connect", serial))
                peer, _ = await asyncio.wait_for(asyncio.get_running_loop().sock_accept(listener), 10)
                incoming, local = await asyncio.open_connection(sock=peer)
                tasks = [
                    asyncio.create_task(wifi_adb.relay(incoming, writer)),
                    asyncio.create_task(wifi_adb.relay(reader, local)),
                ]
                result = await asyncio.shield(connect_task)
                if (
                    result != "connected to " + serial
                    or await asyncio.to_thread(wifi_adb.adb, "-s", serial, "get-state") != "device"
                ):
                    raise RuntimeError("ADB authentication failed; use the enrolled USB computer and key")

            self._serial = serial
            self._ready.set()

            stop_wait = asyncio.create_task(self._stop_event.wait())
            done, pending = await asyncio.wait(
                [*tasks, stop_wait],
                timeout=self.seconds,
                return_when=asyncio.FIRST_COMPLETED,
            )
            for t in pending:
                t.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            for t in done:
                if t is not stop_wait:
                    t.result()
        finally:
            writer.transport.abort()
            if local is not None:
                local.transport.abort()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if serial is not None:
                try:
                    await asyncio.to_thread(wifi_adb.adb, "disconnect", serial)
                except RuntimeError as exc:
                    if str(exc) != f"error: no such device '{serial}'":
                        pass


def _parse_size_token(token: str) -> int:
    match = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)([KMGTP]?)(?:i?B)?", token, re.I)
    if not match:
        raise ValueError(f"cannot parse size token: {token!r}")
    value = float(match.group(1))
    unit = match.group(2).upper()
    scale = {"": 1, "K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4, "P": 1024**5}[unit]
    return int(value * scale)


def parse_df_free_bytes(df_output: str) -> int:
    """Parse free bytes from either `df -k /data` or Android 6 toolbox `df /data`."""
    lines = [line.strip() for line in df_output.splitlines() if line.strip()]
    if len(lines) < 2:
        raise RuntimeError(f"unexpected df output: {df_output!r}")
    header = lines[0].lower()
    row = lines[-1].split()

    # POSIX `df -k`: Filesystem 1K-blocks Used Available Use% Mounted
    if "1k-blocks" in header or "1024-blocks" in header or "available" in header:
        if len(row) < 4:
            raise RuntimeError(f"unexpected df -k row: {lines[-1]!r}")
        return int(row[3]) * 1024

    # Android 6 toolbox `df`: Filesystem Size Used Free Blksize
    if "free" in header and len(row) >= 4:
        return _parse_size_token(row[3])

    raise RuntimeError(f"unrecognized df format: {df_output!r}")


def parse_sha256sum_output(output: str) -> str:
    line = output.strip().splitlines()[0] if output.strip() else ""
    token = line.split()[0].lower() if line.split() else ""
    if not re.fullmatch(r"[0-9a-f]{64}", token):
        raise RuntimeError(f"unexpected sha256sum output: {output!r}")
    return token


def preflight_device(serial: str, manifest: dict, sparse_size: int, stage_dir: str) -> None:
    rc, device_kernel = adb_shell_rc(serial, "uname -r")
    if rc != 0 or not device_kernel:
        raise RuntimeError(f"failed reading device kernel release (rc={rc}): {device_kernel}")
    if device_kernel != manifest["kernel_release"]:
        raise RuntimeError(
            f"kernel release mismatch: device runs {device_kernel!r}, manifest expects {manifest['kernel_release']!r}"
        )

    rc, _ = adb_shell_rc(serial, f"[ -x {shlex.quote(APPLY_BIN)} ]")
    if rc != 0:
        raise RuntimeError(
            f"{APPLY_BIN} is missing or not executable on device; build/install Silvering OTA opt-in first"
        )

    rc, df_out = adb_shell_rc(serial, "df -k /data 2>/dev/null || df /data")
    if rc != 0:
        raise RuntimeError(f"failed checking /data free space: {df_out}")
    free_bytes = parse_df_free_bytes(df_out)
    required_bytes = int(sparse_size * 1.5)
    if free_bytes < required_bytes:
        raise RuntimeError(
            f"insufficient /data free space: have {free_bytes} bytes, need at least {required_bytes} bytes (1.5x system.img)"
        )

    ensure_stage_dir(serial, stage_dir)


def ensure_stage_dir(serial: str, stage_dir: str) -> None:
    """Make stage_dir writable by the ADB shell. It persists in userdata, so once is enough."""
    quoted_dir = shlex.quote(stage_dir)
    rc, out = adb_shell_rc(
        serial,
        f"{{ [ -d {quoted_dir} ] && [ -w {quoted_dir} ] && [ -x {quoted_dir} ]; }} || "
        f"{{ mkdir -p {quoted_dir} && chmod 0700 {quoted_dir}; }}",
    )
    if rc != 0:
        # /data is 0771 system:system on Android 6. adbd limits the USB shell's capability
        # bounding set to SETUID/SETGID, so `su 0` has no CAP_DAC_OVERRIDE or CAP_CHOWN
        # and cannot write there. Create stage_dir as its owner, system (1000), with
        # group shell (2000) so adb push can write; it is never world-accessible.
        # On images without silvering-sessiond a Wi-Fi ADB session has an empty bounding
        # set, so su fails there and this step needs USB once (the `prepare` command).
        su_cmd = (
            f"/system/xbin/su 1000,2000 sh -c "
            f"{shlex.quote(f'mkdir -p {quoted_dir} && chgrp shell {quoted_dir} && chmod 0770 {quoted_dir}')}"
        )
        rc, out = adb_shell_rc(serial, su_cmd)
    if rc != 0:
        raise RuntimeError(
            f"cannot create stage directory {stage_dir}: {out}. Over Wi-Fi an image without "
            f"silvering-sessiond cannot make it: connect USB once and run `wifi_ota.py prepare --serial DEVICE_SERIAL`"
        )


def push_image(serial: str, image_path: Path, remote_path: str) -> None:
    """Push a large file as parallel parts, then join them on the device.

    ADB waits for a reply after every packet, so one stream over a sleepy Wi-Fi link
    moves under 1 MB/s and a full image outlasts the 900 s session. Parallel streams
    were over six times faster on the project's unit. The caller verifies the SHA-256.
    """
    size = image_path.stat().st_size
    if size <= PART_BYTES:
        adb_run(serial, "push", str(image_path), remote_path, timeout=600)
        return
    parts_dir = f"{remote_path}.parts"
    q_parts, q_remote = shlex.quote(parts_dir), shlex.quote(remote_path)
    rc, out = adb_shell_rc(serial, f"rm -rf {q_parts} {q_remote} && mkdir {q_parts}")
    if rc != 0:
        raise RuntimeError(f"cannot prepare {parts_dir}: {out}")
    names = [f"{index:04d}" for index in range((size + PART_BYTES - 1) // PART_BYTES)]

    def push_part(index: int) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            local = Path(tmp) / names[index]
            with image_path.open("rb") as source:
                source.seek(index * PART_BYTES)
                local.write_bytes(source.read(PART_BYTES))
            adb_run(serial, "push", str(local), f"{parts_dir}/{names[index]}", timeout=600)

    try:
        with ThreadPoolExecutor(PARALLEL_PARTS) as pool:
            futures = [pool.submit(push_part, index) for index in range(len(names))]
            try:
                for future in as_completed(futures):
                    future.result()
            except BaseException:
                pool.shutdown(cancel_futures=True)
                raise
        # Remove each part once appended, so joining needs only one spare part of space.
        rc, out = adb_shell_rc(
            serial,
            f"for p in {' '.join(names)}; do cat {q_parts}/$p >> {q_remote} && rm {q_parts}/$p || exit 1; done; "
            f"rmdir {q_parts}",
            timeout=300,
        )
        if rc != 0:
            raise RuntimeError(f"cannot join {parts_dir}: {out}")
    except BaseException:
        try:
            adb_shell_rc(serial, f"rm -rf {q_parts} {q_remote}")
        except Exception:
            pass  # The session may be gone; the next push clears both paths first.
        raise


def _remote_sha256(serial: str, remote_path: str) -> str:
    quoted = shlex.quote(remote_path)
    apply_q = shlex.quote(APPLY_BIN)
    rc, out = adb_shell_rc(
        serial,
        f"{apply_q} --sha256 {quoted} 2>/dev/null || sha256sum {quoted} 2>/dev/null || toybox sha256sum {quoted}",
        timeout=300,
    )
    if rc != 0:
        raise RuntimeError(f"remote sha256 failed for {remote_path}: {out}")
    return parse_sha256sum_output(out)


def read_device_status(serial: str, stage_dir: str = DEFAULT_STAGE_DIR) -> dict[str, object]:
    qdir = shlex.quote(stage_dir)
    rc_pending, _ = adb_shell_rc(serial, f"[ -f {qdir}/pending ]")
    pending = rc_pending == 0

    rc_res, last_result = adb_shell_rc(
        serial,
        f"if [ -f {qdir}/last-result.txt ]; then cat {qdir}/last-result.txt; fi",
    )
    if rc_res != 0:
        last_result = ""

    _, fingerprint = adb_shell_rc(serial, "getprop ro.build.fingerprint")
    _, kernel = adb_shell_rc(serial, "uname -r")
    rc_boot, boot_id = adb_shell_rc(serial, "cat /proc/sys/kernel/random/boot_id")
    boot_id = boot_id.strip() if rc_boot == 0 else ""

    parsed: dict[str, str] = {}
    for line in last_result.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            parsed[k.strip()] = v.strip()

    return {
        "stage_dir": stage_dir,
        "pending": pending,
        "last_result_raw": last_result,
        "last_result": parsed,
        "fingerprint": fingerprint,
        "kernel_release": kernel,
        "boot_id": boot_id,
    }


def _wait_for_reconnect(
    *,
    ip: str | None,
    serial: str | None,
    identity: Path,
    stage_dir: str,
    old_boot_id: str,
    timeout_seconds: int = 480,
) -> dict[str, object]:
    if not old_boot_id or not old_boot_id.strip():
        raise ValueError("old_boot_id must be a non-empty string")
    old_boot_id = old_boot_id.strip()

    deadline = time.monotonic() + timeout_seconds
    # Give the device a moment to begin rebooting before polling.
    time.sleep(8)
    last_err: str = "no response yet"
    while time.monotonic() < deadline:
        try:
            with WifiAdbSession(ip=ip, serial=serial, identity=identity, seconds=120) as active_serial:
                _, booted = adb_shell_rc(active_serial, "getprop sys.boot_completed", timeout=15)
                if booted.strip() != "1":
                    last_err = f"device reachable, waiting for sys.boot_completed=1 (got {booted!r})"
                else:
                    status = read_device_status(active_serial, stage_dir=stage_dir)
                    new_boot_id = str(status.get("boot_id") or "").strip()
                    if not new_boot_id:
                        last_err = "device reachable, waiting for non-empty /proc/sys/kernel/random/boot_id"
                    elif new_boot_id == old_boot_id:
                        last_err = f"device still running pre-reboot boot_id {old_boot_id}"
                    else:
                        return status
        except Exception as exc:
            last_err = str(exc) or type(exc).__name__
        time.sleep(5)
    raise TimeoutError(f"Timed out waiting for device to reconnect after OTA reboot: {last_err}")


def push_ota(
    *,
    ip: str | None,
    serial: str | None,
    image_path: Path,
    unit_json_path: Path,
    keys_dir: Path,
    stage_dir: str = DEFAULT_STAGE_DIR,
    stage_only: bool = False,
    reboot: bool = False,
    kernel_release: str | None = None,
    build_id: str | None = None,
    identity: Path = wifi_adb.IDENTITY,
    reconnect_timeout: int = 480,
) -> dict[str, object]:
    if stage_only and reboot:
        raise ValueError("--stage-only and --reboot are mutually exclusive")
    if reboot and stage_dir != DEFAULT_STAGE_DIR:
        raise ValueError(
            "--reboot requires the default --stage-dir (/data/silvering-ota) "
            "because the boot helper only reads that path"
        )

    with tempfile.TemporaryDirectory() as tmp:
        out_dir = Path(tmp)
        manifest, sparse, manifest_path, sig_path = sign_ota(
            image_path,
            unit_json_path,
            keys_dir,
            out_dir,
            kernel_release=kernel_release,
            build_id=build_id,
        )
        manifest_sha = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
        sig_sha = hashlib.sha256(sig_path.read_bytes()).hexdigest()

        old_boot_id: str | None = None
        with WifiAdbSession(ip=ip, serial=serial, identity=identity) as active_serial:
            qdir = shlex.quote(stage_dir)
            # Disarm and drop an earlier or interrupted push first, so that its files do
            # not count against the free space. A missing or unreadable folder is
            # handled by the preflight.
            adb_shell_rc(
                active_serial,
                f"rm -rf {qdir}/pending {qdir}/pending.tmp {qdir}/system.img {qdir}/system.img.parts",
            )
            preflight_device(active_serial, manifest, sparse.sparse_size, stage_dir)

            # The last result goes too: a leftover "ok" for the same image must never pass
            # for the result of this update.
            rc, out = adb_shell_rc(
                active_serial,
                f"rm -f {qdir}/pending {qdir}/pending.tmp {qdir}/attempts {qdir}/last-result.txt",
            )
            if rc != 0:
                raise RuntimeError(f"failed clearing the previous update's state: {out}")

            push_image(active_serial, image_path, f"{stage_dir}/system.img")
            for local_file, remote_name in ((manifest_path, "manifest.json"), (sig_path, "manifest.sig")):
                adb_run(active_serial, "push", str(local_file), f"{stage_dir}/{remote_name}", timeout=60)

            # Tighten permissions explicitly so Windows `adb push` never leaves
            # staged files world-writable (rejected by silvering-ota-apply).
            rc, out = adb_shell_rc(
                active_serial,
                f"chmod 0600 {qdir}/system.img {qdir}/manifest.json {qdir}/manifest.sig",
            )
            if rc != 0:
                adb_shell_rc(
                    active_serial,
                    f"rm -f {qdir}/system.img {qdir}/manifest.json {qdir}/manifest.sig",
                )
                raise RuntimeError(f"failed tightening staged file permissions: {out}")

            expected_hashes = {
                "system.img": manifest["sparse_sha256"],
                "manifest.json": manifest_sha,
                "manifest.sig": sig_sha,
            }
            for remote_name, expected in expected_hashes.items():
                actual = _remote_sha256(active_serial, f"{stage_dir}/{remote_name}")
                if actual != expected:
                    raise RuntimeError(
                        f"remote SHA-256 mismatch for {remote_name}: expected {expected}, got {actual}"
                    )

            marker_val = shlex.quote(str(manifest["build_id"]))
            rc, out = adb_shell_rc(
                active_serial,
                f"printf '%s\\n' {marker_val} > {qdir}/pending.tmp && sync && mv {qdir}/pending.tmp {qdir}/pending && sync",
            )
            if rc != 0:
                raise RuntimeError(f"failed writing atomic pending marker: {out}")

            if reboot:
                rc_boot, pre_boot_id = adb_shell_rc(
                    active_serial, "cat /proc/sys/kernel/random/boot_id", timeout=15
                )
                pre_boot_id = pre_boot_id.strip()
                if rc_boot != 0 or not pre_boot_id:
                    raise RuntimeError(
                        f"failed reading pre-reboot /proc/sys/kernel/random/boot_id "
                        f"(rc={rc_boot}): {pre_boot_id!r}"
                    )
                old_boot_id = pre_boot_id
                try:
                    adb_run(active_serial, "reboot", timeout=30)
                except RuntimeError:
                    rc_reb, out_reb = adb_shell_rc(
                        active_serial,
                        # The Wi-Fi session serves no reboot: command. This is what adbd itself
                        # does, and the shell user may set it.
                        "setprop sys.powerctl reboot",
                        timeout=15,
                    )
                    if rc_reb != 0:
                        raise RuntimeError(f"failed triggering device reboot (rc={rc_reb}): {out_reb}")

        result: dict[str, object] = {
            "staged": True,
            "stage_dir": stage_dir,
            "manifest": manifest,
        }
        if reboot:
            assert old_boot_id is not None
            post_status = _wait_for_reconnect(
                ip=ip,
                serial=serial,
                identity=identity,
                stage_dir=stage_dir,
                old_boot_id=old_boot_id,
                timeout_seconds=reconnect_timeout,
            )
            last_result = post_status.get("last_result")
            if not isinstance(last_result, dict):
                last_result = {}
            if post_status.get("pending") is not False:
                raise RuntimeError(
                    f"OTA pending marker is still present after reboot in {stage_dir}; update did not run"
                )
            if last_result.get("status") != "ok":
                raise RuntimeError(
                    f"OTA failed on device after reboot: {post_status.get('last_result_raw') or last_result}"
                )
            if last_result.get("raw_sha256") != manifest["raw_sha256"]:
                raise RuntimeError(
                    f"post-reboot last-result.txt raw_sha256 mismatch: expected {manifest['raw_sha256']!r}, "
                    f"got {last_result.get('raw_sha256')!r}"
                )
            if last_result.get("build_id") != manifest["build_id"]:
                raise RuntimeError(
                    f"post-reboot last-result.txt build_id mismatch: expected {manifest['build_id']!r}, "
                    f"got {last_result.get('build_id')!r}"
                )
            result["post_reboot"] = post_status
        return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_sign = sub.add_parser("sign", help="Create and sign manifest.json + manifest.sig for a sparse system.img")
    p_sign.add_argument("--image", type=Path, required=True, help="Path to Android sparse system.img")
    p_sign.add_argument("--unit-json", type=Path, required=True, help="Path to unit.json")
    p_sign.add_argument("--keys-dir", type=Path, required=True, help="Directory holding releasekey.pk8 (and certs)")
    p_sign.add_argument("--out-dir", type=Path, required=True, help="Output directory for manifest.json and manifest.sig")
    p_sign.add_argument("--kernel-release", default=None, help="Explicit kernel_release override")
    p_sign.add_argument("--build-id", default=None, help="Explicit build_id override")

    p_push = sub.add_parser("push", help="Sign, verify, and stage system.img OTA onto a device over Wi-Fi ADB")
    conn_push = p_push.add_mutually_exclusive_group(required=True)
    conn_push.add_argument("--ip", type=wifi_adb.private_ip, help="Private Wi-Fi IPv4 address of the Mirror")
    conn_push.add_argument("--serial", help="Already-connected ADB serial (e.g. 127.0.0.1:5555 or USB serial)")
    p_push.add_argument("--image", type=Path, required=True, help="Path to Android sparse system.img")
    p_push.add_argument("--unit-json", type=Path, required=True, help="Path to unit.json")
    p_push.add_argument("--keys-dir", type=Path, required=True, help="Directory holding releasekey.pk8")
    p_push.add_argument("--stage-dir", default=DEFAULT_STAGE_DIR, help=f"Device stage dir (default: {DEFAULT_STAGE_DIR})")
    p_push.add_argument("--stage-only", action="store_true", help="Stage and arm pending marker without rebooting")
    p_push.add_argument("--reboot", action="store_true", help="Reboot after staging and wait for OTA result")
    p_push.add_argument("--kernel-release", default=None, help="Explicit kernel_release override")
    p_push.add_argument("--build-id", default=None, help="Explicit build_id override")
    p_push.add_argument("--identity", type=Path, default=wifi_adb.IDENTITY, help="Wi-Fi ADB identity directory")

    p_prepare = sub.add_parser("prepare", help="Create the staging folder once over USB, before the first Wi-Fi push")
    p_prepare.add_argument("--serial", required=True, help="USB ADB serial of the Mirror")

    p_status = sub.add_parser("status", help="Read staged/last OTA status from a device")
    conn_status = p_status.add_mutually_exclusive_group(required=True)
    conn_status.add_argument("--ip", type=wifi_adb.private_ip, help="Private Wi-Fi IPv4 address of the Mirror")
    conn_status.add_argument("--serial", help="Already-connected ADB serial")
    p_status.add_argument("--stage-dir", default=DEFAULT_STAGE_DIR, help=f"Device stage dir (default: {DEFAULT_STAGE_DIR})")
    p_status.add_argument("--identity", type=Path, default=wifi_adb.IDENTITY, help="Wi-Fi ADB identity directory")
    p_status.add_argument("--json", action="store_true", dest="as_json", help="Emit status as JSON")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "sign":
            manifest, sparse, manifest_path, sig_path = sign_ota(
                args.image,
                args.unit_json,
                args.keys_dir,
                args.out_dir,
                kernel_release=args.kernel_release,
                build_id=args.build_id,
            )
            print(
                json.dumps(
                    {
                        "manifest": str(manifest_path),
                        "signature": str(sig_path),
                        "sparse_size": sparse.sparse_size,
                        **manifest,
                    },
                    indent=2,
                    sort_keys=True,
                )
            )
            return 0

        if args.command == "prepare":
            ensure_stage_dir(args.serial, DEFAULT_STAGE_DIR)
            print(f"{DEFAULT_STAGE_DIR} is ready for Wi-Fi updates")
            return 0

        if args.command == "push":
            res = push_ota(
                ip=args.ip,
                serial=args.serial,
                image_path=args.image,
                unit_json_path=args.unit_json,
                keys_dir=args.keys_dir,
                stage_dir=args.stage_dir,
                stage_only=args.stage_only,
                reboot=args.reboot,
                kernel_release=args.kernel_release,
                build_id=args.build_id,
                identity=args.identity,
            )
            print(json.dumps(res, indent=2, sort_keys=True))
            post = res.get("post_reboot")
            if isinstance(post, dict):
                status_map = post.get("last_result")
                if isinstance(status_map, dict) and status_map.get("status") != "ok":
                    return 1
            return 0

        if args.command == "status":
            with WifiAdbSession(ip=args.ip, serial=args.serial, identity=args.identity) as active_serial:
                info = read_device_status(active_serial, stage_dir=args.stage_dir)
            if args.as_json:
                print(json.dumps(info, indent=2, sort_keys=True))
            else:
                print(f"fingerprint:    {info['fingerprint']}")
                print(f"kernel_release: {info['kernel_release']}")
                print(f"pending:        {'yes' if info['pending'] else 'no'}")
                raw = info["last_result_raw"]
                print("last-result.txt:")
                print(raw if raw else "  (none)")
            return 0

        return 2
    except KeyboardInterrupt:
        print("Stopped.", file=sys.stderr)
        return 130
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, TimeoutError) as exc:
        print(f"wifi_ota: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
