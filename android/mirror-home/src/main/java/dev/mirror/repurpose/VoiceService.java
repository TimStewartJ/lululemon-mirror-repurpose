package dev.mirror.repurpose;

import android.Manifest;
import android.app.Service;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.MediaRecorder;
import android.os.Bundle;
import android.os.Debug;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.Message;
import android.os.Messenger;
import android.os.Process;
import android.os.RemoteException;
import android.os.SystemClock;
import android.util.Log;

import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.InputStream;

/**
 * Hears the microphone and turns speech into sentences, in a process of its
 * own. It only reports what it hears; {@link VoiceManager} in the dashboard's
 * process decides what that means. No sound is stored or leaves the device.
 *
 * <p>Measured on a Mirror: recognising everything the microphone hears takes
 * a third of one of its four cores, and the model about 120 MB.
 */
public final class VoiceService extends Service {
    static final String PROCESS_SUFFIX = ":voice";
    static final int SAMPLE_RATE = 16_000;

    /** To the service: a model folder and a list of sentences; replies go to {@code replyTo}. */
    static final int MSG_START = 1;
    static final int MSG_STOP = 2;
    /** To the service: a WAV file to hear in place of the microphone (debug builds). */
    static final int MSG_CLIP = 3;
    /**
     * Asks for a request as a WAV file: the sound from {@link #KEY_FROM}, past
     * {@link #KEY_TO}, to where {@link RequestEnd} finds that whoever spoke
     * has finished. Answered with {@link #MSG_CUT_DONE} once that is known.
     */
    static final int MSG_CUT = 4;
    /**
     * Whether what the microphone hears is wanted from moment to moment, as
     * {@link #MSG_EAR}; {@code arg1} is 1 for yes. Without it, and while no
     * request is being taken down, only the Mirror's name is reported so.
     */
    static final int MSG_FOLLOW = 5;
    /** The Mirror's own chime may be heard for as many milliseconds from now as {@code arg1} says. */
    static final int MSG_CHIME = 6;
    /** The Mirror speaks, or its room still echoes: until {@code arg1} milliseconds from now nothing is heard. */
    static final int MSG_SPEAKING = 7;
    /** From the service. */
    static final int MSG_STATE = 10;
    static final int MSG_SENTENCE = 11;
    static final int MSG_STATS = 12;
    static final int MSG_CUT_DONE = 13;
    /** What is heard at this moment, ten times a second while anybody needs it; see {@link Ear}. */
    static final int MSG_EAR = 14;

    static final String KEY_MODEL = "model";
    static final String KEY_GRAMMAR = "grammar";
    static final String KEY_WAKE_PHRASE = "wakePhrase";
    /** Which stretch of listening something belongs to: each counts its sound from nothing. */
    static final String KEY_SESSION = "session";
    static final String KEY_PATH = "path";
    static final String KEY_STATE = "state";
    static final String KEY_DETAIL = "detail";
    static final String KEY_PID = "pid";
    static final String KEY_LOAD_MS = "loadMs";
    static final String KEY_JSON = "json";
    /**
     * Where a sentence lies in the sound, in samples since listening began: from a
     * little before it began to the end of its last word; -1 if unknown.
     */
    static final String KEY_FROM = "from";
    static final String KEY_TO = "to";
    /** Where the name lies that came before a request, if that was a sentence of its own; else -1. */
    static final String KEY_NAME_FROM = "nameFrom";
    static final String KEY_NAME_TO = "nameTo";
    /** How long ago a sentence began, in milliseconds; missing if unknown. */
    static final String KEY_AGE_MS = "ageMs";
    /** Whether anybody spoke where the recogniser puts a sentence. */
    static final String KEY_SPOKEN = "spoken";
    static final String KEY_HEARING = "hearing";
    static final String KEY_LOUDNESS = "loudness";
    /** Whether somebody is speaking, and for how long nobody has been: a voice, not a noise. */
    static final String KEY_VOICE = "voice";
    static final String KEY_QUIET_MS = "quietMs";
    static final String KEY_SAMPLES = "samples";
    static final String KEY_LEVEL_DB = "levelDb";
    static final String KEY_PEAK_DB = "peakDb";
    static final String KEY_SILENT = "silent";
    static final String KEY_CPU_SHARE = "cpuShare";
    /** How much work it is to tell a voice from a noise: milliseconds for each second of sound; missing until known. */
    static final String KEY_VOICE_WORK_MS = "voiceWorkMs";
    static final String KEY_BEHIND_MS = "behindMs";
    static final String KEY_LISTENED_MS = "listenedMs";

