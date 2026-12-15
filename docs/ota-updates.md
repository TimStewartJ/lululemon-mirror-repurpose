# LAN OTA updates

**Optional:** first complete [Getting started](getting-started.md), including a
release-signed Home, default HOME selection, and a successful reboot/LAN check.
USB Home updates, Wi-Fi setup, and video upload do not require device-owner
enrollment. The supervisor does not select default HOME.

Mirror OTA Supervisor is a small, separate Android device-owner application.
It remains alive while Mirror Home is replaced, so a broken HOME release cannot
remove the update or rollback channel.

```text
otactl on a trusted computer
  | HMAC-SHA256 authenticated HTTP, TCP 8791
  v
Mirror OTA Supervisor (device owner)
  | package/profile/certificate/version/hash validation
  | local known-good APK backup
  v
Android PackageInstaller
  | silent signed install
  v
Mirror Home health check on loopback TCP 8787
```

The supervisor accepts only `dev.mirror.repurpose` APKs signed by the same
release certificate as the supervisor. It also installs only on firmware it
knows: the factory image's exact fingerprint, or, from supervisor 1.4.0,
[Silvering](../silvering/README.md) for the same board
(`mirror/silvering/msm8916_64:6.0.1/MMB29M/<build number>`, user or
userdebug; signed with its build host's keys, `dev-keys`, from 1.4.1). `status` says which with `firmwareSupported`. The Android release
private key never resides on the Mirror.

## One-time provisioning

Provision with physical USB ADB recovery available. Run these PowerShell
commands from the repository root, one stage at a time; stop on any failure.
Replace `DEVICE_SERIAL` with the intended authorized ADB identifier and
`MIRROR_IP` with its actual private LAN IPv4 address. These are placeholders,
not literal values. Do not commit real serials, credentials, or local logs.

1. Verify the device, working LAN connection, and existing release signing
   configuration. The supervisor and Home must use the **same** private key.
   Do not overwrite an existing key, supervisor bootstrap file, or active
   credential. Check for existing device-owner management before attempting
   enrollment:

   ```powershell
   .\tools\mirror.ps1 --serial DEVICE_SERIAL status
   adb -s DEVICE_SERIAL shell dumpsys device_policy
   ```

   **Expected:** profile `ifc6309-mirror-329` and no conflicting owner.
   If already enrolled, use the existing supervisor/credentials or the
   authentication recovery flow below; do not repeat ownership setup.
   On the factory image `status` reports `"firmware": "factory"`. A unit
   already running Silvering reports `"firmware": "silvering"` (any other
   answer, or an error, is a mismatch: stop) and needs nothing flashed: its
   supervisor is in `/system`, so skip steps 2 and 3 and continue with steps
   4 (device owner) and 5 (provision) below, as the first-flash runbook does
   in its "Device owner" and "Pair and Wi-Fi" steps
   ([FIRST-FLASH.md](../silvering/FIRST-FLASH.md)). Provisioning needs the
   bootstrap file the image's supervisor was built with.

2. Build the signed supervisor with an independent bootstrap capability:

   ```powershell
   .\tools\ota.ps1 build-supervisor
   ```

   **Expected:** a JSON result naming the release APK and bootstrap file
   after a successful build. The first build creates
   `.secrets\mirror-ota-bootstrap.txt`; later builds reuse it. Back it up
   privately before installation. Only its hash goes into the build.

3. Install that release APK:

   ```powershell
   adb -s DEVICE_SERIAL install -r `
     .\android\ota-updater\build\outputs\apk\release\ota-updater-release.apk
   ```

   **Expected:** `Success`. Stop for certificate mismatch or installation
   failure; do not uninstall an existing recovery supervisor to work around it.

4. Explicitly enroll the supervisor as device owner:

   ```powershell
   adb -s DEVICE_SERIAL shell dpm set-device-owner `
     dev.mirror.repurpose.updater/.OtaDeviceAdminReceiver
   ```

   **Expected:** Android reports successful device-owner enrollment.
   Android 6's shell path after setup requires a sole primary user with no
   accounts, as enforced in the
   [Android 6.0.1 device-policy source](https://github.com/aosp-mirror/platform_frameworks_base/blob/android-6.0.1_r1/services/devicepolicy/java/com/android/server/devicepolicy/DevicePolicyManagerService.java).
   These conditions are not a guarantee of vendor acceptance. **Stop** if
   rejected; do not clear setup state, remove accounts/users, or factory-reset
   to force enrollment. Continue using USB updates instead.

5. Provision through the tool's temporary ADB forward, then test LAN status:

   ```powershell
   .\tools\ota.ps1 --host MIRROR_IP provision --serial DEVICE_SERIAL
   .\tools\ota.ps1 status
   ```

   **Expected:** `provisioned: true`, a privately saved active credential, and
   an authenticated status response over LAN. The host selects the saved LAN
   destination; bootstrap exchange still occurs through USB loopback. If it
   fails, retain USB and both secrets and investigate; ownership alone does
   not mean LAN updates work.

The build/provision sequence creates two ignored files:

- `.secrets\mirror-ota-bootstrap.txt`: independent one-time/recovery capability
- `.secrets\mirror-ota.json`: active LAN HMAC credential and default host

Back up both files privately and restrict access to your account; Git-ignore
is not an access control. Neither plaintext secret belongs in source control,
an APK, or a URL. After enrollment, verify status again after an intentional
reboot with the factory helper restored. Initial status does not test failed
update rollback; the known-good Home backup is created on the first update.

## Normal update workflow

Increment Mirror Home's `versionCode` and `versionName`, then:

```powershell
.\gradlew.bat :android:mirror-home:assembleRelease
.\tools\ota.ps1 status
.\tools\ota.ps1 push `
  .\android\mirror-home\build\outputs\apk\release\mirror-home-release.apk
```

Use `--host MIRROR_IP` before the command when the Mirror's DHCP address has
changed. A DHCP reservation is recommended.

`push` exits successfully only after the expected Home version serves a healthy
loopback status response. It exits nonzero when installation fails, recovery is
required, or the candidate is automatically rolled back.

`push` judges Mirror Home by its API, which answers whether or not the
dashboard is in front. Android can start the factory launcher while it
replaces Mirror Home, and that launcher's setup screen can end up on top.
Mirror Home 2.2.0 and newer take the display back after about fifteen
seconds; earlier versions stayed covered until Home was started again.
`.\tools\validate.ps1 mirror` says whether the dashboard is in front.

Android may stop the supervisor's process while the update is installed,
because memory is short at that moment: Android 6 compiles the whole app as
it installs it. Mirror Home 2.3.0 and newer are a fifth of the size to
compile, and the supervisor was not stopped in the updates measured since.
When it is, it restarts within seconds and carries on from its saved state.
`push` reports the silence, keeps waiting, and prints each step as the
supervisor reaches it. If it loses contact for good, run `status` to see how
the update ended before pushing anything again.

## Validation and rollback

Before installation the supervisor:

1. authenticates the request with HMAC-SHA256,
2. permanently consumes its monotonic request counter,
3. enforces a 32 MB upload limit and exact Content-Length,
4. verifies the streamed SHA-256,
5. parses the APK and requires the exact Home package,
6. compares the APK certificate with the supervisor release certificate,
7. requires an increasing version code,
8. copies and re-validates the installed Home APK as the known-good release.

After PackageInstaller succeeds, the supervisor starts Mirror Home and requires
both the expected package version and `/api/v1/status` response. A failed health
check triggers an in-place, data-preserving downgrade using Android 6's guarded
rollback install flag.

Manual rollback is:

```powershell
.\tools\ota.ps1 rollback
```

During `recovery_required`, a newer forward-fix APK may still be uploaded, but
the original known-good backup is never replaced.

On [Silvering](getting-started-silvering.md), automatic rollback is proven
on the Android 6 (API 23) emulator and on one unit. On the emulator, after
an unhealthy signed update the supervisor restored the exact previous
Mirror Home, both when that was the Home built into the system and when it
was an updated Home with an older backup, and pairing and settings were
kept across a reboot. On the project's unit (2026-12-15), a
[failure-injection build](#failure-injection-build) pushed over the air was
installed, failed its health check, and was replaced by the known-good
Mirror Home in the same transaction (state `rolled_back`) within about
100 seconds, without a reboot, with pairing and settings intact.

## Authentication recovery

If the active OTA token file is lost but the bootstrap secret remains, reconnect
ADB locally and rotate the token:

```powershell
.\tools\ota.ps1 --host MIRROR_IP recover-token --serial DEVICE_SERIAL
```

The bootstrap secret is accepted only by an ADB-forwarded loopback request. The
new active token is durably saved before confirmation.

To intentionally remove device-owner status:

```powershell
.\tools\ota.ps1 deprovision --serial DEVICE_SERIAL
```

Do not deprovision during an update. Removing the supervisor afterward also
removes unattended OTA capability.

## Runtime permissions without another USB visit

Supervisor 1.2.0 can grant or revoke four runtime permissions for the
same-certificate Mirror Home app: microphone, camera, fine location and
coarse location. It cannot grant permissions to another app, change a
device-wide permission policy, or grant a permission that Home does not
declare.

Upgrade an already provisioned supervisor with its same-certificate release
APK using authorized ADB:

```powershell
.\tools\ota.ps1 build-supervisor
adb -s DEVICE_SERIAL install -r `
  .\android\ota-updater\build\outputs\apk\release\ota-updater-release.apk
.\tools\ota.ps1 status
.\tools\ota.ps1 permissions
```

Do not uninstall, re-enroll device ownership or provision a new token. An
in-place update preserves ownership, the existing LAN credential and the
known-good Home backup. Keep USB available until signed LAN requests work.

For a later feature, first deliver a signed Home OTA update that declares
the required permission. Then grant it:

```powershell
.\tools\ota.ps1 grant-permission microphone --confirm
.\tools\ota.ps1 permissions
```

Names are `microphone`, `camera`, `fine-location` and `coarse-location`.
Revocation uses `revoke-permission NAME --confirm`; it sets Android's
device-owner policy to denied, rather than merely clearing that policy and
leaving access granted. A later explicit grant restores access. Grants are
not performed automatically on installation or at startup.

Both reads and changes use the existing HMAC and replay protection. Changes
also verify the actual JSON body's signed hash, require an explicit
confirmation value, check Home's signing certificate and manifest, reject
an active OTA transaction, and verify Android's resulting grant and policy
state. The response reports all four permissions because Android 6 may
also change related permissions in the same permission group.

Mirror Home 2.2.0 does not declare the microphone permission; requesting its
grant therefore fails clearly. This does not grant access to the separate
voice lab, which still uses its own authorized ADB installation.

## Security boundary

Port `8791` is an update and narrow permission-control endpoint, not a shell:

- no command execution or arbitrary package names,
- no bearer secret transmitted on requests,
- HMAC covers method, path, body hash, counter, and nonce,
- exact counters are deduplicated and old counters are permanently rejected,
- unauthenticated and replayed requests receive HTTP 401,
- transport disclosure cannot alter a signed APK.

HTTP does not provide confidentiality, so keep the Mirror on a trusted LAN and
never forward port `8791` through a router.

The supervisor deliberately cannot update itself over LAN. It is a small,
stable recovery root; changing it requires a same-certificate APK installed
through physical ADB. This prevents a defective supervisor update from removing
the only rollback authority.

## Supervisor health

From version 1.1.0 the supervisor records its own process history, and
`.\tools\ota.ps1 status` includes it under `health`: when the supervisor
started, how its previous run ended (`update`, `reboot`, `crash` or
`killed`), its last uncaught exception with a stack trace, and its memory
and storage. A supervisor that crashes on start can therefore be diagnosed
once it runs again, instead of leaving no trace. Earlier versions report no
`health`; installing 1.1.0 over one needs USB, like any supervisor change.

Mirror Home separately checks that the supervisor accepts connections and
reports that in its own health report as `otaSupervisor`, so a stopped
supervisor is noticed before an update is attempted. See
[Control protocol](protocol.md#health).

A supervisor that stays silent is most often kept from running by the
kernel. On a Mirror that has not been restarted for more than a week, memory
can run so short that the kernel ends every background process seconds after
Android starts it, the supervisor included; updates and rollbacks are then
refused with a connection error. Mirror Home reports this as `restart` in
its status and health report. Switch the Mirror off and on, and the
supervisor answers again.

### Kept running by Mirror Home

From supervisor 1.3.0 and Mirror Home 2.3.0 that no longer happens to the
supervisor. The kernel ends processes in the order of a number that Android
gives each: 0 for what is on the display, 58 for what that needs, 294 for a
background service, more for what is merely kept around. Alone, the
supervisor is a background service. Mirror Home, which is on the display,
now holds a connection to it for as long as it runs, and Android then ranks
the supervisor at 58, with the recogniser of voice commands, which was never
ended on the Mirror where the supervisor was ended every half minute.

- The supervisor offers the connection (`HoldService`) only to an app that
  holds the permission `dev.mirror.repurpose.updater.permission.HOLD`, which
  Android gives only to apps signed with the supervisor's own key. Over it
  Mirror Home can ask one thing: the supervisor's process and that number.
- The supervisor needs Mirror Home for nothing. It starts with Android and
  by itself as before, and while Mirror Home is being replaced, is rolled
  back or does not start, it runs as a background service, as it always did.
  For those seconds it has no more protection than before 1.3.0.
- Mirror Home takes hold again when Android has restarted the supervisor,
  when the supervisor was replaced, and whenever it looks, every five
  minutes.

`otaSupervisor.hold` in Mirror Home's health report says where this stands:
`held` with the number Android gave (`oomScoreAdj`), `unsupported` for a
supervisor older than 1.3.0, `refused` for one signed with another key, and
`waiting` while Android starts it. `.\tools\ota.ps1 status` carries
`heldByHome`.

The better cure is not to run short of memory in the first place; see
[Staying up for weeks](user-guide.md#staying-up-for-weeks).

## Updating the supervisor

A newer supervisor is installed over the one in place, through ADB, with the
same key and the same bootstrap file. It stays the device owner and keeps
its credential and its saved known-good Home:

```powershell
.\tools\ota.ps1 build-supervisor
adb -s DEVICE_SERIAL install -r `
  .\android\ota-updater\build\outputs\apk\release\ota-updater-release.apk
.\tools\ota.ps1 status
```

**Expected:** `Success`, then a status with the new `updaterVersion`, the
same `deviceOwner: true` and, within a few seconds, `heldByHome: true`. Do
not uninstall the supervisor to get past a certificate mismatch: that would
end its ownership and remove the saved Home. Do not update it while an
update of Mirror Home is in progress.

## Failure-injection build

Maintainers can build a signed Home APK that intentionally withholds its health
API:

```powershell
.\gradlew.bat :android:mirror-home:assembleRelease `
  -PmirrorHomeVersionCode=NEXT_CODE `
  -PmirrorHomeVersionName=health-failure-test `
  -PmirrorOtaHealthFailureTest=true
```

Use only for a recorded rollback test. Never distribute it as a normal release.
