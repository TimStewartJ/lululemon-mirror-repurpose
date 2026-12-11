"""Private, time-limited Wi-Fi debugging for an enrolled Silvering system."""
from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import ipaddress
import os
from pathlib import Path
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile

import install
import mirrorctl

PROVIDER = 'content://dev.mirror.silvering.debug'
IDENTITY = Path.home() / '.android' / 'silvering-wifi'
PORT = 8792


def private_ip(value: str) -> str:
    address = ipaddress.IPv4Address(value)
    if not any(address in ipaddress.IPv4Network(network)
               for network in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')):
        raise ValueError('Use the private IPv4 address of the Mirror on your Wi-Fi')
    return str(address)


def adb(*args: str) -> str:
    if any(os.environ.get(key) for key in ('ADB_SERVER_SOCKET', 'ANDROID_ADB_SERVER_ADDRESS')):
        raise ValueError('Use the local ADB server on the enrolled computer')
    done = subprocess.run([str(mirrorctl.executable('adb')), *args], capture_output=True,
                          text=True, timeout=15, check=False)
    if done.returncode:
        raise RuntimeError(done.stderr.strip() or 'ADB command failed')
    return done.stdout.strip()


def usb_target(serial: str) -> list[str]:
    if adb('-d', 'get-serialno') != serial:
        raise ValueError('Connect only the intended Silvering unit over authorized USB')
    # Pin this connection, not whichever device might be on the cable later.
    rows = [line.split() for line in adb('devices', '-l').splitlines() if line.split()[:1] == [serial]]
    if len(rows) != 1 or rows[0][1:2] != ['device'] or not re.fullmatch(r'transport_id:\d+', rows[0][-1]):
        raise ValueError('Expected one authorized USB transport; use current platform-tools')
    target = ['-t', rows[0][-1].split(':')[1]]
    if adb('-d', 'get-serialno') != serial:
        raise RuntimeError('USB device changed')
    fingerprint = adb(*target, 'shell', 'getprop', 'ro.build.fingerprint')
    if not re.fullmatch(mirrorctl.SILVERING_FINGERPRINT, fingerprint) or fingerprint.endswith('/test-keys'):
        raise ValueError('Requires privately signed Silvering, not factory firmware or test keys')
    return target


def openssl() -> str:
    path = shutil.which('openssl')
    if path is None and os.name == 'nt':
        git = shutil.which('git')
        if git:
            bundled = Path(git).resolve().parents[1] / 'usr' / 'bin' / 'openssl.exe'
            if bundled.is_file():
                path = str(bundled)
    if not path:
        raise RuntimeError('Enrollment requires OpenSSL (also included with Git for Windows)')
    return path


def prepare(folder: Path) -> str:
    if not folder.exists():
        with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
            draft = Path(tmp) / 'identity'
            draft.mkdir(mode=0o700)
            subprocess.run([openssl(), 'req', '-x509', '-newkey', 'ec', '-pkeyopt',
                            'ec_paramgen_curve:prime256v1', '-nodes', '-days', '10950', '-sha256',
                            '-subj', '/CN=Silvering owner', '-keyout', str(draft / 'private.pem'),
                            '-out', str(draft / 'owner.pem')], check=True, capture_output=True, timeout=15)
            (draft / 'private.pem').chmod(0o600)
            draft.rename(folder)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    tls.load_cert_chain(folder / 'owner.pem', folder / 'private.pem')
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert((folder / 'owner.pem').read_text('ascii'))).hexdigest()


def provider(target: list[str], method: str, *arguments: str) -> str:
    text = adb(*target, 'shell', 'content', 'call', '--uri', PROVIDER, '--method', method, *arguments)
    match = re.fullmatch(r'Result: Bundle\[\{reply=([A-Za-z0-9+/=]+)\}\]', text)
    if not match:
        raise RuntimeError('Silvering did not confirm ' + method + '. Check the system version, USB trust, '
                           'and any previous enrollment. ' + text[:200])
    return match.group(1)


def enroll(target: list[str], folder: Path, key: Path) -> None:
    _, line = install.adb_key_line(key)
    adb_pin = hashlib.sha256(base64.b64decode(line.split()[0])).hexdigest()
    owner = prepare(folder) + '.' + adb_pin
    reply = provider(target, 'enroll', '--arg', owner)
    pem = ssl.DER_cert_to_PEM_cert(base64.b64decode(reply, validate=True))
    ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT).load_verify_locations(cadata=pem)
    pin = folder / 'mirror.pem'
    if pin.exists():
        if pin.read_text('ascii') != pem:
            raise RuntimeError('Device identity changed. Verify the USB device, move the old mirror.pem '
                               'aside and repeat enrollment. No local trust changed.')
    else:
        with pin.open('x', encoding='ascii') as output:
            output.write(pem)
    print('Enrolled. Test connect now and after a cold boot with USB disconnected.')


