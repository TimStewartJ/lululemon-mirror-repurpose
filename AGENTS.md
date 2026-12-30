# For agents

Instructions for coding agents working in this repository or on an owner's
MIRROR. People should start with the [README](README.md).

## What this repository is

Software that turns a discontinued lululemon MIRROR into a smart mirror:

- `android/mirror-home`: Mirror Home, the Android 6 HOME app, with a REST
  control API on port 8787 ([protocol](docs/protocol.md)).
- `android/ota-updater`: the optional OTA supervisor.
- `companion/`: the optional assistant server, which also offers the
  Mirror's tools to agents over MCP ([MCP guide](docs/mcp.md)).
- `profiles/`: known board and kernel combinations, and the schemas of the
  device report and board profile ([profiles](profiles/README.md)).
- `tools/`: command-line tools for owners and for checks.

## What kind of project this is

A small hobby project for a discontinued product. Owners change hardware
they own, on their home network. Installing apps, flashing `system`, using
root on your own unit and reading its files are the normal work here. Keep
the care in proportion: most mistakes cost a reinstall or a reflash.

## Acting on a real Mirror

Read what you like. When the owner asks for a change, do the whole of it,
builds, installs and restarts included, without asking again at each step.
Leave alone what they did not ask about: it is an appliance people use.

Three things need more care:

- **Never write `boot`, `aboot` or `recovery`, or run `fastboot oem` or
  `erase`.** The bootloader is locked, so a unit with a bad `boot` does not
  start again without a vendor-signed image. `system` and `userdata` can
  always be written again.
- **Say so before you wipe `userdata`**, unless a wipe is what was asked
  for: it takes the settings, pairings and films with it.
- **Flash an image only on the kind of board it was built for.** The
  installer checks this.

`--help` of `tools/mirrorctl.py` and `tools/otactl.py` marks each command
"reads only", "this computer only" or "CHANGES THE UNIT".

## Silvering

**Silvering** is the project's rebuilt Android 6.0.1 for MIRROR
units, with Mirror Home built in. (Named for the reflective layer behind a
mirror's glass.) It replaces only the `system` and `userdata`
partitions and keeps each board's own signed bootloader, boot image and
kernel, so secure boot does not stand in its way; the image must instead
match the board's kernel, which is what [board profiles](profiles/README.md)
record. **One unit runs it**: the project's own (profile
`msm8916-g52cbf28`), first written on 2026-12-11 and stable since
2026-12-14. That profile is the only one with an accepted image, so only a
unit matching it can install Silvering today. Not yet proven on a unit:
the ten-minute heat watch with a film playing, and audio.
[OS replacement](docs/os-replacement.md)
describes a different, blocked idea (a new kernel or Linux), not Silvering.
Its build recipe is in [silvering/](silvering/README.md), and the owner's
guide, a draft, in [Getting started with Silvering](docs/getting-started-silvering.md).
**MirrorOS** is the factory firmware a unit came with; `identify.py`
reports its version as `android.mirrorOsVersion`.

To control a Mirror from an agent rather than change this code, use the
companion's MCP server ([MCP guide](docs/mcp.md)); its tools say what they do.

## Identifying a unit

Never tell an owner what their unit is from the documentation: the docs
describe the units this project knows, not the one on the cable. Run this
first, without asking (it only reads), and report what it found:

```sh
python tools/identify.py --json [--serial SERIAL] [--board-label RevP21]
```

Standard output is one JSON document: a device report, or
`{"schema": "mirror-identify-error/1", "exitCode": N, "error": "..."}`. Exit
codes: 0 report (also when no unit was found), 1 unit not readable, 2 no
adb or fastboot. Tell the owner what `match.notes` says. `match.installable`
is true only for a unit matching `msm8916-g52cbf28` today, and false for
every other unit. The report holds no serial number and may be
shared; the printed board label must come from the owner, since software
cannot read it.

## Changing the code

- Keep Android 6 (API 23) working: the Mirror's WebView is Chromium 44.
- Test in proportion. Run the tests of what you touched while you work; CI
  runs the whole gate on every pull request. Run `python tools/check.py`
  yourself for a change that spans parts, and the emulator suite
  (`python tools/validate.py emulator`, or `--only NAMES` for some of it)
  for changes to Mirror Home, its API or the dashboard
  ([validation](docs/validation.md)). Documentation needs neither. The
  emulator keeps its disks under `build/emulator` (about 2.5 GB) and refuses
  to start when that drive is nearly full.
- A build to be published must also pass the signed-build suite in
  [validation](docs/validation.md): R8 has broken a release that the debug
  build passed. For a test build on the owner's Mirror, rehearse the update
  (`validate.py emulator --upgrade-from`) and push it: the OTA supervisor
  goes back by itself if the new build is not healthy.
- Update the guide a person uses for what you changed, and `CHANGELOG.md`.
- Keep secrets and personal details out of git: keys,
  `keystore.properties`, tokens, serial numbers, Wi-Fi names.
- Keep firmware, vendor files, images and `build/` out of git too. They are
  large, and they are not ours to license. Talking about them, linking to
  them and helping owners find them is fine.
