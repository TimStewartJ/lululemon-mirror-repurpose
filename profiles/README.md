# Board profiles

**Silvering** is the project's rebuilt Android 6.0.1, with Mirror Home
built in. The project's own unit (`msm8916-g52cbf28`) was first flashed on
2026-12-11 (that image reset into download mode in a loop, fixed by
[#38](https://github.com/TimStewartJ/lululemon-mirror-repurpose/pull/38) and
[#39](https://github.com/TimStewartJ/lululemon-mirror-repurpose/pull/39)) and
has run it stably since 2026-12-14; that profile has an accepted image
([guide](../docs/getting-started-silvering.md)). It writes only
`system` and `userdata` and keeps the board's signed boot image and kernel.

A MIRROR keeps its own signed boot image and kernel whatever runs above them,
so anything installed in place of the factory Android must fit that kernel.
Each file in `boards/` describes one known combination of board and factory
kernel; Silvering images will be built for exactly one profile.

- `schema/board-profile.schema.json`: what a profile holds.
- `schema/device-report.schema.json`: what `tools/identify.py` writes about a unit.
- `boards/*.json`: the known combinations, named after the platform and the
  kernel's build hash.

## Evidence

`evidence` says how a profile is known:

- `observed`: seen on a unit this project works with.
- `reported`: read from an owner's report (linked in `sources`) and not seen
  here.

`install` records the Silvering image accepted for the profile, or is `null`
while there is none:

- `acceptedOn` and `firstFlash`: the day the image was accepted and the day
  of the profile's first flash.
- `recipe`: the whole hash of the earliest commit in main's history whose
  `silvering/` recipe built an image proven on such a unit. An image's build
  number (`ro.build.version.incremental`, the end of its fingerprint) begins
  with the commit that built it. Later commits of main are the current
  recipe: build from `recipe` or a later commit of main.
- `evidence`: what was shown on such a unit, one short statement or link
  each.
- `notProven`: what has not been shown on such a unit yet (empty once
  nothing is outstanding).
- `knownIssues`: what is known to be wrong with the image on such a unit
  (empty when nothing is).

The schema refuses any other field, a missing one, or a shortened commit; a
test refuses an accepted image on a `reported` profile or one without
`match.moduleMachine`.

### From report to accepted image

1. **Reported.** An owner opens a
   [board report](https://github.com/TimStewartJ/lululemon-mirror-repurpose/issues/new?template=board-report.yml)
   with what `tools/identify.py` wrote; a pull request adds the profile with
   `evidence` `reported`, the report in `sources`, and `install` `null`. The
   installer writes nothing for it.
2. **Observed.** The project reads such a unit itself, with the owner in the
   board report's issue: `tools/identify.py` over ADB names the kernel, and
   the ELF header of the unit's own `/system/lib/modules/wlan.ko` gives
   `match.moduleMachine` (`aarch64` or `arm`). A pull request sets
   `evidence` to `observed`, adds `match.moduleMachine`, and says where it
   was read in `sources`. `install` stays `null`.
3. **First flash.** An image built for the profile is written once, by the
   owner's go-ahead, with `--first-flash <profile>` on `plan` and `flash`
   ([FIRST-FLASH.md](../silvering/FIRST-FLASH.md)). Only an `observed`
   profile without an accepted image takes the flag.
4. **Accepted.** Once an image passes the first flash's checks on the unit,
   a pull request fills in `install`. A first flash that fails is fixed in
   the recipe and repeated with the flag, as `msm8916-g52cbf28`'s was
   (first flash 2026-12-11, stable from recipe `150a7fe` on 2026-12-14). From then on `plan` and `flash` write images
   for the profile without the flag, refuse the flag for it, and
   `tools/identify.py` reports `Silvering can be installed: yes`.

Today `msm8916-g52cbf28`, the project's own unit, is the one profile with an
accepted image. Every other profile is `reported`: no image is written for
those until they are observed and have had a first flash.

`tools/install.py plan` and `flash` hold every image to this. They read the
kernel an image was made for from the vermagic of its Wi-Fi module
(`/system/lib/modules/wlan.ko`) and refuse it unless that kernel is an
`observed` profile's with an accepted image, and the module is built for the
machine the profile names in `match.moduleMachine` (`aarch64` or `arm`, from
the ELF header of the unit's own `wlan.ko`; a profile without it gets no
image). The one exception is that profile's first flash, which must be named
with `--first-flash <profile>` (the maintainer's runbook,
[FIRST-FLASH.md](../silvering/FIRST-FLASH.md)). They do not check which
recipe commit an image was built from.

## Identify a unit

```powershell
python tools\identify.py --board-label RevP21 --output build\identify\report.json
```

`--board-label` is optional. **Only `msm8916-g52cbf28` has an accepted
image today, so only a unit matching it reports `Silvering can be installed:
yes`; for any other unit the report's value is identification and a board
report.**

It reads the unit over ADB (or, in fastboot, what the bootloader answers to
`getvar all`) and changes nothing: no reboot, write, install or
authorization. A unit with Mirror Home on Wi-Fi can be read without USB:
`python tools\identify.py --mirror .secrets\mirror-background-video.json`
(any JSON file with `host`, `port` and a paired client's `token`). The board label is printed on the board and cannot be read by
software, so give it if you know it. The report names the profile the unit
matches by its kernel release, and holds no serial number, network name, key
or account, so it can be attached to an issue.

A unit whose kernel is in no profile, whose ADB is unauthorized, or that is
only in fastboot gets a report all the same: open a
[board report](https://github.com/TimStewartJ/lululemon-mirror-repurpose/issues/new?template=board-report.yml)
with it to add the combination. Devices that ADB lists as offline are passed
over; with more than one usable unit connected, choose one with `--serial`.

### From a program

`--json` prints only JSON on standard output, and no summary: the report
(`mirror-device-report/1`, schema above), or on failure
`{"schema": "mirror-identify-error/1", "exitCode": N, "error": "..."}`. Exit
codes: 0 a report was written (also when no unit was found: `state` is
`none`), 1 the unit could not be read, 2 neither adb nor fastboot is
installed. Read `match.installable` for whether Silvering can be installed,
and `match.notes` for what to tell the owner.

## Adding a profile

Copy an existing file, name it `msm8916-<kernel build hash>.json`, set
`evidence` to `reported` with the link to the report, and run
`python -m unittest tools.tests.test_identify`, which checks every profile
against its schema and that no two claim the same kernel.
