# Control protocol

Mirror Home exposes a versioned JSON API over HTTP.

## Pairing

1. Mirror Home shows a short-lived numeric pairing code: on its setup screen,
   in the Pairing code widget, or to a paired client that asks for one with
   `POST /api/v1/pair/window`.
2. A browser or script submits the code over Wi-Fi Direct, USB, or LAN.
3. Mirror Home returns a random per-client bearer token.
4. Only its SHA-256 hash is persisted on the Mirror.
5. Individual clients can be listed and revoked.

A code is accepted only while one is on display; otherwise `POST /api/v1/pair`
answers 403 with `reason: "closed"` without checking it, and `bootstrap`
reports `pairingOpen: false`. Codes expire after ten minutes and are
single-use. Five wrong codes answer 429 with `reason: "locked"`,
`retryAfterSeconds` and a `Retry-After` header for 30 seconds, doubling with
each further lockout up to an hour. A wrong code is 401 `wrong-code`, and a
full client list is 409 `full`. A correct code or a new pairing window clears
the lock.

## API surface

```text
GET  /api/v1/bootstrap
GET  /api/v1/status
GET  /api/v1/health
POST /api/v1/pair
POST /api/v1/pair/window
POST /api/v1/pair/revoke
GET  /api/v1/clients
POST /api/v1/clients/revoke
POST /api/v1/wifi/configure
GET  /api/v1/wifi/scan-guard
PUT  /api/v1/wifi/scan-guard
GET  /api/v1/journal
POST /api/v1/journal/logs
GET  /api/v1/journal/logs/{name}
GET  /api/v1/dashboard
PUT  /api/v1/dashboard
GET  /api/v1/dashboard/layout
PUT  /api/v1/dashboard/layout
POST /api/v1/dashboard/layout/reset
POST /api/v1/dashboard/layout/validate
GET  /api/v1/notes
POST /api/v1/notes
PUT  /api/v1/notes/{id}
DELETE /api/v1/notes/{id}
GET  /api/v1/board/guide
GET  /api/v1/board
GET  /api/v1/board/items
POST /api/v1/board/items
GET  /api/v1/board/items/{id}
PUT  /api/v1/board/items/{id}
PATCH /api/v1/board/items/{id}
DELETE /api/v1/board/items/{id}
DELETE /api/v1/board/items?...
GET  /api/v1/moments
POST /api/v1/moments
DELETE /api/v1/moments
DELETE /api/v1/moments/{id}
GET  /api/v1/preferences
PUT  /api/v1/preferences
GET  /api/v1/weather
PUT  /api/v1/weather
POST /api/v1/weather/refresh
GET  /api/v1/weather/locations?q=...
GET  /api/v1/automation
PUT  /api/v1/automation
POST /api/v1/automation/sleep
POST /api/v1/automation/wake
GET  /api/v1/sound
PUT  /api/v1/sound
POST /api/v1/sound/chime
POST /api/v1/sound/voice
GET  /api/v1/voice
PUT  /api/v1/voice
PUT  /api/v1/voice/model
DELETE /api/v1/voice/model
GET  /api/v1/assistant
PUT  /api/v1/assistant
POST /api/v1/assistant/ask
POST /api/v1/assistant/say
GET  /api/v1/screenshot[?width=180..1080]
GET  /api/v1/photos
GET  /api/v1/photos/{name}
GET  /api/v1/photos/{name}/thumbnail
GET  /api/v1/photos/{name}/display
PUT  /api/v1/photos/{name}
DELETE /api/v1/photos/{name}
GET  /api/v1/background-videos/bootstrap
POST /api/v1/background-videos/bootstrap
POST /api/v1/background-videos/bootstrap/confirm
GET  /api/v1/background-videos
PUT  /api/v1/background-videos/upload/{name}
GET  /api/v1/background-videos/{id}/poster
POST /api/v1/background-videos/{id}/activate
POST /api/v1/background-videos/rollback
PUT  /api/v1/background-videos/schedule
POST /api/v1/background-videos/schedule/resume
DELETE /api/v1/background-videos/{id}
GET  /api/v1/dashboard/ambient-video
POST /api/v1/control/brightness
POST /api/v1/control/name
POST /api/v1/media/play
POST /api/v1/media/pause
POST /api/v1/media/resume
POST /api/v1/media/seek
POST /api/v1/media/volume
POST /api/v1/media/stop
GET  /api/v1/media/status
GET  /api/v1/system
POST /api/v1/system/prepare-kiosk
POST /api/v1/system/home
```

Only bootstrap, pairing, the board's guide, static controls, and loopback-only
dashboard resources are public. Full status, health, and all state changes require authentication
for LAN clients. ADB-forwarded and on-device loopback status and health remain
available for recovery and local templates.