    static final String STATE_LOADING = "loading";
    static final String STATE_LISTENING = "listening";
    static final String STATE_ERROR = "error";
    static final String STATE_STOPPED = "stopped";

    private static final String TAG = "VoiceService";
    /** The sound is taken a tenth of a second at a time. */
    static final int CHUNK_SAMPLES = SAMPLE_RATE / 10;
    /** Room for sound that waits while the processor is busy, so that it is late rather than lost. */
    private static final int BUFFER_SECONDS = 10;
    private static final long STATS_INTERVAL_MS = 5_000L;
    private static final double SILENCE_DB = -120.0;
    /** A request for the assistant is cut out of the last half minute of sound. */
    static final int RING_SECONDS = 30;
    /**
     * Sound kept before a sentence's first word. The recogniser places the
     * first word of speech it does not know late, by as much as the word:
     * with half a second, a request heard at a real Mirror arrived without
     * its first word, "Can". A second of quiet costs the companion nothing.
     */
    private static final int LEAD_SAMPLES = SAMPLE_RATE;
    /** How long the process waits to be wanted again before it ends. */
    private static final long EXIT_DELAY_MS = 2_000L;

    /** Services alive in this process; only its main thread counts them. */
    private static int alive;

    private final Handler handler = new Handler(Looper.getMainLooper(), message -> {
        handle(message);
        return true;
    });
    private final Messenger messenger = new Messenger(handler);
    private Listening listening;

    /** Whether this process is the recogniser's, which runs none of Mirror Home's other parts. */
    static boolean isVoiceProcess() {
        byte[] name = new byte[256];
        try (FileInputStream input = new FileInputStream("/proc/self/cmdline")) {
            int length = Math.max(0, input.read(name));
            int end = 0;
            while (end < length && name[end] != 0) {
                end++;
            }
            return new String(name, 0, end, java.nio.charset.StandardCharsets.UTF_8).endsWith(PROCESS_SUFFIX);
        } catch (IOException unreadable) {
            return false;
        }
    }

    @Override
    public void onCreate() {
        super.onCreate();
        alive++;
    }

    @Override
    public IBinder onBind(Intent intent) {
        return messenger.getBinder();
    }

    @Override
    public boolean onUnbind(Intent intent) {
        stopListening();
        return false;
    }

    @Override
    public void onDestroy() {
        stopListening();
        alive--;
        // Switched off means gone: Android would otherwise keep the process, and
        // whatever the recogniser's libraries still hold, for as long as it pleases.
        handler.postDelayed(() -> {
            if (alive == 0) {
                Process.killProcess(Process.myPid());
            }
        }, EXIT_DELAY_MS);
        super.onDestroy();
    }

    private void handle(Message message) {
        Bundle data = message.getData();
        switch (message.what) {
            case MSG_START:
                stopListening();
                listening = new Listening(
                        new File(data.getString(KEY_MODEL, "")),
                        data.getString(KEY_GRAMMAR, "[]"),
                        data.getString(KEY_WAKE_PHRASE, "hey mirror"),
                        data.getInt(KEY_SESSION, 0),
                        message.replyTo);
                listening.start();
                break;
            case MSG_STOP:
                stopListening();
                break;
            case MSG_CLIP:
                if (BuildConfig.DEBUG && listening != null) {
                    listening.hear(new File(data.getString(KEY_PATH, "")));
                }
                break;
            case MSG_CUT:
                Cut cut = new Cut(
                        SpokenSpan.of(
                                data.getLong(KEY_NAME_FROM, -1),
                                data.getLong(KEY_NAME_TO, -1),
                                data.getLong(KEY_FROM, -1),
                                data.getLong(KEY_TO, -1)),
                        data.getString(KEY_PATH, ""),
                        message.replyTo);
                if (listening == null || listening.session != data.getInt(KEY_SESSION, 0)
                        || !cut.span.known() || cut.path.isEmpty()) {
                    cut.answer(0, -1, -1);
                } else {
                    listening.cut(cut);
                }
                break;
            case MSG_FOLLOW:
                if (listening != null) {
                    listening.followed = message.arg1 == 1;
                }
                break;
            case MSG_CHIME:
                if (listening != null) {
                    listening.chimeFrom = SystemClock.elapsedRealtime();
                    listening.chimeUntil = listening.chimeFrom + message.arg1;
                }
                break;
            case MSG_SPEAKING:
                if (listening != null) {
                    long from = SystemClock.elapsedRealtime();
                    if (from > listening.speakingUntil) {
                        listening.speakingFrom = from;
                    }
                    listening.speakingUntil = from + message.arg1;
                }
                break;
            default:
                break;
        }
    }

