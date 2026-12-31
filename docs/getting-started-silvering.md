# Getting started with Silvering (draft)

**Draft: not yet followed by an owner outside the project.** Silvering was
first written to the project's own Mirror (profile `msm8916-g52cbf28`) on
2026-12-11, and has run stably there since 2026-12-14. That
[board profile](../profiles/README.md) is the only one with an accepted
image, so only a unit that matches it gets past stage 2; every other unit
stops there. On another unit, check
[Supported devices](supported-devices.md) first:
[Getting started](getting-started.md), which keeps the factory Android, fits
only units on the factory firmware it names.

On that unit these work: Wi-Fi, pairing, the device owner, an OTA update of
Mirror Home and an automatic rollback of a failed one
([OTA updates](ota-updates.md#validation-and-rollback)), motion sleep (with
a camera daemon the owner built privately; stage 6), a cold boot with the
cable out, private Wi-Fi debugging, the microphone and the speakers. Not yet
proven on a unit: stage 13's ten-minute heat watch with a film playing.

The guide stays a draft until an owner outside the project has followed it.

Silvering is this project's rebuilt Android 6.0.1 for MIRROR units, with
Mirror Home as HOME and the OTA supervisor built in
([recipe](../silvering/README.md)). This guide takes one unit from its
factory Android to Silvering; the installer, `tools/install.py`, makes the
checks and the only two writes. Once owners have followed it on the
project's unit and on one other, it replaces
[Getting started](getting-started.md). The reasons behind each step are in
the maintainer's runbook, [FIRST-FLASH.md](../silvering/FIRST-FLASH.md).

Run each command on its own and read its answer before the next. Every
**Stop** means: write down what you saw, leave the unit as it is, and do not
look for a way around it (no `fastboot oem`, no unlock, no other partition).
Open an issue with what you saw.

## What is written, kept and lost

| Part of the unit | What happens |
|---|---|
| `system` | Written with your Silvering image. |
| `userdata` | Written with an empty file system that holds only your computer's ADB key. |
| `boot`, `aboot`, `recovery` and every other partition | Never written by the installer. The board's signed bootloader, boot image and kernel stay, so secure boot does not stand in the way. The installer has no command that writes them. Once Silvering runs, the modem keeps its own settings in `modemst1`, `modemst2`, `fsg` and `fsc` through `rmt_storage`, as the factory Android did. |

Lost for good once `system` is written:

- Everything in `userdata`: Mirror Home's pairings, layout, board, photos
  and films, and Android's saved Wi-Fi networks.
- The factory system (MirrorOS). The project keeps no copy, and the unit
  does not let one be read. The way back from a Silvering that does not
  start is another Silvering image, written through fastboot
  ([If it does not start](#if-it-does-not-start)).
- The factory files that the factory's security policy keeps from every
  reader (stage 6). They cannot be copied, so Silvering runs without them.

## What you need

- **A Mirror whose board has an installable profile** (stage 2): the
  Qualcomm APQ8016/MSM8916 generation on its factory Android 6.0.1. Later
  NXP i.MX8 units are not supported ([Supported devices](supported-devices.md)).
- **A flashing computer** on Windows with what
  [Getting started stage 1](getting-started.md#1-confirm-scope-and-prepare-the-computer)
  lists (Git, Python 3.9 or newer, JDK 17, the Android SDK), and Android
  platform-tools **35.0.1** exactly: `fastboot --version` must say
  `35.0.1-11580240`. The installer refuses any other fastboot, because older
  ones erase a partition before writing it. The examples are PowerShell.
- **A build host**: Linux with Docker, git, curl, rsync, e2fsprogs
  (`e2fsck`) and Python 3.6 or newer, about 120 GB free, on the same
  private network. The flashing computer must reach it with `ssh BUILD_HOST`
  (`BUILD_HOST` is its name or address, or `user@host`; a key saves typing
  the password at each step, since the build stage logs in three times). The
  build container takes at most 6 CPUs and 24 GB of memory (`CPUS` and
  `MEMORY` in the build host's environment change that).
- A data-capable USB cable, the unit within reach (its VOL- button and
  power), and a private WPA-PSK Wi-Fi network.
- Time: about 25 GB of sources to fetch once. The first build takes one to
  two hours, later ones minutes.
- **Memory that does not flip bits.** Nothing between the flashing computer
  and the partition checks the image end to end. A computer whose memory
  runs above its rated speed can change a bit of an image in passing; the
  project's own did, in 5 of 45 copies (2026-11-26). Run the memory at its
  rated speed. Stage 11 checks what was written.

## 1. Mirror Home on the factory Android

Follow [Getting started](getting-started.md) stages 1 to 5: authorize USB,
check the firmware, sign and install Mirror Home, pair a browser and join
Wi-Fi. Build Mirror Home from the same checkout as this guide: 2.2.0 and
earlier cannot read the unit's files (stage 4) or its heat protection
(stage 3). Stages 6 to 8 are not needed: on Silvering, Mirror Home is HOME
and the supervisor is built in.

Keep the release key from stage 4 (`keystore.properties` and the key file it
names). The same key signs the Mirror Home and the supervisor built into
your image, and every OTA update after it.

Pair a command-line client with a code from **Settings > Paired devices >
Show code** in the paired browser. `MIRROR_IP` is the address Settings shows:

```powershell
.\tools\background-video.ps1 --host MIRROR_IP pair --code PAIRING_CODE --name "Installer"
```

This saves `.secrets\mirror-background-video.json` (host, port and the
client's token), which the next stages read. Keep it private.

## 2. Identify the board

```powershell
python tools\identify.py --mirror .secrets\mirror-background-video.json --output build\identify\report.json
```

Add `--board-label` with the revision printed on the board (such as
`RevP21`) if you know it. The command only reads. It names the profile the
unit's kernel matches and says whether Silvering can be installed.

**Expected:** `Silvering can be installed: yes`, from a checkout of main at
a commit whose CI is green (once the first platform release is tagged, from
a checkout of the latest platform release tag instead; `v2.2.0` does not
contain the installer). A `yes` from a checkout with your own changes is not
the project's word. Anything else: **Stop**. Today only
`msm8916-g52cbf28`, the project's own unit, has an accepted image and
answers `yes`. For any other unit:

- an `observed` profile without an accepted image is written only by its
  first flash, with `--first-flash PROFILE`, by the runbook
  [FIRST-FLASH.md](../silvering/FIRST-FLASH.md) and not by this guide;
- a `reported` profile must first be observed: the project reads such a
  unit itself, as [board profiles](../profiles/README.md#from-report-to-accepted-image)
  describes, before its first flash;
- a kernel in no profile gets a report instead of a flash: open a
  [board report](https://github.com/TimStewartJ/lululemon-mirror-repurpose/issues/new?template=board-report.yml)
  with `report.json`. It holds no serial number, network name, key or
  account.

Note the profile's name (such as `msm8916-g52cbf28`): the stages below call
it `PROFILE`.

## 3. Heat protection and storage, over Wi-Fi

Silvering has no `thermal-engine`, the factory's heat daemon (which does not
stay running on the factory Android either). The kernel must protect the
chip by itself.

```powershell
python tools\install.py thermal --mirror .secrets\mirror-background-video.json
```

**Expected:** exit 4, `incomplete`: everything Mirror Home can read passes,
and the rest (the kernel log and the device tree) is read over USB in
stage 8. Exit 3: **Stop**.

The board's boot image is kept, so it decides how the new `system` and
`userdata` are mounted. Check early what Android shows of that now:

```powershell
python tools\install.py storage --mirror .secrets\mirror-background-video.json
```

**Expected:** exit 4, `incomplete`: `ro.vold.forceencryption` is empty or
`0`, `ro.crypto.state` is `unencrypted`, and the block-device mounts Mirror
Home lists put `/system` and `/data` straight on the `system` and
`userdata` partitions as ext4 (no dm-verity or encryption device). Whether
the boot image would verify or encrypt them is in its fstab and init's rc
files, which an app may not read; stage 8 reads them over USB. Exit 3:
**Stop**.

## 4. Copy the board's files

The image needs the board's own files: Qualcomm's libraries, daemons and
firmware, the kernel modules for its kernel, and its audio, Wi-Fi and input
settings. They come from your unit, because another board's may not fit, and
they are not in this repository. Keep them out of git; the copy may also hold
details of your own unit, so look through it before you pass it on. The board's firmware goes
into the image byte for byte as the unit has it: the video decoder's
(`venus.*`), for one, is signed for the board.

On the flashing computer:

```powershell
$unit = "$env:USERPROFILE\mirror-unit"
python tools\install.py copy --mirror .secrets\mirror-background-video.json --to $unit
```

It only reads from the unit. It copies the boot image's ramdisk
(`ramdisk.tar`, which holds the unit's SELinux labels) and then `/system`
(`system.tar`: about 750 MB, ten minutes at about 1.4 MB/s on the project's
unit) into that folder, which must be in no git work tree. The installer
refuses a folder with a `.git` above it and will not run while `GIT_DIR` or
`GIT_WORK_TREE` is set; a work tree whose git data lives elsewhere it cannot
see, so check that yourself. On Windows
keep it inside your user profile, as above, which only you may read; on
Linux and macOS the installer makes it private, and refuses an existing
folder others may read. Each copy must be whole and as Mirror Home writes
one, holding exactly what its `MIRROR-FILES.json` counts; the ramdisk's
holds `file_contexts` in full (`userdata.sh` labels the new `userdata` with
it in stage 9), and every kernel module in `/system` was read. Each file is
hashed as it arrives and again from disk. `SHA256SUMS` lists the two copies
only when both are whole.

**Expected:** exit 0, `Copied the board's files`, and `SHA256SUMS` beside
the two copies. Exit 1: run it again (only one copy runs at a time; a second
answers 409). Exit 3: **Stop**. Stage 6 sends them to the build host.

**Keep the two copies for good**, private, with a second copy elsewhere.
They are the only backup of the unit's factory system: the project keeps
none, and once `system` is written it is gone. Files from another unit or a
similar board do not fit: a public set of HY22 camera files differed from
the project's unit in 352 of 354 files.

## 5. Prepare the build host

Build on the same commit as the flashing computer's checkout: the image
carries that commit in its fingerprint, and the recipe's manifest pins the
sources. The build stage refuses a build host at another commit. On the
flashing computer:

```powershell
git rev-parse HEAD
```

On the build host, check out that commit (`COMMIT`, the full hash just
printed) in `~/mirror-repurpose`, and fetch the sources (Qualcomm's public
CAF release `LA.BR.1.2.7-01010-8x16.0`, which the factory image was built
from) into `~/silvering/src`:

```sh
git clone https://github.com/TimStewartJ/lululemon-mirror-repurpose.git ~/mirror-repurpose
cd ~/mirror-repurpose
git checkout --detach COMMIT
git rev-parse HEAD
git status --porcelain --ignored
cd silvering
./sync.sh
```

`git rev-parse HEAD` must print `COMMIT` again, and `git status` nothing:
`sync.sh` takes the manifest from this checkout as it is. (Other folders: give
`build` and `userdata` `--checkout` and `--root`.) The build stage checks the commit, and
that `~/silvering/src` holds sources, not which revisions: run `sync.sh`
again whenever you check out another commit.

On the flashing computer, build Mirror Home and the OTA supervisor with your
release key:

```powershell
.\gradlew.bat :android:mirror-home:assembleRelease
.\tools\ota.ps1 build-supervisor
```

The first `build-supervisor` makes `.secrets\mirror-ota-bootstrap.txt`;
later builds reuse it. Back it up privately: setting up OTA after the flash
(stage 12) needs the one your image's supervisor was built with. The
supervisor must be 1.4.1 or later; older ones refuse updates on Silvering.
The build stage takes both apps from where these commands leave them
(`--mirror-home` and `--updater` name others). **Run `build-supervisor`
after `tools/check.py`**: the tests leave a release APK built with a
placeholder instead of your setup secret.

If you keep the secret elsewhere, use `.\tools\ota.ps1 --bootstrap-file FILE build-supervisor`
and give the same `--bootstrap-file FILE` to both `install.py build` commands
and to `install.py pair` in stage 12. `FILE` is a path, not the secret.

## 6. Build the image

First a test image, to learn which of the unit's files it cannot have:

```powershell
python tools\install.py build --host BUILD_HOST --unit $unit
```

It checks the two copies against `SHA256SUMS` again and reads which kernel
the unit's Wi-Fi module (`/system/lib/modules/wlan.ko`) was built for, which
names the board profile (`PROFILE`); a kernel no profile names is a Stop.
It checks that the apps are Mirror Home and the OTA supervisor 1.4.1 or
later, both signed with the same key, with the Android SDK's `aapt` and
`apksigner`. Before contacting the build host, it uses the SDK's `dexdump`
to check that the supervisor accepts the setup secret in your local file.
A missing file, wrong secret or unrecognized check is a Stop (exit 3) for
both builds. Restore the right file or rebuild the supervisor with it;
do not delete or replace the secret to fix an APK. The secret file is
neither changed nor uploaded. Only its hash is in the APK.

On the build host it checks the checkout (at this commit, with
its manifest, `sync.sh` and `userdata.sh` as committed) and makes the
private folder
`~/silvering/units/PROFILE`, which, like `~/silvering`, only you may read,
outside any git work tree. It sends what the build host does not already
hold, by `scp`: the two copies, `SHA256SUMS`, and the apps as
`~/silvering/apps/MirrorHome.apk` and `MirrorUpdater.apk`. Then, holding the
build's lock until the image is made, it checks that each file arrived with
this computer's sha256 before it replaces the one there, unpacks the
ramdisk to `~/silvering/units/PROFILE/ramdisk`, and runs `silvering/build.sh`
with every unread file allowed from a new work tree of the commit, so that
nothing changed in the checkout reaches the image. It shows the build's
output. While it runs, `copy` into the same folder refuses to start.

The first build makes the build host's signing keys in `~/silvering/keys`.
**Back them up now**, private keys and certificates together. Every later
system image for this unit must carry the same platform key; with another
key, `userdata` has to be erased again.

**Expected:** exit 0, `Built a TEST image`, its folder on the build host
(`TEST_IMAGE`), and `unread-proposed.txt` in
`$unit`. Exit 1: run it again (another build was running, a file did not
arrive whole, or the build host could not be reached). Exit 3: **Stop**;
when the build itself failed, its log on the build host is named.

**Never write this test image.** `unread-proposed.txt` lists what the unit
would lose: files the transfer could not read, which are either absent from
the image or carried in the build's own version. On the project's unit this
lists 65 files, among them `qseecomd` (TrustZone), `time_daemon` (the
clock), and `rmt_storage` and `tftp_server` (the modem's storage). Neither
Mirror Home nor `adb` may read them under the factory policy (SELinux), so
your copies from stage 4 do not hold them either, and once `system` is
written they are gone. What Silvering lacks without them is not
known until it runs. Decide whether to go on without them. **Stop** if not.

The first flash (2026-12-11) reached Android, then reset into Qualcomm's
download mode in a loop; PR #38 and #39 fixed that, and Silvering has run
stably since 2026-12-14. Those flashes showed what three of the unread
files cost, and Silvering now carries its own replacements. Without them
the image is not usable:

- **`ssr_setup`** (Silvering's own). Without it, early Silvering kept the
  factory kernel's defaults: subsystem restart at `SYSTEM` and
  `download_mode=1`, so any modem or DSP fault took the whole unit into
  Qualcomm's 9008 download mode. `ssr_setup` sets each subsystem to
  `RELATED` and download mode to 0.
- **`rmt_storage`** (Silvering's own, `silvering/device/rmtfs`). Without it the
  modem's watchdog fires about every 40 seconds ("stalled initialization") and
  the unit restarts about every three minutes. It serves the modem's EFS
  partitions (`modemst1`, `modemst2`, `fsg`, `fsc`) over the QMI RMTFS service.
- **Keystore without `qseecomd`.** The vendor keystore and gatekeeper HALs need
  TrustZone's `qseecomd`, so the image leaves them out and Android uses its
  software keystore.

It also leaves out TeleService, which crash-loops on a unit with no cellular
service, and Trebuchet, so that Mirror Home is the only home screen. With
`ssr_setup` and `rmt_storage` built, the project's unit approves 63 files,
not 65.

**The clock.** Nothing replaces `time_daemon`, which kept the time across
boots. After every boot the clock reads 1970 until Android gets network
time over Wi-Fi; on the project's unit, with network time reachable, that
took about a minute. Until then Mirror Home's schedules may act at the
wrong time; they catch up once the time is right.

**The backlight in sleep.** Earlier Silvering images clamped brightness at
10 of 255 and left the backlight enable line on in sleep. Silvering now
sets `config_screenBrightnessSettingMinimum` to `0` via its framework overlay
and keeps the unit's own `lights.msm8916.so` HAL (`board-hal`) for `gpio1000`
backlight switching. On the project's unit (2026-12-21) sleep reaches 0 with
the enable line off, and waking restores both.

**The camera.** Among the unread files is `mm-qcamera-daemon`, so Silvering
has no camera and Mirror Home's motion sleep cannot see anyone (the display
stays awake on its schedule). Mirror Home 2.3.0-dev.34 and later then try
the camera ever more rarely
([Automation](automation.md#when-the-camera-cannot-open));
earlier ones retried it many times a second until memory ran out and the
glass went black. The camera's libraries and sensor files are
read and carried, so the daemon alone is missing. This project cannot publish
one. A build host may hold an owner's own additions in
`vendor/mirror-private` of its source tree: `silvering.mk` takes
`vendor/mirror-private/camera/camera.mk` when it exists, and the approved list
then leaves out the file it builds. On the project's unit a daemon built there
against the unit's own camera libraries streams the OV5640 front camera and
motion sleep works (2026-12-14).

If you go on, save that list as `unread-approved.txt` and build the image
you will write:

```powershell
Copy-Item "$unit\unread-proposed.txt" "$unit\unread-approved.txt"
python tools\install.py build --host BUILD_HOST --unit $unit --approved "$unit\unread-approved.txt"
```

It sends the list as `~/silvering/units/PROFILE/unread-approved.txt`. The
build refuses unless the files it could not read are exactly the ones
listed, and the installer checks the image's own list again.
**Expected:** exit 0, `Built the image to write`, its folder on the build
host (`IMAGE`, a full path such as
`/home/you/silvering/images/silvering-userdebug-20261201-094808`) and its
`system.img` sha256. On the build host it leaves beside the image the
approved list and the `file_contexts` of the ramdisk it was built with,
which stage 9 uses; on this computer it writes `image-to-write.json` in
`$unit`, naming that folder and that sha256. That folder, and only that
one, holds the image you will write.

## 7. Check the image on the flashing computer

Fetch the image that `$unit\image-to-write.json` names into a new folder
(the same `--root` as for `build`, if you gave one):

```powershell
$images = "$env:USERPROFILE\mirror-images"
python tools\install.py fetch --host BUILD_HOST --unit $unit --images $images
```

On the build host it checks that folder first: in `~/silvering/images`,
reached through no link, holding the approved list `build` sent (a test
image has none, so it is never fetched), and a `system.img` whose sha256,
hashed again, is the one `build` named. `$unit` must still hold the copies
that image was built from (a folder copied again needs its own approved
build). The files the image's `unit.json`
says it lacks must be the approved ones. Then it copies `system.img` and
`system.img.sha256` by `scp` into a private folder of its own in
`$images`, which must be new or empty and in no git checkout. Before it
keeps them, it does what `plan` does with them: it hashes the image, walks
every chunk and checks that it is a whole ext4 file system, and reads which
kernel it was made for from its Wi-Fi module
(`/system/lib/modules/wlan.ko`); that kernel's board profile must be
`PROFILE`. Once in place, it reads the image a second time: a computer
whose memory changes bits gives two different answers. **Expected:** exit 0
and `Fetched the image to write`. Exit 1: run it again (a copy that does
not match, or the build host could not be reached); if the second reading
differed, test this computer's memory first. Exit 3: **Stop** and read why.

Then:

```powershell
python tools\install.py plan --images $images
```

**Expected:** exit 4, `incomplete`, with no `Stop` line: the unit is not in
fastboot yet and `userdata.img` is not built. The `system.img` sha256 it
prints must be the one `build` printed at the end of stage 6, and the
profile it names must be `PROFILE`; if not, or there is any `Stop` line:
**Stop**. A profile without an accepted image (`install` still `null`)
is a Stop here: the installer writes only images for a profile this project
has seen and accepted an image for, which today is `msm8916-g52cbf28`
alone. A first flash is the runbook's, not this guide's.

## 8. At the unit: the last checks

From here the unit is on the USB cable and you stay with it. Factory Android
is running, and ADB is authorized from stage 1.

```powershell
adb devices
$serial = 'SERIAL'
```

`adb devices` must list exactly one unit as `device`. Put its serial in
`$serial`; every command below names it.

**Storage.** Read how the unit mounts `system` and `userdata`:

```powershell
python tools\install.py storage --serial $serial
```

It reads `ro.vold.forceencryption`, `ro.crypto.state` and `/proc/mounts`,
and, where adb's shell may read them, init's rc files and the fstab they
name. A factory user build keeps those from the shell; the stage then judges
from what Android mounted. **Expected:** exit 0, `verified`: `/system` ext4
read-only and `/data` ext4, each straight from its partition (no dm-verity
or dm-crypt device), not encrypted, nothing forcing encryption; and, if the
fstab was read, no `verify` on `/system` and `encryptable=footer` on
`/data`. Exit 3: **Stop**. Exit 4: no unit runs Android with ADB
authorized. Exit 1: run it again.

**Heat protection:**

```powershell
python tools\install.py thermal --serial $serial
```

**Expected:** exit 0, `verified`: the kernel's `msm_thermal` driver is
enabled. Where the device tree can be read, its `qcom,msm-thermal` node must
set credible limits; a driver kernel line reporting a failure is a Stop.
Exit 3: **Stop**.

**Image and unit.** Check that this unit runs the kernel the image was made
for:

```powershell
python tools\install.py plan --images $images --serial $serial
```

**Expected:** exit 4 with the line `This unit runs kernel ... on platform
..., the kernel system.img was made for`. A `Stop` line (such as `holds
another board's files`): **Stop**. In fastboot neither the kernel nor the
platform can be read, so `plan` keeps what it read in the unit's journal on
this computer (`~\.mirror-install`, named by a hash of the serial), and in
fastboot `plan` and `flash` go on only if the latest reading there ran the
image's kernel.

**The way back, by hand.** Show now that fastboot can be reached without ADB,
because a Silvering that does not start offers no ADB. Power the unit off,
then hold VOL- while powering it on:

```powershell
fastboot devices
fastboot -s $serial reboot
```

`fastboot devices` must list the unit under the same serial `adb devices`
gave (`$serial`): the installer knows the unit in fastboot by it. If the
serial differs, or `reboot` does not bring the factory Android back:
**Stop**. Then power it off again and hold VOL-
while powering it on: it stays in fastboot for the next stages. While Android
runs with ADB authorized, `adb -s $serial reboot bootloader` reaches fastboot
with no buttons.

**On Windows, fastboot lists nothing** while Device Manager shows the unit
(`USB\VID_18D1&PID_D00D`): a driver installed by a third-party tool (libwdi or
Zadig) may give it an interface GUID fastboot does not look for. Bind it to
Windows' own signed WinUSB entry instead: in Device Manager, update the
driver, browse, pick from the list, choose **Universal Serial Bus devices**,
then **ADB Device**. A Windows on ARM computer cannot take Google's x64-only USB
driver either, and this entry works there too. Avoid USB-C dongle hubs: the
project's unit failed to enumerate in fastboot through one ("Device Descriptor
Request Failed") and worked when plugged straight into the computer.

## 9. Plan and the userdata image

```powershell
python tools\install.py plan --images $images --serial $serial
```

It asks the bootloader only the two partitions' sizes. **Stop** on any
`Stop` line (a `system.img` larger than its partition, say). **Expected:**
exit 4 and an `install.py userdata` command with this folder and the
userdata size in hex.

Run that command with your build host in place of `BUILD_HOST` (and the
same `--root` and `--checkout` as for `build`, if you gave them). It builds
`userdata.img` on the build host with the public half of this computer's ADB
key (`~\.android\adbkey.pub`; `--key` names another), so that the new
system trusts this computer from its first boot:

```powershell
python tools\install.py userdata --host BUILD_HOST --images $images --size 0xSIZE
```

**Back up this computer's ADB key first**: `~\.android\adbkey` and
`adbkey.pub`, privately. The new `userdata` trusts only that key. The glass
has no touch and shows no "Allow USB debugging?" dialog, so another
computer, or this one with a new key, stays `unauthorized` with nothing to
approve it on.

Use the size exactly as the plan printed it, with `0x`. On the build host
it finds the image folder holding this `system.img` (by its sha256, hashed
again) and labels the new file system with the `file_contexts` that `build`
left beside it. Holding the build's lock, it runs `silvering/userdata.sh`
from a new work tree of this computer's commit (the build host's checkout
must hold that commit), which checks the new file system before hashing
it. It fetches `userdata.img` and its sha256 into `$images` only after
checking them here: the sha256 the build host printed, a whole ext4 file
system exactly the size the partition takes less its 16 KiB encryption
footer, and in it exactly what `userdata.sh` writes: this computer's key
and the USB setting, with the owners, modes and SELinux labels the board's
`init.rc` and `file_contexts` give them. The build host's copy is
removed. **Expected:** exit 0 and `Made userdata.img`. Exit 1: run it
again. Exit 3: **Stop** and read why; an image folder without
`file_contexts` (built before the installer's `build` stage) needs
`build --approved` again (stage 6).

Then plan again:

```powershell
python tools\install.py plan --images $images --serial $serial
```

**Expected:** exit 0, `ready`, and the two writes it allows: `system`, then
`userdata`.

## 10. Write

```powershell
python tools\install.py flash --images $images --serial $serial
```

It runs the plan again and goes on only if it answers `ready` with this unit
the only one fastboot lists. It shows the two writes with each image's
sha256, then, without asking, writes `system`, then `userdata`, from
private copies of the checked images, and restarts the unit once both are
written. Ctrl-C stops it before its next step, never during a write.

| Exit | What it means | What to do |
|---|---|---|
| 0 | Both written; the unit is restarting. | Stage 11. |
| 1 | Nothing was sent: the unit's journal could not be used, or another run holds the unit. | Read the message and run it again. |
| 3 | Nothing was written, and no earlier attempt left a write unfinished. | Do what it says. If the bootloader refused the write, the unit is unchanged: `fastboot -s $serial reboot` and **Stop**. If it names another cause (another fastboot program still running, a cable or transfer that failed), deal with that and run it again; do not restart the unit for it. |
| 6 | A partition may hold part of an image, or only `system` is written. | Keep the unit in fastboot, do not power it off, and run `flash` again: it writes `system`, then `userdata`. |
| 7 | Both written, but the restart was not seen. | Check the cable, `fastboot devices` and `adb devices` before any power action. |
| 8 | Written and restarting, but the journal could not be completed. | Stage 11; keep the message. |

Every command and answer goes to the unit's journal on this computer,
`~\.mirror-install\flash-<hash of the serial>.jsonl`. Each run reads it
first, so its advice accounts for what earlier runs left on the unit. Run
every attempt on a unit from the same Windows account.

## 11. First boot: check what was written

```powershell
adb devices
adb -s $serial wait-for-device
adb -s $serial get-state
```

`adb devices` may list nothing for a minute while the unit starts; run it
again until the unit appears. If it lists the unit as `unauthorized`, do not
wait for it (`wait-for-device` waits forever for an unauthorized unit; press
Ctrl-C if it hangs): this is not the computer, or the key, that stage 9
built `userdata` with (see stage 9). `get-state` must answer `device`, not
`unauthorized`. Save this boot's logs
at once, before waiting for anything and before any restart: they describe
only this boot. Each attempt gets a folder of its own, outside the images
folder, so a later boot never replaces them; they may name the unit, so
keep them private:

```powershell
$logs = "$env:USERPROFILE\mirror-boot-logs\$(Get-Date -Format yyyyMMdd-HHmmss)"
New-Item -ItemType Directory $logs | Out-Null
adb -s $serial logcat -b all -d > "$logs\logcat.txt"
adb -s $serial shell dmesg > "$logs\dmesg.txt"
```

Then wait until `sys.boot_completed` is `1` and `pm path` names the
supervisor (if the boot never completes, see
[If it does not start](#if-it-does-not-start)):

```powershell
adb -s $serial shell getprop sys.boot_completed
adb -s $serial shell pm path dev.mirror.repurpose.updater
```

Then, before anything else:

```powershell
python tools\install.py verify --images $images --serial $serial
```

It compares the unit's `/system` with `system.img` entry by entry (type,
mode, owner, size, link target, SELinux label, and each file's hash, made on
the unit) and only reads.

| Exit | What it means | What to do |
|---|---|---|
| 5 | No difference, but what it lists was not compared. | The best answer today: the factory policy keeps some files from adb's shell, and no tool on the unit prints file capabilities. Go on only if all of its advice holds: the listed entries are such files (daemons such as `wpa_supplicant`, folders such as `lost+found`) and nothing Mirror Home or the supervisor needs, the limits it lists are acceptable, and no ext4 error was logged for `/system` before the check. If it reports a kernel error it cannot place, run it again first (and write nothing on that alone). Read a long list in full with `--json`. |
| 3 | `/system` differs from `system.img` in two readings. | **Stop**, and do what it advises. It advises writing again (`adb -s $serial reboot bootloader`, then stage 10 with the same folder, then this stage) only when the difference is established and the journal records this folder as the last installation. |
| 4 | Nothing was compared: no unit runs Android with ADB authorized. | Check the cable and `adb devices`. |
| 1 | Nothing concluded. | Run it again. |
| 0 | Every entry is as written. | Not reached today: no tool on the unit prints file capabilities, so 5 is the best answer. |

## 12. Device owner, pairing, Wi-Fi and OTA

Make the supervisor the device owner, and give Mirror Home the one
permission its Wi-Fi setup needs (an app built into `/system` gets no
permission at install):

```powershell
python tools\install.py owner --serial $serial
```

It reads the unit first and sends only what is still to do:
`dpm set-device-owner dev.mirror.repurpose.updater/.OtaDeviceAdminReceiver`,
then `pm grant dev.mirror.repurpose android.permission.ACCESS_FINE_LOCATION`.
Each counts only once `dumpsys` on the unit shows it done. `--check` only
reads and says what is left.

| Exit | What it means | What to do |
|---|---|---|
| 0 | Both are in place, read back from the unit. | Go on. |
| 3 | Android refused the device owner, names another owner, lacks one of the apps, or kept the permission back. | **Stop**, and keep the output. Do not reset anything, clear setup or remove accounts to force it. |
| 4 | No unit runs Android with ADB authorized (or, with `--check`, something is still to do). | Check the cable; without `--check`, run it again. |
| 1 | An answer could not be read. | Run it again: it sends nothing already done. |

Then pair the installer, put the Mirror on Wi-Fi and set up OTA updates, in a
terminal (it asks for the code and the password):

```powershell
python tools\install.py pair --serial $serial --ssid "NETWORK NAME"
```

It runs only on Silvering built for this board. Through the USB cable it
pairs this computer with the six-digit code you read off the glass (the
pairing from stage 1 lived in the factory `userdata`, which stage 10
replaced), then gives Mirror Home the network and asks for its WPA password
(never shown or saved here). Once the Mirror has a Wi-Fi address, Mirror
Home must answer there from the same boot ADB reads. Then it sets up OTA
updates with `.secrets\mirror-ota-bootstrap.txt` (the secret your image's
supervisor was built with; stage 5), and the supervisor must answer its
signed status over Wi-Fi as device owner, on firmware it supports. Last it
prints the Mirror's address and a code for your browser: open
`http://MIRROR_IP:8787/` on the same network and enter it.

It saves `.secrets\mirror-background-video.json` and `.secrets\mirror-ota.json`;
an earlier copy the Mirror no longer accepts is kept beside each as
`*.replaced-DATE`. Each step runs only when a reading shows it still to do,
so running it again is safe; `--check` only reads.

| Exit | What it means | What to do |
|---|---|---|
| 0 | Paired, on Wi-Fi, OTA answering over Wi-Fi, each read back. | Open the browser code it printed, then stage 13. |
| 3 | Not Silvering, no room for another paired device, the Wi-Fi address answers as another unit, or the supervisor refused the secret, holds a token this computer lacks or does not answer as it should. | **Stop** and do what it says. Never reset the unit to force it. |
| 4 | No unit over USB, a wrong or missing code, no Wi-Fi address yet (check the password), or this computer cannot reach that address. | Do what it names and run it again. |
| 5 | Done at `--address` (a unit on Ethernet): Wi-Fi was not checked. | Go on only if the unit is meant to be on Ethernet. |
| 1 | An answer could not be read. | Run it again: it repeats nothing done. |

## 13. Checks before the cable comes out

With the cable still in, start a film (**Display > Background videos >
Upload MP4**) and run:

```powershell
python tools\install.py final --mirror .secrets\mirror-background-video.json --serial $serial
```

It only reads. It asks you to power the unit off at the wall and on again,
and waits up to ten minutes for a new boot. Within five minutes after that,
ADB must answer with the boot completed, and Mirror Home must answer the
paired client over Wi-Fi from that same boot, as the HOME app and in front,
with Wi-Fi connected. The OTA supervisor must answer its signed status over
Wi-Fi (`.secrets\mirror-ota.json`, at the paired client's address) as device
owner, on firmware it supports, with no failed update, naming the same
Mirror Home and fingerprint. It cannot tell a power cycle from a restart:
power it off at the wall, not from ADB.

Then it waits up to three minutes for the film (wake the display if it is
dark) and reads every thermal zone every ten seconds for ten minutes, checking
the film every minute. A zone reports degrees or thousandths of a degree. It
stops at once if any zone passes 90 °C, or if a reading cannot be taken twice
running (each has eight seconds): **power the unit off then.**

| Exit | What it means | What to do |
|---|---|---|
| 0 | Every check passed. | Go on with the checks by hand below. |
| 3 | A check failed (each is listed), or the heat stopped it. | For heat, power the unit off now. Otherwise keep the cable in and this output: Wi-Fi, pairing and OTA are stage 12. |
| 4 | Something was not checked: no new boot within ten minutes, no film, or no unit over USB. | Do what it names and run it again (`--no-restart` keeps the boot as it is, but then the cold boot stays unchecked). |
| 5 | Heat watched without a film (`--no-film`), or the film played less than half of some minute of the watch. | Run it again with a film playing and the display awake. |
| 1 | The unit's boot could not be read before the restart. | Check the cable and run it again. |

By hand, from the paired browser:

- **Sound.** Set **Home > Volume** to 2 and choose **Settings > Sound >
  Play**: two soft notes. The speakers are loud, so begin low.
- **Sleep and wake.** Without a camera daemon (stage 6), as in
  any public Silvering image, motion sleep cannot see anyone: leave it off,
  and the display follows its awake schedule.
- **An OTA update and a rollback**: build Mirror Home with a higher version
  code and `.\tools\ota.ps1 push` it, then push a
  [failure-injection build](ota-updates.md#failure-injection-build) and see
  the supervisor restore the release before it.

Keep stage 11's boot logs with what you saw if anything misbehaves.

### Private Wi-Fi debugging

Optional and **off by default**. This needs a Silvering build with
`SilveringDebug` and `silvering-session` in `/system`; it cannot be installed
on factory firmware by updating Mirror Home. Enrollment lasts across boots,
not the session. It gives one trusted computer Android shell access, including
reading logs, transferring files and installing apps. It does not give root,
bootloader access, JDWP, or the ability to recover a unit that cannot boot or
join Wi-Fi. It does not use `adb tcpip` or change USB debugging.

1. Finish the USB checks above. Use the **same computer and OS account** you
   plan to debug from (you can remote into it later). It needs Python 3.11+,
   current platform-tools, and OpenSSL for enrollment (Git for Windows includes
   it). Android must already trust this computer's `~/.android/adbkey.pub` as
   a saved user key, not a one-time approval. Connect only this Mirror.
2. With the owner's consent, enroll over USB. Replace `DEVICE_SERIAL` with
   the USB serial from `adb devices -l` and `MIRROR_IP` with the unit's
   current private Wi-Fi IPv4 address:

   ```powershell
   python tools\wifi_adb.py enroll --serial DEVICE_SERIAL
   python tools\wifi_adb.py connect MIRROR_IP
   ```

3. Keep `connect` running. In a second terminal use the printed
   `adb -s 127.0.0.1:PORT shell` command. Check `id` (shell, not root),
   `getenforce` (Enforcing) and `getprop ro.build.fingerprint` (your build).
   Exit the shell and press Ctrl-C in the first terminal. The unit caps each
   session at 15 minutes; request less with `--seconds 60`. One session at a
   time. Closing the connection does not undo commands already run.
4. **Prove it before leaving.** Power off, disconnect USB and power on. Wait
   for Android and Wi-Fi. Run only `connect` again; check the same build, a
   fresh boot (`cat /proc/sys/kernel/random/boot_id`), and access to logs.
   Check that raw port 5555 is closed (`Test-NetConnection MIRROR_IP -Port
   5555` on Windows should report `TcpTestSucceeded: False`). If any check
   fails, keep USB available. Do not fall back to exposing raw ADB.

While enrolled, a separate system app accepts mutual TLS on the private
Wi-Fi address, TCP 8792. Only after authentication does it start a shell-UID
CAF ADB worker with a private socket pair. Android must still have debugging
enabled and trust the enrolled ADB key, and the host must prove possession
of that key. Home, the browser, MCP and the updater cannot open a session.
The PC listens on loopback only; other users of the same computer can use
its ADB server during a session. Use a trusted LAN and computer, **never
port-forward** this service, and keep `~/.android/silvering-wifi` and your
ADB key private and backed up. A DHCP address change needs only the new IP.

To revoke from an open Wi-Fi shell use
`content call --uri content://dev.mirror.silvering.debug --method revoke`.
The connection may close before the reply. Verify a new session is refused.
Or use `python tools\wifi_adb.py revoke --serial DEVICE_SERIAL` over USB.
To change computers or replace a lost key, revoke and enroll over USB again.
After a wipe or revocation move the old `silvering-wifi` folder aside; never
accept a changed device certificate over the network. If Android cannot read
its saved keys, or the build lacks this component, access fails closed.

### Wireless `system.img` updates (opt-in)

Optional and **off by default** (`SILVERING_ENABLE_ROOT=0`). If you build
Silvering with `SILVERING_ENABLE_ROOT=1` (see
[silvering/README.md](../silvering/README.md#opt-in-persistent-root-silvering_enable_root1)),
the image includes the opt-in GPL-2.0 kernel module
(`/system/lib/modules/adsprpc.ko`) and `/system/bin/silvering-ota-apply`,
compiled with your build host's `releasekey` RSA-2048 public key embedded.
`/system` stays mounted read-only, and no raw `:5555` TCP ADB or command dropbox
is opened. `su` gives full root in the private Wi-Fi session, so whoever holds
this computer's Wi-Fi debugging keys can change anything on the unit.

Enroll private Wi-Fi debugging. If the unit runs an earlier opt-in image without
`/system/bin/silvering-sessiond`, make the staging folder once over USB:

```powershell
python tools\wifi_ota.py prepare --serial DEVICE_SERIAL
```

After that, `system.img` updates need no USB cable:

```powershell
python tools\wifi_ota.py push --ip MIRROR_IP --image system.img --unit-json unit.json --keys-dir PATH_TO_KEYS --reboot
python tools\wifi_ota.py status --ip MIRROR_IP
```

`silvering-ota-apply` verifies the RSA-2048 PKCS#1 v1.5 SHA-256 signature,
running kernel release, and sparse image SHA-256 before touching the `system`
partition, re-execs from `/dev` RAM, unmounts `/system`, zero-fills
`DONT_CARE` chunks, verifies the full readback SHA-256, cleans up, and
reboots. **Keep the power on while an update installs:** losing it during the
about two minutes of writing can leave the unit unable to start until you flash
it over USB. **Single-slot limitation:** healthy future OS updates need no USB
cable, but a broken OS image that prevents boot or Wi-Fi still requires USB
`fastboot flash system` recovery ([If it does not start](#if-it-does-not-start)).
Proven on the project's unit on 2026-12-21, where an update takes about seven
minutes, most of it with the display off or on the boot logo.

## 14. Set the Mirror up again

Stage 10 replaced `userdata`, so nothing you set on the factory Android is
left. From the paired browser, set again: the time zone (**Settings >
Clock**), the weather place, films and the film schedule, photos, the board,
the Mirror's name, and the layout.

Voice takes four steps ([Voice commands](voice.md#setting-it-up)):

1. The speech model: `.\tools\voice.ps1 install-model`.
2. The microphone. Mirror Home in `/system` gets no runtime permission at
   install (stage 12), so grant it through the OTA supervisor:
   `.\tools\ota.ps1 grant-permission microphone --confirm`.
3. For more than the fixed commands, the assistant's companion
   ([The assistant](assistant.md#setting-it-up)).
4. The switch: `.\tools\voice.ps1 on`.

## If it does not start

`aboot` is untouched, so fastboot is still there: hold VOL- while powering
on, then `fastboot -s $serial getvar all`, and write a corrected `system`
(or a fresh `userdata`) with stages 9 to 11. If ADB comes up but the boot
never completes, first save its logs as stage 11 does (a new folder), then
run stage 11's `verify`: a `system` that differs from its image is the first
thing to rule out. Restart the unit only after both. Never write `boot`: the locked
bootloader starts only a boot image signed for the board, which this project
neither has nor hosts, and an owner who overwrote it has reported a unit that
stays in fastboot.

## What the installer does not do yet

This guide is a draft of the M5 installer's guide. Today these steps are by
hand, and the installer will take them over:

- `plan` and `flash` check the image's profile and that the unit was seen
  running its kernel (stage 8); nothing yet checks that the image was built
  from this unit's own files.
- Preparing the build host (stage 5) is commands you run yourself.
- Stage 13's sound, sleep and wake, and OTA update with a rollback.