`status.address` is the address other devices on the household network use to
reach the Mirror: its Wi-Fi address, or a wired one when there is no Wi-Fi,
and `null` when it has neither. The Wi-Fi Direct setup network does not count.

A request that fails unexpectedly answers 500 with a generic error rather
than dropping the connection, and is counted in the health report.

`PUT /api/v1/wifi/scan-guard` takes `{enabled}` and decides whether Android
may scan for other Wi-Fi networks while it is connected to one; see
[Staying up for weeks](user-guide.md#staying-up-for-weeks). It answers, as
`GET` does, with `enabled`, `supported` (only Android 6 has the switch),
`state` (`off`, `applied`, `waiting` while Wi-Fi has no network and the
switch is handed back to Android, or `error` with the reason in `detail`),
`scanningWhileConnected` as Android reports it (`null` if it cannot be
asked), `appliedAt`, `applied` (how often Mirror Home had to set the switch
since it started; Android forgets it when it restarts), `checks`,
`checkedAt`, and `scans`: how many scans Android has finished while connected
since Mirror Home started (`whileConnected`), how many of them from a minute
after the guard was applied (`sinceApplied`, which stays 0 where the guard
works), and when the last one was (`lastAt`).
Turning it on where `supported` is false answers 409. `status.wifi.scanGuard`
carries `enabled`, `supported`, `state` and `detail`.

`status.device` (and `health.device.controls`) says how this unit is
controlled: `vendorService` is `connected`, `unanswered` or `absent` for the
Mirror's factory service; `brightness` is `vendor`, `system` (Android's own
setting) or `window` (Mirror Home's window holds the level while it is in
front); `name` is `vendor` or `local`. `POST /api/v1/control/brightness`
takes `{value}` from 1 to 255 and succeeds whichever applies.
`POST /api/v1/control/name` takes `{name}` and answers with `keptBy`:
`vendor` when the factory service took it too, `local` when only Mirror Home
keeps it. `status.mirrorBinderConnected` remains for older clients.

