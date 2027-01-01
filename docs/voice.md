# Voice commands

From Mirror Home 2.3.0 a Mirror can be told what to do. Say its wake phrase and
then a command:

> "Hey Mochi, go to sleep."

The default is "hey" followed by the selected [character](assistant.md#a-character):
"Hey Blink", "Hey Wisp", "Hey Mochi" or "Hey Lune". With no character it is
"Hey Mirror". **Settings > Voice** shows the current phrase. Examples on
this page use Mochi; use the phrase your own Mirror shows.

Speech is recognised on the Mirror itself, by the open-source
[Vosk](https://alphacephei.com/vosk/) recogniser. No sound leaves the
Mirror, none is stored, and nothing listens until you switch voice on.

That holds for the commands on this page. A Mirror can also be asked for
anything else, which a computer of yours then works out: that is
[the assistant](assistant.md), a separate switch that is off unless you
turn it on. With it on, the sound of a request that is not one of these
commands is sent to that computer.

## What you can say

| Say "Hey Mochi, ..." | What happens |
|---|---|
| "go to sleep" | The display goes dark and stays dark, as with **Sleep** in the controls: for four hours, or until it is woken. Walking past does not wake it. |
| "wake up" | The display comes on. After that it follows its schedule and presence sensing again. |
| "brighter" or "brightness up" | The display gets a step brighter, now and whenever it wakes. Where a light sensor sets the brightness, the Mirror says so and changes nothing. |
| "dimmer" or "brightness down" | A step dimmer, likewise. |
| "louder" or "volume up" | Everything the Mirror plays gets a step louder: casts, films and the chime. The glass shows **Volume 4**. |
| "quieter" or "volume down" | A step quieter, down to **Sound off**. "Volume down" is heard best from across a room. |
| "next video" or "change the video" | The next background video, if the dashboard shows one. |
| "good morning", "good afternoon" or "good evening" | The display comes on and the glass returns the greeting. With [the assistant](assistant.md) on, where things stand follows under it: the weather, what is due today, and reminders that came due while nobody was looking. |
| "good night" | The display goes dark, as with "go to sleep". With the assistant on, the glass first shows what tomorrow holds and what is still open, and goes dark once that has been read. Say anything else to the Mirror in that time and it stays on. |
| "I'm home" or "I'm back" | The display comes on with **Welcome home**. With the assistant on, what came up while you were out follows. |

Anything but "go to sleep" and "good night" also wakes a dark Mirror, and
counts as someone being there, like being seen by the camera.

The greetings are the Mirror's own, so the display answers at once and
without a network; only what follows under them comes from the assistant's
companion, which has it ready and answers in well under a second. In
trials with synthetic voices played as if from across a room, the
recogniser caught "good morning" and "good night" about as often as the
other commands (five times in six), "I'm back" two times in three and "I'm
home" less than half the time. A greeting it missed goes to the assistant
like any other request, which answers it the same way a few seconds later.

You can pause after the complete wake phrase. The glass then shows **Listening**, and a
command that begins within the next six seconds counts without the name. If the Mirror
heard its name but not a command it knows, it shows **Didn't catch that**
and waits another six seconds. With [the assistant](assistant.md) switched
on, it passes what it heard on instead.

### When to talk

A line of light around the edge of the glass is your time to talk. **On means
talk, off means wait**, and how much of it is lit is how much time is left. It
can be seen from across a room, where words are too small to read:

| The light | What it means |
|---|---|
| comes on, faintly | The Mirror believes it heard its name. This takes a moment, often less than the name itself, so just keep talking: nothing you say meanwhile is lost. |
| runs out slowly, from the top down | The Mirror is waiting for you to begin: for six seconds after its name, for eight after an answer from the assistant, for ten after a question. |
| fills up and stands still | It hears your voice. Take your time. |
| runs out quickly | You have paused. When it has run out, after about a second, the Mirror takes what you said. Speak on before that and it fills up again. |
| is off | The Mirror is not listening for a request. It is working on one, or nobody has called it. |

A faint light that goes away again was other talk that sounded like the name.
A noise does nothing to the light: dishes neither fill it nor keep the
Mirror waiting once you have stopped.

What the Mirror hears is shown apart from that, by a row of bars in the
panel under **Listening**:

| The bars | What it means |
|---|---|
| are small dots | It is quiet. |
| stir, small and grey | The Mirror hears a noise, and takes no notice of it. |
| are a tall green wave, and the word is **Hearing you** | It hears a voice. |

They also stand under an answer for as long as you can go on without the
name, and leave when that time is over. A voice is any voice: a television
or somebody else in the room makes a green wave too. A cough or a laugh now
and then passes for one, and dishes very seldom.

The Mirror shows what it did in a line near the bottom of
the glass: **Sleeping**, **Awake**, **Brighter**, **Next video**. It does not say these
aloud. The answers of the assistant it can say, if you
[switch that on](assistant.md#spoken-answers).

### The chime

For when you are not looking at the glass, **Settings > Sound > Chime** adds
two soft notes that say the same as the light: it is your turn. It is off
until you switch it on. The chime sounds

- when you have said the name and then paused, and
- when an answer after which the Mirror goes on listening appears, or has
  been [said aloud](assistant.md#spoken-answers).

It never sounds while you speak: a request said in one breath with the name
gets no chime. You need not wait for it to end.

A [timer](assistant.md#timers) has a sound of its own, the same two notes to
and fro. It rings with the chime off as well, and waits while you speak.

### How loud

One volume, from 0 to 10, holds for all that the Mirror plays. It is on
**Home > Volume**, and "louder" and "quieter" change it. The speakers are
strong, so a Mirror begins at 3. From 22:00 until 07:00 it plays no louder
than 1, unless you change the volume in that time; **Settings > Sound** sets
the hours and the level, or switches that off.

In trials with synthetic voices played as if from across a room, "volume up"
and "volume down" were understood every time, "louder" eleven times in
twelve and "quieter" nine times in twelve. Before the Mirror knew the word,
it took "quieter" for "brighter". It has no command for "mute"; the
[assistant](assistant.md) understands that.

## Setting it up

Voice needs three things besides Mirror Home 2.3.0 or later: a speech model
on the Mirror, Android's permission to use the microphone, and the switch.
All three are done from the computer that is paired with the Mirror for
[background videos](background-videos.md); none needs the USB cable if the
[OTA supervisor](ota-updates.md) is installed.

1. **The speech model.** It is 39 MB, too large to travel inside an update,
   so it is sent by itself:

   ```powershell
   .\tools\voice.ps1 install-model
   ```

   This downloads Vosk's small model for US English from its makers, checks
   it against the checksum kept in `tools/voice.py`, and sends it to the
   Mirror, which unpacks and checks it. It stays through updates. Without the
   tools, download `vosk-model-small-en-us-0.15.zip` from
   [alphacephei.com/vosk/models](https://alphacephei.com/vosk/models) and
   give it to **Settings > Voice > Speech model > Install** in the controls.

2. **The microphone permission.** A Mirror has nothing to tap "Allow" on.
   On the factory Android, an installation over USB with `adb install -g`
   grants it. On [Silvering](getting-started-silvering.md) nothing does:
   Mirror Home is built into `/system` and gets no runtime permission at
   install. There, and after an update over the network, grant it through
   the OTA supervisor (version 1.2.0 or later):

   ```powershell
   .\tools\ota.ps1 grant-permission microphone --confirm
   ```

   (`python tools\otactl.py --token-file FILE grant-permission microphone --confirm`
   names another token file than `.secrets\mirror-ota.json`.)
   With the USB cable instead:
   `adb shell pm grant dev.mirror.repurpose android.permission.RECORD_AUDIO`.

3. **The switch.** In the controls under **Voice**, or:

   ```powershell
   .\tools\voice.ps1 on
   ```

The order does not matter. Mirror Home starts listening within a quarter of
a minute of the last of the three, and again by itself after every restart.

```powershell
.\tools\voice.ps1 status
```

says where it stands, what is missing, how loud the room is to the
microphone, and what was said to the Mirror lately. `.\tools\voice.ps1 off`
switches voice off, and `remove-model` takes the model off the Mirror.

## What it takes to be heard

### Choosing a wake phrase

In **Settings > Voice**, leave **Follow character** on to have the phrase
follow the selected character. Turn it off, enter one to four English words
(up to 64 characters), and choose **Save wake phrase** for a custom phrase.
For the previous behavior, enter `mirror`. A custom phrase does not change
when the character or the name on the glass changes. Turn **Follow
character** back on and save to restore the default.

With the assistant on, ask "Hey Mochi, change your wake phrase to hello
friend" or "Hello friend, use your character's name again". Its
`set_wake_phrase` tool is also available to [MCP agents](mcp.md). It cannot
switch voice on or off. The assistant tells you what to say next.

Saving the phrase briefly restarts listening, without changing the voice
switch. It survives app restarts, device reboots and updates. Installations
with no saved phrase use the new mascot-following default, not the old
"Mirror" name.

The installed speech model must know each word. The usual US English model
knows all four mascot names. If it does not know a custom word, **Voice**
reports the word it lacks; choose another phrase in the phone controls.
The agent tool restores the previous setting if the running recogniser
rejects a proposed phrase. With voice off or no model installed, a saved
phrase cannot be checked until listening starts.

A command counts only if all of this holds:

- It is addressed to the Mirror: the entire wake phrase comes first, in the same breath
  or up to six seconds before, or the assistant has just answered.
  "Hey Mochi, hey Mochi, go to sleep" is fine.
  "Mochi" alone is not the default phrase.
- The sentence is the command and nothing else. "Hey Mochi, go to sleep" in
  the middle of a longer sentence is talk.
- The recogniser is sure of every word. It reports how sure it is, and
  commands it has doubts about are dropped and counted as `unsure`.

The measurements below were made with the original "Mirror" wake word;
recognition across the room with the mascot phrases needs a trial on your
own Mirror. The command wordings were chosen so that no two commands sound alike. "Turn on" and
"turn off" were tried and taken for each other in noise, which is why sleep
and wake have the words they have.

The recogniser is told which sentences to expect, which is what lets a
processor from 2015 keep up. Told only the commands, it makes commands'
words of whatever it hears. It is therefore also given about 400 of the
commonest words of spoken English, so that talk has something better to be
taken for than the Mirror's name. Mirror Home drops those words unread.

In the trial on a Mirror ([Voice lab](voice-lab.md)), with a shorter list,
all 16 complete commands its owner spoke were understood, some of them from
across the room, and two minutes of conversation in the room set off
nothing. On a computer, with the same model and the list and rules above,
four hours of people reading aloud, half of them made to sound as if across
a room, set off no command. Three times in those four hours the recogniser
heard the Mirror's name followed by other words, which shows **Didn't catch
that** and does nothing else. Without the common words it was 23 times,
counting the name alone and commands in doubt.

What does not work:

- Speech while the Mirror itself plays something. Its microphones hear its
  speakers near full scale and the words do not survive. While it [speaks an
  answer](assistant.md#spoken-answers) it therefore does not listen at all.
- Languages other than English. The command list is English, and the usual
  model is for US English.
- A whisper, or a command spoken while someone else talks louder.

## What it costs the Mirror

The recogniser runs in a process of its own, apart from the dashboard. On a
first-generation Mirror it loads its model in about five seconds, holds
about 125 MB of the 930 MB of memory, and uses about half of one of the
four processor cores for as long as it listens: a third in a quiet room,
more while people talk. Unbroken speech takes it a third as long to
recognise as it lasts, so it catches up: it mostly keeps within a quarter
of a second of the microphone, and fell up to two seconds behind during
talk. The dashboard and its background video were measured beside it and
lost no frame.

Telling a voice from a noise is a second, much smaller piece of work: half a
megabyte in the app, about one more in memory. It runs only while the light
is on. What it takes is in the report of the
[control protocol](protocol.md#voice) as `voiceWorkMs`; on a desktop computer
it is 5 ms for each second of sound, and on a Mirror it has not been measured
yet.

If the recogniser stops, Android starts it again and the dashboard does not
notice. If it stops five times in ten minutes, Mirror Home leaves it alone
for ten minutes. Switched off, its process ends.

While Android installs an app, the recogniser stops and gives its memory
back, and it starts again when the installation has ended. This is for
updates of Mirror Home. Android 6 compiles an app as it installs it, and a
Mirror with voice listening has too little memory left for that: an update
ran one so short that Android stopped the factory launcher and the OTA
supervisor, and restarted Mirror Home four times, in the 44 seconds before
the update went in. With the recogniser out of the way, and with the
smaller app that 2.3.0 gives Android to compile, an update on the same
Mirror was in place in ten seconds and stopped nothing else.

## What the Mirror keeps

No sound. Of what it recognises, Mirror Home keeps, in memory until it
restarts:

- how many stretches of speech the recogniser heard, and how many of them
  were commands, the name alone, not understood, or too uncertain;
- the last twenty sentences that began with the Mirror's name, with every
  word that is not a command's word replaced by "unknown". Speech that was
  not addressed to it is counted and dropped.

Paired devices can read this, and the [health report](validation.md#the-health-report)
includes it.

The recogniser's process also holds the last half minute of sound in
memory, overwritten as it goes, and it is never written anywhere while
[the assistant](assistant.md) is off. With the assistant on, a request to
it is cut out of that half minute and sent to the companion.

## When it does not listen

`.\tools\voice.ps1 status` and the controls name one of these:

| State | Meaning | What to do |
|---|---|---|
| Off | Voice is switched off. Nothing listens. | Switch it on. |
| No speech model | Switched on, but no model is installed. | `.\tools\voice.ps1 install-model` |
| No permission | Android has not allowed Mirror Home the microphone. | Grant it; see above. |
| Paused | Android is installing an app, usually an update of Mirror Home, and the recogniser has stopped to leave it the memory. It starts again when the installation ends, and after three minutes at the latest. | Wait. |
| Starting, loading | The recogniser's process is starting or reading the model. | Wait a few seconds. |
| Listening | It works. If it adds that the microphone is silent, Android delivers no sound at all. | Restart the Mirror. |
| Error | The recogniser could not start, with the reason. "The speech model could not be loaded" means the installed model is damaged or not a Vosk model; install it again. Mirror Home tries again every half minute. | |

## Another speech model

`.\tools\voice.ps1 install-model --file MODEL.zip` sends any Vosk model
archive of up to 96 MB instead. It must be one of the small models, whose
graph comes in two parts (`graph/HCLr.fst` and `graph/Gr.fst`); only those
can be given a list of sentences to expect. Every word of the commands must
be in its vocabulary, so it must be an English model.

## For developers

The command list is `VoiceCommands.java`, the rules about the name are
`VoiceInterpreter.java`, and both have unit tests. The light is
`TalkLight.java`, which decides what it shows and knows nothing of Android,
and `TalkLightView.java`, which draws it; the bars are `SoundMeter.java` and
`SoundMeterView.java` in the same way. The recogniser's process reports
what it hears ten times a second while the light needs it (`Ear.java`): the
light comes on with the recogniser's guess at a sentence under way, which has
the name about a second before the finished sentence does. In four hours of
people reading aloud that guess was wrong 53 times, which is why the first
light is faint and the word **Listening** waits.

Whether a sound is a voice is said by [Silero VAD](https://github.com/snakers4/silero-vad)
6.3 (MIT licence), a network of 244,000 numbers that `SileroVad.java` computes
without a library. `tools/make_voice_detector.py` makes its weights,
`assets/voice-detector.bin`, from the published package. `VoiceWatch.java`
makes voices of what it says: one begins when the network is at least 70% sure
for a tenth of a second, and goes on while it is at least 35% sure. Within 0.9
seconds of a voice, 50% is enough for it to go on: from across an echoing
room the network wavers in the middle of a sentence. `RequestEnd.java` ends a
request 0.9 seconds after the last voice, which is when the light has run
out, or after twelve seconds where a voice never stops. In trials on a
computer it caught all 23 recordings of the owner's voice and all 864
synthetic commands, near and far. Of 2,000 recorded noises at two levels, it
took 3.8% for a voice, mostly coughs and sneezes, and 1.1% of those that
neither people nor animals made.

What becomes of a
sentence that is no command is in [The assistant](assistant.md#for-developers). The API is described in
[Control protocol](protocol.md#voice). The
[emulator suite](validation.md#how-the-suite-speaks) plays recordings to a
debug build in place of a microphone.
