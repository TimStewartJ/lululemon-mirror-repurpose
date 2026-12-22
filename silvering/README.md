# Silvering image recipe

Silvering is this project's rebuilt Android 6.0.1 for MIRROR units, with
Mirror Home built in. It writes only `system` and `userdata` and keeps the
board's own signed boot image and kernel (see [board profiles](../profiles/README.md)).

**Work in progress.** These files fetch the sources and build them in a pinned
container. The first image was written to the project's own unit on
2026-12-11; Silvering has run stably there since 2026-12-14. Its profile,
`msm8916-g52cbf28`, is the only one with an accepted image, so only a unit
that matches it can follow
[Getting started with Silvering](../docs/getting-started-silvering.md)
(a draft until an owner outside the project has followed it); it lists what
is not yet proven on a unit.

## Where the sources come from

The factory MIRROR image (`IFC-6309-2.0-MIR`, MirrorOS 1.5.1) was built from
Qualcomm's public CAF release **LA.BR.1.2.7-01010-8x16.0** (Android 6.0.1,
security patch 2016-02-01): that tag is embedded in the libraries of its
`/system`. [`manifest/default.xml`](manifest/default.xml) is that release's
manifest from CodeLinaro, which now hosts the former CodeAurora repositories,
with every project pinned to a commit. Building the same release means the
board's own Qualcomm libraries fit the rebuilt framework.

Qualcomm's proprietary parts (`vendor/qcom/proprietary`) are not public and
this project never hosts them. They come from the owner's own unit at build
time.

## Requirements

A Linux host with Docker, git, curl and Python 3.6 or newer, about 60 GB free
for the sources and 60 GB more for a build.

## Fetch the sources

```sh
./sync.sh                     # into ~/silvering/src; SILVERING_ROOT changes it
```

Every project is fetched shallow at its pinned commit (about 25 GB).

## Build

```sh
./build.sh                    # silvering-userdebug, goal systemimage
./build.sh <lunch target> <make goals...>
```

Signed `MirrorHome.apk` and `MirrorUpdater.apk` in `~/silvering/apps/` are
built into the image; `msm8916_64-userdebug` builds Qualcomm's plain product
for comparison. The OTA supervisor installs updates on Silvering from 1.4.0,
and on Silvering signed with the host's keys (below) from 1.4.1.

The build number is the recipe commit (12 hex digits, with `.modified` when
`silvering/` has uncommitted changes), so a unit's fingerprint, such as
`mirror/silvering/msm8916_64:6.0.1/MMB29M/54b14ca1d2e3:userdebug/dev-keys`,
names the recipe that built its system.

## Signing keys