`GET /api/v1/device/inventory` describes the unit from inside, for a unit
whose ADB is not at hand: `properties` (Android's build and board
properties, and those that say how the boot image guards the system it starts:
`ro.secure`, `ro.debuggable`, `ro.adb.secure`, `ro.crypto.state` and `type`,
`ro.vold.forceencryption`, `partition.<name>.verified` (set where verity
checks a partition), `ro.boot.veritymode` and the USB
configuration, and `init.svc.<service>` (init's last reported state of each
service it has acted on: `running`, `stopping`, `stopped` or `restarting`;
`stopped` does not mean the service ever ran, and a service init never acted
on has none); never anything that tells one unit from another, such as
serial numbers or MAC addresses), `kernel` (`release`, `version`), `selinux`
(`enforcing`, `permissive` or `null`), `partitions` (name and size, where
the app may read the by-name links; often empty under SELinux), `mounts`,
`packages` (factory and Mirror packages), `thermal` (how the kernel guards
the chip against heat: `msmThermalParameters`, the `msm_thermal` driver's
`enabled`, or `null` where it has none; `deviceTreeNodes`, each
`qcom,msm-thermal*` node at the top of the device tree or under `soc` with
the gate's known `properties` only (`compatible`, `status`, `qcom,poll-ms`,
the limit, reset, step and mask settings), each as hex bytes (numbers are
big-endian 32-bit cells), and whether it could be `listed` (only then is a
property known to be absent); `deviceTreeListed`, false when the app may
not list the tree, in which case the usual node (`soc/qcom,msm-thermal`) is
read by its known property names and other nodes cannot be ruled out;
`cpusPossible`, such as `0-3`; `zones`, each `thermal_zoneN` with
`type`, `temp`, `mode` and its `trips`; and `unreadable`, every path that
could not be read with the reason) and `fileRoots`.
`GET /api/v1/device/files?root=/system` (or `/firmware`, or `/` for the boot
image's ramdisk, where listed in `fileRoots`) streams a tar of every file,
folder and link the app may read, ending with `MIRROR-FILES.json`: counts,
bytes and each path `skipped` with its reason. `/` stays on the root file
system (the same on every unit of a firmware): mounts such as `/system`,
`/data` and `/proc` are listed as skipped, and `/adb_keys` is never sent.
Any other root answers 400; a second transfer while one runs
answers 409, and a transfer that makes no progress for a minute is ended.
Both need a paired client and only read.
`python tools/identify.py --mirror CONFIG` turns the inventory into the
device report.

`GET /api/v1/journal` returns what Mirror Home wrote down of what happened,
which a restart of the Mirror does not erase; see
[Afterwards: the journal](user-guide.md#afterwards-the-journal). `events`
holds the lines, oldest first: `at` (epoch milliseconds), `up` (milliseconds
since Android started), `boot` (different for every start of Android), `run`
(the `runId` of the health report), `kind`, `what`, and `more` with the
details where there are any. `?since=` leaves out lines from before a time,
`?kind=` all but one kind, and `?limit=` (200 unless given, at most 5000) all
but the newest. The kinds are `home` (`started`, with `version`, `code`,
`previousEnd` and `deviceUpSeconds`), `wifi` (below), `log` (`copied`, with
the copy's name) and `journal` (`left-out`, with how many `lines` were not
written because more than 120 came within ten minutes). `lines`, `bytes`,
`oldestAt`, `newestAt`, `leftOut` and `failures` describe the journal as a
whole, `logs` lists the copies of Android's log as `{name, at, reason,
bytes}`, and `wholeLog` says whether a copy taken now would hold Android's
whole log or only Mirror Home's own lines. The journal is two files of 256
KiB; when one is full the older is dropped.

Lines of the kind `wifi` are written by the keeper that brings the Mirror
back to its network: `connected` and `without` (how Mirror Home found Wi-Fi
when it started), `lost`, `state` (what Wi-Fi is doing while it has no
network, such as `SCANNING` or `ASSOCIATING`; each state once, and the steps
towards a connection up to forty times per outage),
`authentication-failed`, `rejoin` (Mirror Home asked Android to join the
saved network again; the first ten times and every twelfth after),
`switched-on`, `restart-wifi` and `wifi-on` (Wi-Fi switched off and on), and
`back`, with how long it took (`after`, in seconds), how often Mirror Home
asked and restarted Wi-Fi, and how often Wi-Fi was in each state. `lost`,
`rejoin`, `restart-wifi` and `back` carry what Android said at that moment:
whether `wifi` is on, what it is `doing`, whether the `display` is on,
`freeMb`, the scan `guard`, the `network` and how many are `saved`, `held`
(what Android holds against the saved network: its `status`, and from
Android 6's own bookkeeping `disableReason`, `autoJoinStatus` and the counts
of failed connections, addresses and passwords), and `inRange` (whether the
last scan `seen` the network, its `rssi` and `frequenciesMhz`, among how many
`networks`; `null` where Android will not say). `lost` adds `before`: the
signal as it was last received, and how many `secondsAgo`.

`POST /api/v1/journal/logs` takes `{reason}` and copies Android's log as it
is now, answering 201 with `{name, at, reason, bytes, whole}`. Mirror Home
makes such copies by itself when Wi-Fi is lost, when it first asks Android to
join again, when it first switches Wi-Fi off and on, and when the network is
back after more than a minute. `GET /api/v1/journal/logs/{name}` returns one
as plain text: what the log says of Wi-Fi and the network (the newest 96
KiB), then the last 300 lines of everything. The newest twelve taken at a
loss are kept, and the newest twelve of all others, so that a network that
comes and goes cannot push out what was kept of a long outage. A copy can
name nearby Wi-Fi networks; it is given only to a paired client.

`GET /api/v1/weather/locations?q=` looks a place up for the weather and
answers `{results: [{label, latitude, longitude, timezone}]}` with up to five
places, best known first. The service behind it searches by a town's name
alone, so `q` is tried as it stands and then with its last one to three words
as a state, province or country, written out or abbreviated ("Portland
Maine", "Portland, ME", "San Jose Costa Rica"); with a comma, what follows it
is the region. When towns of that name exist but none lies in the region,
`results` is empty and `elsewhere` lists them in the same form, so that a
client can say which there are.

Background video list, upload, activation, rollback, schedule, deletion, and poster routes
require an ordinary bearer credential. The bootstrap availability route is
public; its POST exchanges an independently generated build-scoped capability
for one normal revocable client credential. Repeating the exchange returns the
same pending credential until the authenticated confirmation succeeds, so a
lost response cannot strand the bootstrap. Uploaded bytes are content-addressed
by SHA-256 and validated on the Mirror before they become selectable. See
[Background videos](background-videos.md).

Notes are content, not layout. `GET /api/v1/notes` returns
`{notes: [{id, text, createdAt, updatedAt}], version, maxLength, maxNotes}`
newest first and is readable from loopback so the glass can fetch it; the
mutating routes require authentication and take `{text}`. `status` and
`dashboard/runtime` carry `notesVersion`, a counter that changes with every
mutation, so clients re-fetch notes only when something changed.

### Moments

A moment is something on the glass for a while: `GET /api/v1/moments` lists
what is showing as `{moments, version, now}` and is readable from loopback so
the glass can fetch it; `POST /api/v1/moments` puts one there, or replaces
the one with its `id`; `DELETE /api/v1/moments/{id}` takes one down and
`DELETE /api/v1/moments` all of them. `status` and `dashboard/runtime` carry
`momentsVersion`, which changes with every moment that comes, goes or runs
out. Moments are held in memory only, but for timers.

A timer is a `countdown` with `rings`. When it runs out the Mirror rings every
four seconds for a minute, and lights a dark display for as long, at any hour
and by itself: no companion is needed, and a restart of Mirror Home does not
lose it. It is silent, and then carries `answered`, as soon as somebody speaks
to the Mirror or the display is told to sleep, and when it is taken down. It
rings whether or not the chime is on, at the [volume](#sound) in force.

| Field | Meaning |
|---|---|
| `kind` | `text`, `countdown`, `list`, `chart` or `drawing`. |
| `id` | Up to 32 small letters, digits and dashes; made up if left out. |
| `seconds` | How long it stays: 5 to 21600, 45 if left out. |
| `size`, `height`, `side` | `small`, `medium` (default) or `large`; and, to place it, one of the heights and sides that the assistant's answers have. Without a height it stands in the glass's column of moments, in the middle, in the order they came; widgets under a moment fade out until it leaves. |
| `title`, `color`, `motion` | A heading of up to 40 characters; `#rrggbb`; `none`, `pulse`, `float` or `spin`. |
| `text` | For `text`: 1 to 280 characters on up to six lines. |
| `endsAt` | For `countdown`: the instant it runs to, in epoch milliseconds, within six hours. Without `seconds` it stays until 20 seconds after that. |
| `rings` | For `countdown`: `true` for a timer. It stays until a minute after its end and takes no `seconds`. |
| `rows` | For `list`: 1 to 8 of `{label, text}`, a label of up to 14 characters and a text of up to 60. |
| `values`, `chart` | For `chart`: 2 to 12 of `{label, value}`, and `bars` (default) or `line`. |
| `shapes` | For `drawing`: 1 to 40 shapes on a square 100 units wide and high: `line` `{x1, y1, x2, y2}`, `circle` `{x, y, r}`, `rect` `{x, y, w, h, round}`, `path` `{d}` (SVG path commands and numbers only, up to 800 characters), `text` `{x, y, text, size}`. Each may have `stroke` and `fill` (`#rrggbb` or `none`) and `width`. |

The answer to `POST` is `{moment, replaced, shown}`, 201 for a new moment
and 200 for one that took another's place; `shown` is false while the
display is dark. A moment that is refused answers 400 with `{error, field}`.
A seventh moment takes the place of the oldest that is no timer, and is
refused if all six are timers. When the glass has no room
for all of them even at their smallest, the oldest ones but timers leave, and the glass
tells the Mirror with `DELETE /api/v1/moments/{id}`, which loopback may call
without a credential, so that the list is what shows. `status.assistant` now
also carries `place`, which is how the glass knows where the answer appears.

### Board

The board holds what programs post for people to see: notes, to-dos and
reminders, each with a kind, a title, and optionally a body, a due time, a
priority and an expiry. [The board](board.md) is its guide; the Mirror serves
the same as JSON at `GET /api/v1/board/guide`, the one board route that needs
no credential. `GET /api/v1/board` answers what the glass lists now and is
readable from loopback so the glass can fetch it. Every other route requires
authentication.

An item without an expiry is removed 24 hours after it was last written, or
after it is due if that is later. Times are epoch milliseconds in answers; a
request may also give ISO 8601 with a UTC offset. A refused request answers
`{error, field, guide}`. `status` and `dashboard/runtime` carry
`boardVersion`, which changes with every mutation and when an item expires.
`PATCH` is used here and nowhere else in the API. The board reads a request
body as UTF-8 JSON whatever its `Content-Type`.

Wi-Fi passphrases are accepted only through authenticated local channels and
are passed directly to Android's Wi-Fi configuration API.

### Clock

The firmware has no usable time-zone rules, so local time is a UTC offset plus
a list of known changes. `PUT /api/v1/preferences` and `POST /api/v1/pair`
take `timeZone` (an IANA name), `utcOffsetMinutes` (the offset in force) and
optionally `utcOffsetChanges`: up to 64 `{at, utcOffsetMinutes}` entries in
time order, where `at` is the epoch millisecond a new offset starts. A request
with `utcOffsetChanges` is followed exactly, an empty list meaning no changes.
A request without it follows the table bundled with Mirror Home for that zone
when the offset is one the zone uses, and otherwise keeps the offset fixed.

`GET /api/v1/preferences` returns the offset in force, the next eight
`utcOffsetChanges`, and `clockSource`: `client`, `bundled` or `fixed`.
`status` and `dashboard/runtime` carry `utcOffsetMinutes` and
`nextUtcOffsetChange` (one entry or `null`) so a display can switch at the
exact instant. A schedule `hold` reports `untilTime`, its local end time.

### Sound

One volume holds for all that the Mirror plays. `GET /api/v1/sound`, and
`sound` in `status` and in the health report, carry it.

| Field | Contents |
|---|---|
| `volume`, `muted` | The volume that was set, 0 to 10, and whether sound is off for now. |
| `chime`, `chimes` | Whether two notes say that it is somebody's turn to speak, and how often they have sounded since Mirror Home started. |
| `rings` | How often a timer has rung since Mirror Home started. |
| `speak` | Whether the assistant's answers are also said aloud; see [Spoken answers](assistant.md#spoken-answers). |
| `voice` | The name of the voice that says them, or empty for the companion's own. `assistant.speech` in `status` has its name in `voice` and those to choose from in `voices`. |
| `night` | `enabled`, `from`, `until` (`HH:MM`, local time) and `volume`: the most that is played in those hours. |
| `inForce`, `nightLimitHolds` | The volume that holds now, and whether the night's limit is what made it so. A volume set during the night holds until the next one. |
| `system` | Android's own media volume: its `step` of `steps`. |

`PUT /api/v1/sound` takes `volume`, `muted`, `chime`, `speak`, `voice`, and any part of
`night`, and answers with the same report. Setting a volume ends a mute unless `muted`
says otherwise. An invalid request answers `400` and changes nothing.
`POST /api/v1/sound/chime` plays the chime, switched on or not, and answers
`{"played": true}`, or `false` when the volume in force is 0.
`POST /api/v1/sound/voice` has the chosen voice say who it is, whether or not
answers are spoken, and answers the same, with the reason in `detail` if it
cannot be heard.

`POST /api/v1/media/volume` and an FCast sender's volume are the player's
own, from 0 to 1, within this one.

### Voice

Spoken commands are recognised on the Mirror; see [Voice commands](voice.md).
`GET /api/v1/voice` reports where that stands. Times are epoch milliseconds.

| Field | Contents |
|---|---|
| `enabled` | The switch. It is off until an owner turns it on. |
| `state`, `detail` | `off`, `no-model` (switched on, but no speech model is installed), `no-permission` (Android has not given Mirror Home the microphone), `paused` (the recogniser has stopped while Android installs an app), `starting`, `loading`, `listening` or `error`; and a sentence about it for the controls. |
| `wakeWord`, `commands` | What can be said: each command's `id`, the `caption` the glass shows when it is carried out, and every sentence in `say`. |
| `wakePhrase`, `wakePhraseDefault`, `defaultWakePhrase` | The complete phrase to say first, whether it follows the mascot, and the automatic phrase for the currently selected mascot. Default: `hey` plus its name, or `hey mirror` with no mascot. `wakeWord` is retained as an alias of `wakePhrase`. |
| `model`, `maxModelBytes` | `null`, or the installed model's `name`, unpacked `bytes`, number of `files`, the `sha256` of the archive it came in and `installedAt`; and the largest archive that is accepted. |
| `permissionGranted` | Whether Mirror Home may use the microphone. |
| `process` | The recogniser's `pid` and `pssKb`, measured at most every half minute, and `restarts`: how often it stopped by itself since Mirror Home started. |
| `recogniser` | `modelLoadMs`; `cpuShare`, the share of one core it used over the last five seconds; `behindMs`, how late sound reached it at worst in that time; `listenedSeconds`; and `voiceWorkMs`, the milliseconds of processor time that telling a voice from a noise takes for each second of sound it is done for, `null` until it has been done. |
| `microphone` | `levelDb` and `peakDb` of the last five seconds, in dB below full scale, and `silent` when every sample was zero. |
| `light` | The light that says when to talk. Its `state` is `off`, `maybe` (what is being said may have begun with the name), `waiting` (somebody may begin to speak) or `taking` (a request is being taken down). `lit` is how much of the edge is lit, 0 to 1, and `leftMs` for how many milliseconds somebody may still begin, `null` unless it is `waiting`; a noise changes neither, a voice fills `lit`. Of the last time, in milliseconds or `null`: `afterNameMs`, from the first sound of the name said alone until the light came on, and `afterWordsMs`, how long nobody had spoken after a request when the light went off. `frames` it was drawn in since Mirror Home started, and `slowFrames` that came more than 70 ms after the one before. |
| `counts` | Since Mirror Home started: `sentences` (stretches of speech the recogniser ended), `wakeWords` (the name alone), `commands`, `notUnderstood`, `unsure` (commands the recogniser had doubts about, which are not carried out), and `asked` (requests passed to the [assistant](#assistant)). |
| `lastCommand`, `recent` | The last command's `id`, its time `at` and what the glass has `shown`; and up to twenty sentences that were addressed to the Mirror, each with `heard` (in which every word that is not a command's word reads `[unk]`), `confidence`, `outcome` (`command`, `wake`, `not-understood` or `unsure`), `command` and, for a command, what the glass has `shown`. Speech that was not addressed to it is counted and not kept. |
| `testHooks` | True in a debug build only; see below. |

`PUT /api/v1/voice` takes `enabled`, `wakePhrase`, or both and answers with
the same report. `wakePhrase` is one to four English words, at most 64
characters, normalized to lower case and single spaces. Apostrophes are
allowed, other punctuation and digits are not. Empty text restores the
mascot-following default. A custom phrase stays independent of mascot and
display-name changes. An invalid request answers `400` without changing
either setting. Changing the effective phrase briefly restarts recognition
and clears the old wake/follow-up windows. The speech model must know every
word: otherwise voice reports `error` with the missing word and instructions
to choose another phrase. `status` carries `voice` with `enabled`, `state`,
`detail`, `wakePhrase` and `wakePhraseDefault`.

`PUT /api/v1/voice/model` installs a speech model in place of the one
before. The body is a zip archive of a Vosk model with
`Content-Type: application/zip`, at most 96 MB, and optionally its SHA-256
in `X-Content-SHA256`. The archive is unpacked below Mirror Home's own
storage, to at most 256 MB and 64 files, and must hold `am/final.mdl`,
`conf/mfcc.conf`, `conf/model.conf`, `graph/HCLr.fst` and `graph/Gr.fst`,
in one folder or none. The answer is `201` with the report, `400` with the
reason when the upload is not such an archive or does not match its
checksum, `409` when storage is short, and `415` for another content type.
`DELETE /api/v1/voice/model` removes the model.

A debug build has two more routes, for the
[emulator suite](validation.md#how-the-suite-speaks): `POST
/api/v1/voice/test/clip` takes a 16 kHz mono WAV file that the recogniser
hears in place of the microphone, and `POST /api/v1/voice/test/sentence`
takes `{text, confidence}` as if the recogniser had heard it. Both answer
`202`, or `409` unless voice is listening. A release build answers `404`.

### Assistant

What is said to the Mirror beyond its own commands goes to a companion on
the home network; see [The assistant](assistant.md), which also describes
what the Mirror asks of a companion. `GET /api/v1/assistant` reports where
that stands. Times are epoch milliseconds.

| Field | Contents |
|---|---|
| `enabled` | The switch. It is off until an owner turns it on. |
| `address`, `keySet` | Where the companion is, as `http://host:port`; and whether the Mirror has a key to send it. The key itself is never reported. |
| `state`, `detail` | `off`, `unconfigured` (switched on, but the address or the key is missing), `connecting`, `connected`, `trouble` (the companion answers and reports that a part of it is not ready) or `unreachable` (no answer, a late one, or a key that is not accepted); and a sentence about it for the controls. |
| `model` | What the companion says answers its requests. |
| `mascot`, `mascots` | The character that the Mirror answers as, by its id, or `none`; and the characters there are, each with `id` and `name`. |
| `place`, `places` | Where on the glass the answers stand, as `{height, side}`; and the `heights` there are, from the top down (`top`, `upper`, `middle`, `lower`, `bottom`), and the `sides` (`left`, `center`, `right`). A Mirror starts with `bottom` and `center`. |
| `busy`, `lastAnswerAt` | Whether a request is waiting for its answer, and when the companion last answered anything. |
| `counts` | Since Mirror Home started: `requests`, of which `ignored` (the companion heard no words in them) and `failures` (no answer). |
| `recent` | Up to twelve requests: the time `at`, the `source` (`voice`, `controls`, or `shortcut` for a greeting that the Mirror recognised itself), what the companion `heard`, its `reply` and how many `rows` it had under it, whether it was `ignored`, what the companion `did`, how many `millis` the answer took, and the `error` if there was none. |

`PUT /api/v1/assistant` takes any of `enabled`, `address`, `key`, `mascot`
and `place`, and answers with the same report. A `mascot` that is not `none`
or one of `mascots` is refused with `400`; a newly chosen one shows its name
on the glass for a few seconds. `place` is an object with `height`, `side`
or both; what is left out stays, a height or side that there is none of is
refused with `400`, and the glass shows a line at a new place. A request
that is refused changes nothing, also where another part of it was in
order. An address may be given without `http://`; it
ends after its port. A key is up to 256 characters without spaces. An empty
address or key removes it. `400` says what is wrong with either. `status`
carries `assistant` with `enabled` and `state`.

`POST /api/v1/assistant/ask` takes `{"text": "..."}`, 1 to 500 characters,
passes it to the companion as a typed request, shows the answer on the
glass, and answers with what the companion answered. It waits for that, for
up to 55 seconds. `503` with the reason means that there was no answer, or
nobody to ask.

`POST /api/v1/assistant/say` and `GET /api/v1/screenshot` are for the
companion: a line on the glass, with rows under it if it has several parts,
and a picture of the glass. They are described in
[The assistant](assistant.md#the-companion-asks-the-mirror).

### Health

`GET /api/v1/health` reports how Mirror Home itself is doing, for a person or
a monitor that cannot see the glass. Times are epoch milliseconds.

| Section | Contents |
|---|---|
| `process` | `pid`, `runId` (counts starts since Mirror Home's data was created), `startedAt`, `uptimeSeconds`, and `previousRun`: when the last run started and was last known alive, its version, and how it ended: `update`, `reboot`, `crash` or `killed`. `earlyStops` counts processes that Android stopped within ten seconds of starting before this run began. They are not reported as the previous run. One is normal after an update, because Android 6 starts a HOME app while it is still replacing it; several mean Home could not stay up. |
| `crashes` | `count` and `last`: the exception, message, thread, time, version and the first lines of the stack trace of the most recent uncaught exception. |
| `memory` | The app's `pssKb`, Java and native heap, `threads`, `openFiles` (`null` if it cannot be counted) and `oomScoreAdj`, how readily the kernel would end Mirror Home (0 while it is on the display); Android's `systemAvailableKb`, `systemTotalKb` and `systemLow`; and how often Android asked the app to trim memory. `kernel` holds what the kernel itself says, in kilobytes: `freeKb`, `cachedKb`, `swapTotalKb` and `swapFreeKb` (each `null` if it says nothing). Android's figure counts memory that the kernel cannot use for everything, so a Mirror can be short of memory while `systemLow` is false; little `cachedKb` together with a nearly used-up swap is the sign. `largest` lists the five processes that hold most, in memory (`rssKb`) and in swap (`swapKb`) together, by `name`, among those Android lets an app see: on a Mirror those are apps, and not the factory software's daemons. |
| `storage` | `dataFreeBytes` and `dataTotalBytes` of the app's storage volume. |
| `device` | Boot time, `bootId` (different for every boot, or `null`), Android release and SDK, model, build fingerprint, `display` (pixel size, density, refresh rate, and whether the panel is `on`), `input` (whether Android sees a touchscreen, keyboard or navigation keys; stock Android 6 shows crash dialogs only if it sees one), `power` and the `webView` package and version. `power` is what decides whether Android turns the display off: whether it is `interactive` (awake), `keyguardLocked`, `screenOffTimeoutSeconds`, the `stayOnWhilePluggedIn` setting, how Android believes it is `plugged` (0 is not at all, which is what a Mirror reports), and whether its USB port is `usbConnected` and `usbConfigured` by a computer. |
| `activity` | Whether the dashboard is `created`, `resumed`, `focused` and `visible`; `showing` is true only when nothing is drawn over it. `pausedForSeconds` and `unfocusedForSeconds` say for how long it has not been, `pauses` and `stops` count how often it was covered and wholly hidden, and `sleeping` says whether Mirror Home has darkened the display. `selectedHome` says whether Mirror Home is the HOME app Android would start. `front` lists the screens Android will name to an ordinary app, front first: Mirror Home's own and other HOME apps'. `recovery` is what Mirror Home did to stay in front (see [Architecture](architecture.md#staying-in-front)): `attended`, `wakeUps`, `relaunches`, the time, reason (`asleep` or `covered`) and `front` of the last one, and `otherHomeEnds`, how often it asked Android to end the idle processes of other HOME apps. |
| `dashboard` | The dashboard page's load state and last failure, plus `consoleErrors`, `consoleWarnings` and `recentConsoleErrors` from its scripts. |
| `api` | `unhandledErrors` and the last one's method, path and exception. |
| `wifi` | `connected`, and when it is: `rssi`, `signalLevel` (0 to 4), `linkSpeedMbps` and `frequencyMhz`. `scanGuard` is the whole answer of `GET /api/v1/wifi/scan-guard`. `keeper` is what brings the Mirror back to its network: `state` (`connected`; `watching` for the first minute without a network; `rejoining`; `restarting-wifi`; `nothing-saved` on a Mirror that was never on a network; `unsupported` from Android 10 on), `supported`, `withoutNetworkSeconds` and `since` while there is none, the `rejoins` and `wifiRestarts` of this outage, the `outages` since Mirror Home started, `lastOutage` (`lostAt`, `backAt`, `seconds`, `rejoins`, `wifiRestarts`) and `lastAction`. |
| `journal` | How much the [journal](#api-surface) holds: `lines`, `bytes`, `oldestAt`, `newestAt`, `writtenThisRun`, `leftOut` and `failures`; how many copies of Android's log there are (`logs`), and `wholeLog`. |
| `clock` | `timeZone`, `utcOffsetMinutes`, `source`, `knownChanges`, `nextChange` and the IANA release of the bundled table. |
| `pairing` | `open`, `lockedForSeconds`, `wrongCodes` and the number of paired `clients`. |
| `otaSupervisor` | `installed`, and when it is: its version, whether it is `listening` on its port, and since when it has not been. Mirror Home looks every five minutes and whenever this report is read. `hold` says whether Mirror Home keeps the supervisor from being ended when memory is short: `state` is `held`, `waiting` (Android is starting it), `unsupported` (older than 1.3.0) or `refused` (signed with another key), with `since`, how often Mirror Home took hold (`binds`) and lost it (`losses`), and while held the supervisor's `pid` and its `oomScoreAdj` as the supervisor itself reads it: 58 when held, 294 or more when not. See [LAN OTA updates](ota-updates.md#kept-running-by-mirror-home). |
| `restart` | `advised`, and the `reason` as a sentence when it is. A restart is advised when an installed OTA supervisor has not answered for half an hour, or when three quarters of the swap are in use on a Mirror that has been up for three days or more. Once advised it stays so until Mirror Home starts again. `status` carries the same object. |
| `voice` | The whole [voice report](#voice). |
| `assistant` | The [assistant's report](#assistant) without `recent`: what people asked is not part of a health report. |

`appVersion`, `versionCode`, `debuggable` and `now` complete the report. It
holds no credential, pairing code or Wi-Fi name; it does name the page the
glass is showing, including the address of a web dashboard.

The device API does not emit permissive CORS headers. Browser clients load the
control application from the Mirror itself, keeping API calls same-origin.

## FCast

Mirror Home implements FCast protocol v3 on TCP port `46899`:

- Version and Initial handshakes
- Play, Pause, Resume, Stop, Seek, SetVolume, and SetSpeed
- PlaybackUpdate, VolumeUpdate, PlaybackError, Ping, and Pong
- `_fcast._tcp` DNS-SD advertisement

Packets larger than 32 KB and more than eight simultaneous clients are rejected.
Idle clients expire, malformed commands receive a playback error without
tearing down an otherwise healthy connection.

## OTA supervisor

The separate device-owner supervisor listens on TCP `8791`:

```text
GET  /api/v1/bootstrap             loopback only
POST /api/v1/provision             loopback + bootstrap secret
POST /api/v1/provision/confirm     loopback + HMAC
POST /api/v1/provision/recover     loopback + bootstrap secret
GET  /api/v1/status                HMAC
GET  /api/v1/permissions           HMAC; Home's allowlisted runtime permissions
POST /api/v1/permissions           HMAC + verified JSON body + explicit confirmation
PUT  /api/v1/update                HMAC + signed APK body
POST /api/v1/rollback              HMAC
POST /api/v1/deprovision           loopback + HMAC + explicit confirmation
```

The HMAC canonical value is five newline-delimited fields:

```text
METHOD
/path
monotonic-counter
random-nonce
lowercase-body-sha256
```

See [LAN OTA updates](ota-updates.md) for lifecycle and recovery behavior.
From supervisor 1.3.0, `status` carries `heldByHome`. From 1.4.0 it also
carries `firmwareSupported` (whether it installs updates on this firmware) and
`supportedFingerprintPatterns` (the Silvering builds it accepts besides
`supportedFingerprint`).

From supervisor 1.2.0, a permission change accepts only this shape:

```json
{
  "packageName": "dev.mirror.repurpose",
  "permission": "android.permission.RECORD_AUDIO",
  "granted": true,
  "confirm": "CHANGE_RUNTIME_PERMISSION"
}
```

Unknown fields are rejected. The permission must be `RECORD_AUDIO`,
`CAMERA`, `ACCESS_FINE_LOCATION` or `ACCESS_COARSE_LOCATION`, with the
`android.permission.` prefix, and declared by the installed same-certificate
Home app. `granted: false` explicitly denies it. The JSON body is limited to
1024 bytes; its actual SHA-256 must match the authenticated hash. No global
permission policy is changed.
