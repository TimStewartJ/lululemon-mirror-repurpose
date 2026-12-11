#!/usr/bin/env python
"""Put a unit's files (unit-files.py output) into a Silvering system image.

  stage.py stage UNIT_DIR BUILT_SYSTEM STAGE_SYSTEM
      Copy BUILT_SYSTEM to STAGE_SYSTEM (links kept as links), remove the
      build's kernel modules when the unit replaces them, then put each of the
      unit's files and links in place. Every destination entry is replaced
      itself, never written through, and no path may lead through a link.
  stage.py fs-config UNIT_DIR < DEFAULTS > FS_CONFIG
      Take fs_config's default owners and modes for the staged tree and give
      the unit's files, and its folders the build lacks, the owners and modes
      they have on the unit.
  stage.py build-image IN_DIR IMAGE_INFO OUT_FILE FS_CONFIG
      Make system.img from IN_DIR with that complete owner and mode list.
  stage.py check-commands UNIT_DIR > COMMANDS
  stage.py check-meta UNIT_DIR < DEBUGFS_OUTPUT
      Check that the image gives the unit's files and folders those owners
      and modes.
  stage.py check-signers STAGE_SYSTEM PUBLIC_KEY_DIR PLATFORM_CERT < SIGNERS
      With ApkSigners.java's verified signers of every app in STAGE_SYSTEM,
      refuse an app that does not verify or is signed with one of AOSP's
      public keys, and check that the framework and the security policy
      carry the host's platform key.

Runs in the build container, so it keeps to Python 2.7.
"""
from __future__ import print_function

import base64
import binascii
import hashlib
import json
import os
import posixpath
import re
import shutil
import sys


def fail(message):
    print("stage: " + message, file=sys.stderr)
    sys.exit(1)


def check_rel(rel):
    if (not rel or rel.startswith("/") or posixpath.normpath(rel) != rel
            or ".." in rel.split("/")):
        fail("unsafe path %r" % rel)


def make_parents(stage, rel, create=True):
    current = stage
    for part in rel.split("/")[:-1]:
        current = os.path.join(current, part)
        if os.path.islink(current):
            fail("%s leads through a link" % rel)
        if not os.path.isdir(current):
            if os.path.lexists(current):
                fail("%s needs a folder where the build has a file" % rel)
            if not create:
                return False
            os.mkdir(current)
    return True


def clear(dest):
    if os.path.islink(dest) or os.path.isfile(dest):
        os.remove(dest)
    elif os.path.isdir(dest):
        shutil.rmtree(dest)


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 16), b""):
            digest.update(block)
    return digest.hexdigest()


def load_unit(unit):
    with open(os.path.join(unit, "unit.json")) as f:
        summary = json.load(f)
    if summary.get("schema") != "silvering-unit/2":
        fail("%s/unit.json is not unit-files.py output" % unit)
    return summary


def unit_files(unit, summary):
    """The unit's payload, which must be exactly what unit.json lists."""
    files = os.path.join(unit, "files")
    declared = set(summary.get("meta", {}))
    present = set()
    if not os.path.isdir(files) or os.path.islink(files):
        fail("%s has no files/ folder" % unit)
    for folder, dirs, names in os.walk(files):
        for name in dirs + names:
            path = os.path.join(folder, name)
            if os.path.islink(path):
                fail("unexpected link in the unit's files: %s" % path)
            if name in names and not os.path.isfile(path):
                fail("not a regular file: %s" % path)
        for name in names:
            present.add(os.path.relpath(os.path.join(folder, name), files).replace(os.sep, "/"))
    if present != declared:
        fail("the unit's files do not match unit.json: missing %s, unexpected %s"
             % (sorted(declared - present)[:5], sorted(present - declared)[:5]))
    return files, present


def stage(unit, built, stage_dir):
    summary = load_unit(unit)
    build_prop = os.path.join(built, "build.prop")
    if not os.path.isfile(build_prop):
        fail("%s is not a built /system" % built)
    if summary.get("baseline", {}).get("buildProp") != sha256_file(build_prop):
        fail("unit.json was made against another build; run unit-files.py on this one")
    files, present = unit_files(unit, summary)
    replace_modules = summary.get("modules") == "replace"
    if replace_modules and not any(
            p.startswith("lib/modules/") and p.endswith(".ko") for p in present):
        fail("unit.json replaces the kernel modules but has none")

    if os.path.lexists(stage_dir):
        shutil.rmtree(stage_dir)
    shutil.copytree(built, stage_dir, symlinks=True)
    if replace_modules and make_parents(stage_dir, "lib/modules/x", create=False):
        clear(os.path.join(stage_dir, "lib", "modules"))

    for rel in sorted(present):
        check_rel(rel)
        make_parents(stage_dir, rel)
        dest = os.path.join(stage_dir, rel)
        clear(dest)
        shutil.copyfile(os.path.join(files, *rel.split("/")), dest)
        os.chmod(dest, 0o600)  # the image takes owners and modes from fs_config

    links = summary.get("links", [])
    for rel, target in links:
        check_rel(rel)
        if not target or "\n" in target or "\0" in target:
            fail("bad link target for %s" % rel)
        make_parents(stage_dir, rel)
        dest = os.path.join(stage_dir, rel)
        clear(dest)
        os.symlink(target, dest)
    print("staged %d files and %d links over %s" % (len(present), len(links), built))