    /** A request that the dashboard's process waits for as a file. */
    private static final class Cut {
        final SpokenSpan span;
        final String path;
        private final Messenger client;

        Cut(SpokenSpan span, String path, Messenger client) {
            this.span = span;
            this.path = path;
            this.client = client;
        }

        /** Writes the sound to the file and says how much it is, and where it ends. */
        void write(SoundRing ring, long end, int quietMs) {
            short[] samples = span.sound(ring, end);
            int written = 0;
            if (samples.length > 0) {
                try (java.io.FileOutputStream output = new java.io.FileOutputStream(path)) {
                    output.write(SoundRing.wav(samples, SAMPLE_RATE));
                    written = samples.length;
                } catch (IOException error) {
                    Log.w(TAG, "Unable to write what was heard", error);
                }
            }
            answer(written, end, quietMs);
        }

        /** @param quietMs for how long it had been quiet when the end was known; -1 if there was none */
        void answer(int samples, long end, int quietMs) {
            if (client == null) {
                return;
            }
            Bundle data = new Bundle();
            data.putString(KEY_PATH, path);
            data.putInt(KEY_SAMPLES, samples);
            data.putLong(KEY_TO, end);
            data.putInt(KEY_QUIET_MS, quietMs);
            Message done = Message.obtain(null, MSG_CUT_DONE);
            done.setData(data);
            try {
                client.send(done);
            } catch (RemoteException gone) {
                // The dashboard's process has ended; nobody waits for the file.
                new File(path).delete();
            }
        }
    }

    private void stopListening() {
        Listening previous = listening;
        listening = null;
        if (previous == null) {
            return;
        }
        previous.stopRequested = true;
        try {
            // The microphone has to be free before it is opened again.
            previous.join(3_000L);
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
        }
    }

    /** One stretch of listening, from loading the model to letting go of the microphone. */
    private final class Listening extends Thread {
        private final File model;
        private final String grammar;
        private final String wakePhrase;
        final int session;
        private final Messenger client;
        private final Object clipLock = new Object();
        /** Kept in memory only; see {@link SoundRing}. */
        final SoundRing ring = new SoundRing(SAMPLE_RATE * RING_SECONDS);
        private short[] clip;
        private int clipOffset;
        /** A request that was asked for and that the listening thread has not taken up yet. */
        private Cut wanted;
        /** The request whose end is being listened for; the listening thread's own. */
        private Cut cutting;
        private RequestEnd ending;
        /** What is heard from moment to moment; the listening thread's own. */
        private final Ear ear = new Ear();
        private int reportedHearing = Ear.NOTHING;
        /** Whether what is heard is a voice; asked only while that matters. */
        private VoiceWatch voice;
        private long voiceWorkNanos;
        private long voiceWorkSamples;
        volatile boolean followed;
        private volatile long chimeFrom;
        private volatile long chimeUntil = -1;
        private volatile long speakingFrom;
        private volatile long speakingUntil = -1;
        volatile boolean stopRequested;

        Listening(File model, String grammar, String wakePhrase, int session, Messenger client) {
            super("voice-listening");
            this.session = session;
            this.model = model;
            this.grammar = grammar;
            this.wakePhrase = wakePhrase;
            this.client = client;
        }

        void cut(Cut cut) {
            Cut replaced;
            synchronized (clipLock) {
                replaced = wanted;
                wanted = cut;
            }
            if (replaced != null) {
                replaced.answer(0, -1, -1);
            }
        }

        void hear(File wav) {
            try {
                short[] samples = VoiceClip.read(wav);
                synchronized (clipLock) {
                    clip = samples;
                    clipOffset = 0;
                }
            } catch (IOException error) {
                Log.w(TAG, "Unable to read the clip to hear", error);
            } finally {
                wav.delete();
            }
        }

