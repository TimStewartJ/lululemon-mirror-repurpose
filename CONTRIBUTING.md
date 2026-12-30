# Contributing

## Principles

This is a small hobby project, and imperfect contributions are welcome.

- Say what you tested and on what. If you could not test on a Mirror, say so
  and send it anyway.
- Small pull requests get answered soonest.
- Keep Android 6 (API 23) working.
- Keep a way back for anything that changes the system.
- Keep secrets, serial numbers, firmware and vendor files out of git.

## Reporting a board

A unit that does not match a known profile is still useful to us. With it on
USB, run:

```powershell
python tools/identify.py --board-label YOUR_LABEL --output report.json
```

It reads the unit and changes nothing. Open a
[board report](https://github.com/TimStewartJ/lululemon-mirror-repurpose/issues/new?template=board-report.yml)
and paste `report.json`; it holds no serial number, network name, key or
account. To add the combination yourself, follow
[Adding a profile](profiles/README.md#adding-a-profile).

Agents working in this repository: start with [AGENTS.md](AGENTS.md).

## Validation

CI runs the complete gate on every pull request, so running it yourself first is
optional:

```powershell
python tools/check.py
```

GitHub CI runs this same gate. SDK setup requests `platform-tools`, then
explicitly installs Android SDK Platform 35 and Build Tools 35.0.0. The legacy
SDK `tools` package is not needed and must not be part of the bootstrap request.
CI runs once per push to a pull request, and again on `main`. A job that
fails with `Received status code 429 from server: Too Many Requests` was
turned away by Maven Central, not failed by the change: run the failed jobs
again with `gh run rerun RUN_ID --failed`.
Optional artwork tests skip when their Python or GPU dependencies are absent;
validate renderer changes locally with those dependencies installed. The
tests of the character preview (`tools/mascots.py`) skip without Pillow, which
CI does not install; run them locally after changing a character or the
preview.

Changes to the dashboard, the control API or app start-up should also pass the
[Android 6 emulator suite](docs/validation.md), which runs the real app in the
Mirror's WebView generation. It needs the Android Emulator and one system
image, and CI runs it as a second job:

```powershell
python tools/validate.py emulator
python tools/check.py --emulator    # the gate and the suite together
```

Dashboard scripts (`mirror.js`, `custom.js`, `offline.js`) run in Chromium 44:
no arrow functions, `let`, `const` or `Object.assign`. The suite fails on any
script error the glass logs. When a change adds behaviour the suite could
observe, add a check for it to `tools/validate.py` and to the table in the
guide.

For a focused loop:

```powershell
.\gradlew.bat :android:mirror-home:testDebugUnitTest :android:mirror-home:assembleDebug
.\gradlew.bat :android:ota-updater:testDebugUnitTest :android:ota-updater:lintDebug
python -m unittest discover -s tools\tests
```

If you tried a change on a Mirror, these help whoever reads it:

1. the exact device profile used,
2. the pre-change state,
3. the command or UI path exercised,
4. the observed result, and
5. the verified rollback.

Mirror Home release version codes must increase for OTA. A build without
version properties takes the last release's (2.2.0, code 76), below what
units run, so the supervisor refuses it as a downgrade. Build anything meant
for a unit with a higher code, quoting the dotted value in PowerShell:

```powershell
.\gradlew.bat :android:mirror-home:assembleRelease '-PmirrorHomeVersionCode=CODE' '-PmirrorHomeVersionName=X.Y.Z'
```

Test-only `mirrorOtaHealthFailureTest` artifacts must use a unique version
code, remain outside source control, and be followed by a verified automatic
rollback.

Before a release, refresh the bundled time-zone table from the newest IANA
data. `--check` instead lists zones whose rules changed since it was written:

```powershell
python -m pip install --upgrade tzdata
python tools/zone_offsets.py
```

The `tzdata` package can trail a new IANA release by some days. Compare the
release that `--check` names with <https://data.iana.org/time-zones/tzdb/version>;
if IANA is ahead, `python -m pip install git+https://github.com/python/tzdata`
installs the same package from its repository, which is updated first.

## Releasing

Releases follow the checklist in [Releasing the platform](docs/releasing.md).

## Commit scope

Use focused commits for independently reviewable behavior: device tooling,
privileged helper, dashboard/control plane, provisioning, or streaming.