AOSP's own test keys are public: a system signed with them would let anyone
sign an app with system rights. Silvering's platform, shared, media and
default apps are signed with keys of the build host instead. The first
`silvering-*` build makes them in `~/silvering/keys` (`SILVERING_KEYS`
changes it; RSA 2048 without a password, as AOSP's `make_key` makes them),
and the build is tagged `dev-keys`. They never leave the host and must stay
outside this checkout.

**Back the keys up**, private keys and certificates together. A unit's next
system image must carry the same platform key: the framework and its system
apps share the user ID `android.uid.system`, and Android refuses a package
whose certificate differs from the one recorded for that shared user in
`userdata`, so new keys mean erasing `userdata` again. A build refuses a keys
folder that holds only some of them, or a private key that does not belong
to its certificate. When the keys change, the next build builds the whole
product again.

`stage-image.sh` refuses an image in which any app does not verify as
Android 6 verifies it (`ApkSigners.java`: every entry signed by the same
signers, the manifest included) or is signed with one of AOSP's public keys,
or the framework is not signed with the host's platform key and the security
policy (`mac_permissions.xml`) does not map that key to `seinfo` `platform`.

The build runs in an Ubuntu 14.04 container (OpenJDK 7, make 3.81, Python 2.7,
as Android 6 requires), capped by default at 6 CPUs and 24 GB of memory with a
low CPU weight, so other services on the host keep running. `CPUS`, `MEMORY`
and `JOBS` change the caps. Logs go to `~/silvering/logs/`.

CAF keeps some board settings in its proprietary `BoardConfigVendor.mk`, which
an open build does not have. [`device/BoardConfigSilvering.mk`](device/BoardConfigSilvering.mk)
sets the ones Silvering needs, as the factory image has them (so far Wi-Fi:
`wpa_supplicant`, `hostapd`, the `qcwcn` HAL and loading `wlan.ko`), and
`build.sh` passes it to `silvering-*` targets as `ANDROID_BUILDSPEC`. When it
changes, `build.sh` builds the whole product again, because make does not
notice changed compiler flags.

## The board's own files

The image needs the board's own files: Qualcomm's libraries, daemons and
firmware, the kernel modules for the board's kernel, and its audio, Wi-Fi and
input configuration. They come from a copy of the unit's `/system` (Mirror
Home's device-files transfer writes it as a tar) and stay private.

```sh
SYSTEM_TAR=~/silvering/units/<profile>/system.tar ./build.sh
```

After the build, `unit-files.py` compares the unit's copy with exactly that
build's output (which it never changes) and keeps what the build cannot make,
the unit's kernel modules (the whole set, which must have been read
completely), board-specific HALs (`board-hal`, such as `lights.msm8916.so`),
and board configuration where the unit's differs; never apps,
framework jars or security policy, and never a file the transfer could not
read completely. Files the transfer could not read at all are listed in
`unit.json`: under `unread` those the image lacks because the build does not
make them, under `unreadBuildCopy` board configuration the image carries in
the build's version instead of the unit's, and under `unreadNotNeeded` those
the build makes itself or leaves out. The build stops on the first two unless
`ALLOW_UNREAD` names a file listing exactly those paths (the list the owner
approved), or is `1` for a test image. `stage-image.sh`
then lays the unit's files over a copy of the build's `/system`, gives them
the owners and modes they have on the unit, makes `system.img` in
`~/silvering/images/`, and checks that the image holds exactly that tree with
those owners and modes. The overlay is kept in `~/silvering/overlays/`.

## Silvering's own replacements