def wanted(summary):
    """Owners and modes the image must give, by path under /system."""
    want = dict(summary.get("meta", {}))
    want.update(summary.get("configMeta", {}))
    want.update(summary.get("folderMeta", {}))
    return want


def fs_config(unit):
    want = wanted(load_unit(unit))
    seen = set()
    for line in sys.stdin:
        fields = line.split()
        if len(fields) >= 4 and fields[0].startswith("system/"):
            rel = fields[0][len("system/"):].rstrip("/")
            if rel in want:
                mode, uid, gid = want[rel]
                fields[1:4] = [str(uid), str(gid), "%o" % mode]
                seen.add(rel)
        print(" ".join(fields))
    missing = set(want) - seen
    if missing:
        fail("fs_config did not list %s" % sorted(missing)[:5])


def build_image(in_dir, info, out_file, fs_config_file):
    """build_image.py, but with fs_config set on the image's own properties:
    the global ones it reads from INFO do not carry it over."""
    sys.path.insert(0, os.path.join("build", "tools", "releasetools"))
    import build_image as tool
    props = tool.ImagePropFromGlobalDict(tool.LoadGlobalDict(info), "system")
    props["fs_config"] = fs_config_file
    if not tool.BuildImage(in_dir, props, out_file, in_dir):
        fail("could not build %s from %s" % (out_file, in_dir))


def check_commands(unit):
    """debugfs commands listing the folders that hold the unit's entries."""
    for parent in sorted(set(posixpath.dirname(p) for p in wanted(load_unit(unit)))):
        print('ls -p "/%s"' % parent)


def check_meta(unit):
    """Read `debugfs -f` output of check_commands: `ls -p` prints the full
    mode, which `stat` cuts to its permission bits."""
    want = wanted(load_unit(unit))
    found = {}
    folder = None
    for line in sys.stdin:
        command = re.match(r'debugfs:\s+ls -p\s+"/([^"]*)"', line)
        if command:
            folder = command.group(1)
            continue
        entry = re.match(r"^/(\d+)/(\d+)/(\d+)/(\d+)/([^/]+)/", line)
        if entry and folder is not None:
            rel = posixpath.join(folder, entry.group(5)) if folder else entry.group(5)
            found[rel] = [int(entry.group(2), 8) & 0o7777, int(entry.group(3)), int(entry.group(4))]
    wrong = []
    for rel, meta in sorted(want.items()):
        if found.get(rel) != list(meta):
            wrong.append("%s: want %o %d:%d, image has %s" % (rel, meta[0], meta[1], meta[2],
                                                               found.get(rel, "nothing")))
    if wrong:
        fail("owners or modes differ in the image:\n  " + "\n  ".join(wrong[:20]))
    print("owners and modes of %d unit entries match" % len(want))


def pem_certificate(path):
    with open(path) as f:
        text = f.read()
    match = re.search(r"-----BEGIN CERTIFICATE-----(.+?)-----END CERTIFICATE-----", text, re.S)
    if not match:
        fail("%s holds no certificate" % path)
    return base64.b64decode("".join(match.group(1).split()))


