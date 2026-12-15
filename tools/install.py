#!/usr/bin/env python3
"""The Silvering installer: the steps of silvering/FIRST-FLASH.md as commands.

Stages arrive one at a time; each says whether it reads or changes the unit.

    thermal   reads only: whether the kernel guards the chip against heat by
              itself, since Silvering has no thermal-engine (FIRST-FLASH,
              "Thermal protection"). Over Wi-Fi through Mirror Home
              (``--mirror CONFIG``) it checks the driver and its device tree;
              the kernel log can only be read over USB (``--serial``).
    copy      reads only: over Wi-Fi through Mirror Home (``--mirror
              CONFIG``, straight to the unit: no proxy, no redirect), the
              board's own files for the build (guide stage 4): the boot image's
              ramdisk (``ramdisk.tar``), then /system (``system.tar``), into a
              folder outside any git checkout (refused while GIT_DIR or
              GIT_WORK_TREE is set) (``--to FOLDER``); on Linux and macOS the
              folder and every file are private to their owner from the first
              byte. Each copy must be whole and as Mirror Home writes one: a tar
              stream ending with MIRROR-FILES.json and exactly two empty
              blocks, each name once and safe to unpack, every folder before
              what it holds, each skipped path plain, under the root and listed
              once, nothing at or under a skipped path but a file read in part,
              and exactly the files,
              folders, links and bytes that file counts. The ramdisk's copy must
              hold file_contexts in full as a regular file; /system's must pass
              silvering/unit-files.py's check of the transfer report (every
              kernel module read) and hold at least one module. Each file is
              hashed as it arrives and again from disk. Only when both are
              whole are they put in place and listed in SHA256SUMS (for
              ``sha256sum -c`` on the build host); until then an earlier pair
              and its SHA256SUMS stay, and while the new pair replaces them
              there is no SHA256SUMS.
    build     changes no unit: on the build host over SSH (``--host HOST``),
              an image from the unit's copies (``--unit FOLDER``, the folder
              `copy` wrote, checked against its SHA256SUMS again) and the apps
              (guide stage 6). The board profile is the one naming the kernel
              the copy's own Wi-Fi module was built for. The supervisor must
              match the local OTA bootstrap secret (``--bootstrap-file FILE``)
              before the build host is contacted. The build host's
              checkout must be at this checkout's commit with silvering/ as
              committed. Only files the build host lacks are sent (scp), into
              the unit's private folder there; each must arrive with this
              computer's sha256 before it replaces the one there, under the
              build's lock. Without ``--approved`` it builds a test image (every
              unread file allowed; never to be written) and saves its list of
              unread files as unread-proposed.txt; with ``--approved LIST``, the
              image to write, which must lack exactly the files LIST names.
    userdata  changes no unit: on the build host over SSH, userdata.img for
              the unit's userdata partition (``--size``, as ``plan`` printed
              it) holding this computer's ADB key (``--key``, default
              ~/.android/adbkey.pub), so that Silvering trusts this computer
              from its first boot (guide stage 9). The build host finds the
              image folder holding the images folder's system.img by its
              sha256 (hashed again) and labels the new file system with the
              file_contexts `build` left there; under the build's lock it runs
              silvering/userdata.sh from a new work tree of this computer's
              commit. The image and its sha256 are fetched into the images
              folder only once both check out: the hash the build host
              printed, a whole ext4 file system exactly the size the
              partition takes less its 16 KiB encryption footer, and in it
              exactly what userdata.sh writes: this key and the USB setting,
              with the owners, modes and SELinux labels the board gives them.
              Nothing replaces a userdata.img already there. The build host's
              copy is removed.
    plan      reads only: the fastboot client's version, a folder holding
              only system.img, userdata.img and their sha256 files (each image
              hashed, walked chunk by chunk and checked to be ext4), and, with
              the unit in fastboot, the partitions' sizes. Prints the only
              writes the installer ever makes: system, then userdata. Never
              restarts the unit and never sends it anything but getvar (in
              fastboot) or ``uname -r`` and ``getprop ro.board.platform`` (in
              Android).
              The board profile gate: the kernel system.img was made for is
              the release its Wi-Fi module's vermagic begins with
              (/system/lib/modules/wlan.ko, the module Silvering loads). It must
              be a profile's kernel, a profile seen by this project
              (``observed``) with an accepted image (``install``) whose
              ``match.moduleMachine`` is the module's ELF machine; for an
              observed profile without an image, only its first flash, with
              ``--first-flash PROFILE``. A board without a profile gets a
              hardware report (tools/identify.py), not a flash. The unit must
              run that kernel on the profile's platform: read over ADB while it
              runs Android and kept in the unit's journal on this computer
              (named by a hash of the serial), since in fastboot neither can be
              read. The journal first records that a reading begins, then what
              it found; only the latest reading counts, so one that could not
              be completed or kept leaves the unit unknown. In fastboot the plan
              is never ready without a whole latest reading.
    flash     CHANGES THE UNIT: the plan again, which must answer ready with
              this unit the only one fastboot lists; then, without asking, the
              plan's two writes one
              at a time from private copies of the checked images (hashed and
              read back) and a restart once both are written. Ctrl-C stops it
              before its next step, never during a write. The unit's journal
              (one per unit on this computer) records every command and answer,
              and each run replays it to know what earlier runs left.
    verify    reads only: after the first boot, the unit's /system over ADB
              against system.img, entry by entry: inode, type and mode, owner,
              links, size, modification time, symlink target and SELinux label,
              and each regular file's sha1, hashed on the unit (sha1sum) so that
              only digests cross the cable. The board's boot image keeps
              ro.debuggable=0 and its own SELinux policy, so adb's shell can read
              neither the partition itself nor the files that policy keeps from
              it; those, and file capabilities (no tool on the unit prints them),
              are listed as not read. Every answer must account for the same
              names, and the kernel log must show no ext4 error for /system's
              device. A read that fails because the file system is damaged is a
              difference, one that fails for another reason concludes nothing,
              and a difference counts only if a second reading of both sides
              rests on the same evidence.
    owner     CHANGES THE UNIT: over USB ADB (guide stage 12), makes the OTA
              supervisor the device owner (`dpm set-device-owner`), then gives
              Mirror Home ACCESS_FINE_LOCATION (`pm grant`), sending each only
              when the unit's own state shows it still to do. Android 6's
              adbd gives no exit status, so each counts only once a new
              `dumpsys` reading shows it done. ``--check`` only reads.
    storage   reads only: how the board's boot image mounts system and
              userdata (guide stages 3 and 8). Over USB (``--serial``) the
              fstab init's ``mount_all`` names, found by following
              ``import`` from /init.rc as init does (each rc file split by a
              port of Android 6 init's tokenizer, so quotes, escapes and line
              continuations read as init reads them; a service's
              ``onrestart`` command counts; only ${ro.hardware} and
              ${ro.zygote} expanded, being set before init reads its rc
              files; plain names of ramdisk files only, none a link; every
              answer must end with its exit status), which must also be the
              one vold reads, /fstab.<ro.hardware> (/fstab.qcom), named by a
              single ``mount_all`` run ``on fs`` (before init loads /system's
              build.prop, which could set ro.vold.forceencryption). An rc
              ``mount`` (other than a remount) must name a plain absolute
              target, no link for a block device, and a device path without
              `.`, `..` or `//`; at /system or /data it may mount only the
              device the fstab names there (at /system read-only), or at
              /data a tmpfs (CAF's charger and factory test modes do these),
              and never bind a folder there. The fstab is split and its flags
              matched by prefix as Android 6's fs_mgr does: /system ext4,
              ``ro`` and ``wait``; /data ext4 with ``encryptable=footer``; no
              other flag but wait, notrim and defaults (and check on /data);
              on no other line verify, forceencrypt, fileencryption, length or
              formattable unless it names another partition by its by-name
              path (AOSP's /cache is formattable); one
              line for each mount point (as the kernel resolves it from /) or
              partition, naming the system or userdata partition; no relative
              mount point, no device path with `.`, `..` or `//`, no control
              characters.
              Over both, ro.vold.forceencryption empty or 0, ro.crypto.state
              ``unencrypted``, and /proc/mounts mounting each once from that
              partition (no dm- device) as ext4, /system read-only. Over
              Wi-Fi (``--mirror``) only the properties and the mounts Mirror
              Home lists (block devices only): the fstab and the rc files an
              app may not read, so its best answer is incomplete.
    final     reads only: the checks before the cable comes out (guide stage
              13). It reads the unit's boot id, asks the person to power the
              unit off and on, and waits for another (a new boot; it cannot
              tell a power cycle from a restart). Then, within five minutes:
              over USB the boot completed; over Wi-Fi with the paired client
              (``--mirror CONFIG``) Mirror Home answers from that same boot
              (its bootId), is the HOME app and in front, and reports Wi-Fi;
              and the OTA supervisor answers its signed status over Wi-Fi as
              device owner, on firmware it supports, with no failed update and
              the same Mirror Home and fingerprint. Last, with a film playing
              (Mirror Home's ambient video), it reads every thermal zone every
              ten seconds for ten minutes (over USB, or through Mirror Home's
              inventory without a cable) and stops at once when a zone passes
              90 C or a reading cannot be taken twice running (each reading
              has eight seconds). The film is checked every minute; one that
              rendered less than half the frames of a minute makes the answer
              review. Sleep and wake,
              audio and an OTA update with a rollback stay by hand.
    pair      CHANGES THE UNIT: guide stage 12 after `owner`, Silvering only
              (mirrorctl's firmware check). Through an ADB forward, where
              Mirror Home sees it on its own loopback, it pairs this computer
              with the six-digit code a person reads off the glass (the
              installer never reads the code itself), then, when Mirror Home
              reports no Wi-Fi, gives it the network (the password only ever
              at a prompt) and waits for an address. Over that address Mirror
              Home must answer the paired client from the boot ADB reads. Then
              it provisions the OTA supervisor (otactl's provision, over USB)
              unless it already holds a token, and the supervisor's signed
              status over the network must name a device owner, supported
              firmware and ADB's fingerprint. Last it opens a pairing code for
              the person's browser and prints it with the address. Each change
              is made only when a reading shows it still to do; a secrets file
              the unit no longer accepts is kept beside the new one.

The thermal stage passes when the kernel's msm_thermal driver is enabled; the
device tree's limits and the driver's kernel lines are noted when they can be
read, and a node that is read must hold credible limits. The storage stage
passes on what Android mounted and reports when the boot image's fstab cannot
be read (a factory user build keeps it from adb's shell).

Exit codes: 1 the unit could not be read (for flash: this run could not use the
unit's journal, or another flash stage holds the unit; it sent the unit
nothing), 3 Stop (the gate fails; for flash, nothing is written and the unit's
journal records no unfinished write), 4 incomplete (what was read passes; the
rest must be read over USB, or for the plan, the unit is not in fastboot or
userdata.img is not built yet), 5 review (all automatic checks pass; a person
judges the kernel lines shown), 6 a partition may hold part of an image, or
only system is written (keep the unit in fastboot and run flash again), 7 both
partitions written but the restart was not seen (check the cable and
`fastboot devices` before any power action), 8 written and restarting, but the
journal could not be completed. 0 is the plan's ``ready``, the flash done and
every entry verified, and is kept for a thermal pass once the kernel's own
messages are known.

For verify: 0 every entry of system.img is on the unit as written and was read
in full; 5 review: no difference, but adb's shell could not read some entries
in full (listed); 3 Stop: /system differs from system.img in two readings
(restart into fastboot and run flash again); 4 incomplete: no unit runs
Android with ADB authorized; 1 nothing concluded: system.img could not be
used, the unit's answers could not be read, or two readings disagreed.

For owner: 0 the supervisor is the device owner and Mirror Home holds the
permission, read back from the unit; 3 Stop: Android refused the device owner
or the permission, names another device owner, or lacks one of the apps (do not
reset the unit to force it); 4 incomplete: no unit runs Android with ADB
authorized, or with ``--check`` something is still to do; 1 an answer could not
be read (run it again: it sends nothing already done).

For storage: 0 every check passed over USB; 3 Stop: any check failed, or over
USB the fstab could not be read; 4 incomplete: over Wi-Fi everything Mirror
Home can read passed (the fstab is left to USB), or no unit runs Android with
ADB authorized; 1 the unit could not be read (run it again).

For final: 0 every check passed; 3 Stop: keep the cable in (Mirror Home, Wi-Fi,
the paired client, ADB or the supervisor did not come back as they should), or
for heat, power the unit off now; 4 incomplete: something was not checked (no
unit over USB, no new boot seen, no film playing, ``--no-restart`` or
``--minutes 0``); 5 review: heat watched without a film, or the film stopped
during the watch; 1 the unit could not be read before the restart.

For pair: 0 paired, on Wi-Fi, provisioned and answering over Wi-Fi, each read
back; 3 Stop: not Silvering, Mirror Home has no room for another client, the
address answers as another unit, the supervisor is not the device owner, holds
a token this computer lacks or does not answer as it should, or a secrets file
cannot be used; 4 incomplete: no unit over USB, no or a wrong pairing code, no
Wi-Fi address yet, the address cannot be reached, or with ``--check``
something is still to do; 5 review: done at ``--address``, Wi-Fi unchecked; 1
an answer could not be read (run it again: it repeats nothing done).

For copy: 0 both copies whole and listed in SHA256SUMS; 1 run again: Mirror
Home could not be reached or refused, a copy was cut off or is not as Mirror
Home writes one, a file the build needs was read only in part, the file on
disk differs from what arrived, or the folder cannot be used (an earlier pair
stays listed in SHA256SUMS, or there is no SHA256SUMS); 3 Stop: a copy is
whole but the build cannot use it (file_contexts or a kernel module cannot be
read, or /system holds no module).

For build: 0 the image is built (its folder and sha256 named); 1 run again: the
build host could not be reached, another build was running, a file did not
arrive whole, or the copies differ from their SHA256SUMS (copy again); 3 Stop:
no board profile names the copy's kernel, an app or the list cannot be used, the
build host's checkout or sources are not as stage 5 leaves them, or the build
failed or refused (its log is named).

For userdata: 0 userdata.img and its sha256 are in the images folder; 1 run
again: the build host could not be reached, a build was running, or the image
did not arrive whole; 3 Stop: the size, the key or the images folder cannot be
used (it holds no checked system.img, or a userdata.img already), no image
folder on the build host holds that system.img with its file_contexts, the
build host's checkout lacks this commit, or userdata.sh failed or made an
image other than this computer's would.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import codecs
import datetime
import hashlib
import http.client
import importlib.util
import json
import math
import os
import pathlib
import posixpath
import re
import shlex
import shutil
import signal
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import zipfile
import zlib
from typing import Callable

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import identify  # noqa: E402
import ext4image  # noqa: E402

THERMAL_NODE = "qcom,msm-thermal"
DEVICE_TREES = ("/proc/device-tree", "/sys/firmware/devicetree/base")
KERNEL_LOG = re.compile(r"msm[_-]thermal|tsens", re.IGNORECASE)
KERNEL_LOG_FAILURE = re.compile(
    r"fail|error|\berr\b|invalid|unable|could ?not|cannot|can't|not regist|disabl|interrupt[ _]mode",
    re.IGNORECASE)
IDENTIFYING = re.compile(r"serial|androidboot|\bmac\b|mac[_-]?addr|imei|meid|ssid|bdaddr|uuid|android_id",
                         re.IGNORECASE)
# Properties the runbook asks to note, as 32-bit cells.
NOTED_PROPERTIES = (
    "qcom,therm-reset-temp", "qcom,limit-temp", "qcom,temp-hysteresis", "qcom,freq-step",
    "qcom,freq-control-mask", "qcom,core-limit-temp", "qcom,core-temp-hysteresis",
    "qcom,core-control-mask", "qcom,hotplug-temp", "qcom,hotplug-temp-hysteresis",
    "qcom,sensor-id", "qcom,poll-ms",
)
# Only these are read from the driver's node (as Mirror Home does), so nothing else a board's
# device tree holds, such as addresses, ends up in a report.
KNOWN_PROPERTIES = ("compatible", "status") + NOTED_PROPERTIES
# Names the unit lists that are read further; anything else is never put in a command.
SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9,._#@+-]{0,127}")
SAFE_NODE_PATH = re.compile(r"(?:soc/)?(?=qcom,msm-thermal)[A-Za-z0-9][A-Za-z0-9,._#@+-]{0,127}")
# Degrees Celsius a setting must lie in to be credited: a value outside could never
# act (60000) or would act all the time; either way it is no evidence of protection.
RESET_RANGE = (80, 130)
LIMIT_RANGE = (50, 110)
FREQ_STEP_RANGE = (1, 20)
POLL_MS_RANGE = (10, 1000)
# What the CAF msm_thermal probe reads before anything else; any one missing and it gives up.
PROBE_INPUTS = ("qcom,sensor-id", "qcom,poll-ms", "qcom,limit-temp", "qcom,temp-hysteresis", "qcom,freq-step")
MAX_CPUS = 32

# What the gate rests on: anything unreadable here is a Stop; an unreadable zone is only noted.
GATE_PATHS = DEVICE_TREES + ("/sys/module/msm_thermal", "/sys/devices/system/cpu/possible")

STOP, INCOMPLETE, REVIEW = "stop", "incomplete", "review"
EXIT_CODES = {STOP: 3, INCOMPLETE: 4, REVIEW: 5}


def cells(hex_value: str) -> list[int] | None:
    """Big-endian 32-bit cells of a device-tree property, or None if it is not a whole number of them."""
    if not isinstance(hex_value, str) or not re.fullmatch(r"(?:[0-9a-f]{8})+", hex_value):
        return None
    return [int(hex_value[i:i + 8], 16) for i in range(0, len(hex_value), 8)]


def strings(hex_value: str) -> list[str] | None:
    """A device-tree string list (NUL-separated), or None if it is not one."""
    if not isinstance(hex_value, str) or not re.fullmatch(r"(?:[0-9a-f]{2})+", hex_value):
        return None
    raw = bytes.fromhex(hex_value)
    if not raw.endswith(b"\0"):
        return None
    try:
        return raw[:-1].decode("ascii").split("\0")
    except UnicodeDecodeError:
        return None


def parse_cpu_list(text: str | None) -> set[int] | None:
    """CPUs in a kernel list such as ``0-3`` or ``0,2-3``; None if any part of it is not valid."""
    if not isinstance(text, str) or not re.fullmatch(r"\d+(?:-\d+)?(?:,\d+(?:-\d+)?)*", text.strip()):
        return None
    cpus = set()
    for part in text.strip().split(","):
        first, _, last = part.partition("-")
        first_cpu, last_cpu = int(first), int(last or first)
        if first_cpu > last_cpu or last_cpu >= MAX_CPUS:
            return None
        cpus.update(range(first_cpu, last_cpu + 1))
    return cpus


def in_range(value: int | None, limits: tuple[int, int]) -> bool:
    return value is not None and limits[0] <= value <= limits[1]


def redact(line: str) -> str:
    """Text with anything shaped like a hardware address or a long identifier hidden.

    Boundaries are any character that is not a hex digit (``_`` included), not word boundaries.
    """
    line = re.sub(r"(?<![0-9a-fA-F])[0-9a-fA-F]{2}(?:[:-][0-9a-fA-F]{2}){5}(?![0-9a-fA-F])", "<hidden>", line)
    line = re.sub(r"(?<![0-9a-fA-F])[0-9a-fA-F]{4}\.[0-9a-fA-F]{4}\.[0-9a-fA-F]{4}(?![0-9a-fA-F])", "<hidden>",
                  line)
    return re.sub(r"(?<![0-9a-fA-F])(?:0[xX])?[0-9a-fA-F]{12,}(?![0-9a-fA-F])", "<hidden>", line)


def safe(value) -> str:
    """Text from the unit as it may be shown: redacted, short, and withheld if it names an identifier."""
    if value is None:
        return "none"
    text = " ".join(str(value).split())
    if IDENTIFYING.search(text):
        return "<left out: it may identify the unit>"
    return redact(text)[:200]


def plain_text(text: str) -> bool:
    """Text that names nothing: no identifier word, and nothing the address redactor would hide."""
    return not IDENTIFYING.search(text) and redact(text) == text


def showable_name(name) -> bool:
    return isinstance(name, str) and bool(SAFE_NODE_PATH.fullmatch(name)) and plain_text(name)


def label(name) -> str:
    return name if showable_name(name) else "<a node whose name is not shown>"


def showable_property(key: str, value) -> bool:
    """A property as it may be exported: one 32-bit cell, or a short string list that names nothing."""
    if not isinstance(value, str):
        return False
    if key in ("compatible", "status"):
        decoded = strings(value)
        return (decoded is not None and len(value) <= 2 * 256
                and all(re.fullmatch(r"[A-Za-z0-9,._-]{1,64}", entry) and plain_text(entry)
                        for entry in decoded))
    return bool(re.fullmatch(r"[0-9a-f]{8}", value))


def as_dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def as_list(value) -> list:
    return value if isinstance(value, list) else []


def exported(thermal: dict | None) -> dict | None:
    """The thermal section as it may leave this computer: only the fields the gate reads, text redacted."""
    if not isinstance(thermal, dict):
        return None

    def text(value):
        return safe(value) if isinstance(value, str) else None

    nodes = {}
    extra = []
    for name, node in as_dict(thermal.get("deviceTreeNodes")).items():
        if not showable_name(name) or not isinstance(node, dict):
            extra.append({"path": "<a node whose name is not shown>", "reason": "left out of the report"})
            continue
        properties = node.get("properties") if isinstance(node.get("properties"), dict) else {}
        kept = {key: properties[key] for key in KNOWN_PROPERTIES
                if key in properties and showable_property(key, properties[key])}
        extra += [{"path": f"{name}/{key}", "reason": "value not valid; left out of the report"}
                  for key in KNOWN_PROPERTIES if key in properties and key not in kept]
        nodes[name] = {"properties": kept, "listed": node.get("listed") is True}
    parameters = thermal.get("msmThermalParameters")
    return {
        "schema": thermal.get("schema") if thermal.get("schema") == "mirror-thermal/1" else None,
        "cpusPossible": text(thermal.get("cpusPossible")),
        "deviceTreeListed": thermal.get("deviceTreeListed") is True,
        "msmThermalParameters": None if not isinstance(parameters, dict)
        else {"enabled": text(parameters["enabled"])} if "enabled" in parameters else {},
        "deviceTreeNodes": nodes,
        "zones": [{"name": text(zone.get("name")), "type": text(zone.get("type")), "temp": text(zone.get("temp")),
                   "mode": text(zone.get("mode")),
                   "trips": [{"index": trip.get("index") if isinstance(trip.get("index"), int) else None,
                              "type": text(trip.get("type")), "temp": text(trip.get("temp"))}
                             for trip in as_list(zone.get("trips")) if isinstance(trip, dict)]}
                  for zone in as_list(thermal.get("zones")) if isinstance(zone, dict)],
        "unreadable": [{"path": text(entry.get("path")), "reason": text(entry.get("reason"))}
                       for entry in as_list(thermal.get("unreadable")) if isinstance(entry, dict)] + extra,
    }


def driver_nodes(nodes: dict, stops: list[str]) -> dict:
    """The nodes the msm_thermal driver binds to: compatible with it and not disabled."""
    bound = {}
    for name, node in nodes.items():
        properties = node.get("properties", {})
        if "compatible" not in properties:
            stops.append(f"{label(name)} has no readable compatible property, so it cannot be told whose it is")
            continue
        compatible = strings(properties["compatible"])
        if compatible is None:
            stops.append(f"{label(name)}'s compatible is not a string list")
            continue
        status = strings(properties["status"]) if "status" in properties else ["okay"]
        if status is None or len(status) != 1:
            stops.append(f"{label(name)}'s status is not one string")
            continue
        # The kernel compares compatible strings without regard to case.
        if THERMAL_NODE in [entry.lower() for entry in compatible] and status[0] in ("okay", "ok"):
            bound[name] = node
    return bound


def evaluate_thermal(thermal: dict | None, kernel_log: list[str] | None) -> dict:
    """The gate's verdict from a ``mirror-thermal/1`` section and, if read, the kernel's log lines.

    ``kernel_log`` None means the log was not read (over Wi-Fi): the verdict is
    then ``incomplete`` at best. An empty list means it was read and said
    nothing about the driver, which is a Stop.
    """
    stops: list[str] = []
    unresolved: list[str] = []
    notes: list[str] = []
    noted: dict[str, int] = {}
    review: list[str] = []
    if not isinstance(thermal, dict):
        thermal = None
    if not thermal or thermal.get("schema") != "mirror-thermal/1":
        return {"verdict": STOP, "stops": ["The unit gave no thermal report (Mirror Home 2.3.0-dev.30 or later "
                                           "reports it)"], "unresolved": [], "notes": [], "values": {},
                "kernelLines": []}

    listed = thermal.get("deviceTreeListed") is True
    if not listed:
        notes.append(f"The device tree could not be listed; {THERMAL_NODE} settings were not read")
    candidates = {}
    records = thermal.get("deviceTreeNodes")
    if not isinstance(records, dict):
        stops.append("The report's device-tree nodes are not valid")
        records = {}
    for name, node in records.items():
        if not isinstance(name, str) or not name.rsplit("/", 1)[-1].startswith(THERMAL_NODE):
            continue
        if not isinstance(node, dict) or not isinstance(node.get("properties"), dict):
            stops.append(f"{label(name)} has no readable record, so it cannot be told whose it is")
            continue
        if node.get("listed") is not True and not node["properties"] and not any(
                isinstance(entry, dict) and isinstance(entry.get("path"), str)
                and any(entry["path"].startswith(f"{root}/{name}/") for root in DEVICE_TREES)
                and "not valid" in str(entry.get("reason", ""))
                for entry in as_list(thermal.get("unreadable"))):
            # Wholly unreadable: no evidence either way. A property read but not valid is evidence.
            notes.append(f"{label(name)} could not be read")
            continue
        candidates[name] = node
    # A node that could not be listed is recorded as such; that one entry is what "listed" already says.
    unlisted_folders = {f"{root}/{name}" for name, node in candidates.items() if node.get("listed") is not True
                        for root in DEVICE_TREES}

    entries = thermal.get("unreadable")
    if not isinstance(entries, list):
        stops.append("The report's list of unreadable paths is not valid")
        entries = []
    for entry in entries:
        if not isinstance(entry, dict):
            stops.append("The report's list of unreadable paths is not valid")
            continue
        path = entry.get("path") if isinstance(entry.get("path"), str) else ""
        reason = entry.get("reason") if isinstance(entry.get("reason"), str) else ""
        if path in DEVICE_TREES and not listed:
            continue
        if path in unlisted_folders:
            continue
        # Absent evidence is no Stop: a tree folder outside any node read, or the CPU list, which only a node's
        # mask is checked against (and is a Stop there). A thermal node left out of a listing is evidence.
        if path.startswith(DEVICE_TREES) and "node" not in reason and not any(
                path.startswith(f"{root}/{name}") for name in candidates for root in DEVICE_TREES):
            notes.append(f"{safe(path)} could not be read")
            continue
        if path == "/sys/devices/system/cpu/possible":
            continue
        if not path or path.startswith(GATE_PATHS):
            stops.append(f"{safe(path) if path else 'A path'} could not be read: {safe(reason)}")

    enabled = as_dict(thermal.get("msmThermalParameters")).get("enabled")
    if enabled != "Y":
        stops.append(f"msm_thermal's 'enabled' is {safe(enabled)}, not Y")

    nodes = candidates
    bound = driver_nodes(nodes, stops)
    if not bound and nodes:
        stops.append(f"No {THERMAL_NODE} node read is the driver's and enabled: found "
                     f"{sorted(map(label, nodes))}")
    elif not bound:
        # The driver is on (enabled is Y); its device-tree settings are noted when they can be read, and their
        # absence is no reason to refuse.
        notes.append(f"No {THERMAL_NODE} node was read; relying on msm_thermal being enabled")
    elif len(bound) != 1:
        stops.append(f"Expected one enabled device-tree node compatible with {THERMAL_NODE}, found "
                     f"{sorted(map(label, bound))} among {sorted(map(label, nodes))}")
    else:
        credited, node = next(iter(bound.items()))
        if not showable_name(credited):
            stops.append("The node the gate would rely on has a name that cannot be shown; check its binding "
                         "by hand at the unit")
        properties = node.get("properties", {})
        if node.get("listed") is not True:
            notes.append(f"{label(credited)} could not be listed: a property it holds may have been missed")
        for name in NOTED_PROPERTIES:
            if name in properties:
                values = cells(properties[name])
                if values is None or len(values) != 1:
                    stops.append(f"{name} is not one 32-bit cell")
                else:
                    noted[name] = values[0]
        reset = noted.get("qcom,therm-reset-temp")
        limit = noted.get("qcom,limit-temp")
        step = noted.get("qcom,freq-step")
        mask = noted.get("qcom,freq-control-mask", 0)
        poll = noted.get("qcom,poll-ms")
        cpus = parse_cpu_list(thermal.get("cpusPossible"))
        if cpus is None:
            stops.append("Which CPUs exist could not be read, or the list is not valid")
            cpus = set()
        uncovered = sorted(cpu for cpu in cpus if not mask >> cpu & 1)
        # The driver checks the temperature for both the reset and the throttling every poll-ms.
        polls = in_range(poll, POLL_MS_RANGE)
        # Without these the CAF driver's probe stops before it sets up either the reset or the throttling.
        missing = [name for name in PROBE_INPUTS if name not in noted]
        if missing:
            stops.append(f"The driver cannot start without {', '.join(missing)} (one 32-bit cell each)")
            polls = False
        if "qcom,poll-ms" in noted and not in_range(poll, POLL_MS_RANGE):
            stops.append(f"qcom,poll-ms is {poll!r}: the driver would not check the temperature often enough "
                         f"(credited {POLL_MS_RANGE[0]}-{POLL_MS_RANGE[1]} ms)")
        resets = polls and in_range(reset, RESET_RANGE)
        throttles = (polls and in_range(limit, LIMIT_RANGE) and in_range(step, FREQ_STEP_RANGE)
                     and bool(cpus) and not uncovered)
        if reset is not None:
            notes.append(f"qcom,therm-reset-temp {reset} °C: " + (
                "the kernel resets the chip without a daemon" if resets
                else f"not credited, outside {RESET_RANGE[0]}-{RESET_RANGE[1]} °C"))
        if limit is not None or mask:
            notes.append(f"Throttling from qcom,limit-temp {limit} °C in steps of {step}, mask {mask:#x} for CPUs "
                         f"{sorted(cpus)}: " + ("credited" if throttles else
                                                f"not credited (limit within {LIMIT_RANGE}, step within "
                                                f"{FREQ_STEP_RANGE}, CPUs not covered {uncovered})"))
        if not resets and not throttles:
            stops.append("The device tree sets neither a chip reset (qcom,therm-reset-temp within "
                         f"{RESET_RANGE[0]}-{RESET_RANGE[1]} °C) nor throttling of every CPU (qcom,limit-temp "
                         f"within {LIMIT_RANGE[0]}-{LIMIT_RANGE[1]} °C, qcom,freq-step within "
                         f"{FREQ_STEP_RANGE[0]}-{FREQ_STEP_RANGE[1]} and a qcom,freq-control-mask covering each CPU)")

    for zone in as_list(thermal.get("zones")):
        if not isinstance(zone, dict):
            continue
        critical = [safe(trip.get("temp")) for trip in as_list(zone.get("trips"))
                    if isinstance(trip, dict) and trip.get("type") == "critical"]
        notes.append(f"{safe(zone.get('name'))} ({safe(zone.get('type'))}): {safe(zone.get('temp'))}"
                     + (f", critical trip at {', '.join(critical)}" if critical else ""))

    if kernel_log is not None:
        # The driver's boot lines are often long overwritten on a factory unit, so their absence is no reason
        # to stop; a line that says it failed is.
        for line in kernel_log:
            if not KERNEL_LOG.search(line):
                continue
            if IDENTIFYING.search(line):
                if KERNEL_LOG_FAILURE.search(line):
                    stops.append("A driver kernel line reports a failure (not shown: it may identify the unit)")
                continue
            review.append(redact(line.strip()))
            if KERNEL_LOG_FAILURE.search(line):
                stops.append(f"Kernel log: {redact(line.strip())}")

    verdict = STOP if stops else VERIFIED
    return {"verdict": verdict, "stops": stops, "unresolved": unresolved, "notes": notes, "values": noted,
            "kernelLines": review}


# ---------------------------------------------------------------------------
# Reading the thermal section over ADB, in the shape Mirror Home reports it.
# ---------------------------------------------------------------------------

STATUS_MARKER = "__mirror_status="


def read_thermal_over_adb(tools: identify.Tools, serial: str) -> tuple[dict, list[str] | None]:
    """The same section Mirror Home reports, and the kernel log's lines.

    adb on Android 6 does not pass on a command's exit status, so each command
    prints its own after its output; a command without one counts as failed.
    Every path is quoted, and names the unit lists are used only if they are
    plain. Of the driver's node only the gate's known properties are read.
    """
    def shell(command: str) -> tuple[bool, str]:
        code, out, err = tools.adb("-s", serial, "shell", f"{command} 2>&1; echo {STATUS_MARKER}$?")
        text = (out + err).replace(serial, "<unit>")
        body, marker, status = text.rpartition(STATUS_MARKER)
        ok = code == 0 and bool(marker) and status.strip() == "0"
        return ok, body if marker else text

    unreadable = []

    def failed(path: str, out: str) -> None:
        reason = safe(out) if out.strip() else "no answer"
        unreadable.append({"path": path, "reason": reason})

    def read(path: str) -> str | None:
        ok, out = shell(f"cat {shlex.quote(path)}")
        if not ok:
            failed(path, out)
            return None
        return out.strip()

    def exists(path: str) -> bool:
        return shell(f"[ -e {shlex.quote(path)} ]")[0]

    def read_hex(path: str) -> str | None:
        ok, out = shell(f"od -An -tx1 {shlex.quote(path)}")
        tokens = out.split()
        # od folds repeated lines into "*", which would lose bytes; anything but byte pairs is refused.
        if not ok or not all(re.fullmatch(r"[0-9a-f]{2}", token) for token in tokens):
            failed(path, out if not ok else "od printed something other than bytes")
            return None
        return "".join(tokens)

    def listing(path: str) -> list[str] | None:
        """Every name in a folder; a caller uses only the plain ones it looks for."""
        # Android 6's ls shows a link to a folder (each thermal zone, the device tree) as the link itself
        # unless the path ends in /.
        ok, out = shell(f"ls {shlex.quote(path.rstrip('/') + '/')}")
        if not ok:
            failed(path, out)
            return None
        # Only the line ends are taken off: a name that differs by a space is another name.
        return sorted(line.rstrip("\r") for line in out.split("\n") if line.rstrip("\r"))

    def plain(folder: str, name: str) -> bool:
        if SAFE_NAME.fullmatch(name) and plain_text(name):
            return True
        failed(folder, "a node whose name is not shown was left out")
        return False

    parameters_folder = "/sys/module/msm_thermal/parameters"
    if exists(parameters_folder):
        enabled = read(f"{parameters_folder}/enabled")
        parameters = {} if enabled is None else {"enabled": enabled}
    else:
        parameters = None
        failed(parameters_folder, "not found")
    nodes = {}
    tree = DEVICE_TREES[0]
    top = listing(tree)
    if top is not None:
        parents = [("", tree)] + ([("soc/", f"{tree}/soc")] if "soc" in top else [])
        for prefix, parent in parents:
            entries = top if not prefix else listing(parent)
            for name in entries or []:
                if not name.startswith(THERMAL_NODE) or not plain(parent, name):
                    continue
                node = f"{parent}/{name}"
                present = listing(node)
                properties = {}
                for entry in KNOWN_PROPERTIES:
                    there = entry in present if present is not None else exists(f"{node}/{entry}")
                    if there and (value := read_hex(f"{node}/{entry}")) is not None:
                        properties[entry] = value
                if prefix + name in nodes:
                    failed(parent, "two listed names lead to the same node")
                    continue
                if present is None and not properties:
                    # Wholly unreadable: no evidence either way (its listing is recorded as unreadable).
                    continue
                nodes[prefix + name] = {"properties": properties, "listed": present is not None}
    zones = []
    for name in sorted(listing("/sys/class/thermal") or [], key=zone_number):
        if zone_number(name) < 0:
            continue
        folder = f"/sys/class/thermal/{name}"
        zone = {"name": name}
        for field in ("type", "temp", "mode"):
            zone[field] = read(f"{folder}/{field}")
        trips = []
        present = listing(folder) or []
        for index in range(32):
            # The zone's own listing says which trip points exist; one that cannot be read is recorded.
            if f"trip_point_{index}_temp" not in present:
                break
            trips.append({"index": index, "type": read(f"{folder}/trip_point_{index}_type"),
                          "temp": read(f"{folder}/trip_point_{index}_temp")})
        zone["trips"] = trips
        zones.append(zone)
    thermal = {
        "schema": "mirror-thermal/1",
        "cpusPossible": read("/sys/devices/system/cpu/possible"),
        "deviceTreeListed": top is not None,
        "msmThermalParameters": parameters,
        "deviceTreeNodes": nodes,
        "zones": zones,
        "unreadable": unreadable,
    }
    ok, log = shell("dmesg")
    # A log the shell may not read is no evidence either way.
    return thermal, log.splitlines() if ok else None


def zone_number(name: str) -> int:
    match = re.fullmatch(r"thermal_zone(\d{1,6})", name)
    return int(match.group(1)) if match else -1


def find_one_unit(tools: identify.Tools, serial: str | None) -> tuple[str, str | None]:
    """identify.find_unit, with a refusal that names no serial (it may be pasted into an issue)."""
    try:
        return identify.find_unit(tools, serial)
    except RuntimeError:
        raise RuntimeError("adb or fastboot lists more than one unit, or one in a state this stage cannot "
                           "use: see `adb devices` and `fastboot devices`, and choose one with --serial") from None


def print_verdict(result: dict) -> None:
    print(f"Thermal protection: {result['verdict'].upper()}")
    for stop in result["stops"]:
        print(f"  Stop: {stop}")
    for item in result["unresolved"]:
        print(f"  Not settled: {item}")
    for name, value in result["values"].items():
        print(f"  {name} = {value}")
    for note in result["notes"]:
        print(f"  {note}")
    for line in result["kernelLines"]:
        print(f"  | {line}")


def command_thermal(arguments: argparse.Namespace) -> int:
    try:
        if arguments.mirror:
            fetch = identify.http_fetcher(identify.load_mirror_config(pathlib.Path(arguments.mirror)))
            thermal = json.loads(fetch("/api/v1/device/inventory")).get("thermal")
            kernel_log = None
        else:
            tools = identify.Tools(identify.find_tool("adb"), identify.find_tool("fastboot"))
            state, serial = find_one_unit(tools, arguments.serial)
            if state != "android" or not serial:
                raise RuntimeError(f"Over USB this stage needs Android with ADB authorized; the unit is {state!r}")
            thermal, kernel_log = read_thermal_over_adb(tools, serial)
    except (RuntimeError, ValueError, KeyError) as error:
        print(f"Could not read the unit: {error}", file=sys.stderr)
        return 1
    result = evaluate_thermal(thermal, kernel_log)
    if arguments.json:
        print(json.dumps({"schema": "mirror-install-thermal/1", **result, "thermal": exported(thermal)}, indent=1))
    else:
        print_verdict(result)
    return EXIT_CODES[result["verdict"]]


# ---------------------------------------------------------------------------
# The board's files, copied over Wi-Fi through Mirror Home for the build (guide stage 4).
# ---------------------------------------------------------------------------

# Each root Mirror Home copies, in this order, and the file it becomes: the boot image's ramdisk
# first (a few hundred KB, whose SELinux labels userdata.sh gives the new userdata), then /system
# (about 750 MB; ten minutes over the project's Wi-Fi).
COPIES = (("/", "ramdisk.tar"), ("/system", "system.tar"))
COPY_MANIFEST = "MIRROR-FILES.json"
COPY_SUMS = "SHA256SUMS"
COPY_LOCK = ".copy.lock"
COPY_STALL = 120  # seconds without a byte; Mirror Home itself ends a transfer stalled for a minute
COPY_END = 2 * 512  # Mirror Home ends every copy with two empty tar blocks
PADDED = "padded with zeros"
UNIT_MODULES = "/system/lib/modules/"
SILVERING = pathlib.Path(__file__).resolve().parents[1] / "silvering"
COPY_REFUSALS = {
    400: "Mirror Home does not offer {root} on this unit",
    401: "Mirror Home refused this client's token: pair again (stage 1)",
    403: "Mirror Home refused this client's token: pair again (stage 1)",
    404: "This Mirror Home cannot copy the unit's files: build and install it from this checkout (stage 1)",
    409: "Mirror Home is already sending a copy: run again once it ends (a stalled one ends within a minute)",
}
COPIED, AGAIN = "copied", "again"
COPY_EXIT = {COPIED: 0, AGAIN: 1, STOP: 3}

Opener = Callable[[str], object]


def files_opener(config: dict, timeout: float = COPY_STALL) -> Opener:
    """Opens Mirror Home's device-files transfer of a root; the answer is read as it arrives. Straight to
    the unit: no proxy, and no redirect (urllib would send the token on to wherever it points)."""
    import urllib.error
    import urllib.parse
    import urllib.request

    class Unredirected(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *arguments, **keywords):
            return None  # the 3xx answer is then raised as an HTTPError

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), Unredirected())
    base = f"http://{config['host']}:{config.get('port', 8787)}/api/v1/device/files?root="

    def open_root(root: str):
        request = urllib.request.Request(base + urllib.parse.quote(root, safe="/"),
                                         headers={"Authorization": f"Bearer {config['token']}"})
        try:
            return opener.open(request, timeout=timeout)
        except urllib.error.HTTPError as error:
            message = COPY_REFUSALS.get(error.code, "Mirror Home answered {code} for {root}")
            raise RuntimeError(message.format(root=root, code=error.code)) from None
        except (urllib.error.URLError, OSError) as error:
            raise RuntimeError(f"Mirror Home could not be reached: {error}") from None

    return open_root


def create_private(path: pathlib.Path):
    """A new file only its owner may read, from its first byte, never one that was already there (or a
    link someone left in its place)."""
    path.unlink(missing_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    return os.fdopen(os.open(path, flags, 0o600), "wb")


def receive(response, part: pathlib.Path, root: str, progress: Callable[[str, int], None]) -> tuple[str, int]:
    """Saves the answer to PART as it arrives; returns the sha256 of what was received, and its size."""
    digest, received = hashlib.sha256(), 0
    try:
        with response, create_private(part) as out:
            while True:
                chunk = response.read(1 << 20)
                if not chunk:
                    break
                out.write(chunk)
                digest.update(chunk)
                received += len(chunk)
                progress(root, received)
            out.flush()
            os.fsync(out.fileno())
    except (OSError, http.client.HTTPException) as error:
        raise RuntimeError(f"the copy of {root} stopped after {received:,} bytes ({error}): run again") from None
    return digest.hexdigest(), received


def file_sha256(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def unit_files_module():
    """silvering/unit-files.py, whose refusals of a /system copy are the build's own."""
    spec = importlib.util.spec_from_file_location("unit_files", SILVERING / "unit-files.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def safe_member(name: str, root: str) -> bool:
    """A name the build host's tar may unpack as it is: relative, plain, and under the root's folder."""
    if (not name or name == "." or name.startswith("/") or posixpath.normpath(name) != name
            or ".." in name.split("/")):
        return False
    return root != "/system" or name == "system" or name.startswith("system/")


def canonical_path(path: str, root: str) -> bool:
    """An absolute path as Mirror Home names one (no ., .. or doubled slash) at or under ROOT."""
    if not path.startswith("/") or path.startswith("//") or posixpath.normpath(path) != path:
        return False
    return root == "/" or path == root or path.startswith(root + "/")


def check_copy(path: pathlib.Path, root: str) -> dict:
    """Whether a device-files transfer of ROOT, saved at PATH, is whole and holds what the build needs.
    ``verdict``: COPIED; AGAIN, cut off or a file the build needs read only in part (run again); or
    STOP, whole but unusable for the build. What the unit could not read is listed in ``unread``."""
    result = {"root": root, "verdict": COPIED, "problem": None, "files": 0, "folders": 0, "links": 0,
              "bytes": 0, "unread": []}

    def ends(verdict: str, problem: str) -> dict:
        result.update(verdict=verdict, problem=problem)
        return result

    try:
        with tarfile.open(path, "r:") as tar:
            members = list(tar)  # a damaged header ends the list early, which loses the manifest
            if not members or members[-1].name != COPY_MANIFEST or not members[-1].isfile():
                return ends(AGAIN, f"no {COPY_MANIFEST} at its end: the copy was cut off")
            manifest = members[-1]
            raw = tar.extractfile(manifest).read()
            members = members[:-1]
    except (tarfile.TarError, EOFError, OSError) as error:
        return ends(AGAIN, f"not a whole tar stream ({error}): the copy was cut off")
    end = manifest.offset_data + -(-manifest.size // 512) * 512
    size = path.stat().st_size
    with path.open("rb") as stream:
        stream.seek(end)
        tail = stream.read(COPY_END + 1)
    if size - end != COPY_END or tail.strip(b"\0"):
        return ends(AGAIN, "it does not end as Mirror Home ends a copy: run again")
    try:
        report = json.loads(raw)
    except ValueError:
        return ends(AGAIN, f"{COPY_MANIFEST} cannot be read: run again")
    skipped = report.get("skipped") if isinstance(report, dict) else None
    if (not isinstance(skipped, list) or report.get("schema") != "mirror-files/1" or report.get("root") != root
            or not all(isinstance(entry, dict) and isinstance(entry.get("path"), str)
                       and isinstance(entry.get("reason"), str) for entry in skipped)):
        return ends(STOP, f"{COPY_MANIFEST} does not describe a mirror-files/1 copy of {root}")
    if any(member.name == COPY_MANIFEST for member in members):
        return ends(STOP, f"more than one {COPY_MANIFEST}")
    unsafe = next((member.name for member in members if not safe_member(member.name, root)), None)
    if unsafe is not None:
        return ends(STOP, f"it holds a name the build host must not unpack: {unsafe!r}")
    # As Mirror Home writes a copy: each name once, every folder before what it holds (only the root's
    # own folder, /system, has none above it), each skipped path plain, under the root and reported
    # once, and present only when read in part.
    named = {"/" + member.name: member for member in members}
    folders = {member.name for member in members if member.isdir()}
    padded = {entry["path"] for entry in skipped if PADDED in entry["reason"]}

    def unlike_mirror_home() -> str | None:
        if len(named) != len(members):
            return "a name appears twice"
        seen = set()
        for member in members:
            parent = posixpath.dirname(member.name)
            if parent not in seen and not (parent == "" and (root == "/" or member.name == "system")):
                return f"{member.name!r} comes before its folder"
            if member.isdir():
                seen.add(member.name)
        paths = [entry["path"] for entry in skipped]
        odd = next((path for path in paths if not canonical_path(path, root)), None)
        if odd is not None:
            return f"it reports {odd!r}, not a plain path under {root}"
        if len(set(paths)) != len(paths):
            return "it reports a path twice"
        # A path skipped for any reason but a short read was never entered: nothing at or under it is sent.
        covered = set()
        for name in named:
            while name not in covered:
                covered.add(name)
                name = posixpath.dirname(name)
        for path in paths:
            if (path in covered) if path not in padded else (path not in named or not named[path].isreg()):
                return f"what it reports of {path} does not match what it holds"
        return None

    why = unlike_mirror_home()
    if why is not None:
        return ends(AGAIN, f"it is not a copy as Mirror Home writes one ({why}): run again")
    whole = [member for member in members if member.isreg() and "/" + member.name not in padded]
    found = {"files": len(whole), "folders": len(folders),
             "links": sum(member.issym() for member in members), "bytes": sum(member.size for member in whole)}
    sent = {key: report.get(key) for key in found}
    if found != sent or not all(member.isreg() or member.isdir() or member.issym() for member in members):
        return ends(AGAIN, f"it does not hold what Mirror Home counted (sent {sent}, found {found}): run again")
    result.update(found)
    # The ramdisk's copy stays on its own file system: the mounts on it and /adb_keys are left out by design.
    result["unread"] = [[entry["path"], entry["reason"]] for entry in skipped
                        if entry["reason"] not in ("another file system", "never sent")]
    if root == "/":
        contexts = named.get("/file_contexts")
        if "/file_contexts" in padded:
            return ends(AGAIN, "file_contexts was read only in part: run again")
        if contexts is None or not contexts.isreg() or contexts.size == 0:
            return ends(STOP, "file_contexts (the unit's SELinux labels, which userdata.sh gives the new "
                              "userdata in stage 9) is not in it as a whole regular file")
    if root == "/system":
        unit_files = unit_files_module()
        try:
            with tarfile.open(path, "r:") as tar:
                _, unread = unit_files.read_transfer_report(tar)
        except unit_files.Refused as error:
            modules = [entry for entry in skipped if (entry["path"] + "/").startswith(UNIT_MODULES)
                       or UNIT_MODULES.startswith(entry["path"].rstrip("/") + "/")]
            again = bool(modules) and all(PADDED in entry["reason"] for entry in modules)
            return ends(AGAIN if again else STOP, f"the build refuses it: {error}" + (": run again" if again else ""))
        if not any(member.name.startswith(UNIT_MODULES[1:]) and member.name.endswith(".ko") for member in whole):
            return ends(STOP, "the build refuses it: no kernel modules (.ko) in the unit's /system")
        result["unread"] = unread
    return result


def inside_checkout(folder: pathlib.Path) -> pathlib.Path | None:
    """The checkout FOLDER would be in: git finds a work tree only by a .git above it, unless GIT_DIR or
    GIT_WORK_TREE names one, which the copy refuses to guess about."""
    for key in ("GIT_DIR", "GIT_WORK_TREE"):
        if os.environ.get(key):
            raise RuntimeError(f"{key} is set, so git may add files from anywhere it names, this folder too: "
                               "choose a folder in no git work tree, then run again without GIT_DIR and "
                               "GIT_WORK_TREE")
    for above in (folder, *folder.parents):
        if (above / ".git").exists():
            return above
    return None


def prepare_folder(folder: pathlib.Path) -> pathlib.Path:
    """The folder the copies go to: never inside a git checkout; made if missing, and on Linux and macOS
    private to its owner (an existing one must already be)."""
    folder = folder.expanduser().resolve()
    if folder.exists() and not folder.is_dir():
        raise RuntimeError(f"{folder} is not a folder")
    checkout = inside_checkout(folder)
    if checkout is not None:
        raise RuntimeError(f"{folder} is inside a git checkout ({checkout}); the board's files must stay "
                           "private, so choose a folder outside any checkout")
    if not folder.exists():
        folder.mkdir(parents=True, mode=0o700)
        if os.name != "nt":
            os.chmod(folder, 0o700)
    elif os.name != "nt" and folder.stat().st_mode & 0o077:
        raise RuntimeError(f"others may read {folder}; make it private first (chmod 700) or choose a new folder")
    return folder


def copy_files(open_root: Opener, folder: pathlib.Path, progress: Callable[[str, int], None]) -> dict:
    """Copies each root into FOLDER as a .part file and checks it. Only when every copy is whole are they
    put in place and listed in SHA256SUMS: until then an earlier pair and its SHA256SUMS stay as they
    were, and while the new pair replaces them SHA256SUMS is absent, so it never lists files of two runs."""
    parts = {name: folder / f"{name}.part" for _, name in COPIES}
    sums_part = folder / f"{COPY_SUMS}.part"
    copies = []
    try:
        for part in (*parts.values(), sums_part):
            part.unlink(missing_ok=True)
        for root, name in COPIES:
            response = open_root(root)
            progress(root, 0)
            received, size = receive(response, parts[name], root, progress)
            if file_sha256(parts[name]) != received:
                raise RuntimeError(f"the copy of {root} on disk differs from what was received: this computer's "
                                   "memory or disk changed it (see the guide's What you need)")
            checked = {"file": name, **check_copy(parts[name], root), "size": size, "sha256": received}
            copies.append(checked)
            if checked["verdict"] != COPIED:
                break  # a later copy is of no use without this one
        verdict = next((copy["verdict"] for copy in copies if copy["verdict"] != COPIED), COPIED)
        if verdict == COPIED:
            with create_private(sums_part) as stream:
                stream.write("".join(f"{copy['sha256']}  {copy['file']}\n" for copy in copies).encode("ascii"))
                stream.flush()
                os.fsync(stream.fileno())
            (folder / COPY_SUMS).unlink(missing_ok=True)
            for name, part in parts.items():
                os.replace(part, folder / name)
            os.replace(sums_part, folder / COPY_SUMS)
            sync_folder(folder)
    finally:
        for part in (*parts.values(), sums_part):
            part.unlink(missing_ok=True)
    return {"verdict": verdict, "copies": copies}


def progress_printer(every: float = 15.0) -> Callable[[str, int], None]:
    state = {"root": None, "start": 0.0, "shown": 0.0}

    def progress(root: str, received: int) -> None:
        now = time.monotonic()
        if root != state["root"]:
            state.update(root=root, start=now, shown=now)
            say(f"Copying {root}" + (" (about ten minutes over Wi-Fi)" if root == "/system" else ""), error=True)
        if now - state["shown"] >= every:
            state["shown"] = now
            rate = received / max(now - state["start"], 1e-6) / 1e6
            say(f"  {root}: {received / 1e6:,.1f} MB so far ({rate:.1f} MB/s)", error=True)

    return progress


def print_copy(result: dict) -> None:
    if result["verdict"] == COPIED:
        print("Copied the board's files: " + " and ".join(copy["file"] for copy in result["copies"])
              + f" are whole, and {COPY_SUMS} lists them.")
    else:
        print(f"Copy: {'STOP' if result['verdict'] == STOP else 'RUN AGAIN'}")
    for copy in result["copies"]:
        line = (f"  {copy['file']} ({copy['root']}): {copy['size']:,} bytes; {copy['files']:,} files, "
                f"{copy['folders']:,} folders, {copy['links']:,} links; {len(copy['unread'])} not read")
        print(line if copy["verdict"] == COPIED else f"  {copy['file']} ({copy['root']}): {copy['problem']}")
    if result["verdict"] == COPIED:
        print("  Stage 6 lists what the image will lack. Keep these files private: never commit, publish "
              "or share them.")


def command_copy(arguments: argparse.Namespace) -> int:
    holder = None
    try:
        config = identify.load_mirror_config(pathlib.Path(arguments.mirror))
        folder = prepare_folder(pathlib.Path(arguments.to))
        holder = (folder / COPY_LOCK).open("a+b")
        try:
            lock(holder)
        except OSError:
            raise RuntimeError("another copy into this folder is running") from None
        result = copy_files(files_opener(config), folder, progress_printer())
    except (RuntimeError, OSError) as error:
        print(f"Could not copy: {error}", file=sys.stderr)
        return 1
    finally:
        if holder is not None:
            holder.close()
    if arguments.json:
        print(json.dumps({"schema": "mirror-install-copy/1", **result}, indent=1))
    else:
        print_copy(result)
    return COPY_EXIT[result["verdict"]]


# ---------------------------------------------------------------------------
# The build: the unit's copies and the apps on the build host, and an image built there from them.
# ---------------------------------------------------------------------------

BUILT = "built"
BUILD_EXIT = {BUILT: 0, AGAIN: 1, STOP: 3}
REPOSITORY = SILVERING.parent
DEFAULT_BOOTSTRAP = REPOSITORY / ".secrets" / "mirror-ota-bootstrap.txt"
# The apps the image carries, by the names silvering/build.sh takes them under, as stage 5 builds them, with
# the package each must be and the oldest version that works on Silvering (None: any).
DEFAULT_APPS = {
    "MirrorHome.apk": REPOSITORY / "android" / "mirror-home" / "build" / "outputs" / "apk" / "release"
    / "mirror-home-release.apk",
    "MirrorUpdater.apk": REPOSITORY / "android" / "ota-updater" / "build" / "outputs" / "apk" / "release"
    / "ota-updater-release.apk",
}
APP_PACKAGES = {"MirrorHome.apk": ("dev.mirror.repurpose", None),
                "MirrorUpdater.apk": ("dev.mirror.repurpose.updater", (1, 4, 1))}
APPROVED = "unread-approved.txt"
PROPOSED = "unread-proposed.txt"
MAX_APP = 256 << 20
MAX_LIST = 1 << 20
# A host as ssh takes it (a name from ~/.ssh/config, an address, or user@host): never an option. A name of one
# letter alone is refused: Windows' scp reads "b:/folder" as a drive.
BUILD_HOST = re.compile(r"(?:[A-Za-z0-9._-]+@)?[A-Za-z0-9][A-Za-z0-9._-]{0,252}")
# A folder on the build host: under ~ or absolute, plain names only, so that no shell or scp reads more into it.
REMOTE_FOLDER = re.compile(r"(?:~|~/[A-Za-z0-9._/-]*|/[A-Za-z0-9._/-]*)")
IMAGE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
INCOMING = re.compile(r"/[A-Za-z0-9._/-]*/\.incoming/run\.[A-Za-z0-9]{8}")
SHA256 = re.compile(r"[0-9a-f]{64}")
BUILD_MARK = "MIRROR-BUILD "
SSH_OPTIONS = ("-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=4")

# What every script on the build host starts with. The whole script is one function, read in full before it
# runs, and runs with no input, so that nothing it starts can read the rest of the script from ssh.
BUILD_HOST_COMMON = r"""
say() { printf 'MIRROR-BUILD %s\n' "$*"; }
stop() { say stop "$*"; exit 3; }
again() { say again "$*"; exit 1; }
home() {
    case $1 in
        "~") printf '%s' "$HOME" ;;
        "~/"*) printf '%s/%s' "$HOME" "${1#"~/"}" ;;
        *) printf '%s' "$1" ;;
    esac
}
# Refuses a folder whose physical path (that of its nearest folder that exists) lies in a git work tree: the
# unit's files, the images made from them and the keys must never be where git may add them.
outside_work_trees() {
    above=$1
    while [ ! -d "$above" ]; do above=$(dirname "$above"); done
    above=$(cd "$above" 2>/dev/null && pwd -P) || again "cannot enter $1"
    while :; do
        [ -e "$above/.git" ] && stop "$1 is inside a git work tree ($above): keep the unit's files, images and keys out of it"
        [ "$above" = / ] && break
        above=$(dirname "$above")
    done
}
# The unit's folder, as a physical path in no git work tree, reached through no link; the images and keys
# folders (made if missing) in none either. The keys must be named by a full path: build.sh runs from a work tree.
private_folders() {
    [ ! -L "$root/units" ] && [ ! -L "$root/units/$profile" ] || stop "$root/units/$profile must not be a link"
    unit=$(cd "$root/units/$profile" 2>/dev/null && pwd -P) || again "cannot enter $root/units/$profile"
    outside_work_trees "$unit"
    keys=${SILVERING_KEYS:-$root/keys}
    case $keys in /*) ;; *) stop "SILVERING_KEYS=$keys: name the keys' folder by its full path" ;; esac
    outside_work_trees "$root/images"
    [ ! -L "$root/images" ] || stop "$root/images must not be a link"
    outside_work_trees "$keys"
    mkdir -p "$root/images" "$keys" || again "cannot make $root/images or $keys"
    keys=$(cd "$keys" && pwd -P) || again "cannot enter $keys"
    case $keys in /?*) ;; *) again "cannot resolve the keys' folder" ;; esac
}
"""

# Checks the build host and makes the unit's private folder and a folder for this run's files; lists the
# sha256 of what is already there.
BUILD_PREPARE = "main() {\n" + BUILD_HOST_COMMON + r"""
set -u
root=$(home "$1"); checkout=$(home "$2"); profile=$3; commit=$4
for tool in git sha256sum tar python3 flock docker mktemp stat; do
    command -v "$tool" >/dev/null 2>&1 || stop "the build host has no $tool"
done
case $root$checkout in
    *[!A-Za-z0-9._/-]*) stop "use folders whose names hold only letters, digits, '.', '_', '-' and '/': $root, $checkout" ;;
esac
case $root in /*) ;; *) stop "$root is not a full path" ;; esac
head=$(git -C "$checkout" rev-parse HEAD 2>/dev/null) || stop "$checkout is not a git checkout: clone the repository there (stage 5)"
[ "$head" = "$commit" ] || stop "the build host's checkout $checkout is at $head, this computer's at $commit: check out $commit there and run sync.sh (stage 5)"
# sync.sh (with the manifest) runs from the checkout itself (stage 5); userdata.sh, check-ext4.sh and docker are
# kept as committed too, as the guide has always asked.
changes=$(git -C "$checkout" status --porcelain --untracked-files=all --ignored -- silvering/manifest silvering/sync.sh \
    silvering/userdata.sh silvering/check-ext4.sh silvering/docker) || stop "git cannot read $checkout"
[ -z "$changes" ] || stop "silvering/manifest, sync.sh, userdata.sh, check-ext4.sh or docker in $checkout differ from the commit: put them back (git status), then run sync.sh again"
[ -d "$root/src/.repo" ] || stop "no sources in $root/src: run silvering/sync.sh (stage 5)"
case "$(cd "$root" && pwd -P)/" in
    "$(cd "$checkout" && pwd -P)/"*) stop "$root is inside the checkout $checkout: keep the unit's files out of it" ;;
esac
umask 077
[ ! -L "$root/units" ] && [ ! -L "$root/units/$profile" ] || stop "$root/units/$profile must not be a link"
mkdir -p "$root/units/$profile" "$root/apps" || again "cannot make $root/units/$profile"
private_folders
chmod 700 "$root" "$root/units" "$unit" || again "cannot make $unit private"
# Each run's files arrive in a folder of their own; one a run left more than a day ago is removed.
mkdir -p "$unit/.incoming" && [ ! -L "$unit/.incoming" ] || again "cannot make $unit/.incoming"
find "$unit/.incoming" -mindepth 1 -maxdepth 1 -name 'run.????????' -mmin +1440 -exec rm -rf {} + 2>/dev/null
incoming=$(mktemp -d "$unit/.incoming/run.XXXXXXXX") || again "cannot make a folder in $unit/.incoming"
for file in "$unit/ramdisk.tar" "$unit/system.tar" "$unit/SHA256SUMS" "$unit/unread-approved.txt" \
        "$root/apps/MirrorHome.apk" "$root/apps/MirrorUpdater.apk"; do
    if [ -f "$file" ] && [ ! -L "$file" ]; then
        sum=$(sha256sum < "$file" | cut -d' ' -f1) || again "cannot read $file"
        say have "${file##*/}" "$sum"
    fi
done
say ready "$incoming"
}
main "$@" </dev/null
"""

# Under the build's lock from first to last: puts what arrived in place, checks every file the build takes
# against this computer's sha256, unpacks the ramdisk and runs build.sh from a new work tree of the checked
# commit; prints the image it made, beside which it leaves the ramdisk's file_contexts (for stage 9).
BUILD_RUN = "main() {\n" + BUILD_HOST_COMMON + r"""
set -u
root=$(home "$1"); checkout=$(home "$2"); profile=$3; mode=$4; commit=$5; incoming=$6; shift 6
umask 077
private_folders
case ${incoming#"$unit"/.incoming/} in
    */*) stop "$incoming is not this unit's folder for arriving files" ;;
    run.????????) ;;
    *) stop "$incoming is not this unit's folder for arriving files" ;;
esac
[ -d "$incoming" ] && [ ! -L "$incoming" ] || again "$incoming is gone: run again"
tree=
cleanup() {
    if [ -n "$tree" ]; then
        git -C "$checkout" worktree remove --force "$tree" >/dev/null 2>&1
        rm -rf "$tree"
    fi
    rm -rf "$incoming"
}
trap cleanup EXIT
place() { case $1 in *.apk) printf '%s' "$root/apps/$1" ;; *) printf '%s' "$unit/$1" ;; esac; }
case $mode in
    test) allow=1 ;;
    approved) allow=$unit/unread-approved.txt ;;
    *) stop "unknown mode $mode" ;;
esac
# build.sh takes over this lock (SILVERING_LOCK_FD), so that no other build can replace the files between
# their check and their use.
exec 9>"$root/build.lock"
flock -n 9 || again "another build is running in $root: run again once it ends"
for pair in "$@"; do
    name=${pair%%=*}; sum=${pair#*=}
    if [ -e "$incoming/$name" ]; then
        got=$(sha256sum < "$incoming/$name" | cut -d' ' -f1)
        [ "$got" = "$sum" ] || again "$name arrived changed (sha256 $got, sent $sum): run again"
        mv -fT "$incoming/$name" "$(place "$name")" || again "cannot put $name in place"
    fi
done
rm -rf "$incoming"
for pair in "$@"; do
    name=${pair%%=*}; sum=${pair#*=}; file=$(place "$name")
    if [ -L "$file" ] || [ ! -f "$file" ]; then again "$file is missing: run again"; fi
    chmod 600 "$file" || again "cannot make $file private"
    got=$(sha256sum < "$file" | cut -d' ' -f1)
    [ "$got" = "$sum" ] || again "$file is not the file this computer holds: run again"
done
rm -rf "$unit/ramdisk.new"
mkdir "$unit/ramdisk.new" || again "cannot make $unit/ramdisk.new"
tar -xf "$unit/ramdisk.tar" -C "$unit/ramdisk.new" || stop "the ramdisk copy does not unpack on the build host"
[ -f "$unit/ramdisk.new/file_contexts" ] || stop "the unpacked ramdisk holds no file_contexts"
{ rm -rf "$unit/ramdisk" && mv -T "$unit/ramdisk.new" "$unit/ramdisk"; } || again "cannot put the ramdisk in place"
mkdir -p "$root/worktrees" || again "cannot make $root/worktrees"
tree=$(mktemp -d "$root/worktrees/build.XXXXXXXX") && rmdir "$tree" || again "cannot make a work tree folder"
git -C "$checkout" worktree add -q --detach "$tree" "$commit" >/dev/null 2>&1 \
    || again "git cannot make a work tree of $commit from $checkout"
[ "$(git -C "$tree" rev-parse HEAD)" = "$commit" ] || stop "the work tree is not at $commit"
output=$(mktemp) || again "no temporary file on the build host"
( cd "$tree/silvering" && SILVERING_LOCK_FD=9 SILVERING_ROOT=$root SILVERING_KEYS=$keys SYSTEM_TAR=$unit/system.tar \
    ALLOW_UNREAD=$allow bash ./build.sh ) 2>&1 | tee "$output"
code=${PIPESTATUS[0]}
log=$(sed -n 's/^building .*; log: \(.*\)$/\1/p' "$output" | tail -n 1)
image=$(sed -n 's|^system\.img: /images/\([A-Za-z0-9._-]*\) (.*|\1|p' "$output" | tail -n 1)
busy=$(grep -c '^another build is running' "$output")
rm -f "$output"
say log "$log"
say keys "$keys"
if [ "$code" -ne 0 ]; then
    [ "$busy" -eq 0 ] || again "another build is running in $root: run again once it ends"
    stop "the build failed (exit $code); read its log: ${log:-none}"
fi
[ -n "$image" ] || stop "the build ended without naming its image; read its log: ${log:-none}"
for name in file_contexts unread-approved.txt; do
    [ ! -L "$root/images" ] && [ ! -L "$root/images/$image" ] && [ ! -e "$root/images/$image/$name" ] \
        && [ ! -L "$root/images/$image/$name" ] || stop "$root/images/$image already holds $name, or is reached through a link: an image folder is never reused"
done
cp "$unit/ramdisk/file_contexts" "$root/images/$image/file_contexts" || again "cannot put file_contexts beside the image"
# The list beside the image marks it as built to be written; `fetch` copies no image without it.
if [ "$mode" = approved ]; then
    cp "$unit/unread-approved.txt" "$root/images/$image/unread-approved.txt" \
        || again "cannot put unread-approved.txt beside the image"
fi
python3 - "$root/images/$image" <<'EOF' || stop "cannot read unit.json or system.img.sha256 in $root/images/$image"
import json, os, sys
folder = sys.argv[1]
with open(os.path.join(folder, "unit.json")) as f:
    unit = json.load(f)
with open(os.path.join(folder, "system.img.sha256")) as f:
    line = f.read().split()
print("MIRROR-BUILD result " + json.dumps({
    "image": os.path.basename(folder), "folder": folder, "sha256": line,
    "unread": sorted(path for path, _ in unit["unread"] + unit["unreadBuildCopy"])}))
EOF
}
main "$@" </dev/null
"""


class BuildStop(Exception):
    """The build cannot use what it was given; running again changes nothing."""


Runner = Callable[[str, list[str]], tuple[int, list[tuple[str, str]]]]
Sender = Callable[[list[pathlib.Path], str], int]


def unit_path(path: str) -> bool:
    """A path the unit or the build host names, fit to show and to compare: absolute, one line, printable."""
    return isinstance(path, str) and path.startswith("/") and path.isprintable() and len(path) <= 4096


def checked_copies(folder: pathlib.Path) -> tuple[dict[str, str], bytes]:
    """The sha256 of the two copies, as `copy` listed them in SHA256SUMS and as they are on disk now, and the
    bytes of that SHA256SUMS."""
    sums = folder / COPY_SUMS
    if not sums.is_file():
        raise RuntimeError(f"{folder} holds no {COPY_SUMS}: copy the board's files first (stage 4)")
    with sums.open("rb") as stream:
        raw = stream.read(4097)
    text = raw.decode("ascii", "replace")
    hashes = {}
    for line in text.splitlines():
        digest, _, name = line.partition("  ")
        hashes.setdefault(name, digest)
    expected = "".join(f"{hashes.get(name, '')}  {name}\n" for _, name in COPIES)
    if text != expected or not all(SHA256.fullmatch(hashes[name]) for _, name in COPIES):
        raise RuntimeError(f"{sums} is not as `copy` writes it: copy the board's files again (stage 4)")
    for _, name in COPIES:
        if file_sha256(folder / name) != hashes[name]:
            raise RuntimeError(f"{folder / name} differs from {COPY_SUMS}: copy the board's files again (stage 4)")
    return {name: hashes[name] for _, name in COPIES}, raw


def copy_member(members: dict, path: str):
    """The member of a /system copy at PATH (under system/), resolved one name at a time as the kernel would,
    following links (an absolute one from /system); never above /system."""
    pending, done, links = path.split("/"), [], 0
    while pending:
        part = pending.pop(0)
        if part in ("", "."):
            continue
        if part == "..":
            if len(done) <= 1:
                raise ValueError(f"/system/{WIFI_MODULE} links outside /system")
            done.pop()
            continue
        name = "/".join(done + [part])
        member = members.get(name)
        if member is None:
            raise ValueError(f"it holds no /{safe(name)}")
        if member.issym():
            links += 1
            if links > MAX_LINKS:
                raise ValueError(f"/system/{WIFI_MODULE} goes through more than {MAX_LINKS} links")
            target = member.linkname
            if target.startswith("/"):
                done, pending = [], target.lstrip("/").split("/") + pending
            else:
                pending = target.split("/") + pending
            continue
        if pending and not member.isdir():
            raise ValueError(f"/{safe(name)} is not a folder")
        done.append(part)
    if done[:1] != ["system"] or len(done) < 2:
        raise ValueError(f"/system/{WIFI_MODULE} links outside /system")
    return members["/".join(done)], "/".join(done)


def copy_kernel(system_tar: pathlib.Path) -> dict:
    """The kernel a /system copy was made for, as `plan` reads it from an image: the release its Wi-Fi module's
    vermagic begins with. Raises ValueError when that cannot be told."""
    with tarfile.open(system_tar) as tar:
        members = {member.name: member for member in tar}
        member, path = copy_member(members, f"system/{WIFI_MODULE}")
        if not member.isreg():
            raise ValueError(f"/{safe(path)} is not a file")
        if member.size > MAX_MODULE:
            raise ValueError(f"/{safe(path)} is {member.size} bytes, more than a module holds")
        data = tar.extractfile(member).read()
    found = module_vermagic(data)
    release = found["vermagic"].split(" ")[0]
    if not KERNEL_RELEASE.fullmatch(release):
        raise ValueError(f"/{safe(path)} has a vermagic that does not begin with a kernel release")
    return {"kernelRelease": release, "moduleMachine": found["moduleMachine"], "module": f"/{path}"}


def build_profile(kernel: dict, profiles: list[dict]) -> dict:
    """The one board profile naming the kernel the unit's /system was made for."""
    release = kernel["kernelRelease"]
    found = [profile for profile in profiles if profile["match"]["kernelRelease"] == release]
    if len(found) != 1:
        raise BuildStop(f"the unit's Wi-Fi module was built for kernel {release}, which "
                        + ("no board profile names: a board without a profile gets a hardware report "
                           "(tools/identify.py), not an image" if not found else "more than one board profile names"))
    profile = found[0]
    machine = profile["match"].get("moduleMachine")
    if machine and machine != kernel["moduleMachine"]:
        raise BuildStop(f"the unit's Wi-Fi module is built for {kernel['moduleMachine']}, but profile "
                        f"{profile['id']} loads {machine} modules")
    return profile


def app_identity(path: pathlib.Path) -> tuple[str, str, tuple[str, ...]]:
    """An app's package and version name, as the Android SDK's aapt reads them, and the sha256 of each
    certificate it is signed with, once apksigner has verified the signatures."""
    import mirrorctl
    try:
        package, version = mirrorctl.apk_package_and_version(path)
        # apksigner.jar from aapt's build-tools, run by java itself: Windows' apksigner.bat would hand the path
        # to cmd.exe, which reads & and the like in it. As Android 6 verifies (API 23: JAR signing only), and
        # only the app's own signers, not a source stamp's.
        jar = mirrorctl.find_build_tool("aapt").parent / "lib" / "apksigner.jar"
        java = shutil.which("java", path=str(pathlib.Path(os.environ["JAVA_HOME"]) / "bin")) \
            if os.environ.get("JAVA_HOME") else None
        java = java or shutil.which("java")
        if not jar.is_file() or not java:
            raise RuntimeError(f"apksigner needs java and {jar}")
        printed = mirrorctl.run([java, "-jar", str(jar), "verify", "--min-sdk-version", "23", "--max-sdk-version",
                                 "23", "--print-certs", str(path)])
    except (RuntimeError, OSError, subprocess.SubprocessError) as error:
        raise BuildStop(f"the Android SDK's aapt or apksigner could not read {path}: {error}") from None
    signers = tuple(sorted({digest.lower() for digest in re.findall(
        r"^Signer #\d+ certificate SHA-256 digest: ([0-9a-fA-F]{64})\s*$", printed, re.MULTILINE)}))
    return package, version, signers


def app_bytes(path: pathlib.Path) -> bytes:
    if not path.is_file():
        raise BuildStop(f"{path} does not exist: build the apps first (stage 5)")
    if path.stat().st_size > MAX_APP:
        raise BuildStop(f"{path} is larger than an app")
    return path.read_bytes()


def checked_app(name: str, path: pathlib.Path, shown: pathlib.Path) -> tuple[str, ...]:
    """Whether the app at PATH (a private copy of SHOWN) is the package NAME must be, a release recent enough,
    signed; returns its signers."""
    if not zipfile.is_zipfile(path):
        raise BuildStop(f"{shown} is not an Android app, so it cannot be {name}")
    package, oldest = APP_PACKAGES[name]
    found, version, signers = app_identity(path)
    if not signers:
        raise BuildStop(f"{shown} is not signed, so it cannot be {name}")
    if found != package:
        raise BuildStop(f"{shown} is {safe(found)}, not {package}, so it cannot be {name}")
    if oldest is not None:
        numbers = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", version)
        if not numbers or tuple(map(int, numbers.groups())) < oldest:
            raise BuildStop(f"{shown} is {package} {safe(version)}; Silvering needs a release "
                            f"{'.'.join(map(str, oldest))} or later (stage 5)")
    return signers


def local_bootstrap_hash(path: pathlib.Path) -> str:
    """Hash the same trimmed token as otactl, but never make a new one if it is missing."""
    try:
        if not path.is_file():
            raise BuildStop("missing OTA bootstrap file: restore the secret from stage 5 or name it with "
                            "--bootstrap-file")
        with path.open("rb") as stream:
            data = stream.read(4097)
        token = data.decode("utf-8").strip()
    except (OSError, UnicodeDecodeError):
        raise BuildStop("cannot read the OTA bootstrap file: check --bootstrap-file (stage 5)") from None
    # otactl sends it as an HTTP header; OtaAuthenticator accepts at most 128 characters.
    if len(data) > 4096 or not re.fullmatch(r"[ -~]{40,128}", token):
        raise BuildStop("invalid OTA bootstrap file: use the secret from build-supervisor (stage 5)")
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def supervisor_bootstrap_hash(apk: pathlib.Path) -> str:
    """Read the digest actually passed to bootstrapTokenMatches, not just a string elsewhere in the APK.

    The supervisor is not minified. javac inlines BuildConfig.BOOTSTRAP_TOKEN_SHA256. Accept only the
    known call shape; tools/check.py checks it against a fresh release without needing the owner's secret.
    """
    import dex_guard

    try:
        with zipfile.ZipFile(apk) as archive:
            dex = [e for e in archive.infolist() if re.fullmatch(r"classes\d*\.dex", e.filename)]
            if len(dex) != 1 or dex[0].filename != "classes.dex" or dex[0].file_size > 4 << 20:
                raise BuildStop("unexpected OTA supervisor code: rebuild with build-supervisor (stage 5)")
        lines = dex_guard.disassemble(apk).splitlines()
    except (RuntimeError, OSError, zipfile.BadZipFile, zlib.error, EOFError):
        # Do not include tool output: even a failed disassembly can contain the digest.
        raise BuildStop("cannot inspect the OTA bootstrap check: verify the supervisor APK and the Android "
                        "SDK's dexdump (stage 5)") from None

    method = "] dev.mirror.repurpose.updater.OtaAuthenticator.requireBootstrapToken:(Ljava/lang/String;)V"
    starts = [i for i, line in enumerate(lines) if line.rstrip().endswith(method)]
    if len(starts) == 1 and starts[0] + 2 < len(lines):
        load = re.search(r'\|0000: const-string (v\d+), "([0-9a-f]{64})" //', lines[starts[0] + 1])
        call = re.search(r"\|0002: invoke-static \{(v\d+), (v\d+)\}, Ldev/mirror/repurpose/updater/"
                         r"OtaAuthenticator;\.bootstrapTokenMatches:\(Ljava/lang/String;Ljava/lang/String;\)Z //",
                         lines[starts[0] + 2])
        if load and call and call[1] != call[2] and call[2] == load[1]:
            return load[2]
    raise BuildStop("unrecognized OTA bootstrap check: rebuild with build-supervisor from this checkout (stage 5)")


def read_list(path: pathlib.Path) -> list[str]:
    """The paths of an approved list (one per line; blank lines and lines starting with # are left out), as
    silvering/unit-files.py reads one."""
    if not path.is_file():
        raise BuildStop(f"{path} does not exist")
    if path.stat().st_size > MAX_LIST:
        raise BuildStop(f"{path} is too large for a list of paths")
    try:
        text = path.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        raise BuildStop(f"{path} is not UTF-8 text") from None
    paths = read_list_text(text.encode("utf-8"))
    if any(not unit_path(line) for line in paths):
        raise BuildStop(f"{path} holds a line that is not an absolute path")
    return paths


def local_commit() -> str:
    try:
        done = subprocess.run(["git", "-C", str(REPOSITORY), "rev-parse", "HEAD"], capture_output=True, text=True,
                              timeout=60)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise BuildStop(f"git could not name this checkout's commit ({error}): the build host must build the "
                        "commit this installer comes from (stage 5)") from None
    commit = done.stdout.strip()
    if done.returncode != 0 or not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise BuildStop("this installer is not in a git checkout, so the commit the build host must build is "
                        "unknown (stage 5)")
    return commit


def host_answer(code: int, marks: list[tuple[str, str]], what: str) -> None:
    """Raises for what the build host refused (Stop) or could not do (run again)."""
    for kind, text in marks:
        if kind == "stop":
            raise BuildStop(f"the build host: {text}")
        if kind == "again":
            raise RuntimeError(f"the build host: {text}")
    if code != 0:
        raise RuntimeError(f"the build host could not {what} (ssh exit {code}): check that `ssh HOST` works "
                           "from this computer, then run again")


def build_image(folder: pathlib.Path, run: Runner, send: Sender, root: str, checkout: str,
                apps: dict[str, pathlib.Path], bootstrap: pathlib.Path, approved: pathlib.Path | None,
                progress: Callable[[str], None]) -> dict:
    """Sends the unit's copies, the apps and any approved list to the build host (only what it does not
    hold already), and builds an image there: a test image (every unread file allowed, never to be written)
    without an approved list, else the image to write. Holds the folder's copy lock throughout, so that no
    copy replaces the files on their way."""
    mode = "approved" if approved is not None else "test"
    result = {"verdict": BUILT, "mode": mode, "problem": None, "profile": None, "kernelRelease": None,
              "sent": [], "image": None, "folder": None, "sha256": None, "unread": None, "log": None,
              "keys": None, "approvedSha256": None, "copiesSha256": None}
    holder = None
    try:
        checkout_found = inside_checkout(folder)
        if checkout_found is not None:
            raise BuildStop(f"{folder} is inside a git checkout ({checkout_found}); the board's files must stay "
                            "private")
        if not folder.is_dir():
            raise RuntimeError(f"{folder} is not a folder: copy the board's files first (stage 4)")
        if os.name != "nt" and folder.stat().st_mode & 0o077:
            raise BuildStop(f"others may read {folder}; make it private (chmod 700) and copy the board's files "
                            "again, since others may have read them")
        outputs = [folder / name for name in (COPY_LOCK, PROPOSED, IMAGE_RECORD, IMAGE_RECORD + ".part")]
        if bootstrap.resolve() in {path.resolve() for path in outputs} or (
                approved is not None and approved.is_file() and bootstrap.is_file() and approved.samefile(bootstrap)):
            raise BuildStop("--bootstrap-file must be separate from the build's outputs and --approved list")
        holder = (folder / COPY_LOCK).open("a+b")
        try:
            lock(holder)
        except OSError:
            raise RuntimeError("a copy into this folder is running: run again once it ends") from None
        sums, sums_bytes = checked_copies(folder)
        try:
            kernel = copy_kernel(folder / "system.tar")
        except (ValueError, tarfile.TarError) as error:
            raise BuildStop(f"the unit's /system copy does not tell its kernel: {error}") from None
        result["kernelRelease"] = kernel["kernelRelease"]
        try:
            profiles = board_profiles()
        except (ValueError, OSError) as error:
            raise BuildStop(f"the board profiles cannot be read: {error}") from None
        profile = build_profile(kernel, profiles)["id"]
        result["profile"] = profile
        apps = {name: path.expanduser() for name, path in apps.items()}
        listed = read_list(approved) if approved is not None else None
        commit = local_commit()
        with tempfile.TemporaryDirectory(dir=folder, prefix=".send-") as staging:
            # Every file is sent from a private copy under the name the build takes, hashed after it was
            # made; the two copies are sent as they are, already hashed under the lock.
            files = {name: folder / name for _, name in COPIES}
            staged = {COPY_SUMS: sums_bytes}
            for name, path in apps.items():
                staged[name] = app_bytes(path)
            if approved is not None:
                staged[APPROVED] = approved.read_bytes()
                if read_list_text(staged[APPROVED]) != listed:
                    raise RuntimeError(f"{approved} changed while it was read: run again")
            for name, data in staged.items():
                with create_private(pathlib.Path(staging) / name) as stream:
                    stream.write(data)
                files[name] = pathlib.Path(staging) / name
                sums[name] = hashlib.sha256(data).hexdigest()
            result["approvedSha256"] = sums.get(APPROVED)
            result["copiesSha256"] = hashlib.sha256(sums_bytes).hexdigest()
            signers = {name: checked_app(name, files[name], path) for name, path in apps.items()}
            if len(set(signers.values())) != 1:
                raise BuildStop("Mirror Home and the OTA supervisor are signed with different keys, and the "
                                "supervisor updates only a Mirror Home signed as it is: build both with your "
                                "release key (stage 5)")
            expected = local_bootstrap_hash(bootstrap)
            if supervisor_bootstrap_hash(files["MirrorUpdater.apk"]) != expected:
                raise BuildStop("the OTA supervisor does not match the local bootstrap secret. Check "
                                "--bootstrap-file and --updater, or rerun build-supervisor (stage 5) after "
                                "tools/check.py, which builds with a placeholder")
            progress(f"Checking the build host (checkout {checkout} at {commit[:12]}, folder {root})")
            code, marks = run(BUILD_PREPARE, [root, checkout, profile, commit])
            host_answer(code, marks, "be checked")
            held = {}
            incoming = None
            for kind, text in marks:
                if kind == "have":
                    name, _, digest = text.partition(" ")
                    held[name] = digest
                elif kind == "ready":
                    incoming = text
            if incoming is None or not INCOMING.fullmatch(incoming) or ".." in incoming.split("/"):
                raise RuntimeError("the build host did not name a folder for the files: run again")
            wanted = [name for name in files if held.get(name) != sums[name]]
            result["sent"] = wanted
            if wanted:
                paths = [files[name] for name in wanted]
                size = sum(path.stat().st_size for path in paths)
                progress(f"Sending {', '.join(wanted)} ({size / 1e6:,.1f} MB)")
                code = send(paths, incoming)
                if code != 0:
                    raise RuntimeError(f"the files could not be sent (scp exit {code}): run again")
            else:
                progress("The build host already holds every file")
        progress("Building " + ("a test image" if mode == "test" else "the image to write")
                 + " (minutes; the first build on a host about twenty)")
        code, marks = run(BUILD_RUN, [root, checkout, profile, mode, commit, incoming,
                                      *(f"{name}={sums[name]}" for name in files)])
        for kind, text in marks:
            if kind == "log":
                result["log"] = text or None
            elif kind == "keys":
                result["keys"] = text or None
        host_answer(code, marks, "build")
        answers = [text for kind, text in marks if kind == "result"]
        try:
            built = json.loads(answers[-1])
            image, line, unread = built["image"], built["sha256"], built["unread"]
            if not (isinstance(image, str) and IMAGE_NAME.fullmatch(image) and isinstance(line, list)
                    and len(line) == 2 and isinstance(line[0], str) and SHA256.fullmatch(line[0])
                    and line[1] == "system.img" and isinstance(unread, list)
                    and all(unit_path(path) for path in unread) and unit_path(built.get("folder"))
                    and built["folder"].endswith(f"/images/{image}")):
                raise ValueError
        except (IndexError, ValueError, KeyError, TypeError):
            raise RuntimeError("the build host built an image but did not say which: run again") from None
        if local_bootstrap_hash(bootstrap) != expected:
            raise BuildStop("the OTA bootstrap secret changed during the build: do not write this image")
        result.update(image=image, folder=built["folder"], sha256=line[0], unread=sorted(set(unread)))
        if listed is not None and result["unread"] != listed:
            raise BuildStop(f"the image lacks other files than {approved} lists: do not write it")
    except BuildStop as error:
        result.update(verdict=STOP, problem=str(error))
    except (RuntimeError, OSError) as error:
        result.update(verdict=AGAIN, problem=str(error))
    finally:
        if holder is not None:
            holder.close()
    return result


def read_list_text(data: bytes) -> list[str] | None:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return sorted({line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#")})


def ssh_runner(ssh: str, host: str, echo: Callable[[str], None]) -> Runner:
    """Runs a script with bash on the build host, showing what it prints, and collects its MIRROR-BUILD lines."""
    import threading

    def run(script: str, arguments: list[str]) -> tuple[int, list[tuple[str, str]]]:
        command = [ssh, *SSH_OPTIONS, "--", host, "bash -s -- " + " ".join(shlex.quote(a) for a in arguments)]
        try:
            process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        except OSError as error:
            raise RuntimeError(f"ssh could not be started ({error})") from None

        def feed():
            try:
                process.stdin.write(script.encode("utf-8"))
                process.stdin.close()
            except OSError:
                pass

        feeder = threading.Thread(target=feed, daemon=True)
        feeder.start()
        marks = []
        for raw in process.stdout:
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            if line.startswith(BUILD_MARK):
                kind, _, text = line[len(BUILD_MARK):].partition(" ")
                marks.append((kind, text))
            else:
                echo(line)
        process.stdout.close()
        code = process.wait()
        feeder.join(5)
        return code, marks

    return run


def scp_sender(scp: str, host: str) -> Sender:
    def send(paths: list[pathlib.Path], target: str) -> int:
        try:
            return subprocess.run([scp, "-q", *SSH_OPTIONS, "--", *map(str, paths), f"{host}:{target}/"]).returncode
        except OSError as error:
            raise RuntimeError(f"scp could not be started ({error})") from None

    return send


def print_build(result: dict, host: str, folder: pathlib.Path) -> None:
    if result["verdict"] != BUILT:
        print(f"Build: {'STOP' if result['verdict'] == STOP else 'RUN AGAIN'}: {result['problem']}")
        if result["log"]:
            print(f"  The build's log on {host}: {result['log']}")
        return
    count = len(result["unread"])
    if result["mode"] == "test":
        print(f"Built a TEST image on {host} for profile {result['profile']}: {result['folder']}. Never write it.")
        print(f"  system.img sha256 {result['sha256']}")
        print(f"  It lacks {count} of the unit's files that could not be read; {folder / PROPOSED} lists them.")
        print("  Decide whether to go on without them (stage 6). If you do, save that list as "
              f"{folder / APPROVED} and run build again with --approved {folder / APPROVED}.")
        if result["keys"]:
            print(f"  If this was the build host's first build, back up its keys now ({result['keys']}).")
    else:
        print(f"Built the image to write on {host} for profile {result['profile']}: {result['folder']}")
        print(f"  system.img sha256 {result['sha256']}")
        print(f"  It lacks the {count} files {APPROVED} lists; {folder / IMAGE_RECORD} names it. Next: fetch "
              "copies it to this computer (stage 7); stage 9 uses its file_contexts.")
    if result["log"]:
        print(f"  The build's log on {host}: {result['log']}")


def command_build(arguments: argparse.Namespace) -> int:
    host = arguments.host
    problems = remote_problems(host, arguments.root, arguments.checkout)
    if problems:
        print("Could not build: " + "; ".join(problems), file=sys.stderr)
        return 1
    ssh, scp = shutil.which("ssh"), shutil.which("scp")
    folder = pathlib.Path(arguments.unit).expanduser().resolve()
    apps = {"MirrorHome.apk": pathlib.Path(arguments.mirror_home) if arguments.mirror_home
            else DEFAULT_APPS["MirrorHome.apk"],
            "MirrorUpdater.apk": pathlib.Path(arguments.updater) if arguments.updater
            else DEFAULT_APPS["MirrorUpdater.apk"]}
    approved = pathlib.Path(arguments.approved).expanduser() if arguments.approved else None
    result = build_image(folder, ssh_runner(ssh, host, lambda line: say(line, error=True)), scp_sender(scp, host),
                         arguments.root, arguments.checkout, apps, pathlib.Path(arguments.bootstrap_file),
                         approved, lambda line: say(line, error=True))
    if result["verdict"] == BUILT and result["mode"] == "test":
        try:
            with create_private(folder / PROPOSED) as stream:
                stream.write("".join(f"{path}\n" for path in result["unread"]).encode("utf-8"))
        except OSError as error:
            result.update(verdict=AGAIN, problem=f"the list of unread files could not be saved ({error}): run again")
    elif result["verdict"] == BUILT:
        try:
            save_image_record(folder, result)
        except OSError as error:
            result.update(verdict=AGAIN, problem=f"{IMAGE_RECORD} could not be saved ({error}): run again")
    if arguments.json:
        print(json.dumps({"schema": "mirror-install-build/1", **result}, indent=1))
    else:
        print_build(result, host, folder)
    return BUILD_EXIT[result["verdict"]]


# ---------------------------------------------------------------------------
# The userdata image: built on the build host for the unit's partition, with this computer's ADB key.
# ---------------------------------------------------------------------------

MADE = "made"
USERDATA_EXIT = {MADE: 0, AGAIN: 1, STOP: 3}
DEFAULT_ADB_KEY = pathlib.Path.home() / ".android" / "adbkey.pub"
MAX_KEY_FILE = 4096
MAX_DATA_FILE = 1 << 16
RUN_FOLDER = re.compile(r"/[A-Za-z0-9._/-]*/userdata/run\.[A-Za-z0-9]{8}")
USERDATA_PARTS = ("userdata.img", "userdata.img.sha256")
# Everything userdata.sh puts in the new userdata (paths under /data), as the board's init.rc owns and the
# unit's file_contexts labels each: type and mode, owner, group, SELinux type. Read back from the image
# before it is kept; adbd reads the key only through these labels, and the unit has no screen to fall back on.
USERDATA_TREE = {"": (0o40755, 0, 0, "system_data_file"),
                 "lost+found": (0o40700, 0, 0, "system_data_file"),
                 "misc": (0o41771, 1000, 9998, "system_data_file"),
                 "misc/adb": (0o42750, 1000, 2000, "adb_keys_file"),
                 "misc/adb/adb_keys": (0o100640, 1000, 2000, "adb_keys_file"),
                 "property": (0o40700, 0, 0, "property_data_file"),
                 "property/persist.sys.usb.config": (0o100600, 0, 0, "property_data_file")}
USB_CONFIG = b"mtp,adb"

Fetcher = Callable[[list[str], pathlib.Path], int]

# Finds the image folder holding the flashing computer's system.img (by its sha256, hashed again) and the
# file_contexts `build` left beside it; under the build's lock, runs userdata.sh from a new work tree of this
# computer's commit into a private run folder, which it names (the installer fetches from it, then removes it).
USERDATA_RUN = "main() {\n" + BUILD_HOST_COMMON + r"""
set -u
root=$(home "$1"); checkout=$(home "$2"); commit=$3; want=$4; size=$5; key=$6
for tool in git sha256sum python3 flock docker mktemp base64; do
    command -v "$tool" >/dev/null 2>&1 || stop "the build host has no $tool"
done
case $root$checkout in
    *[!A-Za-z0-9._/-]*) stop "use folders whose names hold only letters, digits, '.', '_', '-' and '/': $root, $checkout" ;;
esac
case $root in /*) ;; *) stop "$root is not a full path" ;; esac
git -C "$checkout" rev-parse --git-dir >/dev/null 2>&1 || stop "$checkout is not a git checkout: clone the repository there (stage 5)"
git -C "$checkout" cat-file -e "$commit^{commit}" 2>/dev/null \
    || stop "the build host's checkout $checkout lacks this computer's commit $commit: fetch it there (git -C $checkout fetch)"
[ -d "$root/src/.repo" ] || stop "no sources in $root/src: run silvering/sync.sh (stage 5)"
umask 077
# None of the folders this run writes in, nor the lock, may lead elsewhere through a link.
for path in "$root/images" "$root/userdata" "$root/worktrees" "$root/build.lock"; do
    [ ! -L "$path" ] || stop "$path must not be a link"
done
[ -d "$root/images" ] || stop "$root/images holds no images: build the image first (stage 6)"
outside_work_trees "$root/images"
outside_work_trees "$root/userdata"
# The lock first, so that no build replaces the image or its labels while they are found and used.
exec 9>>"$root/build.lock" || again "cannot open $root/build.lock"
flock -n 9 || again "a build is running in $root: run again once it ends"
found=
for sums in "$root"/images/*/system.img.sha256; do
    [ -f "$sums" ] && [ ! -L "$sums" ] && [ ! -L "${sums%/*}" ] || continue
    set -f
    set -- $(head -c 1024 "$sums")
    set +f
    [ "${1:-}" = "$want" ] && [ "${2:-}" = system.img ] && [ $# -eq 2 ] || continue
    [ -z "$found" ] || stop "two image folders hold this system.img ($found, ${sums%/*}): remove the one you will not write"
    found=${sums%/*}
done
[ -n "$found" ] || stop "no folder in $root/images holds this system.img (sha256 $want): fetch it with install.py fetch (stage 7)"
[ -f "$found/system.img" ] && [ ! -L "$found/system.img" ] || stop "$found holds no system.img"
got=$(sha256sum < "$found/system.img" | cut -d' ' -f1) || again "cannot read $found/system.img"
[ "$got" = "$want" ] || stop "$found/system.img is not what its system.img.sha256 records: build the image again (stage 6)"
contexts=$found/file_contexts
[ -f "$contexts" ] && [ ! -L "$contexts" ] \
    || stop "$found holds no file_contexts beside system.img (an image built before the installer's build stage): build it again with build --approved (stage 6)"
say image "$found"
mkdir -p "$root/userdata" "$root/worktrees" && chmod 700 "$root/userdata" || again "cannot make $root/userdata"
find "$root/userdata" -mindepth 1 -maxdepth 1 -name 'run.????????' -mmin +1440 -exec rm -rf {} + 2>/dev/null
run=$(mktemp -d "$root/userdata/run.XXXXXXXX") || again "cannot make a folder in $root/userdata"
tree=
kept=
cleanup() {
    if [ -n "$tree" ]; then
        git -C "$checkout" worktree remove --force "$tree" >/dev/null 2>&1
        rm -rf "$tree"
    fi
    [ -n "$kept" ] || rm -rf "$run"
}
trap cleanup EXIT
printf '%s' "$key" | base64 -d > "$run/adbkey.pub" 2>/dev/null || stop "the ADB key did not arrive whole"
tree=$(mktemp -d "$root/worktrees/userdata.XXXXXXXX") && rmdir "$tree" || again "cannot make a work tree folder"
git -C "$checkout" worktree add -q --detach "$tree" "$commit" >/dev/null 2>&1 \
    || again "git cannot make a work tree of $commit from $checkout"
[ "$(git -C "$tree" rev-parse HEAD)" = "$commit" ] || stop "the work tree is not at $commit"
( cd "$tree/silvering" && SILVERING_ROOT=$root FILE_CONTEXTS=$contexts \
    bash ./userdata.sh "$size" "$run/adbkey.pub" "$run/userdata.img" ) 2>&1
code=$?
[ "$code" -eq 0 ] || stop "userdata.sh failed (exit $code); its output is above"
[ -f "$run/userdata.img" ] && [ -f "$run/userdata.img.sha256" ] || stop "userdata.sh made no userdata.img"
rm -f "$run/adbkey.pub"
say sha256 "$(cut -d' ' -f1 < "$run/userdata.img.sha256")"
kept=1
say result "$run"
}
main "$@" </dev/null
"""

USERDATA_CLEAN = "main() {\n" + BUILD_HOST_COMMON + r"""
root=$(home "$1"); run=$2
# Only a folder USERDATA_RUN made: run. and eight letters or digits (no /), straight under $root/userdata.
case ${run#"$root"/userdata/} in
    run.[A-Za-z0-9][A-Za-z0-9][A-Za-z0-9][A-Za-z0-9][A-Za-z0-9][A-Za-z0-9][A-Za-z0-9][A-Za-z0-9]) ;;
    *) stop "$run is not a userdata run folder" ;;
esac
[ "${run%/*}" = "$root/userdata" ] && [ ! -L "$root/userdata" ] && [ ! -L "$run" ] \
    || stop "$run is not a userdata run folder"
rm -rf "$run" || again "cannot remove $run"
}
main "$@" </dev/null
"""


def adb_key_line_text(raw: bytes) -> bytes:
    """The line userdata.sh writes to /data/misc/adb/adb_keys for an ADB public key file's bytes (adbkey.pub),
    checked as userdata.sh and Android 6's adbd read one: base64 of a 2048-bit RSAPublicKey (len 64, n0inv,
    n[64], rr[64], exponent, little-endian), then a name. Raises ValueError saying why it is not one."""
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError:
        raise ValueError("not plain text") from None
    lines = [line for line in text.splitlines() if line.strip()]
    if len(lines) != 1:
        raise ValueError(f"{len(lines)} lines, not one")
    fields = lines[0].strip().split(None, 1)
    try:
        blob = base64.b64decode(fields[0], validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("not base64") from None
    if len(blob) != 524:
        raise ValueError(f"{len(blob)} bytes, not 524")
    words = struct.unpack("<131I", blob)
    n = int.from_bytes(blob[8:264], "little")
    if words[0] != 64:
        raise ValueError(f"length {words[0]}, not 64 words")
    if n.bit_length() != 2048 or n % 2 == 0:
        raise ValueError("the modulus is not an odd 2048-bit number")
    if (words[1] * n) % (1 << 32) != (1 << 32) - 1:
        raise ValueError("n0inv does not match the modulus")
    if int.from_bytes(blob[264:520], "little") != pow(2, 4096, n):
        raise ValueError("rr does not match the modulus")
    if words[130] not in (3, 65537):
        raise ValueError(f"exponent {words[130]}")
    name = re.sub(r"[^\x21-\x7e ]", "", fields[1]).strip() if len(fields) > 1 else ""
    return (base64.b64encode(blob).decode("ascii") + " " + (name or "owner") + "\n").encode("ascii")


def adb_key_line(path: pathlib.Path) -> tuple[bytes, bytes]:
    """An ADB public key file's bytes and the line userdata.sh writes for it (adb_key_line_text)."""
    try:
        if path.stat().st_size > MAX_KEY_FILE:
            raise BuildStop(f"{path} is not an ADB public key (adbkey.pub): too large")
        raw = path.read_bytes()
    except FileNotFoundError:
        raise BuildStop(f"{path} does not exist: run `adb devices` once on this computer to make its key, or "
                        "name it with --key") from None
    except OSError as error:
        raise BuildStop(f"{path} cannot be read: {error}") from None
    try:
        return raw, adb_key_line_text(raw)
    except ValueError as error:
        raise BuildStop(f"{path} is not an ADB public key (adbkey.pub): {error}") from None


def partition_bytes(text: str) -> int:
    """A userdata partition's size as `plan` prints it (0x hex) or in decimal; hex without 0x is refused, since
    it would read as decimal."""
    if re.fullmatch(r"0[xX][0-9a-fA-F]{1,16}", text):
        size = int(text, 16)
    elif re.fullmatch(r"[1-9][0-9]{0,18}", text):
        size = int(text)
    else:
        raise BuildStop(f"--size {safe(text)} is not a number of bytes: use it as `plan` printed it, with 0x")
    if not USERDATA_RANGE[0] <= size <= USERDATA_RANGE[1]:
        raise BuildStop(f"--size {size} is not between 1 and 64 GiB, so it is not a MIRROR's userdata partition")
    return size


def userdata_tree(image: pathlib.Path) -> dict[str, tuple[int, int, int, str | None, bytes | None]]:
    """Every entry of a userdata image's file system (paths under /data, "" for /data itself): its type and
    mode, owner, group, SELinux label and, for a file, its bytes. Raises ValueError when it cannot be read or
    holds more than userdata.sh ever puts there."""
    found = {}
    with image.open("rb") as stream:
        file_system = ext4image.Ext4(ext4image.Unpacked(stream, os.fstat(stream.fileno()).st_size))
        pending = [("", file_system.inode(ext4image.ROOT_INODE))]
        while pending:
            path, inode = pending.pop()
            if len(found) >= 4 * len(USERDATA_TREE):
                raise ValueError("it holds more than userdata.sh puts in it")
            if path in found:
                raise ValueError(f"it holds /data/{path} twice")
            label = file_system.attributes(inode).get((ext4image.SELINUX_INDEX, ext4image.SELINUX_NAME))
            data = None
            if stat.S_ISDIR(inode["mode"]):
                names = [name for name, _ in file_system.directory(inode)]
                if len(names) != len(set(names)):
                    raise ValueError(f"{('/data/' + path).rstrip('/')} names an entry twice")
                pending += [(f"{path}/{name.decode('utf-8', 'replace')}".lstrip("/"), file_system.inode(number))
                            for name, number in file_system.directory(inode)]
            elif stat.S_ISREG(inode["mode"]):
                if inode["size"] > MAX_DATA_FILE:
                    raise ValueError(f"/data/{path} is larger than userdata.sh writes")
                data = b"".join(file_system.data(inode))
            found[path] = (inode["mode"], inode["uid"], inode["gid"],
                           label.decode("ascii", "replace") if label is not None else None, data)
    return found


def check_userdata(image: pathlib.Path, hash_file: pathlib.Path, sha256: str, size: int, key_line: bytes) -> dict:
    """Whether a fetched userdata image is the one the build host made, for this partition, with this key, and
    holds only what userdata.sh puts there, owned and labelled as the board's init.rc and file_contexts make it."""
    try:
        checked = check_image(image, hash_file)
    except ValueError as error:
        raise RuntimeError(f"the fetched userdata.img cannot be used: {error}: run again") from None
    if checked["sha256"] != sha256:
        raise RuntimeError(f"the fetched userdata.img.sha256 records {checked['sha256']}, the build host "
                           f"{sha256}: run again")
    wanted = (size - CRYPT_FOOTER) // 4096 * 4096
    if checked["afterFileSystem"] == "unknown" or checked["unpackedBytes"] != checked["fileSystemBytes"]:
        raise BuildStop("userdata.img holds bytes after its file system, which userdata.sh never writes")
    if checked["fileSystemBytes"] != wanted:
        raise BuildStop(f"userdata.img holds a {checked['fileSystemBytes']}-byte file system, not the {wanted} "
                        f"bytes a {size}-byte partition takes: the build host's userdata.sh is not this "
                        "computer's")
    try:
        tree = userdata_tree(image)
    except ValueError as error:
        raise BuildStop(f"userdata.img cannot be read as userdata.sh makes it: {error}") from None
    if sorted(tree) != sorted(USERDATA_TREE):
        others = sorted(set(tree) ^ set(USERDATA_TREE))
        raise BuildStop("userdata.img does not hold exactly what userdata.sh puts in it: "
                        + ", ".join(f"/data/{path}".rstrip("/") for path in others))
    contents = {"misc/adb/adb_keys": key_line, "property/persist.sys.usb.config": USB_CONFIG}
    for path, (mode, uid, gid, kind) in USERDATA_TREE.items():
        found_mode, found_uid, found_gid, label, data = tree[path]
        shown = f"/data/{path}".rstrip("/")
        if (found_mode, found_uid, found_gid) != (mode, uid, gid):
            raise BuildStop(f"{shown} in userdata.img is {found_uid}:{found_gid} {found_mode:o}, not "
                            f"{uid}:{gid} {mode:o}")
        if label != f"u:object_r:{kind}:s0\0":
            raise BuildStop(f"{shown} in userdata.img is labelled {safe((label or 'nothing').rstrip(chr(0)))}, "
                            f"not u:object_r:{kind}:s0: adbd could not read the key")
        if path in contents and data != contents[path]:
            raise BuildStop(f"{shown} in userdata.img is not "
                            + ("this computer's ADB key" if path.endswith("adb_keys") else USB_CONFIG.decode()))
    return checked


def place_new(source: pathlib.Path, target: pathlib.Path) -> None:
    """Puts SOURCE at TARGET only if nothing is there yet (FileExistsError otherwise): never replaces a file.
    Once it returns, or raises after TARGET exists, TARGET is this file; on POSIX SOURCE stays as a second name,
    for its temporary folder to remove."""
    if os.name == "nt":
        os.rename(source, target)  # Windows' rename never replaces an existing file
    else:
        os.link(source, target)


def make_userdata(folder: pathlib.Path, run: Runner, fetch: Fetcher, root: str, checkout: str, size_text: str,
                  key: pathlib.Path, progress: Callable[[str], None]) -> dict:
    """Builds userdata.img on the build host for a partition of SIZE bytes with this computer's ADB key, using the
    file_contexts beside the image folder that holds this folder's system.img, fetches it and its sha256 into
    the folder once both are checked, and removes the build host's copy."""
    result = {"verdict": MADE, "problem": None, "image": None, "sha256": None, "partitionBytes": None,
              "fileSystemBytes": None, "hostCopy": None}
    remote = None
    try:
        if not folder.is_dir():
            raise BuildStop(f"{folder} is not a folder: fetch system.img into it first (stage 7)")
        present = [name for name in USERDATA_PARTS if (folder / name).exists()]
        if present:
            raise BuildStop(f"{folder} already holds {', '.join(present)}: remove {'them' if len(present) > 1 else 'it'} "
                            "first, if that image is not the one to write")
        size = partition_bytes(size_text)
        result["partitionBytes"] = size
        try:
            system = check_image(folder / "system.img", folder / "system.img.sha256")
        except (OSError, ValueError) as error:
            raise BuildStop(f"{folder} holds no checked system.img ({error}): fetch it with install.py fetch "
                            "(stage 7)") from None
        raw, key_line = adb_key_line(key)
        commit = local_commit()
        progress(f"Building userdata.img on the build host for a {size}-byte partition (system.img sha256 "
                 f"{system['sha256'][:12]}..., commit {commit[:12]})")
        code, marks = run(USERDATA_RUN, [root, checkout, commit, system["sha256"], f"{size:#x}",
                                         base64.b64encode(raw).decode("ascii")])
        named = None
        for kind, text in marks:
            if kind == "image":
                result["image"] = text
            elif kind == "result":
                named = text
        # Only a run folder of the form USERDATA_RUN makes is ever fetched from or removed.
        if named is not None and RUN_FOLDER.fullmatch(named) and ".." not in named.split("/"):
            remote = named
        host_answer(code, marks, "build userdata.img")
        sha256 = next((text for kind, text in marks if kind == "sha256"), "")
        if remote is None or not SHA256.fullmatch(sha256):
            raise RuntimeError("the build host made userdata.img but did not say where: run again")
        with tempfile.TemporaryDirectory(dir=folder, prefix=".userdata-") as staging:
            arrived = pathlib.Path(staging)
            progress("Fetching userdata.img")
            code = fetch([f"{remote}/{name}" for name in USERDATA_PARTS], arrived)
            if code != 0:
                raise RuntimeError(f"userdata.img could not be fetched (scp exit {code}): run again")
            if sorted(entry.name for entry in arrived.iterdir()) != sorted(USERDATA_PARTS):
                raise RuntimeError("the fetch did not bring userdata.img and its .sha256 alone: run again")
            checked = check_userdata(arrived / USERDATA_PARTS[0], arrived / USERDATA_PARTS[1], sha256, size,
                                     key_line)
            # The labels came from the image folder holding this system.img: it must still be the one here.
            try:
                same = identity((folder / "system.img").stat()) == system["identity"] \
                    and recorded_hash(folder / "system.img.sha256", "system.img") == system["sha256"]
            except (OSError, ValueError):
                same = False
            if not same:
                raise RuntimeError(f"system.img in {folder} changed while userdata.img was made for it: run again")
            placed = []
            try:
                for name in USERDATA_PARTS:
                    place_new(arrived / name, folder / name)
                    placed.append(name)
            except BaseException as error:
                for name in placed:
                    (folder / name).unlink(missing_ok=True)
                if isinstance(error, FileExistsError):
                    raise RuntimeError(f"{folder} gained a userdata.img while this ran: run again") from None
                raise
        result.update(sha256=checked["sha256"], fileSystemBytes=checked["fileSystemBytes"])
    except BuildStop as error:
        result.update(verdict=STOP, problem=str(error))
    except (RuntimeError, OSError) as error:
        result.update(verdict=AGAIN, problem=str(error))
    finally:
        if remote is not None:
            try:
                code, marks = run(USERDATA_CLEAN, [root, remote])
                result["hostCopy"] = "removed" if code == 0 else remote
            except RuntimeError:
                result["hostCopy"] = remote
    return result


def scp_fetcher(scp: str, host: str) -> Fetcher:
    def fetch(paths: list[str], target: pathlib.Path) -> int:
        try:
            return subprocess.run([scp, "-q", *SSH_OPTIONS, "--", *(f"{host}:{path}" for path in paths),
                                   str(target)]).returncode
        except OSError as error:
            raise RuntimeError(f"scp could not be started ({error})") from None

    return fetch


def remote_problems(host: str, root: str, checkout: str) -> list[str]:
    """What is wrong with the build host and its folders as given, and whether ssh and scp are there."""
    problems = []
    if not BUILD_HOST.fullmatch(host):
        problems.append(f"--host {safe(host)} is not a host name or user@host")
    elif len(host) == 1:
        problems.append(f"--host {safe(host)}: scp reads a name of one letter as a drive; use user@{safe(host)} "
                        "or a longer name")
    for option, value in (("--root", root), ("--checkout", checkout)):
        if not REMOTE_FOLDER.fullmatch(value) or ".." in value.split("/"):
            problems.append(f"{option} {safe(value)}: use a folder under ~ or a full path of plain names")
    if not shutil.which("ssh") or not shutil.which("scp"):
        problems.append("ssh and scp are needed (OpenSSH; Windows has it as an optional feature)")
    return problems


def print_userdata(result: dict, folder: pathlib.Path) -> None:
    if result["verdict"] != MADE:
        print(f"Userdata: {'STOP' if result['verdict'] == STOP else 'RUN AGAIN'}: {result['problem']}")
    else:
        print(f"Made userdata.img for a {result['partitionBytes']}-byte userdata partition: {folder / 'userdata.img'}")
        print(f"  sha256 {result['sha256']}; a {result['fileSystemBytes']}-byte file system holding this computer's "
              f"ADB key, with the SELinux labels beside {result['image']}")
        print("  Next: run plan again (stage 9).")
    if result["hostCopy"] not in (None, "removed"):
        print(f"  The build host's copy in {result['hostCopy']} could not be removed; a later run removes it once "
              "it is a day old.")


def command_userdata(arguments: argparse.Namespace) -> int:
    problems = remote_problems(arguments.host, arguments.root, arguments.checkout)
    if problems:
        print("Could not make userdata.img: " + "; ".join(problems), file=sys.stderr)
        return 1
    ssh, scp = shutil.which("ssh"), shutil.which("scp")
    folder = pathlib.Path(arguments.images).expanduser().resolve()
    key = pathlib.Path(arguments.key).expanduser() if arguments.key else DEFAULT_ADB_KEY
    result = make_userdata(folder, ssh_runner(ssh, arguments.host, lambda line: say(line, error=True)),
                           scp_fetcher(scp, arguments.host), arguments.root, arguments.checkout, arguments.size,
                           key, lambda line: say(line, error=True))
    if arguments.json:
        print(json.dumps({"schema": "mirror-install-userdata/1", **result}, indent=1))
    else:
        print_userdata(result, folder)
    return USERDATA_EXIT[result["verdict"]]


# ---------------------------------------------------------------------------
# The fetch: the image `build --approved` made, copied from the build host into a new images folder.
# ---------------------------------------------------------------------------

FETCHED = "fetched"
FETCH_EXIT = {FETCHED: 0, AGAIN: 1, STOP: 3}
IMAGE_RECORD = "image-to-write.json"
IMAGE_RECORD_SCHEMA = "mirror-install-image/1"
SYSTEM_PARTS = ("system.img", "system.img.sha256")
MAX_RECORD = 1 << 20


def save_image_record(folder: pathlib.Path, result: dict) -> None:
    """Names, in the unit's folder, the image an approved build made: `fetch` copies that one and no other.
    Replaced whole, so that it never names half of one image and half of another."""
    record = {"schema": IMAGE_RECORD_SCHEMA, "profile": result["profile"], "image": result["image"],
              "folder": result["folder"], "sha256": result["sha256"], "approvedSha256": result["approvedSha256"],
              "copiesSha256": result["copiesSha256"], "unread": result["unread"]}
    part = folder / (IMAGE_RECORD + ".part")
    with create_private(part) as stream:
        stream.write(json.dumps(record, indent=1).encode("utf-8"))
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(part, folder / IMAGE_RECORD)


def read_image_record(folder: pathlib.Path) -> dict:
    """The image `build --approved` last made for the unit in FOLDER, as it named it; BuildStop if none."""
    path = folder / IMAGE_RECORD
    try:
        if path.stat().st_size > MAX_RECORD:
            raise BuildStop(f"{path} is not one build wrote: too large")
        record = json.loads(path.read_bytes())
    except FileNotFoundError:
        raise BuildStop(f"{folder} names no image to write ({IMAGE_RECORD}): build it with build --approved "
                        "(stage 6); a test image is never fetched") from None
    except (OSError, ValueError) as error:
        raise BuildStop(f"{path} cannot be read ({error}): build the image again with build --approved") from None
    image, folder_name = record.get("image") if isinstance(record, dict) else None, None
    try:
        folder_name = record["folder"]
        if not (record["schema"] == IMAGE_RECORD_SCHEMA and isinstance(image, str) and IMAGE_NAME.fullmatch(image)
                and unit_path(folder_name) and folder_name.endswith(f"/images/{image}")
                and REMOTE_FOLDER.fullmatch(folder_name) and ".." not in folder_name.split("/")
                and all(isinstance(record[key], str) and SHA256.fullmatch(record[key])
                        for key in ("sha256", "approvedSha256", "copiesSha256"))
                and isinstance(record["profile"], str) and isinstance(record["unread"], list)
                and all(unit_path(path) for path in record["unread"])):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise BuildStop(f"{path} is not one build wrote: build the image again with build --approved") from None
    return record


# Checks, on the build host, that the image folder the unit's record names is one an approved build made with
# the list sent then, under ROOT/images, holding the system.img its .sha256 and the record name (hashed
# again); prints the files its unit.json says the image lacks.
FETCH_CHECK = "main() {\n" + BUILD_HOST_COMMON + r"""
set -u
root=$(home "$1"); folder=$2; want=$3; listed=$4
for tool in sha256sum python3 head; do
    command -v "$tool" >/dev/null 2>&1 || stop "the build host has no $tool"
done
case $root in /*) ;; *) stop "$root is not a full path" ;; esac
case $folder in *[!A-Za-z0-9._/-]*) stop "$folder is not an image folder" ;; esac
[ "${folder%/*}" = "$root/images" ] || stop "$folder is not in $root/images: fetch takes only an image build made there (use --root)"
for path in "$root/images" "$folder" "$folder/system.img" "$folder/system.img.sha256" \
        "$folder/unread-approved.txt" "$folder/unit.json"; do
    [ ! -L "$path" ] || stop "$path must not be a link"
done
[ -d "$folder" ] || stop "$folder is gone: build the image again with build --approved (stage 6)"
[ -f "$folder/unread-approved.txt" ] \
    || stop "$folder holds no unread-approved.txt, so no approved build made it (a test image, or one built before the installer kept the list): never write it; build it with build --approved (stage 6)"
got=$(sha256sum < "$folder/unread-approved.txt" | cut -d' ' -f1) || again "cannot read $folder/unread-approved.txt"
[ "$got" = "$listed" ] || stop "$folder was built with another list of unread files than the one build --approved sent: build it again (stage 6)"
set -f
set -- $(head -c 1024 "$folder/system.img.sha256")
set +f
[ "${1:-}" = "$want" ] && [ "${2:-}" = system.img ] && [ $# -eq 2 ] \
    || stop "$folder/system.img.sha256 does not record the sha256 build named ($want): build the image again (stage 6)"
[ -f "$folder/system.img" ] || stop "$folder holds no system.img"
got=$(sha256sum < "$folder/system.img" | cut -d' ' -f1) || again "cannot read $folder/system.img"
[ "$got" = "$want" ] || stop "$folder/system.img is not what its system.img.sha256 records: build the image again (stage 6)"
python3 - "$folder" <<'EOF' || stop "cannot read unit.json in $folder"
import json, os, sys
with open(os.path.join(sys.argv[1], "unit.json")) as f:
    unit = json.load(f)
print("MIRROR-BUILD result " + json.dumps(sorted(path for path, _ in unit["unread"] + unit["unreadBuildCopy"])))
EOF
}
main "$@" </dev/null
"""


def image_profile(checked: dict, profiles: list[dict]) -> str:
    """The id of the one board profile whose kernel and module machine system.img was made for."""
    found = [profile for profile in profiles if profile["match"]["kernelRelease"] == checked["kernelRelease"]]
    if len(found) != 1:
        raise BuildStop(f"system.img was made for kernel {checked['kernelRelease']}, which "
                        + ("no board profile names" if not found else "more than one board profile names"))
    if found[0]["match"].get("moduleMachine") != checked["moduleMachine"]:
        raise BuildStop(f"system.img's Wi-Fi module is built for {checked['moduleMachine']}, not the modules "
                        f"profile {found[0]['id']} loads")
    return found[0]["id"]


def prepare_images_folder(folder: pathlib.Path) -> None:
    """A new, private images folder, outside any git checkout; an empty one is taken as it is."""
    checkout = inside_checkout(folder)
    if checkout is not None:
        raise BuildStop(f"{folder} is inside a git checkout ({checkout}); the image holds the board's files and "
                        "must stay private")
    if folder.exists():
        if not folder.is_dir() or folder.is_symlink():
            raise BuildStop(f"{folder} is not a folder")
        if any(folder.iterdir()):
            raise BuildStop(f"{folder} is not empty: fetch into a new folder, so that no other image can be "
                            "written by mistake")
    else:
        try:
            folder.mkdir(mode=0o700)
        except FileNotFoundError:
            raise BuildStop(f"{folder.parent} does not exist") from None
    if os.name != "nt":
        folder.chmod(0o700)


def fetch_image(unit: pathlib.Path, folder: pathlib.Path, run: Runner, fetch: Fetcher, root: str,
                progress: Callable[[str], None]) -> dict:
    """Copies the system.img that `build --approved` last made for the unit, and its sha256, from the build host
    into FOLDER, new and empty: only after the build host has checked that folder, and this computer the copy,
    as plan does, then a second time once in place."""
    result = {"verdict": FETCHED, "problem": None, "image": None, "folder": None, "sha256": None,
              "profile": None, "kernelRelease": None, "unread": None}
    placed, kept, holder = {}, False, None
    try:
        record = read_image_record(unit)
        result.update(image=record["image"], folder=record["folder"], profile=record["profile"])
        # The record holds for the copies it was built from, as they are on disk now and while this runs: a
        # folder copied again (another unit, or this one anew) needs its own approved build.
        try:
            holder = (unit / COPY_LOCK).open("a+b")
            lock(holder)
        except OSError:
            raise RuntimeError(f"a copy into {unit} is running: run again once it ends") from None
        try:
            _, sums_bytes = checked_copies(unit)
        except RuntimeError as error:
            raise BuildStop(str(error)) from None
        if hashlib.sha256(sums_bytes).hexdigest() != record["copiesSha256"]:
            raise BuildStop(f"{unit} no longer holds the copies the image was built from ({COPY_SUMS} differs): "
                            "build it again with build --approved (stage 6)")
        prepare_images_folder(folder)
        try:
            profiles = board_profiles()
        except (ValueError, OSError) as error:
            raise BuildStop(f"the board profiles cannot be read: {error}") from None
        progress(f"Checking {record['folder']} on the build host (system.img sha256 {record['sha256'][:12]}...)")
        code, marks = run(FETCH_CHECK, [root, record["folder"], record["sha256"], record["approvedSha256"]])
        host_answer(code, marks, "show the image")
        try:
            unread = json.loads([text for kind, text in marks if kind == "result"][-1])
            if not (isinstance(unread, list) and all(unit_path(path) for path in unread)):
                raise ValueError
        except (IndexError, ValueError):
            raise RuntimeError("the build host did not say which files the image lacks: run again") from None
        if sorted(set(unread)) != sorted(set(record["unread"])):
            raise BuildStop(f"{record['folder']} lacks other files than the approved build named: build the "
                            "image again with build --approved (stage 6)")
        result["unread"] = sorted(set(unread))
        with tempfile.TemporaryDirectory(dir=folder, prefix=".fetch-") as staging:
            arrived = pathlib.Path(staging)
            progress(f"Fetching system.img ({record['image']})")
            code = fetch([f"{record['folder']}/{name}" for name in SYSTEM_PARTS], arrived)
            if code != 0:
                raise RuntimeError(f"system.img could not be fetched (scp exit {code}): run again")
            if sorted(entry.name for entry in arrived.iterdir()) != sorted(SYSTEM_PARTS):
                raise RuntimeError("the fetch did not bring system.img and its .sha256 alone: run again")
            progress("Checking the copy: its sha256, every chunk, its file system and its kernel")
            try:
                checked = check_image(arrived / SYSTEM_PARTS[0], arrived / SYSTEM_PARTS[1], kernel=True)
            except ValueError as error:
                raise RuntimeError(f"the copy of system.img cannot be used: {error}: run again") from None
            if checked["sha256"] != record["sha256"]:
                raise RuntimeError(f"the fetched system.img.sha256 records {checked['sha256']}, the build "
                                   f"{record['sha256']}: run again")
            if checked["afterFileSystem"] == "unknown":
                raise BuildStop("system.img holds bytes after its file system that do not begin with dm-verity's "
                                "metadata")
            profile = image_profile(checked, profiles)
            if profile != record["profile"]:
                raise BuildStop(f"system.img was made for profile {profile}, but the build named {record['profile']}")
            result.update(kernelRelease=checked["kernelRelease"])
            for name in SYSTEM_PARTS:
                # Known before it is placed, so that an interruption at any point removes it, and only it.
                status = (arrived / name).stat()
                placed[name] = (status.st_dev, status.st_ino)
                place_new(arrived / name, folder / name)
        # Read again where it stays: this computer may change bytes it reads (a flipped bit in memory).
        progress("Reading system.img a second time, in place")
        try:
            second = check_image(folder / SYSTEM_PARTS[0], folder / SYSTEM_PARTS[1])
        except ValueError as error:
            raise RuntimeError(f"system.img read differently the second time ({error}): this computer may "
                               "change what it reads; test its memory, then run again") from None
        if second["sha256"] != record["sha256"] or sorted(entry.name for entry in folder.iterdir()) != sorted(SYSTEM_PARTS):
            raise RuntimeError(f"{folder} changed while system.img was fetched into it: run again")
        result["sha256"] = record["sha256"]
        kept = True
    except BuildStop as error:
        result.update(verdict=STOP, problem=str(error))
    except (RuntimeError, OSError) as error:
        result.update(verdict=AGAIN, problem=str(error))
    finally:
        # Also when interrupted: nothing stays that was not read twice, and nothing else is removed.
        if not kept:
            left = []
            for name, placed_identity in placed.items():
                try:
                    status = (folder / name).stat()
                except FileNotFoundError:
                    continue
                except OSError:
                    left.append(name)
                    continue
                try:
                    if (status.st_dev, status.st_ino) == placed_identity:
                        (folder / name).unlink()
                except OSError:
                    left.append(name)
            if left:
                result.update(verdict=STOP, problem=f"{result['problem']}; {', '.join(left)} could not be removed "
                                                    f"from {folder}: remove {'them' if len(left) > 1 else 'it'} "
                                                    "by hand, then fetch into a new folder")
        if holder is not None:
            holder.close()
    return result


def print_fetch(result: dict, folder: pathlib.Path) -> None:
    if result["verdict"] != FETCHED:
        print(f"Fetch: {'STOP' if result['verdict'] == STOP else 'RUN AGAIN'}: {result['problem']}")
        return
    print(f"Fetched the image to write ({result['image']}) into {folder}")
    print(f"  system.img sha256 {result['sha256']}: made for kernel {result['kernelRelease']}, profile "
          f"{result['profile']}; it lacks the {len(result['unread'])} files the approved list names.")
    print(f"  Next: python tools\\install.py plan --images {folder} (stage 7).")


def command_fetch(arguments: argparse.Namespace) -> int:
    problems = remote_problems(arguments.host, arguments.root, "~")
    if problems:
        print("Could not fetch: " + "; ".join(problems), file=sys.stderr)
        return 1
    ssh, scp = shutil.which("ssh"), shutil.which("scp")
    unit = pathlib.Path(arguments.unit).expanduser().resolve()
    folder = pathlib.Path(arguments.images).expanduser().resolve()
    result = fetch_image(unit, folder, ssh_runner(ssh, arguments.host, lambda line: say(line, error=True)),
                         scp_fetcher(scp, arguments.host), arguments.root, lambda line: say(line, error=True))
    if arguments.json:
        print(json.dumps({"schema": "mirror-install-fetch/1", **result}, indent=1))
    else:
        print_fetch(result, folder)
    return FETCH_EXIT[result["verdict"]]


# ---------------------------------------------------------------------------
# The plan: the images and the unit in fastboot, checked before any write.
# ---------------------------------------------------------------------------

# The only partitions the installer ever writes, in the order it writes them. boot, aboot,
# recovery and the rest stay as the factory left them: a unit whose boot is overwritten stays
# in fastboot until it gets a boot image signed for its board, which nobody hosts.
WRITABLE = ("system", "userdata")
FASTBOOT_VERSION = "35.0.1-11580240"
IMAGE_FILES = {f"{partition}{suffix}" for partition in WRITABLE for suffix in (".img", ".img.sha256")}
SPARSE_MAGIC = 0xED26FF3A
CHUNK_RAW, CHUNK_FILL, CHUNK_DONT_CARE, CHUNK_CRC32 = 0xCAC1, 0xCAC2, 0xCAC3, 0xCAC4
EXT4_MAGIC = 0xEF53
VERITY_MAGIC = 0xB001B001
SUPERBLOCK = (1024, 1024)  # offset and length in the unpacked image
# The board's fstab marks userdata encryptable=footer: its last 16 KiB stay outside the file system.
CRYPT_FOOTER = 16384
USERDATA_RANGE = (1 << 30, 64 << 30)
MAX_HASH_FILE = 1024
READY = "ready"
EXIT_CODES[READY] = 0


def flash_arguments(serial: str, partition: str, image: str) -> list[str]:
    """fastboot's arguments for one write: the only kind of write the installer builds.

    Only ``system`` and ``userdata``, each from the image of its own name.
    """
    if partition not in WRITABLE:
        raise ValueError(f"{partition!r} is never written; only {' and '.join(WRITABLE)} are")
    if image != f"{partition}.img":
        raise ValueError(f"{partition} is written only from {partition}.img, not {image!r}")
    return ["-s", serial, "flash", partition, image]


def recorded_hash(path: pathlib.Path, image: str) -> str:
    """The sha256 a ``sha256sum`` line records for ``image``; raises ValueError if it records anything else."""
    with path.open("rb") as stream:
        raw = stream.read(MAX_HASH_FILE + 1)
    lines = [line for line in raw.decode("ascii", errors="replace").splitlines() if line.strip()]
    match = re.fullmatch(r"([0-9a-f]{64}) [ *](\S+)", lines[0].strip()) \
        if len(raw) <= MAX_HASH_FILE and len(lines) == 1 else None
    if not match or match.group(2) != image:
        raise ValueError(f"{path.name} is not one sha256sum line for {image}")
    return match.group(1)


def check_superblock(superblock: bytes | None) -> int:
    """The size in bytes of the ext4 file system this superblock describes; raises ValueError
    unless the superblock is consistent.

    This tells a whole ext4 image from anything else named like one. It does not show that the
    file system mounts: the build shows that by reading the image back (stage-image.sh with
    debugfs, userdata.sh with e2fsck) before writing its sha256, and the hash ties this copy to it.
    """
    if superblock is None or struct.unpack_from("<H", superblock, 0x38)[0] != EXT4_MAGIC:
        raise ValueError("it is not an ext4 file system")
    inodes, blocks, first_block, log_block_size, blocks_per_group, inodes_per_group = (
        struct.unpack_from("<I", superblock, offset)[0] for offset in (0x00, 0x04, 0x14, 0x18, 0x20, 0x28))
    if struct.unpack_from("<I", superblock, 0x60)[0] & 0x80:
        raise ValueError("it is a 64-bit ext4 file system, which Silvering's build never makes")
    if log_block_size > 6:
        raise ValueError("its ext4 block size is not valid")
    block_size = 1024 << log_block_size
    revision, inode_size = struct.unpack_from("<I", superblock, 0x4C)[0], struct.unpack_from("<H", superblock, 0x58)[0]
    groups = -(-(blocks - first_block) // blocks_per_group) if blocks_per_group and blocks > first_block else 0
    if (first_block != (1 if block_size == 1024 else 0) or not 0 < blocks_per_group <= 8 * block_size
            or not 0 < inodes_per_group <= 8 * block_size or not groups or inodes != groups * inodes_per_group
            or (revision >= 1 and (inode_size < 128 or inode_size > block_size or inode_size & (inode_size - 1)))):
        raise ValueError("its ext4 superblock is not consistent")
    return blocks * block_size


def read_layout(stream, file_size: int) -> dict:
    """How big an image is once unpacked, its ext4 file system's size, and what follows that.

    Reads Android sparse images, walking every chunk header (a cut-off or padded file is
    refused), and raw images. Raises ValueError for anything that is not a whole ext4 image.
    ``afterFileSystem`` is None when the file system fills the image, ``verity`` when the rest
    begins with dm-verity's metadata (the build appends it and the hash tree), else ``unknown``.
    """
    stream.seek(0)
    head = stream.read(28)
    if len(head) == 28 and struct.unpack_from("<I", head)[0] == SPARSE_MAGIC:
        (_, major, _, file_header, chunk_header, block_size, total_blocks, total_chunks,
         checksum) = struct.unpack("<IHHHHIIII", head)
        if major != 1 or file_header < 28 or chunk_header < 12 or not block_size or block_size % 4:
            raise ValueError("its sparse header is not one this tool reads")
        if checksum:
            raise ValueError("it carries a sparse checksum, which this tool does not check")
        if total_chunks > total_blocks or total_chunks * chunk_header > file_size - file_header:
            raise ValueError("its header counts more chunks than it can hold")

        def read_at(offset: int, length: int) -> bytes | None:
            """Walks every chunk; the unpacked bytes at offset if all of them are data (raw or fill)."""
            stream.seek(file_header)
            found, covered, block = bytearray(length), 0, 0
            for _ in range(total_chunks):
                header = stream.read(chunk_header)
                if len(header) != chunk_header:
                    raise ValueError("it ends inside a chunk header")
                kind, _, blocks, total = struct.unpack_from("<HHII", header)
                if kind == CHUNK_CRC32:
                    raise ValueError("it carries sparse checksums, which this tool does not check")
                data = {CHUNK_RAW: blocks * block_size, CHUNK_FILL: 4, CHUNK_DONT_CARE: 0}.get(kind)
                if data is None or total - chunk_header != data or not blocks:
                    raise ValueError(f"a chunk at block {block} is not valid")
                start = stream.tell()
                if start + data > file_size:
                    raise ValueError(f"it ends inside the chunk at block {block}")
                low = max(block * block_size, offset)
                high = min((block + blocks) * block_size, offset + length)
                if low < high and kind != CHUNK_DONT_CARE:
                    if kind == CHUNK_RAW:
                        stream.seek(start + low - block * block_size)
                        piece = stream.read(high - low)
                    else:  # a fill chunk starts on a block, and blocks are whole words
                        pattern = stream.read(4)
                        piece = bytes(pattern[i % 4] for i in range(low, high)) if len(pattern) == 4 else b""
                    if len(piece) != high - low:
                        raise ValueError("it changed while it was being read")
                    found[low - offset:high - offset] = piece
                    covered += high - low
                stream.seek(start + data)
                block += blocks
            if block != total_blocks:
                raise ValueError(f"its chunks hold {block} blocks, its header says {total_blocks}")
            if stream.tell() != file_size:
                raise ValueError("it has bytes after its last chunk")
            return bytes(found) if covered == length else None

        unpacked, sparse = total_blocks * block_size, True
    else:
        def read_at(offset: int, length: int) -> bytes | None:
            stream.seek(offset)
            data = stream.read(length)
            return data if len(data) == length else None

        unpacked, sparse = file_size, False
    file_system = check_superblock(read_at(*SUPERBLOCK))
    if file_system > unpacked:
        raise ValueError(f"its file system ({file_system} bytes) is larger than the image ({unpacked})")
    after = None
    if file_system < unpacked:
        magic = read_at(file_system, 4)
        after = "verity" if magic and struct.unpack("<I", magic)[0] == VERITY_MAGIC else "unknown"
    return {"format": "sparse" if sparse else "raw", "unpackedBytes": unpacked, "fileSystemBytes": file_system,
            "afterFileSystem": after}


def image_layout(path: pathlib.Path) -> dict:
    with path.open("rb") as stream:
        return read_layout(stream, os.fstat(stream.fileno()).st_size)


def identity(status: os.stat_result) -> tuple:
    return status.st_dev, status.st_ino, status.st_size, status.st_mtime_ns


# The one kernel module Silvering loads (silvering/device/BoardConfigSilvering.mk, WIFI_DRIVER_MODULE_PATH). It is
# the unit's own, copied into the image, so its vermagic names the kernel the image was made for. The factory's
# other modules are no second word on it: the project's own unit ships one (core_ctl.ko) built for another kernel.
WIFI_MODULE = "lib/modules/wlan.ko"
MAX_MODULE = 64 << 20
MAX_LINKS = 8
KERNEL_RELEASE = re.compile(r"[0-9][A-Za-z0-9._+-]{0,63}")
PLATFORM = re.compile(r"[A-Za-z0-9._-]{1,64}")
SHT_NOBITS = 8
ET_REL = 1
# The ELF class and machine of a module for MSM8916's kernels, by the name a profile gives them.
MODULE_MACHINES = {(2, 183): "aarch64", (1, 40): "arm"}


def module_vermagic(data: bytes) -> dict:
    """The vermagic a little-endian, relocatable ARM kernel module's .modinfo section records, and the
    machine it was built for (``aarch64`` or ``arm``); raises ValueError unless it has exactly one such
    section holding exactly one, ended within it."""
    if len(data) < 64 or data[:4] != b"\x7fELF":
        raise ValueError("it is not an ELF file")
    if data[5] != 1:
        raise ValueError("it is not a little-endian ELF file")
    kind, machine = struct.unpack_from("<HH", data, 0x10)
    if kind != ET_REL or (data[4], machine) not in MODULE_MACHINES:
        raise ValueError(f"it is not a relocatable ARM module (ELF class {data[4]}, type {kind}, machine {machine})")
    built_for = MODULE_MACHINES[(data[4], machine)]
    if data[4] == 2:
        offset, (size, count, names_index), layout = (struct.unpack_from("<Q", data, 0x28)[0],
                                                      struct.unpack_from("<HHH", data, 0x3A), "<IIQQQQIIQQ")
    elif data[4] == 1:
        offset, (size, count, names_index), layout = (struct.unpack_from("<I", data, 0x20)[0],
                                                      struct.unpack_from("<HHH", data, 0x2E), "<10I")
    else:
        raise ValueError("its ELF class is not valid")
    if size != struct.calcsize(layout) or not 0 < count <= 4096 or names_index >= count \
            or offset + count * size > len(data):
        raise ValueError("its section headers are not valid")
    sections = [struct.unpack_from(layout, data, offset + index * size)[:6] for index in range(count)]

    def content(section: tuple) -> bytes:
        _, kind, _, _, start, length = section
        if kind == SHT_NOBITS:
            return b""
        if start + length > len(data):
            raise ValueError("a section lies outside the file")
        return data[start:start + length]

    names = content(sections[names_index])

    def name(section: tuple) -> bytes:
        end = names.find(b"\0", section[0])
        if section[0] >= len(names) or end < 0:
            raise ValueError("a section's name is not valid")
        return names[section[0]:end]

    found = [section for section in sections if name(section) == b".modinfo"]
    if len(found) != 1:
        raise ValueError(f"it has {len(found)} .modinfo sections, not one")
    # Only entries ended by a NUL inside the section: whatever follows the last one is not an entry.
    entries = content(found[0]).split(b"\0")[:-1]
    vermagic = [entry[len(b"vermagic="):] for entry in entries if entry.startswith(b"vermagic=")]
    if len(vermagic) != 1:
        raise ValueError(f"its .modinfo records {len(vermagic)} vermagic strings, not one")
    try:
        return {"vermagic": vermagic[0].decode("ascii"), "moduleMachine": built_for}
    except UnicodeDecodeError:
        raise ValueError("its vermagic is not plain text") from None


def image_entry(file_system: ext4image.Ext4, path: str) -> tuple[dict, str]:
    """The regular file at ``path`` (relative to the file system's root, mounted at /system), resolved as the
    kernel resolves it: one name at a time, following links (an absolute one must stay inside /system), ``..``
    only from a folder and never above /system, and a name followed by ``/`` (or by more names) only if it is
    a folder. Returns the file's inode and its path; raises ValueError if it cannot be reached."""
    root = file_system.inode(ext4image.ROOT_INODE)
    folders: list[tuple[str, dict]] = []  # the folders walked into below the root, innermost last
    pending, links = path.split("/"), 0
    while pending:
        part = pending.pop(0)
        here = folders[-1][1] if folders else root
        where = "/".join([SYSTEM_MOUNT] + [name for name, _ in folders])
        if part in ("", "."):
            continue
        if part == "..":
            if not folders:
                raise ValueError(f"{SYSTEM_MOUNT}/{WIFI_MODULE} leads above {SYSTEM_MOUNT}")
            folders.pop()
            continue
        if not stat.S_ISDIR(here["mode"]):
            raise ValueError(f"{safe(where)} is not a folder")
        found = [number for entry, number in file_system.directory(here)
                 if entry == part.encode("utf-8", "surrogateescape")]
        if len(found) != 1:
            raise ValueError(f"it holds no {safe(where)}/{safe(part)}" if not found
                             else f"it holds {safe(where)}/{safe(part)} twice")
        child = file_system.inode(found[0])
        if stat.S_ISLNK(child["mode"]):
            links += 1
            if links > MAX_LINKS:
                raise ValueError(f"{SYSTEM_MOUNT}/{WIFI_MODULE} goes through more than {MAX_LINKS} links")
            target = file_system.symlink_target(child).decode("utf-8", "surrogateescape")
            if target.startswith("/"):
                names = target.lstrip("/").split("/")
                if names[0] != SYSTEM_MOUNT.lstrip("/"):
                    raise ValueError(f"{safe(where)}/{safe(part)} links outside {SYSTEM_MOUNT} ({safe(target)})")
                folders, names = [], names[1:]
            else:
                names = target.split("/")
            pending = names + pending
            continue
        if stat.S_ISDIR(child["mode"]):
            folders.append((part, child))
            continue
        if pending:
            raise ValueError(f"{safe(where)}/{safe(part)} is not a folder")
        return child, f"{where}/{part}"
    raise ValueError(f"{SYSTEM_MOUNT}/{WIFI_MODULE} is a folder")


def image_kernel(file_system: ext4image.Ext4) -> dict:
    """The kernel an image was made for: the release its Wi-Fi module's vermagic begins with, the whole
    vermagic, and the module's path (after any links, which must stay inside /system). Raises ValueError
    when that cannot be told."""
    inode, module = image_entry(file_system, WIFI_MODULE)
    if not stat.S_ISREG(inode["mode"]):
        raise ValueError(f"its Wi-Fi module {safe(module)} is not a file")
    if inode["size"] > MAX_MODULE:
        raise ValueError(f"its Wi-Fi module {safe(module)} is {inode['size']} bytes, more than a module holds")
    try:
        found = module_vermagic(b"".join(file_system.data(inode)))
    except ValueError as error:
        raise ValueError(f"its Wi-Fi module {safe(module)} does not tell the kernel it was made for: {error}") from None
    vermagic = found["vermagic"]
    release = vermagic.split(" ")[0]
    if not KERNEL_RELEASE.fullmatch(release):
        raise ValueError(f"its Wi-Fi module {safe(module)} has a vermagic that does not begin with a kernel release "
                         f"({safe(vermagic)})")
    return {"kernelRelease": release, "vermagic": vermagic, "moduleMachine": found["moduleMachine"], "module": module}


def check_image(image: pathlib.Path, hash_file: pathlib.Path, kernel: bool = False) -> dict:
    """An image hashed and read through one open handle; raises ValueError if anything is wrong,
    including either file changing while it was checked. With ``kernel``, also the kernel the image
    was made for (``image_kernel``), read through the same handle."""
    expected = recorded_hash(hash_file, image.name)
    with image.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        digest = hashlib.sha256()
        while chunk := stream.read(1 << 20):
            digest.update(chunk)
        if digest.hexdigest() != expected:
            raise ValueError(f"{image.name}'s sha256 is {digest.hexdigest()}, but {hash_file.name} records "
                             f"{expected}")
        layout = read_layout(stream, opened.st_size)
        made_for = image_kernel(ext4image.Ext4(ext4image.Unpacked(stream, opened.st_size))) if kernel else {}
        if identity(os.fstat(stream.fileno())) != identity(opened) or identity(image.stat()) != identity(opened) \
                or recorded_hash(hash_file, image.name) != expected:
            raise ValueError(f"{image.name} or its hash changed while it was being checked")
    return {"sha256": expected, **layout, **made_for, "identity": identity(opened)}


def unchanged(folder: pathlib.Path, names: list[str], images: dict) -> bool:
    """Whether the folder still holds exactly what was checked: the same names, the same image
    files and the same recorded hashes."""
    try:
        return (sorted(entry.name for entry in folder.iterdir()) == names
                and all(identity((folder / f"{partition}.img").stat()) == image["identity"]
                        and recorded_hash(folder / f"{partition}.img.sha256", f"{partition}.img") == image["sha256"]
                        for partition, image in images.items()))
    except (OSError, ValueError):
        return False


def check_images(folder: pathlib.Path, stops: list[str], unresolved: list[str]) -> tuple[dict, list[str]]:
    """What the images folder holds (its names, for the last look before ready), each image
    checked against its hash and as ext4."""
    images = {}
    if not folder.is_dir():
        stops.append(f"{folder} is not a folder")
        return images, []
    names = sorted(entry.name for entry in folder.iterdir())
    others = [name for name in names if name not in IMAGE_FILES]
    if others:
        stops.append(f"The images folder holds {', '.join(others)} as well: it may hold only "
                     f"{', '.join(sorted(IMAGE_FILES))}, so no other image can be written by mistake")
    for partition in WRITABLE:
        image, hash_file = folder / f"{partition}.img", folder / f"{partition}.img.sha256"
        if not image.exists() and not hash_file.exists():
            if partition == "system":
                stops.append("There is no system.img")
            else:
                unresolved.append("There is no userdata.img yet: build it for this unit's partition size "
                                  "(the command is below once the unit is in fastboot)")
            continue
        if not image.is_file() or not hash_file.is_file():
            stops.append(f"{partition}.img and {partition}.img.sha256 must both be there, as files")
            continue
        try:
            checked = check_image(image, hash_file, kernel=partition == "system")
        except ValueError as error:
            stops.append(f"{image.name} cannot be written: {error}")
            continue
        extra = checked["unpackedBytes"] - checked["fileSystemBytes"]
        if checked["afterFileSystem"] == "unknown" or (partition == "userdata" and extra):
            stops.append(f"{image.name} holds {extra} bytes after its file system that "
                         + ("userdata.sh never writes" if partition == "userdata"
                            else "do not begin with dm-verity's metadata"))
            continue
        images[partition] = checked
    return images, names


def fastboot_version(tools: identify.Tools) -> str | None:
    code, out, err = tools.fastboot("--version")
    match = re.search(r"^fastboot version (\S+)", out + "\n" + err, re.MULTILINE)
    return match.group(1) if code == 0 and match else None


def partition_size(tools: identify.Tools, serial: str, partition: str) -> int:
    """``getvar partition-size:<partition>`` in bytes. fastboot prints it on standard error,
    always in hex, with or without 0x (CAF's bootloader sends it either way). Exactly one
    answer line must name the partition, and it must hold the number alone."""
    code, out, err = tools.fastboot("-s", serial, "getvar", f"partition-size:{partition}")
    lines = [line.rstrip("\r") for line in (err + "\n" + out).splitlines()]
    answers = [line for line in lines if line.startswith(f"partition-size:{partition}:")]
    match = re.fullmatch(rf"partition-size:{partition}:[ \t]*(?:0x)?([0-9a-fA-F]{{1,16}})[ \t]*", answers[0]) \
        if len(answers) == 1 else None
    if code != 0 or not match or any("FAILED" in line for line in lines):
        shown = safe("; ".join(line for line in lines if line.strip()).replace(serial, "<unit>"))
        raise RuntimeError(f"fastboot getvar partition-size:{partition} gave no single size: {shown}")
    return int(match.group(1), 16)


SERIAL_PLACEHOLDER = "<serial>"


def render(arguments: list[str], shell: str) -> str:
    """A command for PowerShell or a POSIX shell, with the unit's serial as the shell variable
    ``$serial`` or ``$SERIAL`` in place of the placeholder."""
    if shell == "powershell":
        def word(argument: str) -> str:
            if argument == SERIAL_PLACEHOLDER:
                return "$serial"
            return argument if re.fullmatch(r"[A-Za-z0-9._-]+", argument) \
                else "'" + re.sub("(['\u2018\u2019\u201a\u201b])", r"\1\1", argument) + "'"
        return "& " + " ".join(word(argument) for argument in arguments)
    return " ".join('"$SERIAL"' if argument == SERIAL_PLACEHOLDER else shlex.quote(argument)
                    for argument in arguments)


def evaluate_plan(images: dict, sizes: dict, stops: list[str], unresolved: list[str]) -> list[str]:
    """Checks the images against the partitions; the notes of what fits."""
    notes = []
    system, userdata = images.get("system"), images.get("userdata")
    if "system" in sizes and system:
        if system["unpackedBytes"] > sizes["system"]:
            stops.append(f"system.img unpacks to {system['unpackedBytes']} bytes; the system partition holds "
                         f"{sizes['system']}")
        else:
            notes.append(f"system.img ({system['unpackedBytes']} bytes unpacked) fits the system partition "
                         f"({sizes['system']} bytes)")
    if system and system["afterFileSystem"] == "verity":
        notes.append(f"system.img carries {system['unpackedBytes'] - system['fileSystemBytes']} bytes of "
                     "dm-verity metadata and hash tree after its file system; a board whose fstab has no "
                     "verify flag (the last gate over ADB) never reads them")
    if "userdata" in sizes:
        size = sizes["userdata"]
        if not USERDATA_RANGE[0] <= size <= USERDATA_RANGE[1]:
            stops.append(f"The userdata partition is {size} bytes, not between 1 and 64 GiB")
        elif userdata:
            wanted = (size - CRYPT_FOOTER) // 4096 * 4096
            if userdata["fileSystemBytes"] != wanted:
                stops.append(f"userdata.img holds a {userdata['fileSystemBytes']}-byte file system; this unit's "
                             f"partition takes {wanted} bytes ({size} less the 16 KiB encryption footer): it "
                             "was built for another partition")
            else:
                notes.append(f"userdata.img was built for this partition ({size} bytes, the last 16 KiB left "
                             "for the encryption footer)")
    return notes


def board_profiles() -> list[dict]:
    """Every board profile, each checked against its schema; raises ValueError (or OSError) if any cannot
    be read or does not fit it, so that no gate decision rests on a malformed profile."""
    schema = identify.load_schema("board-profile")
    profiles = []
    for path in sorted(identify.PROFILES.glob("*.json")):
        try:
            profile = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as error:
            raise ValueError(f"{path.name} is not JSON ({error})") from None
        errors = identify.schema_errors(profile, schema)
        if errors:
            raise ValueError(f"{path.name} does not fit the profile schema: {'; '.join(errors[:3])}")
        profiles.append(profile)
    return profiles


def evaluate_profile(system: dict | None, profiles: list[dict], first_flash: str | None,
                     stops: list[str]) -> tuple[dict | None, list[str]]:
    """The board profile whose kernel system.img was made for, if any, and whether it may be written: only
    for a profile seen by this project (observed) with an accepted image (install), or, for an observed
    profile without one, its first flash, allowed by ``--first-flash`` naming that profile."""
    if not system or "kernelRelease" not in system:
        return None, []
    release = system["kernelRelease"]
    found = [profile for profile in profiles if profile["match"]["kernelRelease"] == release]
    if len(found) != 1:
        stops.append(f"system.img was made for kernel {release} (its Wi-Fi module's vermagic), which "
                     + ("no board profile names: a board without a profile gets a hardware report "
                        "(tools/identify.py), not a flash" if not found else "more than one board profile names"))
        return None, []
    profile = found[0]
    name, accepted, observed = profile["id"], profile["install"] is not None, profile["evidence"] == "observed"
    summary = {"id": name, "kernelRelease": release, "platform": profile["match"]["platform"],
               "evidence": profile["evidence"],
               "installable": accepted and observed and bool(profile["match"].get("moduleMachine")),
               "firstFlash": False}
    if not observed:
        stops.append(f"system.img was made for kernel {release}, profile {name}, which comes from an owner's report "
                     "and has not been seen by this project: it gets no flash")
    elif profile["match"].get("moduleMachine") != system["moduleMachine"]:
        expected = profile["match"].get("moduleMachine")
        stops.append(f"system.img's Wi-Fi module is built for {system['moduleMachine']}, but profile {name} "
                     + (f"loads {expected} modules" if expected else
                        "does not say which modules its kernel loads (match.moduleMachine)"))
    elif first_flash is not None and first_flash != name:
        stops.append(f"--first-flash names {safe(first_flash)}, but system.img was made for profile {name} "
                     f"(kernel {release})")
    elif first_flash is not None and accepted:
        stops.append(f"--first-flash is only for a profile no image has been accepted for yet; {name} has one")
    elif not accepted and first_flash is None:
        stops.append(f"No Silvering image has been accepted for profile {name} (kernel {release}) yet. Only its first "
                     f"flash may write one, with --first-flash {name} (silvering/FIRST-FLASH.md)")
    elif not accepted:
        summary["firstFlash"] = True
        return summary, [f"system.img was made for kernel {release}: profile {name}. FIRST FLASH: no image has been "
                         f"accepted for {name} yet; it may be written only because --first-flash {name} was given"]
    else:
        return summary, [f"system.img was made for kernel {release}: profile {name}, seen by this project, with "
                         "an accepted image", identify.accepted_image(profile)]
    return summary, []


def read_unit(tools: identify.Tools, serial: str) -> dict | None:
    """What a unit running Android with ADB authorized says it is, as tools/identify.py matches a profile:
    its kernel release (``uname -r``) and ``ro.board.platform``, each None if it cannot be read."""
    answers = []
    for command, pattern in ((("uname", "-r"), KERNEL_RELEASE), (("getprop", "ro.board.platform"), PLATFORM)):
        code, out, _ = tools.adb("-s", serial, "shell", *command)
        answers.append(out.strip() if code == 0 and pattern.fullmatch(out.strip()) else None)
    return {"kernelRelease": answers[0], "platform": answers[1]}


UNIT_READING, UNIT_SEEN = "unit reading", "unit seen"
# Every event a journal holds; anything else is a line that was damaged.
JOURNAL_EVENTS = {"flash stage", "plan", "not confirmed", "confirmed", "refused", "read", "write", "answer",
                  "not sent", "restart", UNIT_READING, UNIT_SEEN}


def journal_unit(journal: pathlib.Path) -> tuple[dict | None, str | None]:
    """What the unit's journal last saw it run in Android: (the reading, None), or (None, why there is
    none to go by). Only the latest reading counts: one that began and was not recorded as finished, or
    could not read the kernel or platform, leaves the unit unknown, and so does a line after it that
    cannot be read (it may have been a later reading)."""
    try:
        raw = journal.read_bytes()
    except FileNotFoundError:
        return None, "it has not been seen running Android over USB on this computer"
    except OSError as error:
        return None, f"its journal on this computer cannot be read ({safe(str(error))})"
    last, damaged_after = None, False
    for entry in journal_entries(raw):
        if entry is None:
            # Whatever this line was, it may have been a later reading.
            damaged_after = True
        elif entry["event"] in (UNIT_READING, UNIT_SEEN):
            last, damaged_after = entry, False
    if last is None:
        return None, "it has not been seen running Android over USB on this computer"
    if damaged_after:
        return None, "a line of its journal after its last reading in Android cannot be read"
    if last["event"] == UNIT_READING:
        return None, "its last reading in Android did not finish"
    kernel, platform, at = last.get("kernelRelease"), last.get("platform"), last.get("at")
    if kernel is None or platform is None:
        return None, "the last time it ran Android over USB, its kernel or platform could not be read"
    try:
        when = datetime.datetime.fromisoformat(at) if isinstance(at, str) else None
    except ValueError:
        when = None
    if not isinstance(kernel, str) or not KERNEL_RELEASE.fullmatch(kernel) or not isinstance(platform, str) \
            or not PLATFORM.fullmatch(platform) or when is None or when.tzinfo is None:
        return None, "its journal's last reading in Android is not one this installer writes"
    return {"kernelRelease": kernel, "platform": platform, "seenAt": at}, None


def record_unit(tools: identify.Tools, serial: str, journal_path: pathlib.Path, folder: pathlib.Path,
                stops: list[str]) -> dict | None:
    """Reads the unit running Android (``read_unit``) and keeps the reading in its journal: first that a
    reading begins, then what it found, each synced before the next step, so that a reading that is
    not kept whole never leaves an earlier one standing. None (and a Stop) if the journal cannot be
    used; then the unit was not read, or its reading is not kept."""
    problem = journal_problem(journal_path, folder.resolve())
    if problem:
        stops.append(f"{problem}, so the unit's reading cannot be kept")
        return None
    try:
        journal = Journal(journal_path, serial)
    except UnitHeld:
        stops.append("Another installer stage on this computer holds this unit's journal: wait for it to end")
        return None
    except (OSError, ValueError) as error:
        stops.append(f"This unit's journal {journal_path} cannot be used ({safe(str(error))}), so its reading "
                     "cannot be kept for the fastboot stages")
        return None
    try:
        journal.record(UNIT_READING)
    except OSError as error:
        journal.release()
        stops.append(f"This unit's journal {journal_path} could not record a reading ({safe(str(error))}), so "
                     "the unit was not read")
        return None
    try:
        seen = read_unit(tools, serial)
        if any(serial in (value or "") for value in seen.values()):
            # The journal never holds the serial: hiding it would change what the gate compares.
            stops.append("This unit's serial appears in its kernel release or platform, so its reading cannot be "
                         "kept without it")
            return None
        journal.record(UNIT_SEEN, kernelRelease=seen["kernelRelease"], platform=seen["platform"])
        return seen
    except OSError as error:
        try:  # a reading whose line may stand though it was not kept whole must not count
            journal.record(UNIT_READING)
        except OSError:
            pass
        stops.append(f"This unit's reading could not be kept in its journal {journal_path} "
                     f"({safe(str(error))}): the fastboot stages will not go by it")
        return None
    finally:
        journal.release()


def without_android(journal: pathlib.Path) -> str:
    """What to do when the unit's kernel is not known in fastboot: start Android to read it, unless its
    journal shows (or cannot rule out) a write that may not have finished."""
    try:
        # As the flash stage replays it: a line that cannot be read counts as a write of system that may
        # not have finished, until a later installation completes.
        state, _ = replay(journal.read_bytes())
        safe_to_start = set(state.partitions.values()) in ({None}, {WRITTEN})
    except FileNotFoundError:
        safe_to_start = True
    except OSError:
        safe_to_start = False
    if not safe_to_start:
        return ("its journal on this computer shows a write that may not have finished, or cannot be read, so do "
                "not start Android: keep the unit in fastboot and Stop (getting-started-silvering.md, If it does "
                "not start)")
    return ("run this stage once with the unit running Android over USB (getting-started-silvering.md, stage 8), "
            "then come back to fastboot")


def compare_unit(seen: dict, system: dict | None, profile: dict | None, how: str, stops: list[str],
                 notes: list[str]) -> None:
    """The unit as seen against the image, each part that was read on its own: its kernel must be the
    image's, its platform the profile's."""
    made_for = (system or {}).get("kernelRelease")
    if not made_for:
        return
    kernel, platform = seen["kernelRelease"], seen["platform"]
    said = f"kernel {kernel or '(unread)'} on platform {platform or '(unread)'}"
    if kernel is not None and kernel != made_for:
        stops.append(f"This unit {how} {said}, but system.img was made for kernel {made_for}: it holds another "
                     "board's files")
    elif profile and platform is not None and platform != profile["platform"]:
        stops.append(f"This unit {how} {said}, but profile {profile['id']} is for platform {profile['platform']}")
    elif kernel is not None and platform is not None:
        notes.append(f"This unit {how} {said}, the kernel system.img was made for")


def make_plan(tools: identify.Tools, folder: pathlib.Path, serial: str | None, first_flash: str | None = None) -> dict:
    return checked_plan(tools, folder, serial, first_flash)[0]


def checked_plan(tools: identify.Tools, folder: pathlib.Path, serial: str | None, first_flash: str | None = None,
                 journal_of: Callable[[str], pathlib.Path] | None = None,
                 read_android: bool = True) -> tuple[dict, list[str], dict]:
    """The plan, with what the folder held and each image as checked (for ``unchanged``). ``journal_of``
    gives the unit's journal (by default the one in the home folder); ``read_android`` is False for the
    flash stage, which holds that journal and goes on only in fastboot."""
    journal_of = journal_of or default_journal
    stops: list[str] = []
    unresolved: list[str] = []
    version = fastboot_version(tools)
    if version != FASTBOOT_VERSION:
        stops.append(f"fastboot is {version or 'missing or did not say its version'}, not {FASTBOOT_VERSION}: "
                     "older clients erase ext4 partitions before writing them")
    images, names = check_images(folder, stops, unresolved)
    try:
        profiles = board_profiles()
    except (OSError, ValueError) as error:
        profiles = None
        stops.append(f"The board profiles cannot be used, so no image can be judged: {safe(str(error))}")
    profile, profile_notes = evaluate_profile(images.get("system"), profiles, first_flash, stops) \
        if profiles is not None else (None, [])
    state, found = find_one_unit(tools, serial)
    sizes, seen = {}, None
    if state == "fastboot":
        for partition in WRITABLE:
            try:
                sizes[partition] = partition_size(tools, found, partition)
            except RuntimeError as error:
                stops.append(str(error))
        journal = journal_of(found)
        seen, why = journal_unit(journal)
        if seen is None:
            unresolved.append(f"In fastboot this unit's kernel cannot be read, and {why}: {without_android(journal)}")
        else:
            compare_unit(seen, images.get("system"), profile, f"ran Android ({seen['seenAt']}) with", stops,
                         profile_notes)
    elif state == "none":
        unresolved.append("No unit is in fastboot: power it off, then hold VOL- while powering it on")
    else:
        unresolved.append("The unit is running Android. This stage does not restart it: power it off, then "
                          "hold VOL- while powering it on, which also shows the way back works by hand")
        if state == "android" and read_android:
            seen = record_unit(tools, found, journal_of(found), folder, stops)
            if seen is not None:
                if seen["kernelRelease"] is None or seen["platform"] is None:
                    unresolved.append("The unit's kernel release or platform could not be read over ADB (uname -r, "
                                      "getprop ro.board.platform); until both are, fastboot stages are not ready")
                compare_unit(seen, images.get("system"), profile, "runs", stops, profile_notes)
    notes = profile_notes + evaluate_plan(images, sizes, stops, unresolved)
    userdata_command = None
    if "userdata" in sizes and "userdata" not in images and USERDATA_RANGE[0] <= sizes["userdata"] <= USERDATA_RANGE[1]:
        userdata_command = render(["python", str(pathlib.Path("tools") / "install.py"), "userdata", "--host",
                                   "BUILD_HOST", "--images", str(folder.resolve()), "--size", f"{sizes['userdata']:#x}"],
                                  "powershell" if os.name == "nt" else "posix")
    if not stops and not unresolved and not unchanged(folder, names, images):
        stops.append("The images folder changed while it was being checked")
    verdict = STOP if stops else INCOMPLETE if unresolved else READY
    # The very client whose version was checked, so another fastboot on the PATH cannot answer.
    writes = [[tools.fastboot_path, *flash_arguments(SERIAL_PLACEHOLDER, partition, f"{partition}.img")]
              for partition in WRITABLE] if verdict == READY else []
    return {"verdict": verdict, "stops": stops, "unresolved": unresolved, "notes": notes,
            "fastboot": version, "fastbootPath": tools.fastboot_path, "folder": str(folder.resolve()),
            "images": {partition: {key: value for key, value in image.items() if key != "identity"}
                       for partition, image in images.items()},
            "profile": profile,
            "unit": {key: seen[key] for key in ("kernelRelease", "platform", "seenAt") if key in seen} if seen else None,
            "partitionBytes": sizes, "userdataCommand": userdata_command, "writes": writes}, names, images


def print_plan(result: dict, show_writes: bool = True) -> None:
    print(f"Plan: {result['verdict'].upper()}")
    for stop in result["stops"]:
        print(f"  Stop: {stop}")
    for item in result["unresolved"]:
        print(f"  Not settled: {item}")
    for partition, image in result["images"].items():
        made_for = f", made for kernel {image['kernelRelease']}" if "kernelRelease" in image else ""
        print(f"  {partition}.img: sha256 {image['sha256']}, {image['format']}, {image['unpackedBytes']} bytes "
              f"unpacked, ext4{made_for}")
    for note in result["notes"]:
        print(f"  {note}")
    if result["userdataCommand"]:
        print("  Build userdata.img for this partition on the build host (it arrives in this folder), then run "
              "this stage again:")
        print(f"    {result['userdataCommand']}")
    if result["writes"] and show_writes:
        shell = "powershell" if os.name == "nt" else "posix"
        variable = "$serial" if shell == "powershell" else "SERIAL"
        print(f"  The only writes, in {'PowerShell' if shell == 'powershell' else 'a POSIX shell'} from "
              f"{result['folder']} with {variable} set to the serial `fastboot devices` lists, one at a time, "
              "each only after the one before ended with 'Finished' and no 'FAILED' (silvering/FIRST-FLASH.md, "
              "In the session, step 5):")
        for write in result["writes"]:
            print(f"    {render(write, shell)}")


def absolute_tool(path: str | None) -> str | None:
    """A tool's absolute path, fixed before it is first run, so the printed writes name it from any folder."""
    return str(pathlib.Path(path).resolve()) if path else None


def command_plan(arguments: argparse.Namespace) -> int:
    tools = identify.Tools(identify.find_tool("adb"), absolute_tool(identify.find_tool("fastboot")))
    try:
        result = make_plan(tools, pathlib.Path(arguments.images), arguments.serial, arguments.first_flash)
    except (RuntimeError, OSError) as error:
        print(f"Could not read the unit or the images: {error}", file=sys.stderr)
        return 1
    if arguments.json:
        print(json.dumps({"schema": "mirror-install-plan/1", **result}, indent=1))
    else:
        print_plan(result)
    return EXIT_CODES[result["verdict"]]


# ---------------------------------------------------------------------------
# The flash: the plan's two writes, one at a time, after a person confirms.
# ---------------------------------------------------------------------------

# What one fastboot flash did to its partition, and what a partition holds as far as is known.
WRITTEN, UNCHANGED, UNKNOWN = "written", "unchanged", "unknown"
RESTARTED, ACKNOWLEDGED, NOT_RESTARTED_YET = "restarted", "acknowledged", "not restarted"
# The flash stage's own exit codes. 1: this run could not use the unit's journal, or another flash
# stage holds the unit; it sent the unit nothing. 3: nothing is written and the journal records no
# unfinished write. 6: a partition may hold part of an image, or only system is written (keep the unit
# in fastboot and run the stage again). 7: both partitions are written and the restart was not seen.
# 8: written and restarting, but the journal could not be completed.
UNIT_HELD, WRITE_FAILED, NOT_RESTARTED, JOURNAL_INCOMPLETE = 1, 6, 7, 8
# fastboot 35.0.1 prints each step as "%-50s " and then "OKAY [%7.3fs]" or "FAILED (<error>)"; a
# bootloader's INFO line ("(bootloader) ...") may come between the two. A sparse image larger than the
# bootloader's max-download-size goes in pieces, each sent and then written.
STEP = re.compile(r"Sending sparse '([^'\n]*)' (\d+)/(\d+) \(\d+ KB\)|Sending '([^'\n]*)' \(\d+ KB\)"
                  r"|Writing '([^'\n]*)'|Rebooting(?= )|(OKAY \[ *\d+\.\d+s\])|FAILED \(([^\n]*)\)$", re.MULTILINE)
BOOTLOADER_INFO = re.compile(r"\(bootloader\) [^\n]*\n")
# CAF LK's refusals of a flash by policy (app/aboot/aboot.c, cmd_flash_mmc), sent before it writes
# anything; fastboot reports a bootloader's FAIL as remote: '<its message>'.
POLICY_REFUSALS = {f"remote: '{message}'" for message in ("Partition flashing is not allowed",
                                                          "Critical partition flashing is not allowed")}
FINISHED = re.compile(r"^Finished\. Total time: \d+\.\d+s$", re.MULTILINE)


def fastboot_words(output: str) -> str:
    """fastboot's own words: line ends made plain, the bootloader's INFO lines taken out."""
    return BOOTLOADER_INFO.sub("", output.replace("\r\n", "\n"))


def fastboot_steps(text: str) -> list[dict] | None:
    """The steps in fastboot's words, each with its answer; None if an answer has no step before it."""
    steps: list[dict] = []
    for match in STEP.finditer(text):
        sparse_name, piece, pieces, name, written, okay, failed = match.groups()
        if okay or failed is not None:
            if not steps or steps[-1]["answer"] is not None:
                return None
            steps[-1]["answer"] = "OKAY" if okay else "FAILED"
            steps[-1]["error"] = failed
        elif match.group(0) == "Rebooting":
            steps.append({"kind": "reboot", "partition": None, "answer": None, "error": None})
        else:
            steps.append({"kind": "write" if written is not None else "send",
                          "partition": next(value for value in (sparse_name, name, written) if value is not None),
                          "piece": (int(piece), int(pieces)) if sparse_name is not None else None,
                          "answer": None, "error": None})
    return steps


def classify_write(partition: str, code: int, output: str) -> tuple[str, str | None]:
    """What one ``fastboot flash <partition>`` did, and fastboot's error if there was one.

    ``written`` only when fastboot finished with status 0, nothing failed, and the image went as one
    send and one write, or as sparse pieces 1/N to N/N each sent and written, all to this partition.
    ``unchanged`` when fastboot failed before it began any write (it prints a step before sending its
    command, and sending only fills the bootloader's memory), or CAF's bootloader refused the first
    write by policy, which it checks before it writes anything. Anything else is ``unknown``: the
    bootloader writes chunk by chunk, so the partition may hold part of the image.
    """
    text = fastboot_words(output)
    steps = fastboot_steps(text)
    if steps is None or any(step["partition"] != partition for step in steps):
        return UNKNOWN, None
    failed = next((step for step in steps if step["answer"] == "FAILED"), None)
    writes = [step for step in steps if step["kind"] == "write"]
    if code == 0:
        sends = [step for step in steps if step["kind"] == "send"]
        pieces = [step["piece"] for step in sends]
        whole = len(steps) == 2 and pieces == [None]
        in_pieces = (len(sends) == len(writes) >= 1 and pieces[0] is not None
                     and pieces == [(number, len(sends)) for number in range(1, len(sends) + 1)])
        if (failed is None and "FAILED" not in text and FINISHED.search(text)
                and all(step["answer"] == "OKAY" for step in steps)
                and [step["kind"] for step in steps] == ["send", "write"] * len(writes) and (whole or in_pieces)):
            return WRITTEN, None
        return UNKNOWN, None
    if not writes:
        return UNCHANGED, failed["error"] if failed else None
    if (len(steps) == 2 and steps[0]["kind"] == "send" and steps[0]["answer"] == "OKAY"
            and (steps[0]["piece"] is None or steps[0]["piece"][0] == 1)
            and writes[0]["answer"] == "FAILED" and writes[0]["error"] in POLICY_REFUSALS):
        return UNCHANGED, writes[0]["error"]
    return UNKNOWN, failed["error"] if failed else None


def restart_outcome(code: int, output: str) -> str:
    """``restarted`` when fastboot finished a reboot the bootloader acknowledged; ``acknowledged`` when
    the bootloader acknowledged it but fastboot did not finish (the unit may be starting);
    otherwise ``not restarted``."""
    text = fastboot_words(output)
    steps = fastboot_steps(text) or []
    acknowledged = [(step["kind"], step["answer"]) for step in steps] == [("reboot", "OKAY")]
    if acknowledged and code == 0 and "FAILED" not in text and FINISHED.search(text):
        return RESTARTED
    return ACKNOWLEDGED if any(step["kind"] == "reboot" and step["answer"] == "OKAY" for step in steps) \
        else NOT_RESTARTED_YET


def reboot_arguments(serial: str) -> list[str]:
    return ["-s", serial, "reboot"]


# Standard streams that could not be written and were pointed at the null device.
SILENCED: set[int] = set()


def silence(stream) -> None:
    """Points a standard stream that can no longer be written at the null device, so that Python's own
    flush at exit cannot fail and replace the exit code (it would exit 120), and stops ``say`` from
    using it."""
    SILENCED.add(id(stream))
    try:
        null = os.open(os.devnull, os.O_WRONLY)
        os.dup2(null, stream.fileno())
        os.close(null)
    except (OSError, ValueError, AttributeError):  # not a real file, as in tests
        pass


def say(text: str, error: bool = False) -> None:
    """Prints, falling back to the other stream, and never raises: what to do next must not be lost
    to a closed window or pipe."""
    for stream in (sys.stderr, sys.stdout) if error else (sys.stdout, sys.stderr):
        if id(stream) in SILENCED:
            continue
        try:
            print(text, file=stream, flush=True)
            return
        except Exception:  # noqa: BLE001 - any failure to print falls back to the other stream
            silence(stream)


def stream_tool(arguments: list[str], folder: pathlib.Path) -> identify.Result:
    """Runs one fastboot command from ``folder`` with no time limit, showing what it prints as it
    prints it and keeping all of it. fastboot runs in its own process group, so Ctrl-C in the
    console never stops it halfway through a write; it ends each command on its own.

    Never returns while fastboot is still running, even if showing its words fails."""
    group = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" \
        else {"start_new_session": True}
    try:
        process = subprocess.Popen(arguments, cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, **group)
    except OSError as error:
        return 1, "", f"fastboot did not start: {error}"
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    kept, showing = bytearray(), True
    try:
        while chunk := process.stdout.read1(4096):
            kept += chunk
            if showing:
                try:
                    sys.stdout.write(decoder.decode(chunk))
                    sys.stdout.flush()
                except (OSError, ValueError):
                    showing = False
                    silence(sys.stdout)
    finally:
        code = process.wait()
        process.stdout.close()
    return code, kept.decode("utf-8", errors="replace"), ""


def hide_devices(output: str, serial: str) -> str:
    """A ``devices`` listing with each serial written as <unit> (this one) or <other>."""
    lines = []
    for line in output.splitlines():
        fields = line.split()
        if len(fields) >= 2 and not line.startswith(("List of", "*")):
            line = " ".join(["<unit>" if fields[0] == serial else "<other>", *fields[1:]])
        lines.append(line)
    return "\n".join(lines)


class UnitState:
    """What the unit holds as far as its journal knows: for each partition None (not written by the
    installation under way, or as it was), ``written``, or ``unknown`` (a write began and did not
    finish), and whether that installation restarted the unit. Only journal entries change it, the
    same way when a run makes them and when a later run replays them, so both always agree."""

    def __init__(self):
        self.partitions: dict = {partition: None for partition in WRITABLE}
        self.restarted = False
        self.pending: dict = {}

    def apply(self, entry: dict) -> None:
        event, partition = entry.get("event"), entry.get("partition")
        if event == "write" and partition in self.partitions:
            # What it held before, should the write turn out to have changed nothing.
            self.pending[partition] = (dict(self.partitions), self.restarted)
            self.partitions[partition] = UNKNOWN
            if partition == WRITABLE[0]:
                # A new installation: the userdata of an earlier one is not this one's.
                for later in WRITABLE[1:]:
                    self.partitions[later] = None
            self.restarted = False
        elif event in ("answer", "not sent") and partition in self.partitions:
            if partition not in self.pending:
                # Its write entry was lost (a damaged line): the answer still shows a write was sent.
                self.apply({"event": "write", "partition": partition})
            before = self.pending.pop(partition)
            if event == "not sent" or entry.get("outcome") == UNCHANGED:
                self.partitions, self.restarted = dict(before[0]), before[1]
            elif entry.get("outcome") == WRITTEN:
                self.partitions[partition] = WRITTEN
        elif event == "answer" and partition is None and entry.get("outcome") == RESTARTED:
            self.restarted = True


class UnitHeld(Exception):
    """Another flash stage on this computer holds the unit."""


def journal_entries(raw: bytes) -> list[dict | None]:
    """A journal's entries, one per line that is not blank; None for a line that was damaged: not UTF-8,
    not a JSON object, an event no journal holds, or a write or answer naming no partition it could
    write."""
    entries: list[dict | None] = []
    for line in raw.split(b"\n"):
        if not line.strip():
            continue
        try:
            entry = json.loads(line.decode("utf-8"))
        except ValueError:
            entry = None
        if not isinstance(entry, dict) or not isinstance(entry.get("event"), str) \
                or entry["event"] not in JOURNAL_EVENTS \
                or entry["event"] == "write" and entry.get("partition") not in WRITABLE \
                or entry["event"] in ("answer", "not sent") and entry.get("partition") not in (None, *WRITABLE):
            entry = None
        entries.append(entry)
    return entries


def replay(raw: bytes) -> tuple[UnitState, int]:
    """A journal's lines replayed into what the unit holds, and how many lines could not be read."""
    state, damaged = UnitState(), 0
    for entry in journal_entries(raw):
        if entry is not None:
            state.apply(entry)
        else:
            # Whatever this line was, it may have been a write of system that did not finish:
            # count it as one, until a later installation completes.
            damaged += 1
            state.apply({"event": "write", "partition": WRITABLE[0]})
    return state, damaged


def lock(handle, release: bool = False) -> None:
    """Takes (or gives back) an exclusive lock on an open file; raises OSError if another process holds it."""
    if os.name == "nt":
        import msvcrt
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK if release else msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN if release else fcntl.LOCK_EX | fcntl.LOCK_NB)


class Journal:
    """The unit's journal: every command the flash stage sends and every answer, one JSON line each,
    flushed to disk before the next step, the unit's serial written as <unit> wherever it appears
    (but in the fields the replay reads, which never hold it). Opening it locks the unit for this run
    and replays the earlier runs into ``state``; lines that cannot be read (``damaged``, such as one
    cut off when a run was killed) are passed over, and ``report`` then never calls the unit clean."""

    # Fields the replay reads: written as they are, so hiding the serial can never change them.
    CONTROLLED = ("event", "partition", "outcome")

    def __init__(self, path: pathlib.Path, serial: str):
        self.path, self.serial, self.failed, self.damaged = path, serial, False, 0
        self.state = UnitState()
        new_folder = not path.parent.exists()
        path.parent.mkdir(parents=True, exist_ok=True)
        if new_folder:
            hand_back(path.parent)
        lock_path = path.with_name(path.name + ".lock")
        new_lock = not lock_path.exists()
        self.lock = lock_path.open("a+b")
        if new_lock:
            hand_back(self.lock.fileno())
        try:
            lock(self.lock)
        except OSError:
            self.lock.close()
            raise UnitHeld() from None
        try:
            new_file = not path.exists()
            raw = path.read_bytes() if not new_file else b""
            self.state, self.damaged = replay(raw)
            self.stream = path.open("a", encoding="utf-8")
            if new_file:
                hand_back(self.stream.fileno())
            if new_file:
                # The file's name must survive a power cut as surely as its lines (Linux fsync(2)).
                sync_folder(path.parent)
                if new_folder:
                    sync_folder(path.parent.parent)
            if raw and not raw.endswith(b"\n"):
                self.stream.write("\n")  # the next entry starts a line of its own
        except BaseException:
            self.release()
            raise

    def hide(self, value):
        if isinstance(value, str):
            return value.replace(self.serial, "<unit>")
        if isinstance(value, list):
            return [self.hide(item) for item in value]
        if isinstance(value, dict):
            return {key: self.hide(item) for key, item in value.items()}
        return value

    def record(self, event: str, **fields) -> None:
        """Writes one entry and syncs it, then lets it change ``state``. An entry announcing a command
        that cannot be written stops the command from being sent, so it changes nothing; an answer
        that cannot be written is still known, so it changes ``state`` before the error is raised."""
        entry = {"at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
                 "event": event, **fields}
        shown = {key: value if key in self.CONTROLLED else self.hide(value) for key, value in entry.items()}
        try:
            self.stream.write(json.dumps(shown) + "\n")
            self.stream.flush()
            os.fsync(self.stream.fileno())
        except OSError:
            self.failed = True
            if event not in ("write", "restart"):
                self.state.apply(entry)
            raise
        self.state.apply(entry)

    def release(self) -> None:
        for close in (lambda: self.stream.close(), lambda: lock(self.lock, release=True), lambda: self.lock.close()):
            try:
                close()
            except (OSError, AttributeError):
                pass


def recording(tools: identify.Tools, journal: Journal, serial: str) -> identify.Tools:
    """The same tools, with every command and its answer recorded before the answer is used."""
    def runner(arguments: list[str]) -> identify.Result:
        code, out, err = tools.runner(arguments)
        listing = arguments[-1:] == ["devices"]
        journal.record("read", command=arguments, exitCode=code,
                       output=hide_devices(out, serial) if listing else out,
                       error=hide_devices(err, serial) if listing else err)
        return code, out, err
    return identify.Tools(tools.adb_path, tools.fastboot_path, runner)


def invoking_home(environ=os.environ, euid: int | None = None, getpwnam=None) -> pathlib.Path:
    """The home folder of the person running the installer, also under sudo, whose HOME may be
    root's: every attempt on a unit then finds the same journal."""
    if euid is None:
        euid = os.geteuid() if hasattr(os, "geteuid") else -1
    if euid == 0 and environ.get("SUDO_USER"):
        if getpwnam is None:
            import pwd
            getpwnam = pwd.getpwnam
        return pathlib.Path(getpwnam(environ["SUDO_USER"]).pw_dir)
    return pathlib.Path.home()


def hand_back(target) -> None:
    """Under sudo, gives a file or folder this run has just made (an open descriptor, or a folder's
    path) back to the person who ran sudo, so that a later run without sudo can still write the
    unit's journal. Never used on anything that existed before."""
    if not (hasattr(os, "geteuid") and os.geteuid() == 0 and os.environ.get("SUDO_UID")):
        return
    try:
        uid, gid = int(os.environ["SUDO_UID"]), int(os.environ.get("SUDO_GID", "-1"))
        if isinstance(target, int):
            os.fchown(target, uid, gid)
        else:
            descriptor = os.open(target, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fchown(descriptor, uid, gid)
            finally:
                os.close(descriptor)
    except (OSError, ValueError):
        pass


def sync_folder(folder: pathlib.Path) -> None:
    """Syncs a folder's own entries to disk (POSIX; Windows offers no handle to a folder for it)."""
    if os.name == "nt":
        return
    descriptor = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def default_journal(serial: str) -> pathlib.Path:
    """The unit's journal: one per unit on this computer for the person running the installer,
    whichever folder its images come from, so that every run knows what earlier runs left on the
    unit. Named by a hash of the serial."""
    return invoking_home() / ".mirror-install" / f"flash-{hashlib.sha256(serial.encode()).hexdigest()[:16]}.jsonl"


def fastboot_running(posix: bool | None = None) -> bool | None:
    """Whether a fastboot program is running on this computer (any account), such as one left
    running when an earlier run was stopped; None if that cannot be told (the lister is missing,
    fails or times out). Only a lister that ran and found none answers False."""
    posix = os.name != "nt" if posix is None else posix
    command = ["pgrep", "-x", "fastboot"] if posix else \
        ["tasklist", "/FO", "CSV", "/NH", "/FI", "IMAGENAME eq fastboot.exe"]
    try:
        done = subprocess.run(command, text=True, capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if posix:
        return {0: True, 1: False}.get(done.returncode)
    if done.returncode != 0:
        return None
    return any(line.lower().startswith('"fastboot.exe"') for line in done.stdout.splitlines())


def journal_problem(journal: pathlib.Path, folder: pathlib.Path) -> str | None:
    path = journal.resolve()
    if path == folder or folder in path.parents:
        return "The journal cannot be in the images folder: the folder may hold only the images and their hashes"
    if path.exists():
        if not path.is_file():
            return f"The journal {journal} is not a file"
        try:
            entries = list(folder.iterdir()) if folder.is_dir() else []
        except OSError:
            entries = []
        for entry in entries:
            try:
                if os.path.samefile(path, entry):
                    return f"The journal {journal} is the same file as {entry.name} in the images folder"
            except OSError:
                continue
    return None


def the_only_fastboot_unit(tools: identify.Tools, serial: str) -> bool:
    """Whether ``fastboot devices`` lists exactly one row, and it is this unit in fastboot (fastboot
    35.0.1 prints ``<serial>\\t fastboot``). A row of any other shape (a device without permissions,
    an interface name) counts as another device."""
    code, out, _ = tools.fastboot("devices")
    return code == 0 and [line.split() for line in out.splitlines() if line.strip()] == [[serial, "fastboot"]]


def remove_copies(folder: pathlib.Path) -> None:
    def writable(function, path, _):
        os.chmod(path, 0o600)
        function(path)
    shutil.rmtree(folder, **({"onexc": writable} if sys.version_info >= (3, 12) else {"onerror": writable}))


def private_copies(folder: pathlib.Path, images: dict) -> pathlib.Path:
    """The checked images copied into a new folder that only this run uses (beside the images folder,
    on the disk that already holds them), each hashed while it is read from the folder, made
    read-only, and read back and hashed again. fastboot writes from these copies, so the bytes it
    sends are the bytes that were checked, whatever happens to the images folder meanwhile."""
    copies = pathlib.Path(tempfile.mkdtemp(prefix=f".{folder.name}-flashing-", dir=folder.parent))
    try:
        for partition, image in images.items():
            copy = copies / f"{partition}.img"
            digest = hashlib.sha256()
            with (folder / f"{partition}.img").open("rb") as source, copy.open("xb") as target:
                if identity(os.fstat(source.fileno())) != image["identity"]:
                    raise ValueError(f"{partition}.img changed after it was checked")
                while chunk := source.read(1 << 20):
                    digest.update(chunk)
                    target.write(chunk)
                target.flush()
                os.fsync(target.fileno())
            if digest.hexdigest() != image["sha256"]:
                raise ValueError(f"{partition}.img changed after it was checked")
            copy.chmod(stat.S_IREAD)
            readback = hashlib.sha256()
            with copy.open("rb") as written:
                opened = identity(os.fstat(written.fileno()))
                while chunk := written.read(1 << 20):
                    readback.update(chunk)
                if readback.hexdigest() != image["sha256"]:
                    raise ValueError(f"the copy of {partition}.img does not read back as it was written")
                # The kernel the gate passed, read again from the very bytes fastboot will send.
                if "kernelRelease" in image:
                    copied = image_kernel(ext4image.Ext4(ext4image.Unpacked(written, os.fstat(written.fileno()).st_size)))
                    if (copied["kernelRelease"], copied["moduleMachine"]) != (image["kernelRelease"],
                                                                              image["moduleMachine"]):
                        raise ValueError(f"the copy of {partition}.img was made for kernel {copied['kernelRelease']} "
                                         f"({copied['moduleMachine']}), not {image['kernelRelease']} "
                                         f"({image['moduleMachine']}) as checked")
                if identity(os.fstat(written.fileno())) != opened:
                    raise ValueError(f"the copy of {partition}.img changed while it was read back")
            image["copy"] = opened
    except BaseException:
        remove_copies(copies)
        raise
    return copies


def copies_unchanged(copies: pathlib.Path, images: dict) -> bool:
    try:
        return (sorted(entry.name for entry in copies.iterdir()) == sorted(f"{p}.img" for p in images)
                and all(identity((copies / f"{p}.img").stat()) == image["copy"] for p, image in images.items()))
    except OSError:
        return False


Writer = Callable[[list[str], pathlib.Path], identify.Result]


def write_summary(result: dict) -> str:
    images, profile = result["images"], result["profile"]
    lines = ["", "This writes the unit, in this order, each only after the one before has finished:"]
    for partition in WRITABLE:
        lines.append(f"  {partition} <- {partition}.img (sha256 {images[partition]['sha256']}, partition "
                     f"{result['partitionBytes'][partition]} bytes)")
    lines += ["then restarts it. Everything in the unit's userdata (pairings, layout, photos, films, Wi-Fi",
              "networks) is lost. Nothing else is written: not boot, aboot, recovery or any other partition.",
              "Ctrl-C does not stop a write under way: it stops this stage before its next step.",
              "",
              f"system.img was made for kernel {profile['kernelRelease']}, board profile {profile['id']}"
              + (". This is the profile's FIRST FLASH: no image has been accepted for it yet." if profile["firstFlash"]
                 else ", which has an accepted image."),
              f"This unit was seen running that kernel in Android over USB ({result['unit']['seenAt']}).",
              ""]
    return "\n".join(lines)


def report(journal: Journal, sent_write: bool, restart: str | None, error: str | None, reason: str | None,
           restart_command: str) -> int:
    """What the unit holds now, from its journal (this run included), and what to do; the exit code.
    ``sent_write`` says whether this run sent a write; ``restart`` is this run's restart outcome, or
    None if it sent none."""
    held, restarted = journal.state.partitions, journal.state.restarted
    said = f" fastboot reported: {safe(error)}." if error else ""
    why = f" ({reason})" if reason else ""
    stay = ("Keep the unit in fastboot and run this stage again (it writes system, then userdata). If the "
            "cable came out, plug it back in; if the unit has left fastboot, power it off and hold VOL- while "
            "powering it on, so that it comes back to fastboot without starting the unfinished system.")
    if all(state is None for state in held.values()) or (restarted and restart != RESTARTED
                                                         and held["system"] == held["userdata"] == WRITTEN):
        code = EXIT_CODES[STOP]
        if restarted:
            text = (f"This run wrote nothing{why}. The journal shows that the last installation wrote system and "
                    f"userdata and restarted the unit.{said}")
        elif sent_write:
            text = (f"Nothing was written: fastboot stopped before writing{why}.{said} The journal records no "
                    "unfinished write on this unit, so it is as it was (unless it was written outside this "
                    "installer). If the bootloader refused the write, this unit cannot be flashed this way: "
                    f"restart it with `{restart_command}` and Stop (silvering/FIRST-FLASH.md, In the session, "
                    "step 5). If the cable or the transfer failed, this stage may be run again.")
        else:
            text = f"Nothing was written{why}. The journal records no write on this unit."
    elif UNKNOWN in held.values():
        partial = " and ".join(partition for partition in WRITABLE if held[partition] == UNKNOWN)
        code, text = WRITE_FAILED, f"{partial} may hold part of an image{why}.{said} {stay}"
    elif held["system"] != WRITTEN or held["userdata"] != WRITTEN:
        code, text = WRITE_FAILED, f"system is written and userdata is not{why}.{said} {stay}"
    elif restarted:
        code = 0
        text = ("system and userdata are written and the unit is restarting into Silvering. Next "
                "(silvering/FIRST-FLASH.md, In the session, step 6): `adb -s <serial> wait-for-device`, then wait "
                "for sys.boot_completed.")
    else:
        code = NOT_RESTARTED
        seen = ("the bootloader accepted the restart, but fastboot did not confirm it" if restart == ACKNOWLEDGED
                else "this run did not restart the unit")
        text = (f"system and userdata are written, but {seen}{why}.{said} Both are written, so the unit may start. "
                f"Check the cable, then `fastboot devices`: if it lists the unit, restart it with `{restart_command}`. "
                "If `adb devices` lists it instead, it is starting. If neither lists it, plug the cable in again "
                "and look again before holding the power button.")
    if journal.damaged:
        text += (f" {journal.damaged} line(s) of the journal could not be read; each counts as a write of system "
                 "that may not have finished, until a later installation completes. Keep the journal: it is the "
                 "only record of what earlier runs left on the unit.")
    if journal.failed:
        text += f" The journal could not be completed, so it lacks this run's last steps: {journal.path}."
        if code == 0:
            code = JOURNAL_INCOMPLETE
    else:
        text += f" Journal: {journal.path}"
    say("\n" + text)
    return code


class Stop(Exception):
    """Ends the flash stage before its next step; the report says why."""


def flash(tools: identify.Tools, writer: Writer, folder: pathlib.Path, serial: str, journal_path: pathlib.Path,
          first_flash: str | None = None) -> int:
    """The plan, checked again; then, when it is ready, the plan's two writes and a restart. Returns the exit code (see ``report``)."""
    folder = folder.resolve()
    restart_command = render([tools.fastboot_path or "fastboot", *reboot_arguments(SERIAL_PLACEHOLDER)],
                             "powershell" if os.name == "nt" else "posix")
    problem = journal_problem(journal_path, folder)
    if problem:
        say(f"{problem}. This run sent the unit nothing.", error=True)
        return UNIT_HELD
    try:
        journal = Journal(journal_path, serial)
    except UnitHeld:
        say("Another flash stage on this computer is working on this unit: wait for it to end and follow its "
            "advice. This run sent the unit nothing.", error=True)
        return UNIT_HELD
    except (OSError, ValueError) as error:
        say(f"The unit's journal {journal_path} cannot be used ({error}). This run sent the unit nothing; what "
            "earlier runs left on it is in that journal.", error=True)
        return UNIT_HELD
    copies, sent_write, restart, error, reason = None, False, None, None, None
    interrupted: list[bool] = []
    previous, installed = None, False

    def step_problem() -> str | None:
        """Why the next step may not be sent: read-only checks, then Ctrl-C last, so that a Ctrl-C
        during the checks is still seen before the step is announced."""
        running = fastboot_running()
        problem = ("another fastboot program is running on this computer" if running
                   else "it cannot be told whether another fastboot program is running" if running is None
                   else "fastboot no longer lists this unit alone" if not the_only_fastboot_unit(tools, serial)
                   else None if copies_unchanged(copies, images) else "the checked copies changed")
        return problem or ("Ctrl-C" if interrupted else None)

    try:
        try:
            journal.record("flash stage", fastbootVersionRequired=FASTBOOT_VERSION, folder=str(folder))
            if fastboot_running() is not False:
                raise Stop("another fastboot program may be running on this computer, perhaps one left by an "
                           "earlier run that was stopped: wait until none is")
            tools = recording(tools, journal, serial)
            result, names, images = checked_plan(tools, folder, serial, first_flash, lambda _: journal_path,
                                                 read_android=False)
            print_plan(result, show_writes=False)
            journal.record("plan", verdict=result["verdict"], stops=result["stops"],
                           unresolved=result["unresolved"], images=result["images"],
                           partitionBytes=result["partitionBytes"], profile=result["profile"], unit=result["unit"])
            if result["verdict"] != READY:
                raise Stop(f"the plan is {result['verdict']}, not ready")
            if not the_only_fastboot_unit(tools, serial):
                raise Stop("fastboot must list this unit and no other")
            say(write_summary(result))
            journal.record("writing")
            copies = private_copies(folder, images)
            # From here on Ctrl-C only asks this stage to stop before its next step; fastboot, in a
            # process group of its own, does not see it.
            previous, installed = signal.signal(signal.SIGINT, lambda *_: interrupted.append(True)), True
            for partition in WRITABLE:
                problem = step_problem()
                if problem:
                    journal.record("refused", partition=partition, reason=problem)
                    raise Stop(problem)
                say(f"\nWriting {partition} (do not unplug the unit or close this window):")
                arguments = [tools.fastboot_path, *flash_arguments(serial, partition, f"{partition}.img")]
                journal.record("write", partition=partition, command=arguments)
                sent_write = True
                code, output, note = writer(arguments, copies)
                outcome, error = classify_write(partition, code, output)
                journal.record("answer", partition=partition, exitCode=code, outcome=outcome, output=output,
                               note=note)
                if outcome != WRITTEN:
                    raise Stop(None)
            problem = step_problem()
            if problem:
                journal.record("refused", reason=problem)
                raise Stop(problem)
            arguments = [tools.fastboot_path, *reboot_arguments(serial)]
            journal.record("restart", command=arguments)
            restart = NOT_RESTARTED_YET
            code, output, note = writer(arguments, copies)
            restart = restart_outcome(code, output)
            journal.record("answer", exitCode=code, outcome=restart, output=output, note=note)
        except Stop as stop:
            reason = stop.args[0]
        except BaseException as caught:  # anything at all: report from what is known, never guess
            reason = f"stopped: {safe(str(caught).replace(serial, '<unit>')) if str(caught) else type(caught).__name__}"
        finally:
            if copies is not None:
                try:
                    remove_copies(copies)
                except BaseException:  # noqa: BLE001 - the report matters more than leftover copies
                    say(f"The private copies in {copies} could not be removed; remove them by hand.", error=True)
        if not installed:
            try:
                previous, installed = signal.signal(signal.SIGINT, lambda *_: interrupted.append(True)), True
            except ValueError:  # not the main thread, as when called from another program
                pass
        return report(journal, sent_write, restart, error and error.replace(serial, "<unit>"), reason,
                      restart_command)
    finally:
        journal.release()
        if installed and previous is not None:
            signal.signal(signal.SIGINT, previous)


def command_flash(arguments: argparse.Namespace) -> int:
    tools = identify.Tools(identify.find_tool("adb"), absolute_tool(identify.find_tool("fastboot")))
    return flash(tools, stream_tool, pathlib.Path(arguments.images), arguments.serial,
                 default_journal(arguments.serial), first_flash=arguments.first_flash)


# ---------------------------------------------------------------------------
# The check after the first boot: the unit's /system, entry by entry, against system.img.
# ---------------------------------------------------------------------------

VERIFIED = "verified"
EXIT_CODES[VERIFIED] = 0
SYSTEM_MOUNT = "/system"
VERIFY_TIMEOUT = 1800
VERIFY_MARKER = "__mirror_verify_end="
# toybox's %Y prints the seconds as an unsigned 64-bit number.
STAT_FORMAT = "%i %f %u %g %h %s %Y %n"
STAT_LINE = re.compile(r"(\d+) ([0-9a-f]+) (\d+) (\d+) (\d+) (\d+) (\d+) (/.+)")
LABEL_LINE = re.compile(r"([-dlcbps][-rwxsStT]{9}) +\S+ +\S+ +(\S+) (.+)")
HASH_LINE = re.compile(r"([0-9a-f]{40})  (/.+)")
# The only reason a read may fail on a sound file system: the board's policy or permissions refuse it.
REFUSED = "Permission denied"
# EIO: ext4 or the storage under it. A Stop that rests only on it, or on a read that stopped without a
# reason, does not call for a rewrite: failing storage gives the same.
STORAGE_ERROR = "I/O error"
# What bionic's strerror says when the file system itself is damaged (EIO, EUCLEAN, EBADMSG): a
# difference. Any other reason (too many open files, out of memory) says nothing about the partition,
# so nothing is concluded.
DAMAGED = ("I/O error", "Structure needs cleaning", "Not a data message")
# adb on Android 6 takes a command of at most 4 KiB; the follow-ups' paths stay well within it.
FOLLOW_UP_BYTES = 3000
STAT_FIELDS = ("inode", "mode", "uid", "gid", "links", "size", "mtime")
MISSING = "missing on the unit (a folder block ext4 cannot read hides names the same way)"
# toolbox ls reads a link into 256 bytes and shows a longer target as its first 252 and "...".
LS_LINK_BYTES = 255
# Each pass runs through `adb exec-out` (the unit's bytes as they are, no terminal turning line ends
# into CR LF) and prints only what cannot mix inside a line: a buffered output and an unbuffered error
# stream would. The walks end with find's own exit status, which must be 0 or 1 and the same in every
# one. This toybox (c96e424, Silvering's and the API 23 emulator's) never runs the command of
# `find -exec ... {} +`, hence xargs -0, whose own status says nothing (it is 0 even when its command
# is missing or killed): every pass must instead account for exactly the names the first lists, and
# toolbox `ls -a`, which never lstats, lists each folder a second way. toybox's `stat %N` prints a
# link target without ending it, so targets come from toolbox `ls -aZ`; both find and ls take a read
# error while listing a folder for its end, which the kernel log shows instead.
FIND_STATUS = "${PIPESTATUS[0]}"
WALKS = ("names", "errors", "listing", "stat", "labels", "hashes")
VERIFY_PASSES = {
    "names": f"find {SYSTEM_MOUNT} -xdev -print0 2>/dev/null; echo {VERIFY_MARKER}$?",
    "errors": f"find {SYSTEM_MOUNT} -xdev 2>&1 >/dev/null; echo {VERIFY_MARKER}$?",
    "listing": f"find {SYSTEM_MOUNT} -xdev -type d -print0 2>/dev/null | xargs -0 sh -c 'for d; do "
               f"echo \"@@ $d\"; ls -a \"$d\" 2>&1; echo \"## $?\"; done' sh; echo {VERIFY_MARKER}{FIND_STATUS}",
    "stat": f"find {SYSTEM_MOUNT} -xdev -print0 2>/dev/null | xargs -0 stat -c '{STAT_FORMAT}' 2>/dev/null; "
            f"echo {VERIFY_MARKER}{FIND_STATUS}",
    "labels": f"echo '@@ /'; ls -dZ {SYSTEM_MOUNT} 2>/dev/null; find {SYSTEM_MOUNT} -xdev -type d -print0 "
              "2>/dev/null | xargs -0 sh -c 'for d; do echo \"@@ $d\"; ls -aZ \"$d\" 2>/dev/null; done' sh; "
              f"echo {VERIFY_MARKER}{FIND_STATUS}",
    "hashes": f"find {SYSTEM_MOUNT} -xdev -type f -print0 2>/dev/null | xargs -0 sha1sum 2>/dev/null; "
              f"echo {VERIFY_MARKER}{FIND_STATUS}",
    "kernel": f"stat -c %D {SYSTEM_MOUNT}; cat /proc/partitions; echo @@; dmesg 2>&1; echo {VERIFY_MARKER}$?",
}
# The kernel log as it stood before the walks: its last line marks where the walks' own messages begin.
KERNEL_BEFORE = f"dmesg 2>&1; echo {VERIFY_MARKER}$?"
EXT4_MESSAGE = r"EXT4-fs (?:error|warning)[^(]*\(device {device}\)"
# Always true of this check: no tool on the unit prints extended attributes but the SELinux label.
ATTRIBUTES_LIMIT = ("extended attributes other than SELinux labels (file capabilities such as run-as's) are "
                    "not read anywhere on the unit: no tool there prints them")
# Always true as well: ext4 skips a folder block it cannot read (fs/ext4/dir.c), find and ls take that for
# the folder's end, and dmesg may drop the kernel's word of it (kernel/printk.c, syslog_print_all).
FOLDERS_LIMIT = ("a folder's listing can match the image while a block of that folder could not be read: find "
                 "and ls take such a block for the folder's end, and the kernel log may not hold its error")


def verify_runner(arguments: list[str]) -> identify.Result:
    """Like identify.run_tool, with time to hash a whole system partition, and the unit's bytes kept as
    they are (UTF-8, any other byte held as a surrogate, as the image reader holds names)."""
    try:
        completed = subprocess.run(arguments, capture_output=True, timeout=VERIFY_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as error:
        return 1, "", str(error)
    return (completed.returncode, completed.stdout.decode("utf-8", "surrogateescape"),
            completed.stderr.decode("utf-8", "surrogateescape"))


def shown_text(text: str | None, limit: int = 200) -> str | None:
    """Text from the unit or the image as it may be printed: control characters and undecodable bytes
    escaped, cut short. For display only: comparisons use the text itself."""
    if text is None:
        return None
    escaped = "".join(char if char.isprintable() else repr(char)[1:-1] for char in text)
    return escaped if len(escaped) <= limit else escaped[:limit] + "..."


def tool_error(line: str, tool: str) -> tuple[bool, str, str] | None:
    """(a folder that could not be opened, path, reason) from toybox's `<tool>: [No ]<path>: <reason>`;
    the reason never holds a colon, so the path is everything before the last ': '."""
    if not line.startswith(f"{tool}: "):
        return None
    rest = line[len(tool) + 2:]
    unopened = rest.startswith("No /")
    path, separator, reason = (rest[3:] if unopened else rest).rpartition(": ")
    if not separator or not path.startswith("/") or not reason or ":" in reason:
        return None
    return unopened, path, reason


def judged(reason: str, what: str) -> bool:
    """Whether a read failure is a difference (True) or a refusal (False); raises RuntimeError for any
    other reason, which concludes nothing."""
    if reason in DAMAGED:
        return True
    if reason == REFUSED:
        return False
    raise RuntimeError(f"{what} failed for a reason that says nothing about the partition ({reason}); nothing "
                       "is concluded. Run this stage again")


def expected_system(folder: pathlib.Path) -> tuple[list[dict], str, str | None]:
    """system.img's entries as the unit must show them under /system, its sha256 and its build
    fingerprint. The image is hashed and read through one open handle; raises ValueError if it does not
    match its sha256 file, changes while it is read, or holds a name no line of the unit's answers can
    carry."""
    image, hash_file = folder / "system.img", folder / "system.img.sha256"
    expected = recorded_hash(hash_file, image.name)
    with image.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        digest = hashlib.sha256()
        while chunk := stream.read(1 << 20):
            digest.update(chunk)
        if digest.hexdigest() != expected:
            raise ValueError(f"system.img's sha256 is {digest.hexdigest()}, but {hash_file.name} records {expected}")
        file_system = ext4image.Ext4(ext4image.Unpacked(stream, opened.st_size))
        entries = file_system.walk(SYSTEM_MOUNT)
        broken = [entry["path"] for entry in entries if "\n" in entry["path"] or "\n" in entry.get("target", "")]
        if broken:
            raise ValueError(f"it holds a name or link target with a line break ({shown_text(broken[0])}), which "
                             "this check cannot compare")
        fingerprint = None
        properties = [entry for entry in entries if entry["path"] == f"{SYSTEM_MOUNT}/build.prop"]
        if properties and stat.S_ISREG(properties[0]["mode"]):
            text = b"".join(file_system.data(file_system.inode(properties[0]["inode"]))).decode("utf-8", "replace")
            found = re.search(r"^ro\.build\.fingerprint=(.*)$", text, re.MULTILINE)
            fingerprint = found.group(1).strip() if found else None
        if identity(os.fstat(stream.fileno())) != identity(opened) or identity(image.stat()) != identity(opened) \
                or recorded_hash(hash_file, image.name) != expected:
            raise ValueError("system.img or its hash changed while it was being read")
    return entries, expected, fingerprint


def parent(path: str) -> str:
    return path.rpartition("/")[0]


def batches(paths: list[str]) -> list[list[str]]:
    """The paths in groups whose quoted form fits one adb command."""
    groups: list[list[str]] = []
    for path in paths:
        if not groups or sum(len(shlex.quote(item)) + 1 for item in groups[-1]) + len(shlex.quote(path)) \
                >= FOLLOW_UP_BYTES:
            groups.append([])
        groups[-1].append(path)
    return groups


def read_system_over_adb(tools: identify.Tools, serial: str, expected_sha1: dict[str, str]) -> dict:
    """What adb's shell sees under /system: every name, exactly as find -print0 gives it; what find
    could not lstat or open, and why; each folder's names a second way (ls -a, which never lstats);
    each entry's lstat, SELinux label and link target; each regular file's sha1, hashed on the unit so
    that only digests cross the cable, or why sha1sum could not read it; for each file whose sha1 is not
    ``expected_sha1``'s, whether it reads to its end; and the ext4 errors the kernel logged for /system's
    device. Raises RuntimeError unless every pass ran to its end over the same walk and every answer
    accounts for exactly the same names. A name with a line break, which no line can carry, is returned
    alone (``broken``): it is a difference by itself."""
    statuses: dict = {}

    def run(command: str, name: str) -> str:
        code, out, err = tools.adb("-s", serial, "exec-out", command)
        body, marker, status = out.rpartition(VERIFY_MARKER)
        match = re.fullmatch(r"(\d{1,3})\n", status)
        if code != 0 or err.strip() or not marker or not match:
            shown = safe(shown_text((out[-200:] + " " + err).replace(serial, "<unit>")))
            raise RuntimeError(f"adb did not finish the {name} pass: {shown}")
        statuses[name] = int(match.group(1))
        return body

    def lines(name: str, command: str | None = None) -> list[str]:
        text = run(command or VERIFY_PASSES[name], name)
        if text and not text.endswith("\n"):
            raise RuntimeError(f"the {name} pass ended inside a line: {safe(shown_text(text[-80:]))}")
        return text.split("\n")[:-1]

    def strange(name: str, line: str) -> RuntimeError:
        return RuntimeError(f"the {name} pass printed a line this stage does not account for: "
                            f"{safe(shown_text(line))}")

    seen: dict = {"names": set(), "broken": [], "lstatErrors": {}, "openErrors": {}, "stat": {}, "labels": {},
                  "hashes": {}, "hashErrors": {}, "readErrors": {}, "kernelErrors": [], "kernelHistory": [],
                  "kernelUnplaced": [], "limits": [ATTRIBUTES_LIMIT, FOLDERS_LIMIT]}
    before = lines("kernel before", KERNEL_BEFORE)
    if statuses.pop("kernel before") != 0:
        before = None
    body = run(VERIFY_PASSES["names"], "names")
    if body and not body.endswith("\0"):
        raise RuntimeError(f"the names pass ended inside a name: {safe(shown_text(body[-80:]))}")
    for path in body.split("\0")[:-1]:
        if path != SYSTEM_MOUNT and not path.startswith(SYSTEM_MOUNT + "/") or path in seen["names"]:
            raise RuntimeError(f"the names pass printed {safe(shown_text(path))} twice or outside {SYSTEM_MOUNT}")
        seen["names"].add(path)
    if SYSTEM_MOUNT not in seen["names"] or statuses["names"] not in (0, 1):
        raise RuntimeError(f"find did not list {SYSTEM_MOUNT} to its end (exit {statuses['names']})")
    seen["broken"] = sorted(path for path in seen["names"] if "\n" in path)
    if seen["broken"]:
        return seen
    names = seen["names"]

    for line in lines("errors"):
        parsed = tool_error(line, "find")
        target = None if parsed is None else seen["openErrors"] if parsed[0] else seen["lstatErrors"]
        if parsed is None or parsed[1] in target or (parsed[1] in names) != parsed[0] \
                or (not parsed[0] and parent(parsed[1]) not in names):
            raise strange("errors", line)
        target[parsed[1]] = parsed[2]
    for path in names | set(seen["lstatErrors"]):
        if any(path[:index] in seen["openErrors"] or path[:index] in seen["lstatErrors"]
               for index in range(1, len(path)) if path[index] == "/"):
            raise RuntimeError(f"find listed {safe(shown_text(path))} inside a folder it says it could not enter")
    listed: dict[str, set] = {}
    unlisted: dict[str, str] = {}
    folder, block = None, []
    # Each folder's block is its names, then ls's own status: a folder ls could not open holds exactly its
    # one diagnostic and a nonzero status, so a name that reads like the diagnostic is still a name.
    for line in lines("listing") + ["@@ /"]:
        if line.startswith("@@ /"):
            if folder is not None:
                status = re.fullmatch(r"## (\d{1,3})", block[-1]) if block else None
                if not status:
                    raise strange("listing", f"@@ {folder}")
                content = block[:-1]
                if status.group(1) == "0":
                    listed[folder] = {f"{folder}/{name}" for name in content}
                    if len(listed[folder]) != len(content):
                        raise strange("listing", f"@@ {folder}")
                elif len(content) == 1 and content[0].startswith("opendir failed, "):
                    unlisted[folder] = content[0][len("opendir failed, "):]
                else:
                    raise strange("listing", f"@@ {folder}")
            folder, block = line[3:], []
            if line != "@@ /" and (folder not in names or folder in listed or folder in unlisted):
                raise strange("listing", line)
        elif folder is None:
            raise strange("listing", line)
        else:
            block.append(line)
    for line in lines("stat"):
        match = STAT_LINE.fullmatch(line)
        path = match.group(8) if match else None
        if not match or path not in names or path in seen["stat"]:
            raise strange("stat", line)
        inode, mode, uid, gid, links, size, mtime = (int(value, 16 if index == 1 else 10)
                                                     for index, value in enumerate(match.groups()[:7]))
        seen["stat"][path] = {"inode": inode, "mode": mode, "uid": uid, "gid": gid, "links": links, "size": size,
                              "mtime": mtime - (1 << 64) if mtime >= 1 << 63 else mtime}
    folder = None
    for line in lines("labels"):
        if line.startswith("@@ "):
            folder = line[3:] if line[3:] == "/" or line[3:] in names else None
            if folder is None:
                raise strange("labels", line)
            continue
        match = LABEL_LINE.fullmatch(line)
        if not match or folder is None:
            raise strange("labels", line)
        rest, target = match.group(3), None
        name = rest
        if match.group(1).startswith("l"):
            # The name is the part before an arrow that makes a name find listed in this folder.
            splits = [index for index in range(len(rest)) if rest.startswith(" -> ", index)
                      and f"{folder.rstrip('/')}/{rest[:index]}" in names]
            if len(splits) != 1:
                # A link whose name holds " -> " beside a sibling named like its start: ls cannot say which.
                raise RuntimeError(f"the labels pass printed a link line that fits {len(splits)} names find listed "
                                   f"in {safe(shown_text(folder))}; this check cannot tell them apart")
            name, target = rest[:splits[0]], rest[splits[0] + 4:]
        path = f"{folder.rstrip('/')}/{name}"
        if path not in names or path in seen["labels"] or (folder == "/") != (path == SYSTEM_MOUNT):
            raise strange("labels", line)
        seen["labels"][path] = {"label": match.group(2), "target": target}
    for line in lines("hashes"):
        match = HASH_LINE.fullmatch(line)
        path = match.group(2) if match else None
        if not match or path not in seen["stat"] or path in seen["hashes"] \
                or not stat.S_ISREG(seen["stat"][path]["mode"]):
            raise strange("hashes", line)
        seen["hashes"][path] = match.group(1)

    walks = {name: statuses[name] for name in WALKS}
    if any(status not in (0, 1) for status in walks.values()) or len(set(walks.values())) != 1 \
            or (walks["errors"] == 1) != bool(seen["lstatErrors"] or seen["openErrors"]):
        raise RuntimeError(f"find did not walk {SYSTEM_MOUNT} to its end the same way in every pass "
                           f"(exit statuses {walks})")
    for name, found in (("stat", seen["stat"]), ("labels", seen["labels"])):
        if set(found) != names:
            left = sorted(names ^ set(found))
            raise RuntimeError(f"the {name} pass did not cover exactly the names find listed ({len(left)} apart, "
                               f"such as {safe(shown_text(left[0]))})")
    folders = {path for path, found in seen["stat"].items() if stat.S_ISDIR(found["mode"])}
    entered = folders - set(seen["openErrors"])
    if set(listed) | set(unlisted) != folders or set(unlisted) != set(seen["openErrors"]) \
            or any(unlisted[path] != seen["openErrors"][path] for path in unlisted):
        raise RuntimeError("ls and find do not agree on which folders could be listed")
    for path in entered:
        found = {name for name in names | set(seen["lstatErrors"]) if name != SYSTEM_MOUNT and parent(name) == path}
        if listed[path] != found:
            apart = sorted(listed[path] ^ found)
            raise RuntimeError(f"ls and find list {safe(shown_text(path))} differently (such as "
                               f"{safe(shown_text(apart[0]))}): a name went unaccounted for")

    def follow_up(paths: list[str], command: str, name: str) -> list[str]:
        found = []
        for batch in batches(paths):
            quoted = " ".join(shlex.quote(path) for path in batch)
            found += lines(name, command.format(paths=quoted))
            statuses.pop(name)
        return found

    unhashed = sorted(path for path, found in seen["stat"].items()
                      if stat.S_ISREG(found["mode"]) and path not in seen["hashes"])
    for line in follow_up(unhashed, "for f in {paths}; do sha1sum \"$f\" 2>&1; done; echo " + VERIFY_MARKER + "$?",
                          "hash follow-up"):
        hashed, failed = HASH_LINE.fullmatch(line), tool_error(line, "sha1sum")
        path = hashed.group(2) if hashed else failed[1] if failed and not failed[0] else None
        if path not in unhashed or path in seen["hashes"] or path in seen["hashErrors"]:
            raise strange("hash follow-up", line)
        if hashed:
            seen["hashes"][path] = hashed.group(1)
        else:
            judged(failed[2], f"sha1sum of {shown_text(path)}")
            seen["hashErrors"][path] = failed[2]
    if any(path not in seen["hashes"] and path not in seen["hashErrors"] for path in unhashed):
        raise RuntimeError("sha1sum printed neither a sha1 nor an error for a file it was asked to hash again")

    # toybox's sha1sum takes a read error for the end of a file, and its cat stops on one without saying
    # why: a file whose sha1 differs is read once more through cat into sha1sum, so the digest and
    # whether the read reached the end come from the same read.
    suspect = sorted(path for path, digest in seen["hashes"].items()
                     if path in expected_sha1 and digest != expected_sha1[path])
    current = digest = None
    for line in follow_up(suspect, "for f in {paths}; do echo \"@@ $f\"; toybox cat \"$f\" 2>/dev/null | sha1sum; "
                                   "echo \"## ${{PIPESTATUS[0]}}\"; done; echo " + VERIFY_MARKER + "$?",
                          "read follow-up"):
        match = re.fullmatch(r"([0-9a-f]{40})  -", line)
        if line.startswith("@@ ") and current is None and line[3:] in suspect and line[3:] not in seen["readErrors"]:
            current, digest = line[3:], None
        elif current is not None and match and digest is None:
            digest = match.group(1)
        elif current is not None and digest is not None and re.fullmatch(r"## \d{1,3}", line):
            if line == "## 0" and digest != seen["hashes"][current]:
                raise RuntimeError(f"{shown_text(current)} gave two different sha1s in two full reads; nothing is "
                                   "concluded. Run this stage again")
            if line not in ("## 0", "## 1"):
                # toybox exits 1 for a failed read; anything else is the command failing or being killed.
                raise RuntimeError(f"reading {shown_text(current)} again ended with exit {line[3:]}, which says "
                                   "nothing about the partition; nothing is concluded. Run this stage again")
            # What the stopped read got is kept, so a second reading must stop at the same place.
            seen["readErrors"][current], current = None if line == "## 0" else {"exit": 1, "sha1": digest}, None
        else:
            raise strange("read follow-up", line)
    if current is not None or set(seen["readErrors"]) != set(suspect):
        raise RuntimeError("cat did not answer for every file it was asked to read")

    kernel = lines("kernel")
    device = kernel[0][:-1] if kernel and re.fullmatch(r"[0-9a-f]{1,16}h", kernel[0]) else None
    split = kernel.index("@@") if "@@" in kernel else None
    disk = None
    if device is not None and split is not None:
        number = int(device, 16)
        major, minor = (number >> 8) & 0xFFF, (number & 0xFF) | ((number >> 12) & 0xFFF00)
        rows = [line.split() for line in kernel[1:split]]
        disk = next((row[3] for row in rows if len(row) == 4 and row[:2] == [str(major), str(minor)]), None)
    if disk is None or statuses["kernel"] != 0 or before is None:
        seen["limits"].append("the kernel log, or which device /system is, could not be read: a read error while "
                              "listing a folder, which find and ls take for its end, is not ruled out")
    # Each snapshot that was read counts on its own. Without the device, every ext4 message is shown.
    pattern = re.compile(EXT4_MESSAGE.format(device=re.escape(disk) if disk else r"[^)]+"))
    log = kernel[split + 1:] if split is not None and statuses["kernel"] == 0 else None
    if before is not None:
        seen["kernelHistory"] = [line for line in before if pattern.search(line)]
    if log is None:
        return seen
    # The walks' own messages follow the before-snapshot's last line, which must appear exactly once in the
    # later log (its time makes it unique); anything else in the later log that the snapshot did not hold
    # cannot be placed in either period and is listed for review. Even then the log is no proof that
    # nothing was lost: dmesg skips records overwritten while it copies (kernel/printk.c, syslog_print_all).
    anchor = None if before is None else next((line for line in reversed(before) if line.strip()), "")
    if disk is not None and anchor == "":
        # Nothing was logged before the walks, so every message is theirs.
        seen["kernelErrors"] = [line for line in log if pattern.search(line)]
        earlier = []
    elif disk is not None and anchor and log.count(anchor) == 1:
        start = log.index(anchor) + 1
        seen["kernelErrors"] = [line for line in log[start:] if pattern.search(line)]
        earlier = log[:start]
    else:
        if disk is not None and before is not None:
            seen["limits"].append("the kernel log turned over during the walks, so which of its ext4 messages the "
                                  "walks met is not known; those not logged before them are listed for review")
        earlier = log
    seen["kernelUnplaced"] = [line for line in earlier if pattern.search(line) and line not in (before or [])]
    return seen


def kernel_event(line: str) -> str:
    """A kernel message without its time and the program that met it, so that the same fault met in two
    readings is the same event."""
    return re.sub(r"comm [^:]*: ", "", re.sub(r"^\[\s*\d+\.\d+\]\s*", "", line))


def compare_system(expected: list[dict], seen: dict) -> dict:
    """The unit's answers against the image, field by field: each entry with any field that differs,
    each that adb's shell could not read in full (with what was left unread), what this check cannot
    read anywhere (``limits``), and the evidence each difference rests on."""
    differences, unread, evidence, storage = [], [], {}, []
    hashed_bytes = file_bytes = full = 0
    by_path = {entry["path"]: entry for entry in expected}

    def observed(path: str) -> dict:
        return {source: (path in seen[source]) if isinstance(seen[source], set) else seen[source].get(path)
                for source in ("names", "lstatErrors", "openErrors", "stat", "labels", "hashes", "hashErrors",
                               "readErrors")}

    def differ(path: str, what: str) -> None:
        differences.append({"path": shown_text(path), "what": what})
        # What it was judged to be belongs to the evidence too: a second reading must reach the same judgement.
        evidence[path] = {"image": by_path.get(path), "unit": observed(path) if not seen["broken"] else None,
                          "what": what}

    if seen["broken"]:
        for path in seen["broken"]:
            differ(path, "on the unit, a name with a line break that system.img does not have; nothing else was "
                         "compared, since such a name garbles every other answer")
        return {"verdict": STOP, "entries": len(expected), "fullyChecked": 0, "differences": differences,
                "unread": [], "limits": [], "kernelHistory": [], "kernelUnplaced": [], "storage": [], "hashedBytes": 0,
                "fileBytes": 0, "evidence": evidence}
    for entry in expected:
        path = entry["path"]
        regular = stat.S_ISREG(entry["mode"])
        file_bytes += entry["size"] if regular else 0
        what = {"path": shown_text(path), "label": entry["label"], "size": entry["size"]}
        ancestors = [path[:index] for index in range(1, len(path)) if path[index] == "/"]
        closed = [ancestor for ancestor in ancestors
                  if ancestor in seen["lstatErrors"] or ancestor in seen["openErrors"]]
        if closed:
            reason = seen["lstatErrors"].get(closed[-1]) or seen["openErrors"][closed[-1]]
            unread.append({**what, "reason": "in a folder adb's shell may not open" if reason == REFUSED
                           else f"in a folder find could not read ({reason})"})
            continue
        if path not in seen["names"] and path not in seen["lstatErrors"]:
            # ext4 skips a folder block it cannot read (fs/ext4/dir.c), so find and ls both miss its names, and
            # no kernel log proves it did not: an absence alone is storage evidence, never a reason to write.
            differ(path, MISSING)
            storage.append(path)
            continue
        if path in seen["lstatErrors"]:
            reason = seen["lstatErrors"][path]
            if judged(reason, f"find's lstat of {shown_text(path)}"):
                differ(path, f"find could not read it: {reason}")
                if reason == STORAGE_ERROR:
                    storage.append(path)
            else:
                unread.append({**what, "reason": f"find: {REFUSED}"})
            continue
        # Each change, and whether it is only a read that failed in a way failing storage also gives.
        changed: list[tuple[str, bool]] = []
        missing = []
        found = seen["stat"][path]
        changed += [(f"{field} {entry[field]!r} in the image, {found[field]!r} on the unit", False)
                    for field in STAT_FIELDS if entry[field] != found[field]]
        if path in seen["openErrors"]:
            reason = seen["openErrors"][path]
            if judged(reason, f"find's listing of {shown_text(path)}"):
                changed.append((f"find could not open it: {reason}", reason == STORAGE_ERROR))
            else:
                missing.append(f"its listing ({REFUSED})")
        listed = seen["labels"][path]
        if listed["label"] != entry["label"]:
            changed.append((f"label {entry['label']!r} in the image, {listed['label']!r} on the unit", False))
        target = entry.get("target")
        # toolbox ls cuts a target at bytes, not characters; the unit's bytes are kept the same way.
        encoded = None if target is None else target.encode("utf-8", "surrogateescape")
        shown = target if encoded is None or len(encoded) <= LS_LINK_BYTES \
            else (encoded[:LS_LINK_BYTES - 3] + b"...").decode("utf-8", "surrogateescape")
        if listed["target"] != shown:
            changed.append((f"target {shown_text(target)!r} in the image, {shown_text(listed['target'])!r} on the "
                            "unit", False))
        elif shown != target:
            missing.append("the link target's end")
        # A file the unit shows as another type is a difference already (its mode); nothing was hashed.
        if regular and stat.S_ISREG(found["mode"]):
            failure = seen["hashErrors"].get(path)
            if path in seen["hashes"]:
                if seen["hashes"][path] != entry["sha1"]:
                    reading = seen["readErrors"].get(path)
                    if reading is None:
                        changed.append((f"sha1 {entry['sha1']} in the image, {seen['hashes'][path]} on the unit, "
                                        "the file read to its end", False))
                    else:
                        changed.append(("reading it stops with an error of unknown cause (toybox cat exit 1)", True))
                else:
                    hashed_bytes += entry["size"]
            elif judged(failure, f"sha1sum of {shown_text(path)}"):
                changed.append((f"sha1sum could not read it: {failure}", failure == STORAGE_ERROR))
            else:
                missing.append(f"content ({failure})")
        if entry.get("attributes"):
            missing.append(", ".join(entry["attributes"]))
        if changed:
            differ(path, "; ".join(text for text, _ in changed))
            if all(read_failure for _, read_failure in changed):
                storage.append(path)
        elif missing:
            unread.append({**what, "reason": f"{' and '.join(missing)} not read"})
        else:
            full += 1
    for path in sorted(seen["names"] | set(seen["lstatErrors"])):
        if path not in by_path:
            differ(path, "on the unit, not in system.img")
    if seen["kernelErrors"]:
        differences.append({"path": SYSTEM_MOUNT, "what": "the kernel logged ext4 errors for its device during the "
                            "walks: " + " | ".join(shown_text(line) for line in seen["kernelErrors"][:5])})
        evidence["<kernel>"] = sorted({kernel_event(line) for line in seen["kernelErrors"]})
        # ext4 logs a failed block read the same way as damage it found: on its own, no proof of a bad write.
        storage.append("<kernel>")
    noted = seen["limits"] or seen["kernelHistory"] or seen["kernelUnplaced"]
    verdict = STOP if differences else REVIEW if unread or noted else VERIFIED
    return {"verdict": verdict, "entries": len(expected), "fullyChecked": full, "differences": differences,
            "unread": unread, "limits": list(seen["limits"]), "kernelHistory": list(seen["kernelHistory"]),
            "kernelUnplaced": list(seen["kernelUnplaced"]), "storage": storage, "hashedBytes": hashed_bytes,
            "fileBytes": file_bytes, "evidence": evidence}


def journal_installation(serial: str, path: pathlib.Path | None = None) -> tuple[dict | None, str]:
    """The images (sha256 of system and userdata) of the last installation this computer's journal for
    the unit records as complete, and how sure that is: ``complete``; ``unfinished`` (a write has not
    been followed by both writes succeeding); ``none``; ``damaged``; or ``no journal``.

    Each attempt (from its "flash stage" entry) has at most one plan, each write takes the digest that
    plan gives its partition when the write is recorded, and each answer answers the write before it. A
    line that is not an entry, or an attempt that breaks these rules, leaves that attempt ``damaged``: it
    can no longer complete, but a later attempt that completes on its own replaces it, as the flash
    stage's replay lets a later complete installation supersede a damaged line."""
    try:
        text = (path or default_journal(serial)).read_bytes().decode("utf-8", errors="replace")
    except OSError:
        return None, "no journal"
    last, state = None, "none"
    attempt: dict | None = None
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            entry = None
        if not isinstance(entry, dict) or not isinstance(entry.get("event"), str):
            attempt, state = None, "damaged"
            continue
        event, partition, outcome = entry["event"], entry.get("partition"), entry.get("outcome")
        if event == "flash stage":
            if attempt is not None and attempt["pending"] is not None:
                state = "unfinished"  # the earlier attempt was cut off with a write unanswered
            attempt = {"planned": False, "plan": None, "pending": None, "writing": None, "written": {},
                       "saved": None}
            continue
        if attempt is None or event not in ("plan", "write", "answer", "not sent") \
                or (event in ("answer", "not sent") and partition is None):
            continue  # a spoiled attempt's entries, or entries that change nothing (the restart's answer)
        spoiled = False
        if event == "plan":
            images = entry.get("images")
            hashes = {name: images[name].get("sha256") if isinstance(images.get(name), dict) else None
                      for name in WRITABLE} if isinstance(images, dict) else {}
            spoiled = attempt["planned"]
            attempt["planned"] = True
            attempt["plan"] = hashes if all(isinstance(hashes.get(name), str)
                                            and re.fullmatch(r"[0-9a-f]{64}", hashes[name])
                                            for name in WRITABLE) else None
        elif event == "write":
            spoiled = attempt["plan"] is None or partition not in WRITABLE or attempt["pending"] is not None \
                or (partition == WRITABLE[1] and WRITABLE[0] not in attempt["written"])
            if not spoiled:
                attempt["saved"] = (last, state, dict(attempt["written"]))
                attempt["pending"], attempt["writing"], state = partition, attempt["plan"][partition], "unfinished"
                if partition == WRITABLE[0]:
                    attempt["written"] = {}
        else:
            spoiled = partition != attempt["pending"]
            if not spoiled:
                attempt["pending"] = None
                if event == "not sent" or outcome == UNCHANGED:
                    last, state, attempt["written"] = attempt["saved"]
                elif outcome == WRITTEN:
                    attempt["written"][partition] = attempt["writing"]
                    if partition == WRITABLE[1]:
                        last, state = dict(attempt["written"]), "complete"
                else:
                    state = "unfinished"
        if spoiled:
            attempt, state = None, "damaged"
    if attempt is not None and attempt["pending"] is not None:
        state = "unfinished"
    return (last, state) if state == "complete" else (None, state)


def print_verification(result: dict) -> None:
    print(f"System check: {result['verdict'].upper()}")
    print(f"  system.img sha256 {result['sha256']}: {result['entries']} entries under {SYSTEM_MOUNT}")
    if result.get("fingerprint") or result.get("unitFingerprint"):
        print(f"  Image fingerprint {shown_text(result.get('fingerprint')) or 'not found'}; the unit reports "
              f"{result.get('unitFingerprint') or 'nothing'}")
    if "fullyChecked" in result:
        # Rounded down, so that a share short of every byte never reads as 100%.
        share = math.floor(10000 * result["hashedBytes"] / result["fileBytes"]) / 100 if result["fileBytes"] else 100
        print(f"  Read in full and equal: {result['fullyChecked']} of {result['entries']} entries; file content "
              f"hashed on the unit and equal: {result['hashedBytes']} of {result['fileBytes']} bytes "
              f"({share:.2f}%)")
    for item in result.get("differences", [])[:40]:
        print(f"  Differs: {item['path']}: {item['what']}")
    if len(result.get("differences", [])) > 40:
        print(f"  ... and {len(result['differences']) - 40} more differences (--json lists them all)")
    for item in result.get("unread", [])[:60]:
        print(f"  Not read: {item['path']} ({item['label']}, {item['size']} bytes): {item['reason']}")
    if len(result.get("unread", [])) > 60:
        print(f"  ... and {len(result['unread']) - 60} more not read (--json lists them all)")
    for limit in result.get("limits", []):
        print(f"  Not read anywhere: {limit}")
    for line in result.get("kernelHistory", [])[:10]:
        print(f"  Logged before this check: {shown_text(line)}")
    for line in result.get("kernelUnplaced", [])[:10]:
        print(f"  Logged at a time this check cannot place: {shown_text(line)}")
    for line in result["advice"]:
        print(f"  {line}")


VERIFY_ADVICE = {
    VERIFIED: ["Every entry of system.img is on the unit as written. Go on with the session."],
    REVIEW: ["No entry differs. What is listed was not compared: go on only if the entries are what the board's own "
             "SELinux policy keeps from adb's shell (on the project's unit, daemons whose labels the factory policy "
             "grants no reader, and folders such as lost+found), not a folder or file Mirror Home or the supervisor "
             "needs, the limits are acceptable for this session, and no ext4 error was logged for /system before "
             "this check (an error this check did not meet again points at a file it could not read). Review is "
             "the best answer this stage gives on a unit today: no tool there prints file capabilities."],
}


def stop_advice(images: dict, journal: tuple[dict | None, str], compared: dict) -> list[str]:
    """What to do after a Stop: write again only when a difference is established (not only a read that
    stopped without a reason) and the journal binds both images in this folder to the last complete
    installation on the unit."""
    last, state = journal
    keep = "Keep this output (with --json) as the record of what differed."
    if len(compared["storage"]) == len(compared["differences"]):
        return ["Stop: every difference is an entry not seen on the unit or a read that fails (an I/O error, a stop "
                "without a reason, or an ext4 error the kernel logged), in two readings, with no content or metadata "
                "seen to differ. Neither establishes a bad write: a folder block ext4 cannot read hides names, and "
                "failing storage gives the same failed reads, so a rewrite may not help. Write nothing yet: run this "
                f"stage again; if it stays the same, whether to write again is the owner's call. {keep}"]
    if last == images:
        return [f"Stop: the unit's /system differs from system.img, in two readings, and this computer's journal "
                f"for the unit records the system.img and userdata.img in this folder as the last complete "
                f"installation. Do not go on with the session: `adb -s <serial> reboot bootloader`, run `install.py "
                f"flash` again with the same folder (it writes system, then userdata), and verify again after the "
                f"first boot. If the same entries differ again, test this computer's memory before a third write. "
                f"{keep}"]
    if last is not None:
        record = ("records another system.img as the last complete installation" if last["system"] != images["system"]
                  else "records another userdata.img in the last complete installation (sha256 "
                       f"{last['userdata']}); a write with this folder would give the unit a different userdata")
    else:
        record = {"unfinished": "records an installation that did not finish",
                  "none": "records no complete installation",
                  "damaged": "cannot be fully read",
                  "no journal": "cannot be found (the unit may have been flashed from another account or "
                                "computer, or adb and fastboot may name it differently)"}[state]
    return [f"Stop: the unit's /system differs from this folder's system.img, in two readings, but this "
            f"computer's journal for the unit {record}. Write nothing yet: run this stage with the folder that "
            f"was written to the unit, and flash again only if /system still differs from that one. {keep}"]


def verify(tools: identify.Tools, folder: pathlib.Path, serial: str | None) -> tuple[dict, int]:
    """The whole stage; the result and the exit code. Sends the unit only reads through `adb exec-out`."""
    try:
        expected, image_hash, fingerprint = expected_system(folder)
    except (OSError, ValueError) as error:
        return {"verdict": "unverified", "error": f"system.img cannot be used: {error}"}, 1
    result = {"sha256": image_hash, "entries": len(expected), "fingerprint": fingerprint}
    try:
        state, found = find_one_unit(tools, serial)
    except RuntimeError as error:
        return {**result, "verdict": "unverified", "error": str(error)}, 1
    if state != "android" or not found:
        advice = {
            "fastboot": "Nothing was compared: the unit is in fastboot. Do not restart it on this stage's word: "
                        "follow what `install.py flash` said when it last ended (its exits 0, 7 and 8 mean both "
                        "partitions are written; 6 that they are not), and run this stage once Android runs with "
                        "ADB.",
            "android-unauthorized": "Nothing was compared: the unit does not accept this computer's ADB key. Wait "
                                    "until it has finished starting and run this stage again; if it stays "
                                    "unauthorized, check that userdata.img was built with the key this adb uses "
                                    "(%USERPROFILE%\\.android\\adbkey.pub) before anything else.",
        }.get(state, "Nothing was compared: no unit runs Android with ADB. Connect the cable and wait for the "
                     "first boot to bring up ADB.")
        return {**result, "verdict": INCOMPLETE, "advice": [advice]}, EXIT_CODES[INCOMPLETE]
    try:
        compared = compare_system(expected, read_system_over_adb(
            tools, found, {entry["path"]: entry["sha1"] for entry in expected if "sha1" in entry}))
        if compared["verdict"] == STOP:
            # This computer's memory has flipped bits before: a difference counts only if a second reading
            # of both sides, the same image included, rests on exactly the same evidence.
            again_expected, again_hash, _ = expected_system(folder)
            again = compare_system(again_expected, read_system_over_adb(
                tools, found, {entry["path"]: entry["sha1"] for entry in again_expected if "sha1" in entry}))
            if again_hash != image_hash or again["evidence"] != compared["evidence"]:
                raise RuntimeError("two readings did not rest on the same evidence, so either this computer or the "
                                   "unit did not read the same bytes twice; nothing is concluded. Run this stage "
                                   "again; if it happens again, test this computer's memory")
        code, out, _ = tools.adb("-s", found, "exec-out", "getprop ro.build.fingerprint")
        unit_fingerprint = out.strip() if code == 0 and out.strip() else None
    except (RuntimeError, OSError, ValueError) as error:
        return {**result, "verdict": "unverified", "error": str(error).replace(found, "<unit>")}, 1
    compared.pop("evidence")
    result.update(compared)
    result["unitFingerprint"] = shown_text(unit_fingerprint)
    result["advice"] = []
    if fingerprint and unit_fingerprint and unit_fingerprint != fingerprint:
        result["advice"].append("The unit reports another build fingerprint than system.img's build.prop: first "
                                "check that --images names the folder that was written to this unit.")
    if compared["verdict"] == STOP:
        try:
            userdata = recorded_hash(folder / "userdata.img.sha256", "userdata.img")
        except (OSError, ValueError):
            userdata = None
        journal = journal_installation(found)
        result["journal"] = {"installation": journal[0], "state": journal[1]}
        result["advice"] += stop_advice({"system": image_hash, "userdata": userdata}, journal, compared)
    else:
        result["advice"] += VERIFY_ADVICE[compared["verdict"]]
        if compared["kernelUnplaced"]:
            result["advice"].append("The kernel logged an ext4 error whose device or time this check cannot establish "
                                    "(it may be /system's, during the walks): run this stage again before going on, "
                                    "and write nothing on that message alone.")
    return result, EXIT_CODES[compared["verdict"]]


def command_verify(arguments: argparse.Namespace) -> int:
    tools = identify.Tools(identify.find_tool("adb"), identify.find_tool("fastboot"), runner=verify_runner)
    result, code = verify(tools, pathlib.Path(arguments.images), arguments.serial)
    if arguments.json:
        print(json.dumps({"schema": "mirror-install-verify/1", **result}, indent=1))
    elif code == 1:
        print(f"Could not verify: {result['error']}", file=sys.stderr)
    else:
        print_verification(result)
    return code


# ---------------------------------------------------------------------------
# Guide stage 12 over USB: the supervisor as device owner, and Mirror Home's location permission.
# ---------------------------------------------------------------------------

HOME_PACKAGE = "dev.mirror.repurpose"
SUPERVISOR_PACKAGE = "dev.mirror.repurpose.updater"
SUPERVISOR_ADMIN = f"{SUPERVISOR_PACKAGE}/.OtaDeviceAdminReceiver"
SUPERVISOR_ADMIN_CLASS = f"{SUPERVISOR_PACKAGE}.OtaDeviceAdminReceiver"
# The one permission Mirror Home's Wi-Fi setup needs that an app built into /system is not given.
LOCATION = "android.permission.ACCESS_FINE_LOCATION"
DONE, TO_DO = "done", "to do"
ENABLED_ADMINS = "Enabled Device Admins (User 0):"
OWNER_TIMEOUT = 120


def owner_runner(arguments: list[str]) -> identify.Result:
    """identify.run_tool with the unit's bytes kept as they are, and time for a busy unit to answer."""
    try:
        completed = subprocess.run(arguments, capture_output=True, timeout=OWNER_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as error:
        return 1, "", str(error)
    return (completed.returncode, completed.stdout.decode("utf-8", "replace"),
            completed.stderr.decode("utf-8", "replace"))


def unit_text(tools: identify.Tools, serial: str, command: str) -> str:
    """What a command prints on the unit, through `adb exec-out` (no terminal, so no CR LF); raises
    when adb itself fails. Android 6's adbd gives no exit status, so the answer is judged by its text."""
    code, out, err = tools.adb("-s", serial, "exec-out", command)
    if code != 0:
        raise RuntimeError(f"adb could not run `{command.split()[0]}` on the unit: "
                           f"{shown_text((err or out).strip().replace(serial, '<unit>')) or 'no answer'}")
    return out + err


def device_owner(dump: str) -> tuple[str | None, str | None]:
    """(package, admin component) of the device owner `dumpsys device_policy` names, or (None, None) when
    it names none. Raises unless the dump is Android 6's device policy state in full: its heading, then
    user 0's enabled admins ending with mPasswordOwner, so that a dump cut short never reads as no owner."""
    lines = dump.splitlines()
    heading = next((index for index, line in enumerate(lines) if line.strip() == ENABLED_ADMINS), None)
    if "Current Device Policy Manager state:" not in lines[:1] or heading is None \
            or not any(line.strip().startswith("mPasswordOwner=") for line in lines[heading + 1:]):
        raise ValueError("`dumpsys device_policy` did not print the device policy state in full")
    for index, line in enumerate(lines):
        if line.strip() == "Device Owner:":
            indent = len(line) - len(line.lstrip())
            fields = {}
            for following in lines[index + 1:]:
                if following.strip() and len(following) - len(following.lstrip()) <= indent:
                    break
                name, separator, value = following.strip().partition("=")
                if separator:
                    fields[name] = value
            # Android 6 prints the owner as `admin=ComponentInfo{PACKAGE/}`: a package with no class, and no
            # package= line.
            match = re.fullmatch(r"ComponentInfo\{([^/}]+)/([^}]*)\}", fields.get("admin", ""))
            package = fields.get("package") or (match.group(1) if match else None)
            if not package:
                raise ValueError("`dumpsys device_policy` names a device owner without its package")
            admin = None
            if match and match.group(2):
                admin_class = match.group(2)
                if admin_class.startswith("."):
                    admin_class = match.group(1) + admin_class
                admin = f"{match.group(1)}/{admin_class}"
            return package, admin
    return None, None


def admin_enabled(dump: str, admin: str) -> bool:
    """Whether user 0's enabled admins in `dumpsys device_policy` (as device_owner checked it) list ADMIN,
    printed as `PACKAGE/.Class:`."""
    lines = dump.splitlines()
    heading = next(index for index, line in enumerate(lines) if line.strip() == ENABLED_ADMINS)
    for line in lines[heading + 1:]:
        if line.strip().startswith("mPasswordOwner="):
            break
        if line.strip() == f"{admin}:":
            return True
    return False


def supervisor_owns(state: dict) -> bool:
    """The supervisor's package is the device owner, through its own receiver (where Android names one)
    and with that receiver an enabled admin."""
    return state["owner"] == SUPERVISOR_PACKAGE and state["adminEnabled"] \
        and state["ownerAdmin"] in (None, f"{SUPERVISOR_PACKAGE}/{SUPERVISOR_ADMIN_CLASS}")


def permission_granted(dump: str, package: str, permission: str) -> bool | None:
    """Whether `dumpsys package PACKAGE` shows the permission granted to the package for user 0 (or as an
    install-time permission); None when the dump holds no such package, or its block lacks user 0's runtime
    permissions heading (a dump cut short; one cut inside that list cannot be told, but then a grant sent
    again is harmless and the reading after it decides). Only the package's own block is read: the dump's other sections name permissions
    too."""
    lines = dump.splitlines()
    start = next((index for index, line in enumerate(lines)
                  if line.strip().startswith(f"Package [{package}] (")), None)
    if start is None:
        return None
    indent = len(lines[start]) - len(lines[start].lstrip())
    user = None
    granted, user_0 = False, False
    for line in lines[start + 1:]:
        if line.strip() and len(line) - len(line.lstrip()) <= indent:
            break
        heading = re.match(r"\s*User (\d+):", line)
        if heading:
            user = int(heading.group(1))
            continue
        # Android 6 prints this heading for each user even when the list under it is empty.
        if user == 0 and line.strip() == "runtime permissions:":
            user_0 = True
            continue
        state = re.fullmatch(rf"\s*{re.escape(permission)}: granted=(true|false)(?:, flags=.*)?", line)
        if state and user in (None, 0):
            if state.group(1) == "false":
                return False
            granted = True
    return granted if user_0 else None


def owner_state(tools: identify.Tools, serial: str) -> dict:
    """What stage 12 rests on, read from the unit: both apps installed, the device owner, the permission."""
    installed = {}
    for package in (SUPERVISOR_PACKAGE, HOME_PACKAGE):
        # Android 6's pm prints nothing for a package it does not know; anything else is an error.
        answer = [line for line in unit_text(tools, serial, f"pm path {package}").splitlines() if line.strip()]
        if any(not line.startswith("package:/") for line in answer):
            raise ValueError(f"`pm path {package}` answered {shown_text(answer[0], 120)!r}")
        installed[package] = bool(answer)
    policy = unit_text(tools, serial, "dumpsys device_policy")
    owner, admin = device_owner(policy)
    granted = None
    if installed[HOME_PACKAGE]:
        granted = permission_granted(unit_text(tools, serial, f"dumpsys package {HOME_PACKAGE}"), HOME_PACKAGE,
                                     LOCATION)
        if granted is None:
            raise ValueError("`dumpsys package` did not print Mirror Home's package state")
    fingerprint = unit_text(tools, serial, "getprop ro.build.fingerprint").strip() or None
    return {"installed": installed, "owner": owner, "ownerAdmin": admin,
            "adminEnabled": admin_enabled(policy, SUPERVISOR_ADMIN), "locationGranted": granted,
            "fingerprint": shown_text(fingerprint)}


def answer_lines(text: str) -> list[str]:
    return [shown_text(line.strip()) for line in text.splitlines() if line.strip()][:6]


def owner_stage(tools: identify.Tools, serial: str | None, check: bool) -> tuple[dict, int]:
    """The whole stage; the result and the exit code. Each change is sent only when the unit's own state
    shows it is still to do, and counts only once a new reading of that state shows it done."""
    try:
        state, found = find_one_unit(tools, serial)
    except RuntimeError as error:
        return {"verdict": "unverified", "error": str(error)}, 1
    if state != "android" or not found:
        advice = {
            "fastboot": "Nothing was read: the unit is in fastboot. Run this stage once Android has started and "
                        "stage 11's verify has answered.",
            "android-unauthorized": "Nothing was read: the unit does not accept this computer's ADB key. Wait until "
                                    "it has finished starting and run this stage again.",
        }.get(state, "Nothing was read: no unit runs Android with ADB. Connect the cable and wait for it to start.")
        return {"verdict": INCOMPLETE, "advice": [advice]}, EXIT_CODES[INCOMPLETE]
    result: dict = {"changes": [], "answers": {}, "advice": []}
    try:
        before = owner_state(tools, found)
        result["before"] = before
        missing = [package for package, present in before["installed"].items() if not present]
        if missing:
            result["advice"].append(f"Stop: {', '.join(missing)} {'is' if len(missing) == 1 else 'are'} not "
                                    f"installed on the unit. The image must carry "
                                    f"Mirror Home and the supervisor; check that stage 11's verify passed for the "
                                    f"images that were written. This stage changed nothing.")
            return {**result, "verdict": STOP, "after": before}, EXIT_CODES[STOP]
        if before["owner"] not in (None, SUPERVISOR_PACKAGE):
            result["advice"].append(f"Stop: Android names another device owner ({shown_text(before['owner'])}). This "
                                    f"stage changed nothing; do not reset the unit or remove that app to force it.")
            return {**result, "verdict": STOP, "after": before}, EXIT_CODES[STOP]
        if before["owner"] == SUPERVISOR_PACKAGE and not supervisor_owns(before):
            result["advice"].append(f"Stop: Android names the supervisor's package as device owner, but not through "
                                    f"{SUPERVISOR_ADMIN} as an enabled admin (it names "
                                    f"{shown_text(before['ownerAdmin']) or 'no receiver'}). This stage changed "
                                    f"nothing; keep this output and ask before going on.")
            return {**result, "verdict": STOP, "after": before}, EXIT_CODES[STOP]
        steps = {"owner": DONE if before["owner"] == SUPERVISOR_PACKAGE else TO_DO,
                 "location": DONE if before["locationGranted"] else TO_DO}
        result["steps"] = dict(steps)
        if check:
            result["after"] = before
            if TO_DO in steps.values():
                result["advice"].append("Read only (--check): run this stage without --check to make what is "
                                        "listed as to do.")
                return {**result, "verdict": INCOMPLETE}, EXIT_CODES[INCOMPLETE]
            result["advice"].append("Both are in place. Go on with pairing and Wi-Fi.")
            return {**result, "verdict": VERIFIED}, EXIT_CODES[VERIFIED]
        if steps["owner"] == TO_DO:
            command = f"dpm set-device-owner {SUPERVISOR_ADMIN}"
            result["changes"].append(command)
            result["answers"]["owner"] = answer_lines(unit_text(tools, found, command))
            owned = owner_state(tools, found)
            if not supervisor_owns(owned):
                result["after"] = owned
                result["advice"].append(
                    "Stop: Android did not make the supervisor the device owner (its answer is listed). On Android "
                    "6 that needs a sole user with no accounts. Do not reset the unit, clear its setup or remove "
                    "accounts to force it; keep the cable in and the answer, and ask before going on. Mirror Home "
                    "works without OTA updates, which then go over USB.")
                return {**result, "verdict": STOP}, EXIT_CODES[STOP]
            steps["location"] = DONE if owned["locationGranted"] else TO_DO
        if steps["location"] == TO_DO:
            command = f"pm grant {HOME_PACKAGE} {LOCATION}"
            result["changes"].append(command)
            result["answers"]["location"] = answer_lines(unit_text(tools, found, command))
        after = owner_state(tools, found)
        result["after"] = after
    except (RuntimeError, ValueError) as error:
        return {**result, "verdict": "unverified",
                "error": shown_text(str(error).replace(found, "<unit>"), 400)}, 1
    if not supervisor_owns(after):
        result["advice"].append("Stop: the supervisor was the device owner, then was not when read again. Keep the "
                                "cable in and this output, and change nothing more.")
        return {**result, "verdict": STOP}, EXIT_CODES[STOP]
    if not after["locationGranted"]:
        result["advice"].append(f"Stop: Mirror Home still lacks {LOCATION} (Android's answer is listed); its Wi-Fi "
                                f"setup cannot list networks without it. Check that the image's Mirror Home is the "
                                f"project's build.")
        return {**result, "verdict": STOP}, EXIT_CODES[STOP]
    result["advice"].append("The supervisor is the device owner and Mirror Home has its location permission, each "
                            "read back from the unit. Go on with pairing and Wi-Fi.")
    return {**result, "verdict": VERIFIED}, EXIT_CODES[VERIFIED]


def print_owner(result: dict) -> None:
    print(f"Device owner and permission: {result['verdict'].upper()}")
    before, after = result.get("before"), result.get("after")
    if before:
        print(f"  The unit reports {before.get('fingerprint') or 'no fingerprint'}")
        print(f"  Before: device owner {before['owner'] or 'none'}; Mirror Home's {LOCATION} "
              f"{'granted' if before['locationGranted'] else 'not granted'}")
    for command in result.get("changes", []):
        print(f"  Sent: adb shell {command}")
    if not result.get("changes") and result.get("steps"):
        for name, step in result["steps"].items():
            print(f"  {'Device owner' if name == 'owner' else 'Location permission'}: {step}")
    for name, lines in result.get("answers", {}).items():
        for line in lines:
            print(f"  Android answered ({name}): {line}")
    if after and after is not before:
        print(f"  After: device owner {after['owner'] or 'none'}; Mirror Home's {LOCATION} "
              f"{'granted' if after['locationGranted'] else 'not granted'}")
    for line in result.get("advice", []):
        print(f"  {line}")


def command_owner(arguments: argparse.Namespace) -> int:
    tools = identify.Tools(identify.find_tool("adb"), identify.find_tool("fastboot"), runner=owner_runner)
    result, code = owner_stage(tools, arguments.serial, arguments.check)
    if arguments.json:
        print(json.dumps({"schema": "mirror-install-owner/1", **result}, indent=1))
    elif code == 1:
        print(f"Could not finish: {result['error']}", file=sys.stderr)
        for command in result.get("changes", []):
            print(f"  Sent before that: adb shell {command}", file=sys.stderr)
    else:
        print_owner(result)
    return code


# ---------------------------------------------------------------------------
# Storage: how the board's boot image mounts system and userdata (guide stage 8).
# ---------------------------------------------------------------------------

# Android 6's fs_mgr flags (system/core/fs_mgr/fs_mgr_fstab.c), in its order: it takes a flag as the first
# name it begins with, so `verifyatboot` is `verify` and `encryptable=x` names the key location x.
FS_MGR_FLAGS = ("wait", "check", "encryptable=", "forceencrypt=", "fileencryption", "nonremovable",
                "voldmanaged=", "length=", "recoveryonly", "swapprio=", "zramsize=", "verify", "noemulatedsd",
                "notrim", "formattable", "defaults")
# What would refuse or change the images the installer writes: dm-verity on /system, /data encrypted at
# first boot, or a userdata file system of another length than the partition less its footer.
REFUSED_FLAGS = {"verify": "verifies /system with dm-verity",
                 "forceencrypt=": "encrypts /data at first boot",
                 "fileencryption": "encrypts /data's files",
                 "length=": "sets userdata's length, which userdata.img does not follow",
                 "recoveryonly": "is mounted only by recovery",
                 "voldmanaged=": "is left to vold, not mounted at boot",
                 "formattable": "lets Android format the partition when it does not mount"}
# The only fs_mgr flags this stage accepts on /system and /data: anything else fails closed.
# fs_mgr's `check` mounts the partition writable first to replay its journal; CAF's fstab notes that /system,
# which holds the checker, cannot have it.
ALLOWED_FLAGS = {"/system": {"wait", "notrim", "defaults"},
                 "/data": {"wait", "check", "notrim", "defaults", "encryptable="}}
STORAGE_PARTITIONS = {"/system": "system", "/data": "userdata"}
MAX_FSTAB = 64 << 10
HARDWARE = re.compile(r"[a-z0-9_-]{1,32}")
# Bytes fs_mgr and init treat otherwise than this stage's split would (a CR kept in a field, a NUL ending a
# line early): a file holding one is refused.
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def fs_mgr_flag(token: str) -> str | None:
    return next((name for name in FS_MGR_FLAGS if token.startswith(name)), None)


def fstab_entries(text: str) -> list[dict]:
    """The fstab's lines as fs_mgr splits them; raises ValueError for a line it would refuse."""
    if CONTROL.search(text):
        raise ValueError("it holds control characters")
    entries = []
    for line in text.split("\n"):
        line = line.lstrip(" \t")
        if not line or line.startswith("#"):
            continue
        fields = [field for field in re.split(r"[ \t]+", line) if field]
        if len(fields) < 5:
            raise ValueError(f"the line {shown_text(line, 120)!r} has fewer than five fields")
        entries.append({"device": fields[0], "mountPoint": fields[1], "type": fields[2],
                        "mountFlags": fields[3].split(","), "fsMgrFlags": [flag for flag in fields[4].split(",")
                                                                            if flag]})
    if not entries:
        raise ValueError("it holds no entries")
    return entries


def mount_point(path: str) -> str:
    """A mount point as the kernel resolves it from / (init's working folder): `/system/`, `//system` and
    `system` are /system."""
    return "/" + posixpath.normpath("/" + path).lstrip("/")


def partition_device(device: str, partition: str) -> bool:
    return device.endswith(f"/by-name/{partition}") and not device.startswith("/dev/block/dm-")


def evaluate_storage(fstab: str | None, properties: dict, mounts: list[dict] | None,
                     fstab_problem: str | None = None, init_mounts: list[dict] = ()) -> dict:
    """The verdict on how the boot image mounts system and userdata. FSTAB is the text of the fstab the board's
    init mounts from (None when it was not read, with FSTAB_PROBLEM saying why); PROPERTIES and MOUNTS are
    what Android reports now (`getprop`, /proc/mounts)."""
    stops, unresolved, seen = [], [], {}
    forced = properties.get("ro.vold.forceencryption")
    seen["ro.vold.forceencryption"] = shown_text(forced) or "(empty)"
    if forced not in (None, "", "0"):
        stops.append(f"ro.vold.forceencryption is {shown_text(forced)!r}: Android would encrypt /data")
    state = properties.get("ro.crypto.state")
    seen["ro.crypto.state"] = shown_text(state) or "(empty)"
    if state != "unencrypted":
        stops.append(f"ro.crypto.state is {shown_text(state) or 'empty'!r}, not 'unencrypted': /data is "
                     f"encrypted or Android has not said")
    mounted = {}
    if mounts is None:
        stops.append("/proc/mounts could not be read")
    else:
        for mount in mounts:
            if mount.get("mountPoint") in STORAGE_PARTITIONS:
                mounted.setdefault(mount["mountPoint"], []).append(mount)
        for point, partition in STORAGE_PARTITIONS.items():
            found = mounted.get(point, [])
            if len(found) != 1:
                stops.append(f"/proc/mounts lists {point} {len(found)} times, not once")
                continue
            mount = found[0]
            seen[f"mounted {point}"] = f"{shown_text(mount.get('device'))} {shown_text(mount.get('type'))}"
            if not partition_device(str(mount.get("device")), partition) or mount.get("type") != "ext4":
                stops.append(f"{point} is mounted from {shown_text(mount.get('device'))} as "
                             f"{shown_text(mount.get('type'))}, not straight from the {partition} partition as "
                             f"ext4 (a dm- device is dm-verity or encryption)")
            if point == "/system" and "ro" not in str(mount.get("options", "")).split(","):
                stops.append("/system is mounted writable")
    if fstab is None:
        # A factory user build keeps its ramdisk from adb's shell and from apps; what Android mounted, and how,
        # is then the evidence.
        seen["fstab"] = f"not read ({fstab_problem or 'not read'}); judged from the live mounts and properties"
        for mount in init_mounts:
            point = mount_point(mount["target"])
            if point not in STORAGE_PARTITIONS:
                continue
            live = [entry.get("device") for entry in mounted.get(point, [])]
            if point == "/system" and "ro" not in mount["flags"]:
                stops.append(f"{mount['file']} mounts /system writable: `{mount['line']}`")
            if "bind" in mount["flags"]:
                stops.append(f"{mount['file']} binds another folder at {point}: `{mount['line']}`")
            elif not mount["remount"] and not (mount["device"] in live and mount["type"] == "ext4") and not (
                    point == "/data" and mount["type"] == "tmpfs" and not mount["device"].startswith("/")):
                stops.append(f"{mount['file']} mounts {shown_text(mount['device'])} at {point} itself, not the "
                             f"partition Android mounts there: `{mount['line']}`")
    else:
        try:
            entries = fstab_entries(fstab)
        except ValueError as error:
            entries = []
            stops.append(f"the fstab cannot be read as fs_mgr reads it: {error}")
        for entry in entries:
            point, device = entry["mountPoint"], entry["device"]
            if not point.startswith("/") and point not in ("none", "auto"):
                stops.append(f"the fstab mounts {shown_text(device)} at the relative path {shown_text(point)}")
            if re.search(r"//|(^|/)\.\.?(/|$)", device):
                stops.append(f"the fstab names the device {shown_text(device)}, whose path this stage cannot judge")
            if mount_point(point) in STORAGE_PARTITIONS:
                continue
            named = BY_NAME.fullmatch(device)
            if named and named.group(1) not in STORAGE_PARTITIONS.values():
                continue
            for flag in entry["fsMgrFlags"]:
                if fs_mgr_flag(flag) in NEVER_FLAGS:
                    stops.append(f"the fstab's {shown_text(point)} line has the flag {shown_text(flag)!r}: it "
                                 f"{REFUSED_FLAGS[fs_mgr_flag(flag)]}, and its device may be system or userdata")
        for point, partition in STORAGE_PARTITIONS.items():
            if not entries:
                break
            lines = [entry for entry in entries if mount_point(entry["mountPoint"]) == point
                     or entry["device"].endswith(f"/by-name/{partition}")]
            if len(lines) != 1:
                stops.append(f"the fstab has {len(lines)} lines for {point} or the {partition} partition, not one")
                continue
            entry = lines[0]
            flags = entry["fsMgrFlags"]
            seen[f"fstab {point}"] = (f"{shown_text(entry['device'])} {shown_text(entry['mountPoint'])} "
                                      f"{shown_text(entry['type'])} {shown_text(','.join(entry['mountFlags']))} "
                                      f"{shown_text(','.join(flags))}")
            for mount in init_mounts:
                if mount_point(mount["target"]) != point:
                    continue
                if point == "/system" and "ro" not in mount["flags"]:
                    stops.append(f"{mount['file']} mounts /system writable: `{mount['line']}`")
                if "bind" in mount["flags"]:
                    stops.append(f"{mount['file']} binds another folder at {point}: `{mount['line']}`")
                elif not mount["remount"] and not (mount["device"] == entry["device"]
                                                   and mount["type"] == entry["type"]) and not (
                        point == "/data" and mount["type"] == "tmpfs" and not mount["device"].startswith("/")):
                    stops.append(f"{mount['file']} mounts {shown_text(mount['device'])} at {point} itself, not "
                                 f"the device the fstab names: `{mount['line']}`")
            if entry["mountPoint"] != point:
                stops.append(f"the fstab mounts the {partition} partition at {shown_text(entry['mountPoint'])}, "
                             f"not {point}")
            if not partition_device(entry["device"], partition):
                stops.append(f"the fstab mounts {point} from {shown_text(entry['device'])}, not the {partition} "
                             f"partition the installer writes")
            elif any(mount.get("device") != entry["device"] for mount in mounted.get(point, [])):
                stops.append(f"{point} is mounted from another device than the fstab names")
            if entry["type"] != "ext4":
                stops.append(f"the fstab mounts {point} as {shown_text(entry['type'])}, not ext4")
            for flag in flags:
                name = fs_mgr_flag(flag)
                if name in REFUSED_FLAGS:
                    stops.append(f"{point} has the flag {shown_text(flag)!r}: it {REFUSED_FLAGS[name]}")
                elif name not in ALLOWED_FLAGS[point]:
                    stops.append(f"{point} has the flag {shown_text(flag)!r}; this stage accepts only "
                                 f"{', '.join(sorted(ALLOWED_FLAGS[point]))}")
            if point == "/system":
                if "ro" not in entry["mountFlags"]:
                    stops.append("the fstab does not mount /system read-only (`ro`)")
                if "wait" not in [fs_mgr_flag(flag) for flag in flags]:
                    stops.append("the fstab's /system line lacks `wait`")
            else:
                keys = [flag.partition("=")[2] for flag in flags if fs_mgr_flag(flag) == "encryptable="]
                if keys != ["footer"]:
                    stops.append("the fstab's /data line lacks `encryptable=footer`, the 16 KiB footer "
                                 "userdata.img leaves free")
    verdict = STOP if stops else INCOMPLETE if unresolved else VERIFIED
    return {"verdict": verdict, "stops": stops, "unresolved": unresolved, "values": seen}


MAX_RC_FILES = 64
RC_PROPERTY = re.compile(r"\$\{([A-Za-z0-9._-]{1,64})\}")
ROOT_NAME = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,127}")
RC_KEYWORDS = ("import", "mount_all", "mount")  # as init's lookup_keyword matches them: whole tokens
# Set before init reads its rc files (ro.hardware from the kernel, ro.zygote from the ramdisk's default.prop) and
# never changed after: an import naming any other property may have read another file at boot.
IMPORT_PROPERTIES = {"ro.hardware", "ro.zygote"}
# Flags no other line of the fstab may carry unless it names another partition by name (AOSP formats /cache with
# `formattable`): a device such as /dev/block/mmcblk0p25 may be system or userdata.
NEVER_FLAGS = ("verify", "forceencrypt=", "fileencryption", "length=", "formattable")
BY_NAME = re.compile(r"/dev/block/(?:bootdevice|platform/[A-Za-z0-9._-]+)/by-name/([A-Za-z0-9_]+)")


class StorageStop(Exception):
    """Something read over USB that this stage cannot accept: a Stop, not a read to try again."""


class RamdiskUnreadable(StorageStop):
    """A file of the boot image's ramdisk that adb's shell may not read, as on a factory user build: no
    evidence either way, so the stage judges from what Android mounted."""


def marked_read(tools: identify.Tools, serial: str, command: str) -> tuple[str, str]:
    """(exit status, output) of a command on the unit; Android 6's adbd gives no exit status, so the command
    prints its own last. Raises RuntimeError when the answer does not end with it."""
    text = unit_text(tools, serial, f"{command} 2>&1; echo {STATUS_MARKER}$?")
    body, marker, status = text.rpartition(STATUS_MARKER)
    if not marker or not re.fullmatch(r"\d{1,3}\n", status):
        raise RuntimeError(f"`{command.split()[0]}` on the unit ended without its exit status")
    return status.strip(), body


def checked_read(tools: identify.Tools, serial: str, command: str) -> str:
    status, body = marked_read(tools, serial, command)
    if status != "0":
        raise RuntimeError(f"`{command}` failed on the unit: {shown_text(body.strip(), 160) or 'no answer'}")
    return body


def proc_mounts(text: str) -> list[dict]:
    mounts = []
    for line in text.splitlines():
        fields = line.split(" ")
        if len(fields) >= 4:
            mounts.append({"device": fields[0], "mountPoint": fields[1], "type": fields[2], "options": fields[3]})
    return mounts


def root_path(path: str, what: str) -> str:
    """A path init resolves from / (its working folder), which must name a file of the boot image's ramdisk
    by its plain name (no folder, no `.` or `..`, which a link could lead elsewhere): anything else is
    replaced by the flash or cannot be judged here."""
    name = path[1:] if path.startswith("/") else path
    if not ROOT_NAME.fullmatch(name):
        raise StorageStop(f"init's {what} names {shown_text(path)!r}, not a file of the boot image's ramdisk by "
                          f"its plain name")
    return "/" + name


def read_ramdisk_file(tools: identify.Tools, serial: str, path: str, optional: bool) -> str | None:
    """A file of the ramdisk's root, which must not be a link (one could lead to a partition the flash changes);
    None when OPTIONAL and it does not exist."""
    status, body = marked_read(tools, serial, f"[ -L {shlex.quote(path)} ]")
    if status == "0":
        raise StorageStop(f"{path} is a link, not a file of the boot image's ramdisk")
    if status != "1":
        raise RuntimeError(f"`[ -L {path} ]` answered {shown_text(body.strip(), 120) or 'nothing'}")
    status, body = marked_read(tools, serial, f"cat {shlex.quote(path)}")
    if status != "0":
        if optional and body.strip().endswith(f"{path}: No such file or directory"):
            return None
        raise RamdiskUnreadable(f"{path} could not be read: {shown_text(body.strip(), 160) or 'no answer'}")
    return body


def init_lines(text: str) -> list[list[str]]:
    """An rc file's lines as Android 6's init splits them (init/parser.cpp, next_token), given the file with
    the line end init_parse_config_file adds: tokens end at a space, tab or CR; `#` at a token's start comments
    out the rest of the line; quotes group and are dropped; a backslash before a line end (spaces and tabs
    after it dropped) continues the token on the next line; `\\n`, `\\r`, `\\t` and `\\\\` give a line end,
    CR, tab or backslash and then, as init does, read the escaped character again (so `\\n` is a line end and
    an n, and `\\\\` before a line end continues the token); any other escaped character is copied. A NUL
    ends the file, and a line is run only once its line end is read."""
    text = text.split("\0", 1)[0]
    lines, args, index, size = [], [], 0, len(text)
    while index < size:
        char = text[index]
        if char == "\n":
            index += 1
            if args:
                lines.append(args)
            args = []
            continue
        if char in " \t\r":
            index += 1
            continue
        if char == "#":
            end = text.find("\n", index)
            if end < 0:
                break
            index = end
            continue
        token, line_end = [], False
        while True:
            if index >= size:
                break
            char = text[index]
            if char in " \t\r":
                index += 1
                break
            if char == "\n":
                index += 1
                line_end = True
                break
            if char == '"':
                close = text.find('"', index + 1)
                if close < 0:
                    return lines
                token.append(text[index + 1:close])
                index = close + 1
                continue
            if char == "\\":
                index += 1
                if index >= size:
                    break
                escaped = text[index]
                if escaped in "nrt\\":
                    # init does not step past the escaped character: it is read again.
                    token.append({"n": "\n", "r": "\r", "t": "\t", "\\": "\\"}[escaped])
                elif escaped in "\r\n":
                    if escaped == "\r" and text[index + 1:index + 2] != "\n":
                        index += 1
                        continue
                    index += 1
                    while index < size and text[index] in " \t":
                        index += 1
                else:
                    token.append(escaped)
                    index += 1
                continue
            token.append(char)
            index += 1
        args.append("".join(token))
        if line_end:
            lines.append(args)
            args = []
    return lines


def init_fstabs(tools: identify.Tools, serial: str
                ) -> tuple[list[tuple[str, str]], list[dict], int, str | None]:
    """(each `mount_all`: the fstab it names and the section it is in, the `mount` commands, the number of rc
    files read, why a file could not be read or None), following `import` from /init.rc as Android 6's init
    does (relative paths from /, ${property} expanded); an import that does not exist is skipped, as init skips
    it, and a file imported twice is read twice, as init reads it. A service's `onrestart` command counts as a
    command. A file adb's shell may not read is skipped and named, so that every file that can be read is
    still judged."""
    pending, bodies, parsed, fstabs, mounts, values, unreadable = ["/init.rc"], {}, 0, [], [], {}, None
    while pending:
        path = pending.pop(0)
        if parsed >= MAX_RC_FILES:
            raise StorageStop(f"init reads rc files more than {MAX_RC_FILES} times (an import loop?)")
        parsed += 1
        if path not in bodies:
            try:
                bodies[path] = read_ramdisk_file(tools, serial, path, optional=path != "/init.rc")
            except RamdiskUnreadable as error:
                bodies[path], unreadable = None, unreadable or str(error)
        body = bodies[path]
        if body is None:
            continue
        section = ""
        for args in init_lines(body + "\n"):
            if args[0] in ("on", "service", "import"):
                section = " ".join(args[:2] if args[0] != "on" else args)
            if args[0] == "onrestart":
                args = args[1:]
            if not args or args[0] not in RC_KEYWORDS:
                continue
            shown = shown_text(" ".join(args), 120)
            if (len(args) != 2 if args[0] != "mount" else len(args) < 4) or any(CONTROL.search(arg) for arg in args):
                raise StorageStop(f"{path} has the line {shown!r}, which this stage cannot judge")
            if args[0] == "mount":
                mounts.append({"file": path, "type": args[1], "device": args[2], "target": args[3],
                               "flags": args[4:], "remount": "remount" in args[4:], "line": shown})
                continue
            argument = args[1]
            if args[0] == "mount_all":
                fstabs.append((root_path(argument, "mount_all"), section))
                continue
            for name in RC_PROPERTY.findall(argument):
                if name not in IMPORT_PROPERTIES:
                    raise StorageStop(f"{path} imports {shown_text(argument)!r}: ${{{name}}} may have had another "
                                      f"value when init read it")
                if name not in values:
                    values[name] = checked_read(tools, serial, f"getprop {name}").rstrip("\n")
            expanded = RC_PROPERTY.sub(lambda match: values[match.group(1)], argument)
            if "$" in expanded:
                raise StorageStop(f"{path} imports {shown_text(argument)!r}, which this stage cannot expand")
            pending.append(root_path(expanded, "import"))
    return fstabs, mounts, sum(body is not None for body in bodies.values()), unreadable


def check_init_mounts(tools: identify.Tools, serial: str, mounts: list[dict]) -> None:
    """Every `mount` other than a remount names its target as a plain absolute path, which for a block device
    is no link, and its device with no `.`, `..` or `//`; raises StorageStop otherwise. Which device may be
    mounted at /system or /data is judged against the fstab (evaluate_storage)."""
    for mount in mounts:
        if mount["remount"]:
            continue
        target, device = mount["target"], mount["device"]
        if "$" in target + device or target != mount_point(target) or re.search(r"//|(^|/)\.\.?(/|$)", device):
            raise StorageStop(f"{mount['file']} has `{mount['line']}`, whose paths this stage cannot judge")
        if device.startswith("/dev/"):
            status, body = marked_read(tools, serial, f"[ -L {shlex.quote(target)} ]")
            if status == "0":
                raise StorageStop(f"{mount['file']} mounts {shown_text(device)} at {shown_text(target)}, a link")
            if status != "1":
                raise RuntimeError(f"`[ -L {target} ]` answered {shown_text(body.strip(), 120) or 'nothing'}")


def read_storage_over_adb(tools: identify.Tools, serial: str) -> tuple[str | None, str | None, dict, list[dict],
                                                                        list[dict], bool]:
    """(fstab text, why it was not read, properties, mounts, init's own mounts, whether that was only because a
    ramdisk file could not be read) over USB. The fstab must be the
    one init's `mount_all` names and the one vold reads, /fstab.<ro.hardware> (/fstab.qcom on this board)."""
    properties = {}
    for name in ("ro.hardware", "ro.vold.forceencryption", "ro.crypto.state"):
        properties[name] = checked_read(tools, serial, f"getprop {name}").rstrip("\n")
    mounts = proc_mounts(checked_read(tools, serial, "cat /proc/mounts"))
    hardware = properties["ro.hardware"]
    if not HARDWARE.fullmatch(hardware):
        return None, f"ro.hardware is {shown_text(hardware)!r}", properties, mounts, [], False
    path = f"/fstab.{hardware}"
    init_mounts: list[dict] = []
    try:
        found, init_mounts, files, unreadable = init_fstabs(tools, serial)
        fstabs = sorted({fstab for fstab, _ in found})
        properties["init"] = (f"{files} rc files read; mount_all {', '.join(fstabs) or 'nowhere'}; "
                              f"{len(init_mounts)} mount commands")
        if unreadable is not None:
            # What could be read is still judged: its mount_all and mounts, and the fstab vold reads.
            if any(fstab != path for fstab in fstabs) or len(found) > 1 or any(
                    section != "on fs" for _, section in found):
                raise StorageStop(f"init's rc files that could be read run mount_all "
                                  f"{', '.join(f'{fstab} ({section})' for fstab, section in found)}, not only "
                                  f"{path} once on fs")
            check_init_mounts(tools, serial, init_mounts)
            try:
                body = read_ramdisk_file(tools, serial, path, optional=True)
            except RamdiskUnreadable:
                body = None
            if body is None:
                return None, unreadable, properties, mounts, init_mounts, True
        elif fstabs != [path]:
            raise StorageStop(f"init's mount_all names {', '.join(fstabs) or 'no fstab'}, not only {path}, the one "
                              f"vold reads")
        # fs_mgr forces encryption when ro.vold.forceencryption is 1, which /system's build.prop could set for a
        # later mount_all: `on fs` runs before init loads it (late-init triggers fs, post-fs, then
        # load_system_props_action).
        elif [section for _, section in found] != ["on fs"]:
            sections = ", ".join(section or "outside a section" for _, section in found)
            raise StorageStop(f"init runs mount_all {len(found)} times ({sections}), not once on fs, before "
                              f"/system's properties are loaded")
        else:
            check_init_mounts(tools, serial, init_mounts)
            body = read_ramdisk_file(tools, serial, path, optional=False)
    except RamdiskUnreadable as error:
        # The rc files' mounts were judged (check_init_mounts) and are judged against the live mounts.
        return None, str(error), properties, mounts, init_mounts, True
    except StorageStop as stop:
        return None, str(stop), properties, mounts, [], False
    if len(body.encode("utf-8", "surrogateescape")) > MAX_FSTAB:
        return None, f"{path} is larger than an fstab", properties, mounts, [], False
    return body, None, properties, mounts, init_mounts, False


def storage_stage(tools: identify.Tools | None, serial: str | None, fetch=None) -> tuple[dict, int]:
    """The whole stage, over USB (TOOLS) or over Wi-Fi through Mirror Home (FETCH); the result and exit code."""
    if fetch is not None:
        try:
            inventory = json.loads(fetch("/api/v1/device/inventory"))
            properties = {name: inventory["properties"].get(name)
                          for name in ("ro.hardware", "ro.vold.forceencryption", "ro.crypto.state")}
            mounts = inventory.get("mounts")
            if not all(value is None or isinstance(value, str) for value in properties.values()) or not (
                    mounts is None or isinstance(mounts, list) and all(
                        isinstance(mount, dict) and all(isinstance(value, str) for value in mount.values())
                        for mount in mounts)):
                raise ValueError("Mirror Home's inventory lists properties or mounts in a shape this installer "
                                 "does not know")
        except (RuntimeError, ValueError, KeyError, TypeError, AttributeError) as error:
            return {"verdict": "unverified", "error": shown_text(str(error), 400)}, 1
        result = evaluate_storage(None, properties, mounts, "an app may not read it, nor init's rc files")
        result["over"] = "wifi"
    else:
        try:
            state, found = find_one_unit(tools, serial)
        except RuntimeError as error:
            return {"verdict": "unverified", "error": str(error)}, 1
        if state != "android" or not found:
            return {"verdict": INCOMPLETE, "stops": [], "unresolved": [
                "nothing was read: no unit runs Android with ADB authorized (this stage reads the factory "
                "Android, before fastboot)"], "values": {}}, EXIT_CODES[INCOMPLETE]
        try:
            fstab, problem, properties, mounts, init_mounts, unreadable = read_storage_over_adb(tools, found)
        except (RuntimeError, ValueError) as error:
            return {"verdict": "unverified", "error": shown_text(str(error).replace(found, "<unit>"), 400)}, 1
        result = evaluate_storage(fstab, properties, mounts, problem, init_mounts)
        if "init" in properties:
            result["values"]["init"] = shown_text(properties["init"], 300)
        if fstab is None and not unreadable:
            # What was read of init's rc files rules the fstab out: a Stop. Files the shell may not read are no
            # evidence either way, and the live mounts decide (evaluate_storage).
            result["stops"].append(f"the fstab was not checked over USB: {problem}")
            result["verdict"] = STOP
        result["over"] = "usb"
    result["values"]["ro.hardware"] = shown_text(properties.get("ro.hardware")) or "(empty)"
    return result, EXIT_CODES[result["verdict"]]


def print_storage(result: dict) -> None:
    print(f"Storage: {result['verdict'].upper()}")
    for stop in result["stops"]:
        print(f"  Stop: {stop}")
    for item in result["unresolved"]:
        print(f"  Not settled: {item}")
    for name, value in result["values"].items():
        print(f"  {name}: {value}")
    if result["verdict"] == VERIFIED:
        print("  /system is ext4 and read-only, /data ext4 and not encrypted, both straight from their partitions"
              + ("; the fstab has no verify and /data encryptable=footer" if "fstab /system" in result["values"]
                 else "") + ". Go on.")
    elif result["verdict"] == STOP:
        print("  Stop: do not flash this unit. Keep this output.")


def command_storage(arguments: argparse.Namespace) -> int:
    if arguments.mirror:
        try:
            fetch = identify.http_fetcher(identify.load_mirror_config(pathlib.Path(arguments.mirror)))
        except (RuntimeError, ValueError, OSError) as error:
            print(f"Could not read the unit: {error}", file=sys.stderr)
            return 1
        result, code = storage_stage(None, None, fetch)
    else:
        tools = identify.Tools(identify.find_tool("adb"), identify.find_tool("fastboot"), runner=owner_runner)
        result, code = storage_stage(tools, arguments.serial)
    if arguments.json:
        print(json.dumps({"schema": "mirror-install-storage/1", **result}, indent=1))
    elif code == 1:
        print(f"Could not read the unit: {result['error']}", file=sys.stderr)
    else:
        print_storage(result)
    return code


# ---------------------------------------------------------------------------
# Before the cable comes out (guide stage 13): a new boot back to Mirror Home on Wi-Fi with ADB, the supervisor
# over Wi-Fi, and the heat with a film playing.
# ---------------------------------------------------------------------------

HEAT_LIMIT = 90.0  # degrees Celsius: the guide's line, above which the person powers the unit off
HEAT_INTERVAL = 10  # seconds between two readings of every zone
HEAT_RETRY = 2  # seconds before a reading that failed is taken once more
BOOT_WAIT = 600  # seconds for a person to power the unit off and on, and for it to start
SETTLE_WAIT = 300  # seconds for Mirror Home, its Wi-Fi and the supervisor to answer as they should
FILM_WAIT = 180  # seconds for a person to start a film and wake the display
FINAL_POLL = 5
HEAT_TIMEOUT = 8  # seconds a reading of the zones may take before it counts as not taken
MILLIDEGREE_ZONES = ("pm8916_tz", "battery")
FILM_RATE = 24.0  # frames a second, for a film whose rate Mirror Home does not name
FILM_SHARE = 0.5  # of the frames a minute should render, below which the film counts as stopped
# What reading Mirror Home or the unit may raise: a refusal or no answer, a reply cut short, or one not as
# expected. Each is a reading not taken, never a crash.
READ_ERRORS = (RuntimeError, ValueError, OSError, http.client.HTTPException, KeyError, TypeError, AttributeError)
SUPERVISOR_FAILED = ("failed", "recovery_required")
BOOT_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
# Every zone in one answer: its folder's name, type and temperature, an empty field for one that cannot be read.
ZONES_COMMAND = ('for z in /sys/class/thermal/thermal_zone*; do '
                 'echo "${z##*/} $(cat $z/type 2>/dev/null) $(cat $z/temp 2>/dev/null)"; done')
PASSED, NOT_CHECKED = "passed", "not checked"
FINAL_CHECKS = ("newBoot", "adb", "pairedClient", "mirrorHome", "wifi", "supervisor", "heat")
BY_HAND = ("Sleep and wake, and audio, from the paired browser.",
           "An OTA update and a rollback: `ota.ps1 push` of a higher version code, then of a failure-injection "
           "build (docs/ota-updates.md).")


class Clock:
    def now(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


def zone_celsius(value, kind: str | None = None) -> float | None:
    """A zone's reading in degrees. msm8916's tsens sensors give degrees, its PMIC and battery zones
    thousandths of one; a zone of another type counts as thousandths from 1000 up."""
    text = str(value).strip() if isinstance(value, (str, int)) and not isinstance(value, bool) else ""
    if not re.fullmatch(r"-?\d{1,7}", text):
        return None
    number = int(text)
    if kind in MILLIDEGREE_ZONES:
        return number / 1000
    if kind and kind.startswith("tsens_tz_sensor"):
        return float(number)
    return number / 1000 if abs(number) >= 1000 else float(number)


def zone_lines(text: str) -> dict[str, tuple[str, float | None]]:
    """ZONES_COMMAND's answer: each thermal_zoneN with its type and degrees (None when unread)."""
    zones = {}
    for line in text.splitlines():
        name, _, rest = line.strip("\r").partition(" ")
        if zone_number(name) < 0:
            continue
        kind, _, temp = rest.rpartition(" ")
        zones[name] = (safe(kind) if kind else "?", zone_celsius(temp, kind))
    return zones


class FinalUsb:
    """The unit over USB, as this stage reads it; every answer must end with its exit status. HEAT_TOOLS
    give up on a reading within HEAT_TIMEOUT, so that a stalled one cannot hold back a stop."""

    def __init__(self, tools: identify.Tools, serial: str, heat_tools: identify.Tools | None = None):
        self.tools, self.serial, self.heat_tools = tools, serial, heat_tools or tools

    def boot_id(self) -> str:
        text = checked_read(self.tools, self.serial, "cat /proc/sys/kernel/random/boot_id").strip()
        if not BOOT_ID.fullmatch(text):
            raise ValueError("the unit's boot id is not one")
        return text

    def prop(self, name: str) -> str:
        return checked_read(self.tools, self.serial, f"getprop {name}").strip()

    def zones(self) -> dict[str, tuple[str, float | None]]:
        return zone_lines(checked_read(self.heat_tools, self.serial, ZONES_COMMAND))


def heat_runner(arguments: list[str]) -> identify.Result:
    try:
        completed = subprocess.run(arguments, capture_output=True, timeout=HEAT_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as error:
        return 1, "", str(error)
    return (completed.returncode, completed.stdout.decode("utf-8", "replace"),
            completed.stderr.decode("utf-8", "replace"))


def wifi_zones(fetch) -> dict[str, tuple[str, float | None]]:
    """Every zone as Mirror Home's inventory lists it (its thermal section, mirror-thermal/1)."""
    thermal = as_dict(read_json(fetch, "/api/v1/device/inventory").get("thermal"))
    zones = {}
    for zone in as_list(thermal.get("zones")):
        zone = as_dict(zone)
        name, kind = zone.get("name"), zone.get("type")
        if isinstance(name, str) and zone_number(name) >= 0:
            kind = kind if isinstance(kind, str) and kind else None
            zones[name] = (safe(kind) if kind else "?", zone_celsius(zone.get("temp"), kind))
    return zones


def read_json(fetch, path: str) -> dict:
    value = json.loads(fetch(path))
    if not isinstance(value, dict):
        raise ValueError(f"Mirror Home's {path} is not an object")
    return value


def settle_reading(usb: FinalUsb | None, fetch, supervisor, boot: str | None) -> tuple[dict, dict]:
    """One reading of everything but the heat: (each check's problem, or None when it passed; what was read).
    BOOT is the boot id the unit must be in, when one is known."""
    problems: dict[str, str | None] = {}
    values: dict = {}
    usb_fingerprint = None
    if usb is not None:
        try:
            seen = usb.boot_id()
            values["bootId"] = seen
            completed = usb.prop("sys.boot_completed")
            usb_fingerprint = usb.prop("ro.build.fingerprint")
            values["fingerprint"] = shown_text(usb_fingerprint)
            if boot and seen != boot:
                problems["adb"] = "the unit on the cable started again during the check"
            elif completed != "1":
                problems["adb"] = "ADB answers, but Android has not finished starting (sys.boot_completed)"
            else:
                problems["adb"] = None
            boot = seen
        except READ_ERRORS as error:
            problems["adb"] = f"ADB did not answer: {shown_text(str(error).replace(usb.serial, '<unit>'), 200)}"
    try:
        health = read_json(fetch, "/api/v1/health")
        device, activity, wifi = (as_dict(health.get(name)) for name in ("device", "activity", "wifi"))
        problems["pairedClient"] = None
    except READ_ERRORS as error:
        problems["pairedClient"] = (f"Mirror Home did not answer the paired client over Wi-Fi: "
                                    f"{shown_text(str(error), 200)}")
        for name in ("mirrorHome", "wifi", "supervisor"):
            problems[name] = "not read: Mirror Home did not answer over Wi-Fi"
        return problems, values
    values["mirrorHome"] = shown_text(health.get("appVersion"))
    if boot and device.get("bootId") != boot:
        problems["pairedClient"] = ("the Mirror Home that answered over Wi-Fi reports another boot than the unit "
                                    "(is --mirror this unit's paired client, at its present address?)")
    if activity.get("selectedHome") is not True:
        problems["mirrorHome"] = "Android would not start Mirror Home as the HOME app"
    elif activity.get("showing") is not True:
        problems["mirrorHome"] = f"Mirror Home is not in front (Android names {shown_text(activity.get('front'))})"
    else:
        problems["mirrorHome"] = None
    problems["wifi"] = None if wifi.get("connected") is True else "Mirror Home reports no Wi-Fi connection"
    try:
        status = supervisor()
        if not isinstance(status, dict):
            raise ValueError("the supervisor's status is not an object")
    except READ_ERRORS as error:
        problems["supervisor"] = f"the OTA supervisor did not answer over Wi-Fi: {shown_text(str(error), 200)}"
        return problems, values
    fingerprint = status.get("deviceFingerprint")
    supported = status.get("firmwareSupported")
    if supported is None:  # before 1.4.0 the supervisor knew only the factory firmware
        supported = fingerprint == status.get("supportedFingerprint")
    values["supervisor"] = {"state": shown_text(status.get("state")), "deviceOwner": status.get("deviceOwner"),
                            "homeVersionCode": status.get("homeVersionCode")}
    if status.get("deviceOwner") is not True:
        problems["supervisor"] = "the supervisor is not the device owner"
    elif supported is not True:
        problems["supervisor"] = f"the supervisor does not support this firmware ({shown_text(fingerprint)})"
    elif status.get("active") is not False or status.get("state") in SUPERVISOR_FAILED:
        problems["supervisor"] = (f"the supervisor's last update is {shown_text(status.get('state'))}"
                                  f"{' and still running' if status.get('active') else ''}: "
                                  f"{shown_text(status.get('message'))}")
    elif status.get("homeVersionCode") != health.get("versionCode") or not isinstance(health.get("versionCode"), int):
        problems["supervisor"] = (f"the supervisor names Mirror Home {status.get('homeVersionCode')!r}, Mirror Home "
                                  f"itself {health.get('versionCode')!r}")
    elif fingerprint != device.get("fingerprint") or (usb_fingerprint is not None and fingerprint != usb_fingerprint):
        problems["supervisor"] = "the supervisor, Mirror Home and ADB do not report the same fingerprint"
    else:
        problems["supervisor"] = None
    return problems, values


def film_state(fetch) -> tuple[bool, int | None, float]:
    """Whether Mirror Home's background film is playing, how many frames its decoder has rendered (ExoPlayer's
    count, which runs on across loops of one film), and its frame rate (FILM_RATE when it names none)."""
    video = as_dict(read_json(fetch, "/api/v1/dashboard/ambient-video").get("video"))
    frames, rate = video.get("renderedFrames"), video.get("frameRate")
    rate = float(rate) if isinstance(rate, (int, float)) and not isinstance(rate, bool) and 1 <= rate <= 120 \
        else FILM_RATE
    return video.get("playing") is True, frames if isinstance(frames, int) else None, rate


def bounded(call, seconds: float):
    """CALL's answer, or RuntimeError when it has none within SECONDS (connecting, headers and body alike). A
    call that overruns is left to end by itself in its own thread."""
    box: dict = {}

    def run() -> None:
        try:
            box["value"] = call()
        except BaseException as error:  # noqa: BLE001 - handed to the caller as it was raised
            box["error"] = error

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(seconds)
    if worker.is_alive():
        raise RuntimeError(f"no answer within {seconds:g} s")
    if "error" in box:
        raise box["error"]
    return box["value"]


def deadline_fetcher(config: dict, seconds: float = HEAT_TIMEOUT, limit: int = 1 << 20):
    """A paired client's GET that ends within SECONDS in all (urllib's timeout bounds each wait, not the
    whole answer) and refuses an answer over LIMIT bytes. Straight to the unit: no proxy, no redirect."""
    import urllib.request

    class Unredirected(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *arguments, **keywords):
            return None  # the 3xx answer is then raised as an HTTPError (an OSError: a reading not taken)

    base = f"http://{config['host']}:{config.get('port', 8787)}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), Unredirected())

    def answer(path: str) -> bytes:
        request = urllib.request.Request(base + path, headers={"Authorization": f"Bearer {config['token']}"})
        with opener.open(request, timeout=seconds) as response:
            body = b""
            while chunk := response.read1(16384):  # what has arrived, not a full chunk
                body += chunk
                if len(body) > limit:
                    raise RuntimeError(f"Mirror Home's answer to {path} is too long")
            return body

    def fetch(path: str) -> bytes:
        try:
            return bounded(lambda: answer(path), seconds)
        except RuntimeError as error:
            raise RuntimeError(f"Mirror Home did not answer {path}: {error}") from None

    return fetch


def watch_heat(read_zones, samples: int, clock, say, film=None) -> dict:
    """SAMPLES readings of every zone, HEAT_INTERVAL apart. Ends at once with a stop when any zone read passes
    HEAT_LIMIT (even in a reading that is otherwise incomplete), or when a reading cannot be taken twice
    running (an error, a zone unread, or the zones not the ones the first reading listed). FILM, called once a
    minute, says whether the film still plays; the first minute it does not is kept as filmStopped."""
    zones: dict[str, dict] = {}
    names = None
    film_stopped = None
    start = clock.now()
    for index in range(samples):
        # Each reading is due at its own time from the start, so slow answers do not stretch the gaps.
        if index:
            clock.sleep(max(0.0, start + index * HEAT_INTERVAL - clock.now()))
        problem = None
        for attempt in range(2):
            if attempt:
                clock.sleep(HEAT_RETRY)
            try:
                reading = read_zones()
            except READ_ERRORS as error:
                problem = f"a reading could not be taken: {shown_text(str(error), 200)}"
                continue
            over = sorted(name for name, (_, degrees) in reading.items()
                          if degrees is not None and degrees > HEAT_LIMIT)
            if over:
                for name in over:
                    zone = zones.setdefault(name, {"type": reading[name][0], "max": reading[name][1]})
                    zone["last"] = reading[name][1]
                    zone["max"] = max(zone["max"], reading[name][1])
                hot = ", ".join(f"{name} ({reading[name][0]}) at {reading[name][1]:g} C" for name in over)
                return {"samples": index, "zones": zones, "filmStopped": film_stopped,
                        "problem": f"{hot} passed {HEAT_LIMIT:g} C"}
            unread = sorted(name for name, (_, degrees) in reading.items() if degrees is None)
            if not reading:
                problem = "the unit lists no thermal zone"
            elif names is not None and set(reading) != names:
                problem = "the unit lists other thermal zones than at the first reading"
            elif unread:
                problem = f"{', '.join(unread)} could not be read"
            else:
                problem = None
                break
        if problem is not None:
            return {"samples": index, "zones": zones, "filmStopped": film_stopped, "problem": problem}
        names = set(reading)
        for name, (kind, degrees) in reading.items():
            zone = zones.setdefault(name, {"type": kind, "max": degrees})
            zone["last"] = degrees
            zone["max"] = max(zone["max"], degrees)
        if index and index % 6 == 0:
            if film is not None and film_stopped is None:
                # The film may take only what is left before the next reading is due; no answer counts as
                # not playing.
                budget = max(1.0, start + (index + 1) * HEAT_INTERVAL - clock.now() - 1)
                try:
                    playing = bounded(film, budget)
                except READ_ERRORS:
                    playing = False
                if not playing:
                    film_stopped = index * HEAT_INTERVAL // 60
            hottest = max(zones, key=lambda name: zones[name]["last"])
            say(f"  Heat, minute {index * HEAT_INTERVAL // 60}: hottest {hottest} "
                f"({zones[hottest]['type']}) at {zones[hottest]['last']:g} C")
    return {"samples": samples, "zones": zones, "filmStopped": film_stopped, "problem": None}


def final_stage(usb: FinalUsb | None, usb_note: str | None, fetch, supervisor, restart: bool, minutes: int,
                film: bool, clock=None, say=say, heat_fetch=None) -> tuple[dict, int]:
    """The whole stage; the result and the exit code. USB_NOTE says why there is no unit over USB; HEAT_FETCH
    reads the zones through Mirror Home without a cable (default FETCH), within HEAT_TIMEOUT."""
    clock = clock or Clock()
    checks = {name: NOT_CHECKED for name in FINAL_CHECKS}
    result: dict = {"checks": checks, "stops": [], "notChecked": [], "review": [], "values": {},
                    "byHand": list(BY_HAND)}

    def boot_now() -> str:
        if usb is not None:
            return usb.boot_id()
        boot = as_dict(read_json(fetch, "/api/v1/health").get("device")).get("bootId")
        if not isinstance(boot, str) or not BOOT_ID.fullmatch(boot):
            raise ValueError("Mirror Home reports no boot id")
        return boot

    if usb is None:
        result["notChecked"].append(f"ADB: {usb_note or 'no unit over USB'}")
    boot = None
    if restart:
        try:
            before = boot_now()
        except READ_ERRORS as error:
            text = str(error) if usb is None else str(error).replace(usb.serial, "<unit>")
            return {**result, "verdict": "unverified",
                    "error": f"the unit's boot could not be read before the restart: {shown_text(text, 300)}"}, 1
        say("Power the unit off at the wall, wait ten seconds, and power it on again. Waiting up to "
            f"{BOOT_WAIT // 60} minutes for it to start.")
        deadline = clock.now() + BOOT_WAIT
        while clock.now() < deadline:
            clock.sleep(FINAL_POLL)
            try:
                seen = boot_now()
            except READ_ERRORS:
                continue  # off, or still starting
            if seen != before:
                boot = seen
                break
        if boot is None:
            result["notChecked"].append(f"the new boot: the unit was not seen starting again within "
                                        f"{BOOT_WAIT // 60} minutes, so nothing else was checked. Run this stage "
                                        f"again.")
            return {**result, "verdict": INCOMPLETE}, EXIT_CODES[INCOMPLETE]
        checks["newBoot"] = PASSED
        say("  A new boot. Waiting for Mirror Home, Wi-Fi and the supervisor.")
    else:
        result["notChecked"].append("the cold boot (--no-restart): what follows was read on the boot as it is")
    deadline = clock.now() + SETTLE_WAIT
    while True:
        problems, values = settle_reading(usb, fetch, supervisor, boot)
        if not any(problems.values()) or clock.now() >= deadline:
            break
        clock.sleep(FINAL_POLL)
    result["values"].update(values)
    for name, problem in problems.items():
        checks[name] = PASSED if problem is None else STOP
        if problem is not None:
            result["stops"].append(problem)
    if result["stops"]:
        result["notChecked"].append("the heat: the checks above must pass first")
        return {**result, "verdict": STOP}, EXIT_CODES[STOP]
    if minutes <= 0:
        result["notChecked"].append("the heat (--minutes 0)")
    else:
        read_zones = usb.zones if usb is not None else lambda: wifi_zones(heat_fetch or fetch)
        frames = None
        if film:
            deadline = clock.now() + FILM_WAIT
            asked = False
            while True:
                try:
                    playing, frames, _ = film_state(fetch)
                except READ_ERRORS:
                    playing = False
                if playing or clock.now() >= deadline:
                    break
                if not asked:
                    say("  Start a film (Display > Background videos) and wake the display. Waiting up to "
                        f"{FILM_WAIT // 60} minutes for it to play.")
                    asked = True
                clock.sleep(FINAL_POLL)
            if not playing:
                result["notChecked"].append("the heat: no film was playing, and the heat means little without "
                                            "one. Start one and run this stage again (--no-restart).")
                return {**result, "verdict": INCOMPLETE}, EXIT_CODES[INCOMPLETE]
        else:
            result["review"].append("the heat was watched without a film (--no-film): not the load the guide asks")
        say(f"  Watching the heat for {minutes} minute{'s' if minutes != 1 else ''}, every {HEAT_INTERVAL} "
            f"seconds; it stops at {HEAT_LIMIT:g} C.")
        seen = {"frames": frames, "at": clock.now()}

        def still_playing() -> bool:
            """The film plays, and since it was last asked has rendered at least FILM_SHARE of the frames its
            rate gives for that time: a film that played only part of the minute does not count."""
            try:
                playing, now, rate = film_state(heat_fetch or fetch)
            except READ_ERRORS:
                playing, now, rate = False, None, FILM_RATE
            elapsed = clock.now() - seen["at"]
            moved = playing and now is not None and seen["frames"] is not None \
                and now - seen["frames"] >= FILM_SHARE * rate * elapsed
            seen.update(frames=now, at=clock.now())
            return moved

        heat = watch_heat(read_zones, minutes * 60 // HEAT_INTERVAL + 1, clock, say, still_playing if film else None)
        result["heat"] = heat
        if heat["problem"]:
            checks["heat"] = STOP
            result["stops"].append(f"heat: {heat['problem']}. Power the unit off now.")
            return {**result, "verdict": STOP}, EXIT_CODES[STOP]
        checks["heat"] = PASSED
        if not film:
            checks["heat"] = REVIEW
        elif heat["filmStopped"] is not None:
            checks["heat"] = REVIEW
            result["review"].append(f"the film was not playing by minute {heat['filmStopped']} of the heat watch: "
                                    f"the heat may read low")
    if result["notChecked"]:
        return {**result, "verdict": INCOMPLETE}, EXIT_CODES[INCOMPLETE]
    if result["review"]:
        return {**result, "verdict": REVIEW}, EXIT_CODES[REVIEW]
    return {**result, "verdict": VERIFIED}, EXIT_CODES[VERIFIED]


def print_final(result: dict) -> None:
    print(f"Before the cable comes out: {result['verdict'].upper()}")
    names = {"newBoot": "New boot", "adb": "ADB", "pairedClient": "Paired client over Wi-Fi",
             "mirrorHome": "Mirror Home in front", "wifi": "Wi-Fi", "supervisor": "OTA supervisor over Wi-Fi",
             "heat": "Heat"}
    for name in FINAL_CHECKS:
        print(f"  {names[name]}: {result['checks'][name]}")
    for stop in result["stops"]:
        print(f"  Stop: {stop}")
    for item in result["notChecked"]:
        print(f"  Not checked: {item}")
    for item in result["review"]:
        print(f"  Review: {item}")
    heat = result.get("heat")
    if heat and heat["zones"]:
        print(f"  Heat over {heat['samples']} readings (highest, last):")
        for name in sorted(heat["zones"], key=zone_number):
            zone = heat["zones"][name]
            print(f"    {name} {zone['type']}: {zone['max']:g} C, {zone['last']:g} C")
    if result["verdict"] == STOP and result["checks"]["heat"] != STOP:
        print("  Keep the cable in and this output; see the guide's stage 12 for Wi-Fi, pairing and OTA.")
    print("  By hand:")
    for item in result["byHand"]:
        print(f"    {item}")


def command_final(arguments: argparse.Namespace) -> int:
    import otactl

    try:
        config = identify.load_mirror_config(pathlib.Path(arguments.mirror))
        fetch = identify.http_fetcher(config)
        heat_fetch = deadline_fetcher(config)
        token_file = json.loads(pathlib.Path(arguments.ota_token).read_text(encoding="utf-8"))
        if not isinstance(token_file, dict):
            raise ValueError(f"{arguments.ota_token} is not an OTA token file")
        token = token_file.get("token")
        client = otactl.OtaClient(str(config["host"]), token if isinstance(token, str) else "",
                                  int(token_file.get("port", 8791)))
    except (RuntimeError, ValueError, OSError, TypeError, KeyError, AttributeError) as error:
        print(f"Could not start: {error}", file=sys.stderr)
        return 1
    tools = identify.Tools(identify.find_tool("adb"), identify.find_tool("fastboot"), runner=owner_runner)
    usb, note = None, None
    try:
        state, found = find_one_unit(tools, arguments.serial)
        if state == "android" and found:
            usb = FinalUsb(tools, found, identify.Tools(tools.adb_path, None, runner=heat_runner))
        else:
            note = {"none": "no unit over USB", "fastboot": "the unit is in fastboot",
                    "android-unauthorized": "the unit does not accept this computer's ADB key"}.get(state, state)
    except RuntimeError as error:
        note = str(error)
    talk = (lambda text: say(text, error=True)) if arguments.json else say
    result, code = final_stage(usb, note, fetch, client.status, not arguments.no_restart, arguments.minutes,
                               not arguments.no_film, say=talk, heat_fetch=heat_fetch)
    if arguments.json:
        print(json.dumps({"schema": "mirror-install-final/1", **result}, indent=1))
    elif code == 1:
        print(f"Could not read the unit: {result['error']}", file=sys.stderr)
    else:
        print_final(result)
    return code


# ---------------------------------------------------------------------------
# Pair: guide stage 12 after `owner`: the installer paired through the USB forward, Wi-Fi, the same unit over
# Wi-Fi, OTA updates provisioned and answering over Wi-Fi, and a code for the person's browser.
# ---------------------------------------------------------------------------

HOME_PORT, OTA_PORT = 8787, 8791
PAIR_TIMEOUT = 15  # seconds for one answer from Mirror Home or the supervisor
WIFI_WAIT = 90  # seconds for Mirror Home to report a Wi-Fi address once it was given a network
WIFI_CONFIGURE_TIMEOUT = 45  # seconds for Mirror Home's answer to a network, which it gives after up to 15 s
WIFI_POLL = 3
PAIR_STEPS = ("pairing", "wifi", "sameUnit", "ota", "otaStatus", "browserCode")
PAIR_CODE = re.compile(r"\d{6}")
MAX_ANSWER = 1 << 20
# Mirror Home's refusals of a pairing code (ControlServer.pair) a person can act on by trying again.
PAIRING_RETRY = {401: "That code is not right: check the six digits on the glass and run this stage again.",
                 403: "The glass is not showing a code. Wake the display (Mirror Home shows the code until a "
                      "device pairs) and run this stage again.",
                 429: "Too many wrong codes: Mirror Home locked pairing for a while. Wait, then run this stage "
                      "again."}


class PairUsb:
    """The unit over USB, as this stage reads it, with forwards to its local ports."""

    def __init__(self, tools: identify.Tools, serial: str):
        self.tools, self.serial = tools, serial

    def boot_id(self) -> str:
        text = checked_read(self.tools, self.serial, "cat /proc/sys/kernel/random/boot_id").strip()
        if not BOOT_ID.fullmatch(text):
            raise ValueError("the unit's boot id is not one")
        return text

    def prop(self, name: str) -> str:
        return checked_read(self.tools, self.serial, f"getprop {name}").strip()

    def firmware(self) -> str:
        """mirrorctl's judgement, which the OTA supervisor shares: "silvering" for Silvering built for the
        board, "factory" for the factory image, otherwise why it is neither. Raises only when ADB fails."""
        import mirrorctl

        names = ("ro.product.name", "ro.product.device", "ro.board.platform", "ro.build.version.release",
                 "ro.build.id", "ro.build.fingerprint")
        read = {name: self.prop(name) for name in names}

        class Properties:
            property = staticmethod(read.__getitem__)

        try:
            return mirrorctl.verify_device(Properties(), mirrorctl.load_profile(mirrorctl.DEFAULT_PROFILE))
        except RuntimeError as error:
            return shown_text(str(error), 300) or "neither the factory image nor Silvering"

    def forward(self, remote: int) -> int:
        code, out, err = self.tools.adb("-s", self.serial, "forward", "tcp:0", f"tcp:{remote}")
        if code != 0 or not re.fullmatch(r"\d{1,5}", out.strip()):
            raise RuntimeError(f"adb could not forward to the unit's port {remote}: "
                               f"{shown_text((err or out).strip().replace(self.serial, '<unit>')) or 'no answer'}")
        return int(out.strip())

    def unforward(self, local: int) -> None:
        code, out, err = self.tools.adb("-s", self.serial, "forward", "--remove", f"tcp:{local}")
        if code != 0:
            raise RuntimeError(f"adb could not remove the forward from tcp:{local}: "
                               f"{shown_text((err or out).strip().replace(self.serial, '<unit>')) or 'no answer'}")


def unit_call(host: str, port: int, method: str, path: str, token: str | None = None,
              payload: dict | None = None, timeout: float = PAIR_TIMEOUT) -> tuple[int, dict]:
    """One request straight to the unit (no proxy, no redirect): its status and JSON object ({} when the answer
    is empty or not an object). Raises OSError or HTTPException when there is no answer."""
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = None
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    connection = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        data = response.read(MAX_ANSWER + 1)
    finally:
        connection.close()
    if len(data) > MAX_ANSWER:
        raise ValueError(f"the answer to {path} is too long")
    try:
        value = json.loads(data.decode("utf-8")) if data else {}
    except (UnicodeDecodeError, ValueError):
        value = {}
    return response.status, value if isinstance(value, dict) else {}


def network_address(text) -> str | None:
    """TEXT when it is an IPv4 address a unit may have on a home network (private) or through a forward
    (loopback); otherwise None."""
    import ipaddress

    try:
        address = ipaddress.ip_address(text) if isinstance(text, str) else None
    except ValueError:
        return None
    if address is None or address.version != 4 or not (address.is_private or address.is_loopback):
        return None
    return str(address)


def read_secret_json(path: pathlib.Path) -> dict | None:
    """The JSON object in PATH, or None when there is no file; raises ValueError for one that cannot be used."""
    if not path.exists():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as error:
        raise ValueError(f"{path} cannot be read: {error}") from None
    if not isinstance(value, dict) or not isinstance(value.get("token"), str) or not value["token"]:
        raise ValueError(f"{path} holds no token")
    return value


def save_secret_json(path: pathlib.Path, value: dict) -> None:
    import background_video  # its writer keeps the file private to this user on Windows too

    background_video.save_config(path, value)


def keep_aside(path: pathlib.Path, stamp: str) -> str | None:
    """Moves a secrets file this unit no longer accepts beside itself, under a name no file has, so that
    nothing is lost; its new name."""
    if not path.exists():
        return None
    target, number = path.with_name(f"{path.name}.replaced-{stamp}"), 1
    while target.exists():
        number += 1
        target = path.with_name(f"{path.name}.replaced-{stamp}-{number}")
    path.replace(target)
    return str(target)


class PairOta:
    """The OTA supervisor, through otactl: provisioning over USB, and the signed status at an address."""

    def __init__(self, serial: str, token_file: pathlib.Path, bootstrap_file: pathlib.Path):
        self.serial, self.token_file, self.bootstrap_file = serial, token_file, bootstrap_file

    def provision(self, host: str) -> dict:
        import otactl

        return otactl.provision(self.serial, self.token_file, self.bootstrap_file, host)

    def status(self, host: str, port: int, token: str) -> dict:
        import otactl

        return otactl.OtaClient(host, token, port).status()

    @staticmethod
    def refused(error: Exception) -> bool:
        """Whether the supervisor answered that the token's signature is wrong, as against not answering, a
        request counter it would not take (a clock moved back) or any other failure."""
        import otactl

        return isinstance(error, otactl.OtaClientError) and "Invalid OTA request signature" in str(error)

    @staticmethod
    def secret_refused(error: Exception) -> bool:
        """Whether provisioning failed because the supervisor does not take the bootstrap secret."""
        import otactl

        return isinstance(error, otactl.OtaClientError) and "(401)" in str(error) and "bootstrap" in str(error)


def pair_stage(usb, call, ota, mirror_file: pathlib.Path, *, code: str | None = None, ask_code=None,
               network: tuple[str, str, bool] | None = None, ask_network=None, address: str | None = None,
               check: bool = False, browser_code: bool = True, name: str = "Installer", clock=None,
               say=say, stamp: str | None = None) -> tuple[dict, int]:
    """The whole stage; the result and the exit code. CALL is unit_call; OTA is a PairOta. ASK_CODE and
    ASK_NETWORK ask a person (None when nobody can answer); NETWORK is (name, passphrase, hidden). ADDRESS
    replaces the Wi-Fi Mirror Home reports (a unit on Ethernet or reached through forwards): Wi-Fi then stays
    unchecked. Each change is made only when a reading shows it still to do, and counts once read back; with
    CHECK nothing is changed or written."""
    clock = clock or Clock()
    stamp = stamp or datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    steps = {step: NOT_CHECKED for step in PAIR_STEPS}
    result: dict = {"steps": steps, "changes": [], "keptAside": [], "advice": [], "values": {}}
    forwards: list[int] = []
    held: list = []  # each secrets file's lock, held from before it is read until after the last write

    def end(verdict: str, advice: str | None = None) -> tuple[dict, int]:
        if advice:
            result["advice"].append(advice)
        return {**result, "verdict": verdict}, EXIT_CODES[verdict]

    def unread(error: Exception) -> tuple[dict, int]:
        return {**result, "verdict": "unverified",
                "error": shown_text(str(error).replace(usb.serial, "<unit>"), 400)}, 1

    def forward(remote: int) -> int:
        local = usb.forward(remote)
        forwards.append(local)
        return local

    def unforward(local: int) -> None:
        usb.unforward(local)
        forwards.remove(local)

    seen: dict[pathlib.Path, bytes | None] = {}

    def snapshot(path: pathlib.Path) -> bytes | None:
        return path.read_bytes() if path.exists() else None

    def unchanged(path: pathlib.Path) -> None:
        if snapshot(path) != seen[path]:
            raise RuntimeError(f"{path} changed while this stage ran (another installer?); it was left as it is")

    def save(path: pathlib.Path, value: dict) -> None:
        unchanged(path)
        save_secret_json(path, value)
        seen[path] = snapshot(path)

    def set_aside(path: pathlib.Path) -> None:
        unchanged(path)
        kept = keep_aside(path, stamp)
        seen[path] = None
        if kept:
            result["keptAside"].append(kept)

    def paired_elsewhere(local: int) -> tuple[dict, int] | None:
        """A Stop when Mirror Home is paired with a device whose token this computer lacks and shows no code."""
        status, opened = call("127.0.0.1", local, "GET", "/api/v1/bootstrap")
        if status != 200 or opened.get("paired") is not True or opened.get("pairingOpen") is not False:
            return None
        return end(STOP, f"Stop: Mirror Home is paired with a device whose token this computer lacks, and shows no "
                         f"code. Press Show code on that device and run this stage with that code. On a fresh "
                         f"installation with nothing to keep, `adb -s {usb.serial} shell pm clear "
                         f"dev.mirror.repurpose` forgets every pairing (and Mirror Home's settings), and the glass "
                         f"shows a code again.")

    def status_wifi(answer: dict) -> dict:
        wifi = answer.get("wifi")
        if not isinstance(wifi, dict) or not isinstance(wifi.get("connected"), bool):
            raise ValueError("Mirror Home's status does not say whether it is on Wi-Fi")
        return wifi

    def steps_from_usb() -> tuple[dict, int]:
        try:
            firmware = usb.firmware()
            boot = usb.boot_id()
            fingerprint = usb.prop("ro.build.fingerprint")
        except READ_ERRORS as error:
            return unread(error)
        result["values"].update(firmware=firmware, bootId=boot, fingerprint=shown_text(fingerprint))
        if firmware != "silvering":
            what = "the unit runs the factory image" if firmware == "factory" else firmware.rstrip(".")
            return end(STOP, f"Stop: this stage is for Silvering ({what}). Nothing was changed.")
        if address is not None and network_address(address) is None:
            return end(STOP, f"Stop: --address {shown_text(address)} is not a private or loopback IPv4 address.")
        files = [mirror_file, ota.token_file, ota.bootstrap_file]

        def real(path: pathlib.Path) -> str:
            return os.path.normcase(str(path.resolve()))

        names = [real(path) for path in files]
        # A writer's temporary file is its target's name with .tmp, and its lock .lock, both beside the name as
        # given: neither may be another of the three.
        sidecars = {real(path.with_name(path.name + suffix)) for path in files for suffix in (".tmp", ".lock")}
        if len(set(names)) != len(names) or sidecars & set(names):
            return end(STOP, "Stop: --mirror, --ota-token and --bootstrap-file must name three different files, "
                             "none another's name with .tmp or .lock added.")
        try:
            for path in files[:2] if not check else ():  # --check writes nothing, not even a lock
                path.parent.mkdir(parents=True, exist_ok=True)
                handle = open(path.with_name(path.name + ".lock"), "a+")
                held.append(handle)
                try:
                    lock(handle)
                except OSError:
                    return end(STOP, f"Stop: another installer is using {path}; let it finish first.")
            for path in files[:2]:
                seen[path] = snapshot(path)
            client = read_secret_json(mirror_file)
            saved = read_secret_json(ota.token_file)
        except (OSError, ValueError) as error:
            return end(STOP, f"Stop: {error}. Move it away, or name another file.")
        try:
            return with_forward(boot, fingerprint, client, saved)
        except READ_ERRORS as error:
            return unread(error)

    def with_forward(boot: str, fingerprint: str, client: dict | None, saved: dict | None) -> tuple[dict, int]:
        local = forward(HOME_PORT)
        # Pairing, through the USB forward: Mirror Home sees the installer on its own loopback.
        token = None
        if client is not None:
            status, _ = call("127.0.0.1", local, "GET", "/api/v1/clients", client["token"])
            if status == 200:
                token = client["token"]
            elif status != 401:
                raise RuntimeError(f"Mirror Home answered {status} to the paired client's token")
        if token is not None:
            steps["pairing"] = DONE
        elif check:
            steps["pairing"] = TO_DO
            return end(INCOMPLETE, "Read only (--check): run this stage without --check to pair; the rest is read "
                                   "once it is paired.")
        else:
            entered = code if code is not None else (ask_code() if ask_code else None)
            if not entered:
                return paired_elsewhere(local) or end(
                    INCOMPLETE, "Nothing was paired: give the six-digit code the glass shows (--code, or at the "
                                "prompt).")
            entered = re.sub(r"\s", "", entered)
            if not PAIR_CODE.fullmatch(entered):
                return end(INCOMPLETE, "Nothing was paired: the code on the glass is six digits.")
            status, answer = call("127.0.0.1", local, "POST", "/api/v1/pair", None,
                                  {"code": entered, "name": name})
            if status == 403:
                stop = paired_elsewhere(local)
                if stop:
                    return stop
            if status in PAIRING_RETRY:
                return end(INCOMPLETE, f"Nothing was paired: {PAIRING_RETRY[status]}")
            if status == 409:
                return end(STOP, "Stop: Mirror Home has as many paired devices as it allows. Revoke one from a "
                                 "paired browser (Settings > Paired devices) and run this stage again.")
            if status != 200 or not isinstance(answer.get("token"), str) or not answer["token"]:
                raise RuntimeError(f"Mirror Home answered {status} to the pairing code, without a token")
            token = answer["token"]
            if client is not None:
                set_aside(mirror_file)
            client = {"host": "127.0.0.1", "port": HOME_PORT, "token": token,
                      "clientId": answer.get("clientId"), "clientName": answer.get("clientName")}
            save(mirror_file, client)
            result["changes"].append(f"paired as {shown_text(name)}, saved to {mirror_file}")
            steps["pairing"] = DONE

        # Wi-Fi, through the same forward.
        status, home = call("127.0.0.1", local, "GET", "/api/v1/status", token)
        if status != 200:
            raise RuntimeError(f"Mirror Home answered {status} to its status")
        wifi = status_wifi(home)
        host = network_address(wifi.get("ipAddress")) if wifi["connected"] else None
        if address is not None:
            host = network_address(address)
            result["advice"].append(f"Wi-Fi was not checked: --address {host} stands for it.")
        elif host is not None:
            steps["wifi"] = DONE
        elif check:
            steps["wifi"] = TO_DO
            return end(INCOMPLETE, "Read only (--check): Mirror Home reports no Wi-Fi. Run this stage without "
                                   "--check to give it a network.")
        else:
            chosen = network or (ask_network() if ask_network else None)
            if not chosen or not chosen[0]:
                return end(INCOMPLETE, "Mirror Home reports no Wi-Fi: give the network's name (--ssid) and its "
                                       "WPA password at the prompt (run this stage in a terminal).")
            ssid, passphrase, hidden = chosen
            try:
                # Mirror Home waits up to 15 s for an address before it answers.
                status, answer = call("127.0.0.1", local, "POST", "/api/v1/wifi/configure", token,
                                      {"ssid": ssid, "passphrase": passphrase, "hidden": bool(hidden)},
                                      timeout=WIFI_CONFIGURE_TIMEOUT)
            except (OSError, http.client.HTTPException):
                status, answer = None, {}  # sent, its answer lost: the status below tells
            if status is not None and (status != 202 or answer.get("accepted") is not True):
                return end(INCOMPLETE, f"Mirror Home did not take the network {shown_text(ssid)}: "
                                       f"{shown_text(answer.get('message')) or f'it answered {status}'}. Run this "
                                       f"stage again once that is put right.")
            result["changes"].append(f"gave Mirror Home the Wi-Fi network {shown_text(ssid)}"
                                     f"{'' if status else ' (its answer was lost)'}")
            say(f"Waiting up to {WIFI_WAIT} s for Mirror Home to join {shown_text(ssid)}...")
            deadline = clock.now() + WIFI_WAIT
            while True:
                status, home = call("127.0.0.1", local, "GET", "/api/v1/status", token)
                wifi = status_wifi(home) if status == 200 else {"connected": False}
                host = network_address(wifi.get("ipAddress")) if wifi["connected"] else None
                if host is not None or clock.now() >= deadline:
                    break
                clock.sleep(WIFI_POLL)
            if host is None:
                steps["wifi"] = TO_DO
                return end(INCOMPLETE, f"Mirror Home has no Wi-Fi address {WIFI_WAIT} s after it was given the "
                                       f"network. Check the password (the glass's Wi-Fi status says more) and run "
                                       f"this stage again.")
            steps["wifi"] = DONE
            result["values"]["ssid"] = shown_text(wifi.get("ssid"))
        result["values"]["host"] = host

        # The same unit over the network: the address answers from the boot the cable reads.
        try:
            status, health = call(host, HOME_PORT, "GET", "/api/v1/health", token)
        except (OSError, http.client.HTTPException) as error:
            steps["sameUnit"] = TO_DO
            return end(INCOMPLETE, f"This computer cannot reach Mirror Home at {host}: {shown_text(str(error))}. "
                                   f"Put it on the unit's network and run this stage again.")
        if status != 200 or as_dict(health.get("device")).get("bootId") != boot:
            steps["sameUnit"] = STOP
            return end(STOP, f"Stop: {host} does not answer as this unit (another boot, or the paired client "
                             f"refused: {status}). Another device may hold the address; nothing more was changed.")
        steps["sameUnit"] = DONE
        if client.get("host") != host or client.get("port") != HOME_PORT:
            if check:
                result["advice"].append(f"{mirror_file} names {shown_text(client.get('host'))}; run without "
                                        f"--check to save {host}.")
            else:
                client = {**client, "host": host, "port": HOME_PORT}
                save(mirror_file, client)
                result["changes"].append(f"saved the paired client's address {host} to {mirror_file}")

        # OTA updates: the token checked over USB, provisioned there when the supervisor has none.
        ota_local = forward(OTA_PORT)
        status, bootstrap = call("127.0.0.1", ota_local, "GET", "/api/v1/bootstrap")
        if status != 200 or not isinstance(bootstrap.get("deviceOwner"), bool) \
                or not isinstance(bootstrap.get("provisioned"), bool):
            raise RuntimeError(f"the supervisor's bootstrap status could not be read ({status})")
        if not bootstrap["deviceOwner"]:
            steps["ota"] = STOP
            return end(STOP, "Stop: the supervisor is not the device owner. Run `install.py owner` first.")
        recover = (f"keep a copy of {ota.token_file} (it may belong to another Mirror), then "
                   f"`.\\tools\\ota.ps1 --token-file \"{ota.token_file}\" --bootstrap-file "
                   f"\"{ota.bootstrap_file}\" --host {host} recover-token --serial {usb.serial}`")
        if bootstrap["provisioned"]:
            if saved is None:
                unchanged(ota.token_file)  # written meanwhile (provisioning elsewhere): no advice, run again
                steps["ota"] = STOP
                return end(STOP, f"Stop: the supervisor already holds an update token, and {ota.token_file} does "
                                 f"not exist. To give it a new one (any other copy of the old one stops working): "
                                 f"{recover}, then run this stage again.")
            try:
                ota.status("127.0.0.1", ota_local, saved["token"])
            except Exception as error:  # noqa: BLE001 - judged by PairOta.refused
                if not ota.refused(error):
                    raise RuntimeError(f"the supervisor's status over USB: {error}") from None
                unchanged(ota.token_file)
                steps["ota"] = STOP
                return end(STOP, f"Stop: the supervisor refuses the token in {ota.token_file} "
                                 f"({shown_text(str(error))}). To give it a new one (any other copy of the old one "
                                 f"stops working; the file is replaced): {recover}, then run this stage again.")
            steps["ota"] = DONE
        elif check:
            steps["ota"] = TO_DO
            return end(INCOMPLETE, "Read only (--check): OTA updates are not provisioned yet.")
        else:
            if not ota.bootstrap_file.is_file():
                steps["ota"] = STOP
                return end(STOP, f"Stop: {ota.bootstrap_file} does not exist. It holds the secret the image's "
                                 f"supervisor was built with (`ota.ps1 build-supervisor`); name it with "
                                 f"--bootstrap-file.")
            if saved is not None:
                set_aside(ota.token_file)
            unchanged(ota.token_file)
            try:
                provisioned = ota.provision(host)
            except Exception as error:  # noqa: BLE001 - judged by PairOta.secret_refused
                if not ota.secret_refused(error):
                    raise RuntimeError(f"provisioning OTA updates: {error}") from None
                steps["ota"] = STOP
                return end(STOP, f"Stop: the supervisor refused the secret in {ota.bootstrap_file} "
                                 f"({shown_text(str(error))}): the image's supervisor was built with another "
                                 f"one. Name that file with --bootstrap-file; running again with this one cannot "
                                 f"help.")
            if not isinstance(provisioned, dict) or provisioned.get("provisioned") is not True:
                raise RuntimeError("the supervisor did not confirm provisioning")
            result["changes"].append(f"provisioned OTA updates, saved to {ota.token_file}")
            steps["ota"] = DONE
            seen[ota.token_file] = snapshot(ota.token_file)
            saved = read_secret_json(ota.token_file)
            if saved is None:
                raise RuntimeError(f"{ota.token_file} is missing after provisioning")
        unforward(ota_local)

        # The supervisor's signed status at the address, from the boot the cable reads.
        try:
            supervisor = ota.status(host, int(saved.get("port", OTA_PORT)), saved["token"])
        except Exception as error:  # noqa: BLE001 - judged by PairOta.refused
            if ota.refused(error):
                steps["otaStatus"] = STOP
                return end(STOP, f"Stop: the supervisor at {host} refuses the token it accepted over USB: another "
                                 f"device may hold the address.")
            steps["otaStatus"] = TO_DO
            return end(INCOMPLETE, f"The supervisor did not answer at {host}: {shown_text(str(error))}. Run this "
                                   f"stage again.")
        supervisor = as_dict(supervisor)
        supported = supervisor.get("firmwareSupported")
        if supported is None:  # before 1.4.0 the supervisor knew only the factory firmware
            supported = supervisor.get("deviceFingerprint") == supervisor.get("supportedFingerprint")
        problem = None
        if supervisor.get("deviceOwner") is not True:
            problem = "the supervisor is not the device owner"
        elif supported is not True:
            problem = f"the supervisor does not support this firmware ({shown_text(supervisor.get('deviceFingerprint'))})"
        elif supervisor.get("deviceFingerprint") != fingerprint:
            problem = "the supervisor names another fingerprint than ADB reads"
        elif as_dict(as_dict(supervisor.get("health")).get("device")).get("bootId") != boot:
            problem = "the supervisor does not answer from the boot ADB reads"
        result["values"]["supervisor"] = {"version": shown_text(supervisor.get("updaterVersion")),
                                          "state": shown_text(supervisor.get("state"))}
        if problem:
            steps["otaStatus"] = STOP
            return end(STOP, f"Stop: {problem}. Keep the cable in and this output.")
        steps["otaStatus"] = DONE
        if saved.get("host") != host:
            if check:
                result["advice"].append(f"{ota.token_file} names {shown_text(saved.get('host'))}; run without "
                                        f"--check to save {host}.")
            else:
                save(ota.token_file, {**saved, "host": host})
                result["changes"].append(f"saved the supervisor's address {host} to {ota.token_file}")

        # A code for the person's browser, which pairs on the network as the installer did through USB.
        if browser_code and not check:
            status, window = call(host, HOME_PORT, "POST", "/api/v1/pair/window", token)
            shown = window.get("code") if status == 200 else None
            if not (isinstance(shown, str) and PAIR_CODE.fullmatch(shown)):
                steps["browserCode"] = TO_DO
                return end(INCOMPLETE, f"Everything else is in place, but Mirror Home gave no code for a browser "
                                       f"(it answered {status}). Run this stage again for one.")
            expires = window.get("expiresInSeconds")
            minutes = max(1, expires // 60) if isinstance(expires, int) and not isinstance(expires, bool) else 1
            steps["browserCode"] = DONE
            result["browser"] = {"url": f"http://{host}:{HOME_PORT}/", "code": shown, "minutes": minutes}
        if address is not None:
            return end(REVIEW, "Paired and provisioned, read back at the given address; Wi-Fi itself was not "
                               "checked.")
        return end(VERIFIED, "Paired, on Wi-Fi, and OTA updates answer over Wi-Fi, each read back from the unit. "
                             "Go on with stage 13.")

    try:
        outcome = steps_from_usb()
    finally:
        for local in list(forwards):
            try:
                unforward(local)
            except READ_ERRORS as error:
                result["advice"].append(f"{shown_text(str(error).replace(usb.serial, '<unit>'))}; remove it with "
                                        f"`adb forward --remove tcp:{local}`.")
        for handle in held:
            try:
                lock(handle, release=True)
            except OSError:
                pass  # not held: the lock was refused
            handle.close()
    outcome[0]["advice"] = result["advice"]
    return outcome

def print_pair(result: dict) -> None:
    print(f"Pairing, Wi-Fi and OTA: {result['verdict'].upper()}")
    names = {"pairing": "Installer paired", "wifi": "Wi-Fi", "sameUnit": "Same unit over the network",
             "ota": "OTA provisioned", "otaStatus": "OTA status over the network", "browserCode": "Browser code"}
    values = result.get("values", {})
    if values.get("fingerprint"):
        print(f"  The unit reports {values['fingerprint']}")
    for step in PAIR_STEPS:
        print(f"  {names[step]}: {result['steps'][step]}")
    if values.get("host"):
        print(f"  Address: {values['host']}{' (' + values['ssid'] + ')' if values.get('ssid') else ''}")
    for change in result.get("changes", []):
        print(f"  Done: {change}")
    for kept in result.get("keptAside", []):
        print(f"  Kept the file the unit no longer accepts as {kept}")
    browser = result.get("browser")
    if browser:
        print(f"  Open {browser['url']} in a browser on the same network and enter {browser['code']} "
              f"(within {browser['minutes']} min).")
    for line in result.get("advice", []):
        print(f"  {line}")


def prompt(text: str) -> str | None:
    """A line from the person at the terminal, or None when there is no terminal or no more input."""
    if not sys.stdin.isatty():
        return None
    try:
        return input(text).strip() or None
    except EOFError:
        return None


def ask_pairing_code() -> str | None:
    return prompt("The six-digit code on the glass: ")


def network_asker(ssid: str | None, hidden: bool):
    """Asks for the network's name (unless given) and its WPA password, the only kind Mirror Home joins. The
    password is refused rather than read where the terminal would show it."""
    import getpass
    import warnings

    def ask() -> tuple[str, str, bool] | None:
        name = ssid or prompt("Wi-Fi network name: ")
        if not name or not sys.stdin.isatty():
            return None
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            try:
                return name, getpass.getpass(f"WPA password for {name} (not shown): "), hidden
            except (EOFError, getpass.GetPassWarning):
                return None

    return ask


def command_pair(arguments: argparse.Namespace) -> int:
    tools = identify.Tools(identify.find_tool("adb"), identify.find_tool("fastboot"), runner=owner_runner)
    try:
        state, found = find_one_unit(tools, arguments.serial)
    except RuntimeError as error:
        print(f"Could not start: {error}", file=sys.stderr)
        return 1
    if state != "android" or not found:
        advice = {"fastboot": "the unit is in fastboot",
                  "android-unauthorized": "the unit does not accept this computer's ADB key"}.get(
            state, "no unit runs Android with ADB")
        print(f"Pairing, Wi-Fi and OTA: INCOMPLETE\n  Nothing was read: {advice}. Connect the cable and wait for "
              f"it to start.")
        return EXIT_CODES[INCOMPLETE]
    ota = PairOta(found, pathlib.Path(arguments.ota_token), pathlib.Path(arguments.bootstrap_file))
    talk = (lambda text: say(text, error=True)) if arguments.json else say
    result, code = pair_stage(PairUsb(tools, found), unit_call, ota, pathlib.Path(arguments.mirror),
                              code=arguments.code, ask_code=ask_pairing_code,
                              ask_network=network_asker(arguments.ssid, arguments.hidden),
                              address=arguments.address, check=arguments.check,
                              browser_code=not arguments.no_browser_code, name=arguments.name, say=talk)
    if arguments.json:
        print(json.dumps({"schema": "mirror-install-pair/1", **result}, indent=1))
    elif code == 1:
        print(f"Could not finish: {result['error']}", file=sys.stderr)
        for change in result.get("changes", []):
            print(f"  Done before that: {change}", file=sys.stderr)
    else:
        print_pair(result)
    return code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    stages = parser.add_subparsers(dest="stage", required=True)
    thermal = stages.add_parser("thermal", help="reads only: whether the kernel guards the chip against heat")
    where = thermal.add_mutually_exclusive_group()
    where.add_argument("--serial", help="over USB: the unit to read, when more than one is connected")
    where.add_argument("--mirror", metavar="CONFIG",
                       help="over Wi-Fi through Mirror Home: a JSON file with host, port and a paired token")
    thermal.add_argument("--json", action="store_true", help="print the verdict and what was read as JSON")
    thermal.set_defaults(run=command_thermal)
    copy_stage = stages.add_parser("copy", help="reads only: copies the board's ramdisk and /system over Wi-Fi "
                                                "through Mirror Home into a private folder, for the build")
    copy_stage.add_argument("--mirror", required=True, metavar="CONFIG",
                            help="a JSON file with host, port and a paired token")
    copy_stage.add_argument("--to", required=True, metavar="FOLDER",
                            help="the unit's private folder, outside any git checkout (made if missing)")
    copy_stage.add_argument("--json", action="store_true", help="print the result as JSON")
    copy_stage.set_defaults(run=command_copy)
    build_stage = stages.add_parser("build", help="sends the unit's copies and the apps to the build host over "
                                                  "SSH and builds an image there: a test image, or with "
                                                  "--approved the image to write")
    build_stage.add_argument("--host", required=True, help="the build host, as `ssh HOST` reaches it")
    build_stage.add_argument("--unit", required=True, metavar="FOLDER", help="the folder `copy` wrote")
    build_stage.add_argument("--approved", metavar="LIST",
                             help="the unread files you decided to go without (stage 6), one path per line: "
                                  "builds the image to write, which must lack exactly these")
    build_stage.add_argument("--mirror-home", metavar="APK",
                             help="Mirror Home, signed with your release key (default: the release build "
                                  "of this checkout)")
    build_stage.add_argument("--updater", metavar="APK",
                             help="the OTA supervisor, 1.4.1 or later (default: the release build of this "
                                  "checkout)")
    build_stage.add_argument("--bootstrap-file", metavar="FILE", default=str(DEFAULT_BOOTSTRAP),
                             help="local OTA setup secret to check against the supervisor, also needed by pair "
                                  "(default .secrets/mirror-ota-bootstrap.txt); never sent to the build host")
    build_stage.add_argument("--root", default="~/silvering",
                             help="the build host's Silvering folder: sources, keys, units and images "
                                  "(default ~/silvering)")
    build_stage.add_argument("--checkout", default="~/mirror-repurpose",
                             help="the build host's checkout of this repository, at this commit "
                                  "(default ~/mirror-repurpose)")
    build_stage.add_argument("--json", action="store_true", help="print the result as JSON")
    build_stage.set_defaults(run=command_build)
    userdata_stage = stages.add_parser("userdata", help="changes no unit: builds userdata.img on the build host "
                                                        "for the unit's partition with this computer's ADB key, "
                                                        "and fetches it into the images folder")
    userdata_stage.add_argument("--host", required=True, help="the build host, as `ssh HOST` reaches it")
    userdata_stage.add_argument("--images", required=True, metavar="FOLDER",
                                help="the images folder holding system.img (stage 7); userdata.img arrives there")
    userdata_stage.add_argument("--size", required=True,
                                help="the userdata partition's size in bytes, as `plan` printed it (0x...)")
    userdata_stage.add_argument("--key", metavar="ADBKEY_PUB",
                                help="the ADB public key the new system trusts (default: this computer's, "
                                     "~/.android/adbkey.pub)")
    userdata_stage.add_argument("--root", default="~/silvering",
                                help="the build host's Silvering folder, as for build (default ~/silvering)")
    userdata_stage.add_argument("--checkout", default="~/mirror-repurpose",
                                help="the build host's checkout of this repository, holding this commit "
                                     "(default ~/mirror-repurpose)")
    userdata_stage.add_argument("--json", action="store_true", help="print the result as JSON")
    userdata_stage.set_defaults(run=command_userdata)
    fetch_stage = stages.add_parser("fetch", help="changes no unit: copies the image build --approved made from "
                                                  "the build host into a new images folder, and checks it")
    fetch_stage.add_argument("--host", required=True, help="the build host, as `ssh HOST` reaches it")
    fetch_stage.add_argument("--unit", required=True, metavar="FOLDER",
                             help=f"the unit's folder, where build --approved wrote {IMAGE_RECORD}")
    fetch_stage.add_argument("--images", required=True, metavar="FOLDER",
                             help="a new or empty folder outside any git checkout, for system.img and its .sha256")
    fetch_stage.add_argument("--root", default="~/silvering",
                             help="the build host's Silvering folder, as for build (default ~/silvering)")
    fetch_stage.add_argument("--json", action="store_true", help="print the result as JSON")
    fetch_stage.set_defaults(run=command_fetch)
    plan = stages.add_parser("plan", help="reads only: checks the images and the unit in fastboot, and prints "
                                          "the only writes allowed")
    plan.add_argument("--images", required=True, metavar="FOLDER",
                      help="a folder holding only system.img, userdata.img and their .sha256 files")
    plan.add_argument("--serial", help="the unit, when more than one is connected")
    plan.add_argument("--first-flash", metavar="PROFILE",
                      help="allow an image for this board profile although none has been accepted for it yet: "
                           "only for the profile's first flash (silvering/FIRST-FLASH.md)")
    plan.add_argument("--json", action="store_true", help="print the plan as JSON")
    plan.set_defaults(run=command_plan)
    flash_stage = stages.add_parser("flash", help="CHANGES THE UNIT: checks the plan again, then, when it is "
                                                  "ready, writes system, then userdata, and "
                                                  "restarts the unit")
    flash_stage.add_argument("--images", required=True, metavar="FOLDER",
                             help="the folder `plan` answered ready for")
    flash_stage.add_argument("--serial", required=True, help="the unit, as `fastboot devices` lists it")
    flash_stage.add_argument("--first-flash", metavar="PROFILE",
                             help="as for plan: only for the profile's first flash")
    flash_stage.set_defaults(run=command_flash)
    verify_stage = stages.add_parser("verify", help="reads only: after the first boot, compares the unit's "
                                                    "/system over ADB with system.img, entry by entry")
    verify_stage.add_argument("--images", required=True, metavar="FOLDER",
                              help="the folder `flash` wrote from (system.img and its .sha256 are read)")
    verify_stage.add_argument("--serial", help="the unit, when more than one is connected")
    verify_stage.add_argument("--json", action="store_true", help="print the result as JSON")
    verify_stage.set_defaults(run=command_verify)
    owner_stage_parser = stages.add_parser("owner", help="CHANGES THE UNIT: over USB, makes the OTA supervisor the "
                                                         "device owner and gives Mirror Home its location "
                                                         "permission, each read back with dumpsys")
    owner_stage_parser.add_argument("--serial", help="the unit, when more than one is connected")
    owner_stage_parser.add_argument("--check", action="store_true",
                                    help="reads only: says what is in place and what is still to do")
    owner_stage_parser.add_argument("--json", action="store_true", help="print the result as JSON")
    owner_stage_parser.set_defaults(run=command_owner)
    storage = stages.add_parser("storage", help="reads only: how the board's boot image mounts system and "
                                                "userdata (no dm-verity, no forced encryption)")
    storage_where = storage.add_mutually_exclusive_group()
    storage_where.add_argument("--serial", help="over USB: the unit, when more than one is connected")
    storage_where.add_argument("--mirror", metavar="CONFIG",
                               help="over Wi-Fi through Mirror Home: everything but the fstab, which an app may "
                                    "not read")
    storage.add_argument("--json", action="store_true", help="print the verdict and what was read as JSON")
    storage.set_defaults(run=command_storage)
    final = stages.add_parser("final", help="reads only: before the cable comes out, waits for the unit to be "
                                            "powered off and on, checks it came back to Mirror Home on Wi-Fi "
                                            "with ADB and the supervisor, then watches the heat with a film "
                                            "playing")
    final.add_argument("--mirror", required=True, metavar="CONFIG",
                       help="the paired client over Wi-Fi: a JSON file with host, port and token (stage 12)")
    final.add_argument("--ota-token", metavar="FILE",
                       default=str(pathlib.Path(__file__).resolve().parents[1] / ".secrets" / "mirror-ota.json"),
                       help="the OTA token `ota.ps1 provision` wrote (default .secrets/mirror-ota.json); the "
                            "supervisor is asked at --mirror's host")
    final.add_argument("--serial", help="over USB: the unit, when more than one is connected")
    final.add_argument("--no-restart", action="store_true",
                       help="read the boot as it is, without asking for a power cycle (the cold boot stays "
                            "unchecked)")
    final.add_argument("--minutes", type=int, default=10, help="how long to watch the heat (default 10; 0 skips it)")
    final.add_argument("--no-film", action="store_true",
                       help="watch the heat without waiting for a film (its answer is then review at best)")
    final.add_argument("--json", action="store_true", help="print the result as JSON")
    final.set_defaults(run=command_final)
    secrets_folder = pathlib.Path(__file__).resolve().parents[1] / ".secrets"
    pair = stages.add_parser("pair", help="CHANGES THE UNIT: pairs this computer through the USB forward with "
                                          "the code on the glass, gives Mirror Home a Wi-Fi network, provisions "
                                          "OTA updates, and reads each back over Wi-Fi")
    pair.add_argument("--serial", help="the unit, when more than one is connected")
    pair.add_argument("--code", help="the six-digit code the glass shows (asked for when left out)")
    pair.add_argument("--ssid", help="the Wi-Fi network's name (asked for when Mirror Home has no Wi-Fi); its "
                                     "WPA password is only ever asked for, never given on the command line")
    pair.add_argument("--hidden", action="store_true", help="the network does not announce its name")
    pair.add_argument("--address", metavar="IPV4",
                      help="the unit's address when it reaches this computer otherwise than over the Wi-Fi Mirror "
                           "Home reports (Ethernet, or forwards to ports 8787 and 8791): Wi-Fi stays unchecked")
    pair.add_argument("--mirror", metavar="CONFIG", default=str(secrets_folder / "mirror-background-video.json"),
                      help="where the paired client is kept (default .secrets/mirror-background-video.json)")
    pair.add_argument("--ota-token", metavar="FILE", default=str(secrets_folder / "mirror-ota.json"),
                      help="where the OTA token is kept (default .secrets/mirror-ota.json)")
    pair.add_argument("--bootstrap-file", metavar="FILE", default=str(DEFAULT_BOOTSTRAP),
                      help="the secret the image's supervisor was built with (default "
                           ".secrets/mirror-ota-bootstrap.txt)")
    pair.add_argument("--name", default="Installer", help="the name Mirror Home lists this computer by")
    pair.add_argument("--no-browser-code", action="store_true",
                      help="do not open a code for a browser at the end")
    pair.add_argument("--check", action="store_true", help="reads only: says what is in place and what is to do")
    pair.add_argument("--json", action="store_true", help="print the result as JSON")
    pair.set_defaults(run=command_pair)
    arguments = parser.parse_args(argv)
    return arguments.run(arguments)


if __name__ == "__main__":
    sys.exit(main())
