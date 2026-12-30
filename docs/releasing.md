# Releasing the platform

A platform release is a tag of this repository (the Silvering recipe, the
installer, the tools and the guides) with a signed Mirror Home APK, its
checksums, release notes and the evidence behind them. Each owner builds
their own image from their own unit's files, so a release carries no image.
Mirror Home-only releases (`v2.1.0`, `v2.2.0`) follow the same steps without
the Silvering install.

Work through the list in order, and copy it into the release pull request
so that each box is ticked there.

## Names

- Platform releases are tagged `silvering-vX.Y.Z` and titled
  `Silvering X.Y.Z`, versioned on their own from `silvering-v1.0.0`.
- `vX.Y.Z` stays for Mirror Home-only releases. A platform release does not
  also get a `v` tag; its notes name the Mirror Home and supervisor versions
  it carries.

## 1. Before the release

- [ ] CI is green on the `main` commit to be released, both `validate` and
  `emulator`.
- [ ] `## Unreleased` in [CHANGELOG.md](../CHANGELOG.md) lists every change
  since the last release.
- [ ] The bundled time-zone table is refreshed from the newest IANA data
  ([Contributing](../CONTRIBUTING.md#validation)).
- [ ] Hardware evidence from the release candidate, on a unit whose
  [profile](../profiles/README.md) is accepted, recorded with the date, the
  profile and the commit:
  - [ ] a fresh install by [Getting started with Silvering](getting-started-silvering.md),
    stages 1 to 13, as written (a step that had to differ is a guide fix);
  - [ ] `install.py pair` exit 0: pairing, Wi-Fi and OTA set up;
  - [ ] `install.py final` exit 0: cold boot from the wall, Mirror Home in
    front on Wi-Fi, the supervisor answering, and the ten-minute heat watch
    with a film playing;
  - [ ] an OTA update to the release's Mirror Home with `.\tools\ota.ps1 push`;
  - [ ] an OTA rollback, every release: push a signed
    [failure-injection build](ota-updates.md#failure-injection-build) with a
    code above the release's (`.\tools\ota.ps1 push`). `push` exits 1 and the
    same transaction ends in state `rolled_back`, with the release's Mirror
    Home running again;
  - [ ] `.\tools\validate.ps1 mirror --exercise` passes afterwards;
  - [ ] if the release ships it, [private Wi-Fi debugging](getting-started-silvering.md#private-wi-fi-debugging):
    `wifi_adb.py enroll`, `connect` after a cold boot without USB, and
    `revoke`.
- [ ] Every Stop the install met is fixed or written up as a known
  limitation.

Evidence holds no serial number, Wi-Fi name, address, token or unit file.

## 2. Versions

A unit refuses an OTA update whose version code is not higher than the one it
runs, and a source build without version properties is the last release
(Mirror Home 2.2.0, code 76), below what units run.

- [ ] Read what the units run: `versionCode` and `appVersion` of
  `GET /api/v1/health` (or `.\tools\validate.ps1 mirror`), and the
  supervisor's version from `.\tools\ota.ps1 status`. On 2026-12-15 the
  project's unit ran Mirror Home 2.3.0-dev.34 (code 110) and supervisor
  1.4.1 (code 7).
- [ ] Mirror Home: a code above every unit's and a plain `X.Y.Z` name (no
  `-dev`). In the release commit, make them the defaults in
  `android/mirror-home/build.gradle`.
- [ ] Supervisor: if it changed since the last release, raise `versionCode`
  and `versionName` in `android/ota-updater/build.gradle`; never below what
  units run.
- [ ] The release commit also renames `## Unreleased` to
  `## Silvering X.Y.Z - YYYY-MM-DD` with the two versions in its first line,
  and updates version references in the guides.
- [ ] That commit is merged by pull request and CI is green on it.

## 3. Build and check the signed APKs

From a clean checkout of the release commit, with the private release key in
`keystore.properties` (the key the units' Mirror Home and supervisor are
signed with; never a new one):

```powershell
python tools\check.py
.\gradlew.bat :android:mirror-home:assembleRelease `
  '-PmirrorHomeVersionCode=CODE' '-PmirrorHomeVersionName=X.Y.Z' `
  '-PmirrorOtaHealthFailureTest=false' '-PmirrorBackgroundVideoBootstrapTokenSha256='
.\tools\ota.ps1 build-supervisor
```

Run `check.py` first: it leaves a release build of each app with the default
version and a placeholder setup secret. Quote the dotted `-P` values in
PowerShell.

Copy the release APK out of Gradle's output at once; a failure-injection
build writes the same file:

```powershell
New-Item -ItemType Directory -Force build\release
Copy-Item android\mirror-home\build\outputs\apk\release\mirror-home-release.apk build\release\mirror-home-X.Y.Z.apk
```

Every check below and every upload uses `build\release\mirror-home-X.Y.Z.apk`
(`MIRROR_HOME.apk` below), never Gradle's output.

- [ ] `aapt dump badging` (Build Tools 35.0.0) shows the chosen
  `versionCode` and `versionName` for both APKs.
- [ ] `apksigner verify --min-sdk-version 23 --print-certs` passes for both,
  with one certificate, the same as the previous release's and the units'
  (v2.2.0:
  `9eaa9bbf59266f5e970502ffa4cf77fd22b936dc4c5c8a1d8fe790568c87ffa7`).
- [ ] `python tools\dex_guard.py MIRROR_HOME.apk` passes.
- [ ] The signed-build suite and an update rehearsal from the previous
  release ([Validation](validation.md#running-it)):

  ```powershell
  .\tools\validate.ps1 emulator --apk MIRROR_HOME.apk --supervisor-apk SUPERVISOR.apk
  .\tools\validate.ps1 emulator --upgrade-from PREVIOUS.apk --apk MIRROR_HOME.apk
  ```

- [ ] This exact Mirror Home APK is the one pushed in the hardware evidence,
  or is pushed now and passes `.\tools\validate.ps1 mirror`.

## 4. What is published

| Published | Left out |
|---|---|
| The tag | Images (`system.img`, `userdata.img`): they hold one unit's own files and Qualcomm's |
| `mirror-home-X.Y.Z.apk` | The unit's copies, their `SHA256SUMS`, logs and journals |
| `SHA256SUMS.txt` for the attached files | Qualcomm or other vendor files, factory APKs, firmware |
| Release notes with the evidence | Keys, `keystore.properties`, `.secrets\`, the build host's keys |
| `LICENSE.txt`, `NOTICE.txt`, `THIRD-PARTY-NOTICES.txt`, `NanoHTTPD-LICENSE.txt` and `build-provenance.json`, as with v2.2.0 | The supervisor APK: it carries the hash of its builder's setup secret, so no other owner could set it up; owners build their own |
| | Failure-injection or debug builds |

The notice files are not in the tree. Start from v2.2.0's and bring
`THIRD-PARTY-NOTICES.txt` up to date with every library Mirror Home now
bundles (the `implementation` lines of `android/mirror-home/build.gradle`);
`build-provenance.json` records the release commit, versions, tool versions
and the APK's SHA-256 and certificate. Rewrite every field of it, including
`verification` and `limitations`: none of v2.2.0's claims carry over.

```powershell
gh release download v2.2.0 --dir build\release --pattern '*.txt' --pattern build-provenance.json
Remove-Item build\release\SHA256SUMS.txt
Copy-Item LICENSE build\release\LICENSE.txt; Copy-Item NOTICE build\release\NOTICE.txt
# Edit THIRD-PARTY-NOTICES.txt and rewrite build-provenance.json for this release, then:
aapt dump badging build\release\mirror-home-X.Y.Z.apk | Select-String "versionCode='CODE' versionName='X.Y.Z'"
Get-ChildItem build\release\* -File -Exclude SHA256SUMS.txt,NOTES.md | ForEach-Object {
  "$((Get-FileHash $_.FullName -Algorithm SHA256).Hash.ToLower())  $($_.Name)" } |
  Set-Content -Encoding ascii build\release\SHA256SUMS.txt
```

- [ ] `aapt` printed the release's `versionCode` and `versionName` for the
  copy about to be uploaded (no `health-failure-test`); stop otherwise.

The notes follow v2.2.0's: what is new, the release commit and versions,
the supported profiles, how to update, the APK's certificate and SHA-256,
how to build from source, and the evidence with its limits.

## 5. Tag and publish

```powershell
git tag -a silvering-vX.Y.Z RELEASE_COMMIT -m "Silvering X.Y.Z"
git push origin silvering-vX.Y.Z
gh release create silvering-vX.Y.Z --verify-tag --draft --title "Silvering X.Y.Z" `
  --notes-file build\release\NOTES.md `
  build\release\mirror-home-X.Y.Z.apk build\release\SHA256SUMS.txt build\release\LICENSE.txt `
  build\release\NOTICE.txt build\release\THIRD-PARTY-NOTICES.txt build\release\NanoHTTPD-LICENSE.txt `
  build\release\build-provenance.json
gh release view silvering-vX.Y.Z
gh release edit silvering-vX.Y.Z --draft=false
```

- [ ] Before publishing the draft, download its APK and check it against
  `SHA256SUMS.txt` and the certificate again.

## 6. After the release

- [ ] Add an empty `## Unreleased` to CHANGELOG.md.
- [ ] Comment with the release link on the issues and pull requests it
  closes or answers, and on board reports for the profiles it covers.
- [ ] Keep the private build record (key backup checked, build host, tool
  versions) with the evidence; it stays private.