def check_signers(system, public_dir, platform_pem, signers_in):
    """Refuse an image with an app that does not verify or is signed by one of
    AOSP's public keys (PUBLIC_DIR, build/target/product/security), and check
    that the framework and the security policy carry the host's platform key.
    SIGNERS_IN holds ApkSigners.java's verified signers of every app."""
    public = {}
    for name in sorted(os.listdir(public_dir)):
        if name.endswith(".x509.pem"):
            cert = pem_certificate(os.path.join(public_dir, name))
            public[hashlib.sha256(cert).hexdigest()] = (cert, name[:-len(".x509.pem")])
    platform = pem_certificate(platform_pem)
    platform_sha = hashlib.sha256(platform).hexdigest()
    if platform_sha in public:
        fail("the platform key is AOSP's public %s key" % public[platform_sha][1])
    apks = set()
    for folder, dirs, files in os.walk(system):
        for name in files:
            path = os.path.join(folder, name)
            if name.endswith(".apk") and not os.path.islink(path):
                apks.add(os.path.relpath(path, system).replace(os.sep, "/"))
    signers, refused = {}, []
    for line in signers_in:
        rel, _, result = line.rstrip("\r\n").partition("\t")
        if rel.startswith("./"):
            rel = rel[2:]
        if rel in signers or rel not in apks:
            fail("the signer report lists %s %s" % (rel, "twice" if rel in signers else
                                                      "which is not an app of the image"))
        if result.startswith("ERROR ") or not re.match(r"^[0-9a-f]{64}(,[0-9a-f]{64})*$", result):
            refused.append("%s: %s" % (rel, result[len("ERROR "):] if result.startswith("ERROR ") else result))
            signers[rel] = None
            continue
        signers[rel] = set(result.split(","))
    refused.extend("%s: not checked" % rel for rel in sorted(apks - set(signers)))
    signers = dict((rel, certs) for rel, certs in signers.items() if certs is not None)
    for rel in sorted(signers):
        for sha in sorted(signers[rel] & set(public)):
            refused.append("%s: signed with AOSP's public %s key" % (rel, public[sha][1]))
    if refused:
        fail("apps refused:\n  " + "\n  ".join(sorted(refused)))
    if signers.get("framework/framework-res.apk") != set([platform_sha]):
        fail("framework/framework-res.apk is not signed with the host's platform key")
    debug = signers.get("app/SilveringDebug/SilveringDebug.apk")
    if debug is not None and debug != set([platform_sha]):
        fail("SilveringDebug is not signed with the host's platform key")
    # The OTA supervisor updates only a Mirror Home signed exactly as it is
    # (android/ota-updater ApkInspector): as Android 6 verifies them, here.
    home = signers.get("app/MirrorHome/MirrorHome.apk")
    updater = signers.get("app/MirrorUpdater/MirrorUpdater.apk")
    if home is not None and updater is not None and home != updater:
        fail("app/MirrorHome and app/MirrorUpdater are signed with different keys: the OTA supervisor "
             "updates only a Mirror Home signed as it is")
    # PackageManager gives an app the SELinux domain of the seinfo its
    # signer maps to: the platform key must map to "platform".
    import xml.etree.ElementTree as ElementTree
    policy = os.path.join(system, "etc", "security", "mac_permissions.xml")
    if not os.path.isfile(policy):
        fail("no etc/security/mac_permissions.xml")
    try:
        root = ElementTree.parse(policy).getroot()
    except ElementTree.ParseError as error:
        fail("mac_permissions.xml: %s" % error)
    # A signer's certificates are its signature attribute and its <cert>
    # children; its own <seinfo> applies to every app signed by exactly those
    # (a <package>'s applies to that package only).
    rules, named = [], set()
    for signer in root.findall("signer"):
        certs = set(c.get("signature").lower() for c in [signer] + signer.findall("cert")
                    if c.get("signature"))
        rules.append((certs, set(s.get("value") for s in signer.findall("seinfo"))))
    for element in root.iter():
        if element.get("signature"):
            named.add(element.get("signature").lower())
    platform_hex = binascii.hexlify(platform).decode("ascii")
    if not any(certs == set([platform_hex]) and "platform" in seinfo for certs, seinfo in rules):
        fail("mac_permissions.xml does not map the host's platform key to seinfo platform")
    stale = sorted(name for cert, name in public.values()
                   if binascii.hexlify(cert).decode("ascii") in named)
    if stale:
        fail("mac_permissions.xml names AOSP's public keys: %s" % ", ".join(stale))
    print("verified signers of %d apps: none is an AOSP public key; framework and policy "
          "carry the platform key %s" % (len(apks), platform_sha[:16]))


def main():
    args = sys.argv[1:]
    if len(args) == 4 and args[0] == "stage":
        stage(*args[1:])
    elif len(args) == 2 and args[0] == "fs-config":
        fs_config(args[1])
    elif len(args) == 5 and args[0] == "build-image":
        build_image(*args[1:])
    elif len(args) == 2 and args[0] == "check-commands":
        check_commands(args[1])
    elif len(args) == 2 and args[0] == "check-meta":
        check_meta(args[1])
    elif len(args) == 4 and args[0] == "check-signers":
        check_signers(*(args[1:] + [sys.stdin]))
    else:
        fail(__doc__.split("\n\n")[1])


if __name__ == "__main__":
    main()