        @Override
        public void run() {
            VoskRecognizer recognizer = null;
            AudioRecord microphone = null;
            long began = SystemClock.elapsedRealtime();
            long loadMs = 0;
            try {
                report(STATE_LOADING, "", 0);
                recognizer = new VoskRecognizer(model, grammar, wakePhrase);
                try (InputStream weights = getAssets().open(SileroVad.ASSET_NAME)) {
                    voice = new VoiceWatch(new SileroVad(weights));
                }
                loadMs = SystemClock.elapsedRealtime() - began;
                microphone = openMicrophone();
                report(STATE_LISTENING, "", loadMs);
                listen(recognizer, microphone);
                report(STATE_STOPPED, "", loadMs);
            } catch (Throwable error) {
                // Also a library that this device cannot load: the dashboard carries on without voice.
                Log.e(TAG, "Listening ended", error);
                report(STATE_ERROR, explain(error), loadMs);
            } finally {
                if (microphone != null) {
                    if (microphone.getRecordingState() == AudioRecord.RECORDSTATE_RECORDING) {
                        microphone.stop();
                    }
                    microphone.release();
                }
                if (recognizer != null) {
                    recognizer.close();
                }
                // Nobody is left to hear the end of a request.
                Cut unanswered;
                synchronized (clipLock) {
                    unanswered = wanted;
                    wanted = null;
                }
                if (unanswered != null) {
                    unanswered.answer(0, -1, -1);
                }
                if (cutting != null) {
                    cutting.answer(0, -1, -1);
                    cutting = null;
                }
            }
        }

        /**
         * Looks after a request that is being waited for: takes it up, and
         * writes it out once whoever spoke has finished.
         *
         * @param wordsUnderWay whether the recogniser holds words of a sentence it has not ended
         * @param wordEnd where that sentence's last word ended; -1 if it named no place
         * @param lastWordEnd where the last word of any sentence so far ended
         */
        private void attend(int read, boolean wordsUnderWay, long wordEnd, long lastWordEnd) {
            Cut asked;
            synchronized (clipLock) {
                asked = wanted;
                wanted = null;
            }
            long heard = ring.written();
            if (asked != null) {
                if (cutting != null) {
                    cutting.write(ring, heard, ending.quietMs(heard));
                }
                cutting = asked;
                // A sentence may have ended since the one that was asked about.
                ending = new RequestEnd(
                        asked.span.from, Math.min(heard - read, Math.max(asked.span.to, lastWordEnd)));
            }
            if (cutting == null) {
                return;
            }
            if (wordEnd >= 0) {
                ending.sentence(wordEnd);
            }
            long end = ending.heard(heard, voice.lastVoice(heard), wordsUnderWay);
            if (end >= 0) {
                cutting.write(ring, end, ending.quietMs(heard));
                cutting = null;
                ending = null;
            }
        }

        /** Has the detector listen along for as long as anybody needs to know whether there is a voice. */
        private void listenForVoice(short[] chunk, int read, int hearing, boolean own) {
            boolean asked;
            synchronized (clipLock) {
                asked = wanted != null;
            }
            if (hearing < Ear.NAME && !followed && cutting == null && !asked) {
                voice.stop();
                return;
            }
            long began = Debug.threadCpuTimeNanos();
            if (!voice.on()) {
                long before = ring.written() - read;
                short[] lately = ring.copy(before - VoiceWatch.WARM_UP_SAMPLES, before);
                voice.start(lately, before);
                voiceWorkSamples += lately.length;
            }
            if (own) {
                // The Mirror's own chime or speech.
                voice.hearNothing(read);
            } else {
                voice.hear(chunk, read);
            }
            voiceWorkSamples += read;
            voiceWorkNanos += Debug.threadCpuTimeNanos() - began;
        }

        /** Says what is heard at this moment, if anybody needs to know. */
        private void report(int hearing) {
            boolean name = hearing >= Ear.NAME || reportedHearing >= Ear.NAME;
            reportedHearing = hearing;
            if (!name && !followed && cutting == null) {
                return;
            }
            Bundle data = new Bundle();
            data.putInt(KEY_HEARING, hearing);
            data.putFloatArray(KEY_LOUDNESS, ear.loudness());
            data.putBoolean(KEY_VOICE, voice.voice());
            // Of a request that is being taken down, what counts is what will end it.
            data.putInt(KEY_QUIET_MS,
                    cutting == null ? voice.quietMs(ring.written()) : ending.quietMs(ring.written()));
            send(MSG_EAR, data);
        }