def credentials(folder: Path) -> tuple[ssl.SSLContext, bytes]:
    pem = (folder / 'mirror.pem').read_text('ascii')
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    tls.minimum_version = ssl.TLSVersion.TLSv1_2
    tls.check_hostname = False  # A pinned certificate, not a DHCP address or public CA.
    tls.load_verify_locations(cadata=pem)
    tls.load_cert_chain(folder / 'owner.pem', folder / 'private.pem')
    return tls, ssl.PEM_cert_to_DER_cert(pem)


async def relay(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    while data := await reader.read(65536):
        writer.write(data)
        await writer.drain()


async def bridge(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, seconds: int) -> None:
    with socket.socket() as listener:
        if os.name == 'nt':
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(('127.0.0.1', 0))
        listener.listen(1)
        listener.setblocking(False)
        serial = '127.0.0.1:%d' % listener.getsockname()[1]
        command = asyncio.create_task(asyncio.to_thread(adb, 'connect', serial))
        tasks = []
        local = None
        try:
            peer, _ = await asyncio.wait_for(asyncio.get_running_loop().sock_accept(listener), 10)
            incoming, local = await asyncio.open_connection(sock=peer)
            tasks = [asyncio.create_task(relay(incoming, writer)), asyncio.create_task(relay(reader, local))]
            result = await asyncio.shield(command)
            if result != 'connected to ' + serial or await asyncio.to_thread(adb, '-s', serial, 'get-state') != 'device':
                raise RuntimeError('ADB authentication failed; use the enrolled USB computer and key')
            print(f'Private session ({seconds}s maximum, Ctrl-C to close). In another terminal:\n'
                  f'  adb -s {serial} shell', flush=True)
            done, _ = await asyncio.wait(tasks, timeout=seconds, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            writer.transport.abort()
            if local:
                local.transport.abort()
            for task in tasks:
                task.cancel()
            await asyncio.gather(command, *tasks, return_exceptions=True)
            # Remove only our own transport; adb otherwise retries a dead port.
            try:
                await asyncio.to_thread(adb, 'disconnect', serial)
            except RuntimeError as e:
                if str(e) != f"error: no such device '{serial}'":
                    raise


async def connect(host: str, seconds: int, folder: Path) -> None:
    if not 5 <= seconds <= 900:
        raise ValueError('Lifetime must be 5 to 900 seconds')
    tls, expected = credentials(folder)
    reader, writer = await asyncio.wait_for(asyncio.open_connection(host, PORT, ssl=tls), 10)
    try:
        if writer.get_extra_info('ssl_object').getpeercert(binary_form=True) != expected:
            raise ValueError('This is not the Mirror enrolled over USB')
        writer.write(b'SDB1' + seconds.to_bytes(2, 'big'))
        await writer.drain()
        if await asyncio.wait_for(reader.read(1), 10) != b'\x01':
            raise RuntimeError('Session refused; Android must still trust this computer')
        await bridge(reader, writer, seconds)
    finally:
        writer.transport.abort()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='operation', required=True)
    for method, usage in [('enroll', 'Enable private debugging for this computer'),
                          ('revoke', 'Remove enrollment and end sessions')]:
        sub = commands.add_parser(method, help=usage + ' (USB; CHANGES THE UNIT)')
        sub.add_argument('--serial', required=True, help='the only connected USB device')
    sub = commands.add_parser('connect', help='Open one encrypted session; Ctrl-C closes it')
    sub.add_argument('ip', type=private_ip, help='private Wi-Fi IPv4 address of this Mirror')
    sub.add_argument('--seconds', type=int, default=900, help='session limit 5..900 (default: 900)')
    args = parser.parse_args()
    try:
        if args.operation == 'connect':
            asyncio.run(connect(args.ip, args.seconds, IDENTITY))
            print('Session ended.')
        elif args.operation == 'enroll':
            enroll(usb_target(args.serial), IDENTITY, install.DEFAULT_ADB_KEY)
        else:
            if provider(usb_target(args.serial), 'revoke') != 'off':
                raise RuntimeError('Revocation not confirmed')
            print('Wi-Fi debugging revoked. Move the old silvering-wifi folder aside before re-enrolling.')
        return 0
    except KeyboardInterrupt:
        print('Stopped.')
        return 130
    except (OSError, ValueError, RuntimeError, install.BuildStop, subprocess.SubprocessError, asyncio.TimeoutError) as e:
        print(f'Wi-Fi debugging: {str(e) or type(e).__name__}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