Some factory daemons cannot be read off a unit, so Silvering builds its own
(see the [guide, stage 6](../docs/getting-started-silvering.md#6-build-the-image)):
`ssr_setup` (`device/ssr`) and `rmt_storage` (`device/rmtfs`).
`rmt_storage` answers the modem with RMTFS's own QMI error codes, not the
generic ones, and reports a failed `fdatasync` as an error, so the modem
never takes a lost write for a saved one.

## Backlight sleep fix

AOSP's default framework clamps brightness to `10/255` and its generic lights
HAL does not toggle this board's backlight enable line, which left the glass
glowing in sleep on early Silvering images. Two pieces fix this:

- [`device/overlay/frameworks/base/core/res/res/values/config.xml`](device/overlay/frameworks/base/core/res/res/values/config.xml)
  sets `config_screenBrightnessSettingMinimum` to `0`, matching the factory
  `framework-res.apk` so Mirror Home's sleep fade can request brightness `0`.
- `unit-files.py` keeps the unit's own `lib/hw/lights.msm8916.so` and
  `lib64/hw/lights.msm8916.so` under the `board-hal` category so the board's
  backlight enable GPIO (`gpio1000`) switches off in sleep.

Proven on the project's unit on 2026-12-21.

## Opt-in persistent root (`SILVERING_ENABLE_ROOT=1`)

Disabled by default (`SILVERING_ENABLE_ROOT=0`), so standard builds stay
SELinux enforcing with no root module. Building with `SILVERING_ENABLE_ROOT=1`
adds a clean-room kernel module from [`opt-in/root/`](opt-in/root/)
(`silvering_root.c`, `build_module.py`, `extract_abi.py`, licensed
**GPL-2.0-only**; see [`opt-in/root/LICENSE`](opt-in/root/LICENSE) and
[`NOTICE`](../NOTICE)):

```sh
SILVERING_ENABLE_ROOT=1 SYSTEM_TAR=~/silvering/units/<profile>/system.tar ./build.sh
```

At build time `extract_abi.py` reads the unit's own `pronto_wlan.ko` from
`SYSTEM_TAR` (`vermagic`, `struct module` layout, and `modversions` CRCs) and
`build_module.py` compiles and verifies the freestanding module, which
`stage-image.sh` installs at `/system/lib/modules/adsprpc.ko` (with an
`init.qcom.post_boot.sh` fallback if `init.target.rc` does not `insmod` it).
At boot it sets `selinux_enforcing` to `0` and synchronously runs
`/system/bin/silvering-ota-apply` via `call_usermodehelper` before the Android
framework starts.

`/system` stays mounted read-only (`ro`) during normal operation, and nothing
opens raw `:5555` TCP ADB or any `/data/local/rootd/cmd` dropbox.

`su` gives full root in the private Wi-Fi session
([`tools/wifi_adb.py`](../tools/wifi_adb.py)). Android strips every app, and all
that it starts, of the right to gain capabilities, so the module also starts
[`silvering-sessiond`](opt-in/session/silvering_sessiond.c), a small root daemon
that opens the session for the app. It has no network access, takes no commands,
answers only the shell user, and starts only `silvering-session`, which still
runs as the shell user until you type `su`. **Whoever holds the enrolled
computer's Wi-Fi debugging keys can therefore replace the system without
`SILVERING_KEYS`.** Remove an enrollment with `wifi_adb.py revoke`. Proven on the
project's unit on 2026-12-21.

Over USB ADB `su` only changes user: `adbd` leaves its shell no capability except
`SETUID` and `SETGID`, so uid 0 there cannot override file permissions. Use the
owner's uid instead, such as `su 1000` for `system` files.

## Wireless `system.img` updates (`tools/wifi_ota.py`)

Builds with `SILVERING_ENABLE_ROOT=1` also compile
[`opt-in/ota/silvering_ota_apply.c`](opt-in/ota/silvering_ota_apply.c)
statically into `/system/bin/silvering-ota-apply`, embedding the host's
`SILVERING_KEYS/releasekey` RSA-2048 modulus (and `platform` certificate
SHA-256) at build time. Future `system.img` updates can then be signed and
staged over enrolled Wi-Fi ADB without a USB cable:

`push` makes the staging folder itself where `su` works over Wi-Fi. On an earlier
opt-in image, make it once over USB with `prepare`; it stays in `userdata`:

```sh
python tools/wifi_ota.py prepare --serial DEVICE_SERIAL
python tools/wifi_ota.py sign --image system.img --unit-json unit.json --keys-dir ~/silvering/keys --out-dir out/
python tools/wifi_ota.py push --ip MIRROR_IP --image system.img --unit-json unit.json --keys-dir ~/silvering/keys --reboot
python tools/wifi_ota.py status --ip MIRROR_IP
```

`push` pre-checks the running kernel release, `/system/bin/silvering-ota-apply`,
and `/data` free space, pushes `system.img`, `manifest.json`, and
`manifest.sig` to `/data/silvering-ota/`, verifies all three SHA-256 hashes on
the unit, and only then atomically writes `/data/silvering-ota/pending`. On
the next early boot, `silvering-ota-apply` verifies the RSA-2048 PKCS#1 v1.5
SHA-256 signature, kernel release (`uname -r`), partition size, and sparse
image SHA-256 before touching the block device; it then re-execs from `/dev`
RAM, unmounts `/system`, clears the read-only flag Android's `fs_mgr` sets on
its block device, streams the sparse image while explicitly zero-filling
`DONT_CARE` chunks, verifies the full readback SHA-256 against `raw_sha256`,
removes `pending` and `system.img`, records `last-result.txt`, and reboots.

**Keep the power on while an update installs.** After the restart the unit writes
its only `system` partition for about two minutes, then restarts again. Losing
power in that time can leave it unable to start until you flash it over USB.

**Single-slot limitation:** the board has only one `system` partition. Healthy
future OS updates need no USB cable, but a broken OS image that prevents boot
or Wi-Fi still requires USB `fastboot flash system` recovery. Proven on the
project's unit on 2026-12-21, with two updates in a row.

## Private additions

An owner's own additions that cannot be published, such as a camera daemon,
go in `vendor/mirror-private` of the build host's source tree, never in this
repository. `silvering.mk` takes `vendor/mirror-private/camera/camera.mk`
when it exists. `build.sh` counts that folder among the product's inputs, so
adding or removing an addition clears what earlier builds installed; when
it changes, `build.sh` also removes the private modules' intermediates,
because make does not track compiler flags.

## userdata and the first flash

`userdata.sh <partition size> <adbkey.pub>` makes the userdata image a unit is
first flashed with: an empty ext4 file system the size of the partition (less
the 16 KiB footer the board's fstab reserves) holding only the owner's ADB
key, labelled and owned as the board's init makes `/data/misc/adb`. The
session itself is in [FIRST-FLASH.md](FIRST-FLASH.md).