        private AudioRecord openMicrophone() throws IOException {
            if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
                throw new SecurityException("The microphone permission has not been granted");
            }
            int minimum = AudioRecord.getMinBufferSize(
                    SAMPLE_RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT);
            if (minimum <= 0) {
                throw new IOException("This device offers no 16 kHz microphone");
            }
            AudioRecord microphone = new AudioRecord(
                    MediaRecorder.AudioSource.VOICE_RECOGNITION,
                    SAMPLE_RATE,
                    AudioFormat.CHANNEL_IN_MONO,
                    AudioFormat.ENCODING_PCM_16BIT,
                    Math.max(minimum * 4, SAMPLE_RATE * 2 * BUFFER_SECONDS));
            if (microphone.getState() != AudioRecord.STATE_INITIALIZED) {
                microphone.release();
                throw new IOException("The microphone could not be opened");
            }
            microphone.startRecording();
            if (microphone.getRecordingState() != AudioRecord.RECORDSTATE_RECORDING) {
                microphone.release();
                throw new IOException("Recording did not start; something else may hold the microphone");
            }
            return microphone;
        }

        private void listen(VoskRecognizer recognizer, AudioRecord microphone) throws IOException {
            short[] chunk = new short[CHUNK_SAMPLES];
            long began = SystemClock.elapsedRealtime();
            long samplesRead = 0;
            // The ring's count at the first sample of the recogniser in use.
            long recogniserBegan = ring.written();
            // Where the last word of the last sentence ended.
            long lastWordEnd = 0;
            // Where the recogniser ended its last sentence.
            long sentenceFrom = 0;
            long startDelay = -1;
            long behindMs = 0;
            long periodBegan = began;
            long periodCpu = Process.getElapsedCpuTime();
            double sumSquares = 0;
            long measured = 0;
            int peak = 0;
            while (!stopRequested) {
                int read = microphone.read(chunk, 0, chunk.length);
                if (read < 0) {
                    throw new IOException("Reading the microphone failed with code " + read);
                }
                if (read == 0) {
                    continue;
                }
                samplesRead += read;
                long now = SystemClock.elapsedRealtime();
                // Sound that waited to be read arrives later than it was made.
                long late = now - began - samplesRead * 1000 / SAMPLE_RATE;
                if (startDelay < 0) {
                    startDelay = late;
                }
                behindMs = Math.max(behindMs, late - startDelay);
                replaceWithClip(chunk, read);
                for (int index = 0; index < read; index++) {
                    int sample = chunk[index];
                    sumSquares += (double) sample * sample;
                    peak = Math.max(peak, Math.abs(sample));
                }
                measured += read;
                // By when the sound was made, which may be a while ago.
                long madeAt = now - Math.max(0, late - startDelay);
                boolean speaking = madeAt >= speakingFrom && madeAt <= speakingUntil;
                if (speaking) {
                    ear.hush(chunk, read);
                }
                ring.write(chunk, read);
                boolean own = speaking || (madeAt >= chimeFrom && madeAt <= chimeUntil
                        && Chime.heardIn(chunk, read, SAMPLE_RATE));
                if (own) {
                    ear.hearChime(read);
                } else {
                    ear.hear(chunk, read);
                }
                boolean ended = recognizer.accept(chunk, read);
                int hearing = ended
                        ? Ear.NOTHING
                        : Ear.hearing(recognizer.wordsUnderWay(), wakePhrase);
                listenForVoice(chunk, read, hearing, own);
                long wordEnd = -1;
                if (!ended && hearing != Ear.NOTHING && voice.on()
                        && voice.lastVoice(ring.written()) > sentenceFrom
                        && ring.written() - voice.lastVoice(ring.written()) >= RequestEnd.QUIET_SAMPLES) {
                    // Whoever spoke has finished. In a noise the recogniser would go on looking for words.
                    ended = true;
                    hearing = Ear.NOTHING;
                }
                if (ended) {
                    sentenceFrom = ring.written();
                    String json = recognizer.result();
                    Bundle sentence = new Bundle();
                    sentence.putString(KEY_JSON, json);
                    sentence.putString(KEY_WAKE_PHRASE, wakePhrase);
                    long[] place = place(json, recogniserBegan, ring.written());
                    if (place[1] >= 0) {
                        long spokenFrom = ear.began(place[0], place[1]);
                        // Dishes make words too, and where no name is needed they would be a request.
                        sentence.putBoolean(KEY_SPOKEN, voice.knows(place[1])
                                ? voice.heardIn(place[0], place[1] + CHUNK_SAMPLES)
                                : ear.spoken(place[0], place[1]));
                        sentence.putLong(KEY_AGE_MS, (ring.written() - spokenFrom) * 1000 / SAMPLE_RATE
                                + Math.max(0, late - startDelay));
                        // With a little before it, but not into the sentence before it.
                        place[0] = Math.min(place[1], Math.max(Math.max(0, spokenFrom - LEAD_SAMPLES), lastWordEnd));
                        wordEnd = place[1];
                        lastWordEnd = wordEnd;
                    }
                    sentence.putLong(KEY_FROM, place[0]);
                    sentence.putLong(KEY_TO, place[1]);
                    send(MSG_SENTENCE, sentence);
                    if (recognizer.position() == 0) {
                        recogniserBegan = ring.written();
                    }
                }
                attend(read, hearing != Ear.NOTHING, wordEnd, lastWordEnd);
                report(hearing);
                if (now - periodBegan >= STATS_INTERVAL_MS) {
                    long cpu = Process.getElapsedCpuTime();
                    Bundle stats = new Bundle();
                    stats.putDouble(KEY_LEVEL_DB, decibels(Math.sqrt(sumSquares / Math.max(1, measured))));
                    stats.putDouble(KEY_PEAK_DB, decibels(peak));
                    stats.putBoolean(KEY_SILENT, peak == 0);
                    stats.putDouble(KEY_CPU_SHARE, (cpu - periodCpu) / (double) Math.max(1, now - periodBegan));
                    if (voiceWorkSamples > 0) {
                        stats.putDouble(KEY_VOICE_WORK_MS,
                                voiceWorkNanos / 1e6 * SAMPLE_RATE / voiceWorkSamples);
                    }
                    stats.putLong(KEY_BEHIND_MS, behindMs);
                    stats.putLong(KEY_LISTENED_MS, now - began);
                    send(MSG_STATS, stats);
                    periodBegan = now;
                    periodCpu = cpu;
                    sumSquares = 0;
                    measured = 0;
                    peak = 0;
                    behindMs = 0;
                }
            }
        }

