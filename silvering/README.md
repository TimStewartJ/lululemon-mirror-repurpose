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
completely), and board configuration where the unit's differs; never apps,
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