        /** While a clip is being heard, its sound takes the place of the microphone's. */
        private void replaceWithClip(short[] chunk, int count) {
            synchronized (clipLock) {
                if (clip == null) {
                    return;
                }
                int available = Math.min(count, clip.length - clipOffset);
                System.arraycopy(clip, clipOffset, chunk, 0, available);
                java.util.Arrays.fill(chunk, available, count, (short) 0);
                clipOffset += available;
                if (clipOffset >= clip.length) {
                    clip = null;
                }
            }
        }

        private void report(String state, String detail, long loadMs) {
            Bundle data = new Bundle();
            data.putString(KEY_STATE, state);
            data.putString(KEY_DETAIL, detail);
            data.putInt(KEY_PID, Process.myPid());
            data.putLong(KEY_LOAD_MS, loadMs);
            data.putString(KEY_WAKE_PHRASE, wakePhrase);
            send(MSG_STATE, data);
        }

        private void send(int what, Bundle data) {
            data.putInt(KEY_SESSION, session);
            Message message = Message.obtain(null, what);
            message.setData(data);
            try {
                client.send(message);
            } catch (RemoteException gone) {
                // The dashboard's process has ended; there is nobody to listen for.
                stopRequested = true;
            }
        }
    }

    /**
     * Where the recogniser puts a sentence in the sound, from its first word
     * to the end of its last, in samples since listening began.
     *
     * @param json the recogniser's result, whose word times count from its first sample
     * @param recogniserBegan the count of samples heard when that recogniser began
     * @param heard the count of samples heard by now
     * @return first and one past the last sample; -1 for both if the result names no times
     */
    static long[] place(String json, long recogniserBegan, long heard) {
        try {
            VoiceSentence sentence = VoiceSentence.parse(json, "");
            if (sentence == null || sentence.endMs <= sentence.startMs) {
                return new long[]{-1, -1};
            }
            long from = recogniserBegan + sentence.startMs * SAMPLE_RATE / 1000;
            long to = Math.min(heard, recogniserBegan + sentence.endMs * SAMPLE_RATE / 1000);
            return new long[]{Math.max(0, Math.min(from, to)), to};
        } catch (org.json.JSONException unreadable) {
            return new long[]{-1, -1};
        }
    }

    /** Why listening ended, in words for the controls. */
    static String explain(Throwable error) {
        String message = error.getMessage();
        if (error instanceof LinkageError) {
            return "The speech recogniser does not run on this device";
        }
        if ((error instanceof IOException || error instanceof SecurityException)
                && message != null && !message.isEmpty()) {
            return message;
        }
        return error.getClass().getSimpleName() + (message == null ? "" : ": " + message);
    }

    static double decibels(double level) {
        return level < 1 ? SILENCE_DB : Math.round(200.0 * Math.log10(level / 32768.0)) / 10.0;
    }
}
