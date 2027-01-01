package dev.mirror.repurpose;

import android.Manifest;
import android.app.ActivityManager;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.ServiceConnection;
import android.content.pm.PackageInstaller;
import android.content.pm.PackageManager;
import android.os.Bundle;
import android.os.Debug;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.Message;
import android.os.Messenger;
import android.os.RemoteException;
import android.os.SystemClock;
import android.util.Log;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.io.IOException;
import java.util.ArrayDeque;

/**
 * Spoken commands: keeps the recogniser's process running while voice is
 * switched on, a speech model is installed, the microphone may be used and
 * Android is installing nothing; decides what each recognised sentence means;
 * and carries commands out the way the controls would.
 */
public final class VoiceManager {
    /** Sent to the dashboard so that the glass can show what was heard. */
    static final String KIND_LISTENING = "listening";
    static final String KIND_COMMAND = "command";
    static final String KIND_NOT_UNDERSTOOD = "not-understood";
    /** The Mirror has stopped listening: what says that it listens leaves, an answer stays. */
    static final String KIND_RESTING = "resting";

    private static final String TAG = "VoiceManager";
    private static final long CHECK_INTERVAL_MS = 10_000L;
    private static final long RETRY_AFTER_ERROR_MS = 30_000L;
    /** A recogniser that stops this often is left alone for a while. */
    private static final int MAX_STOPS = 5;
    private static final long STOPS_WINDOW_MS = 10 * 60_000L;
    private static final int BRIGHTNESS_STEP = 40;
    /** Measuring another process's memory takes a tenth of a second on a Mirror. */
    private static final long MEMORY_INTERVAL_MS = 30_000L;
    private static final int MAX_RECENT = 20;
    /** The recogniser's process answers once whoever spoke has finished: within twelve seconds, or not at all. */
    private static final long CUT_TIMEOUT_MS = 16_000L;
    /** The panel says that the Mirror listens until it is told otherwise; no longer than this if it never is. */
    private static final long LISTENING_MILLIS = 30_000L;
    private static final long LOOK_AGAIN_MS = 250L;
    /** After this much quiet whoever said the name has stopped for the Mirror to answer it. */
    private static final int CHIME_AFTER_MS = 300;

    /** Told how many samples were written to the file; none if the sound is gone. */
    interface CutListener {
        void written(int samples);
    }

    private static volatile VoiceManager instance;

    private final Context context;
    private final ConfigStore configStore;
    private final VoiceModelStore models;
    private final VoiceInterpreter interpreter;
    private final VoiceStandDown standDown = new VoiceStandDown();
    private final Handler handler = new Handler(Looper.getMainLooper());
    private final Messenger incoming = new Messenger(new Handler(Looper.getMainLooper(), message -> {
        handleMessage(message);
        return true;
    }));
    private final ArrayDeque<JSONObject> recent = new ArrayDeque<>();
    private final ArrayDeque<Long> stops = new ArrayDeque<>();
    private final java.util.HashMap<String, CutListener> cuts = new java.util.HashMap<>();
    /**
     * Where the last request for the assistant ended in what the recogniser's
     * process heard. Its sentences up to there are that request's own words.
     */
    private volatile long requestEnd = -1;
    /** When the glass says to talk; it and what follows are the main thread's own. */
    private final TalkLight light = new TalkLight();
    private final SoundMeter meter = new SoundMeter();
    /** The name that was said alone, for the request that follows it. */
    private SpokenSpan name;
    /** Whether the panel says already that the Mirror listens. */
    private boolean saysListening;
    private boolean followed;
    /** Whether the chime has answered the name that is being said. */
    private boolean chimed;
    private int session;
    private long lightOnAt;
    /** Measured on the last occasion: from the name's first sound to the light, and from the last word to its end. */
    private volatile long nameToLightMs = -1;
    private volatile long wordsToDarkMs = -1;
    private final Runnable lookAgain = () -> {
        stopIfOver();
        follow();
    };
    private final Runnable check = new Runnable() {
        @Override
        public void run() {
            evaluate();
            handler.postDelayed(this, CHECK_INTERVAL_MS);
        }
    };
    private final ServiceConnection connection = new ServiceConnection() {
        @Override
        public void onServiceConnected(ComponentName name, IBinder binder) {
            synchronized (VoiceManager.this) {
                service = new Messenger(binder);
                serviceState = "";
                detail = "";
            }
            sendStart();
        }

        @Override
        public void onServiceDisconnected(ComponentName name) {
            recogniserStopped();
        }
    };

    private boolean started;
    private boolean bound;
    private boolean installing;
    private Messenger service;
    private String serviceState = "";
    private String detail = "";
    private int pid;
    private int restarts;
    private long modelLoadMs;
    private long errorAtElapsed;
    private long pausedUntilElapsed;
    private double levelDb = Double.NaN;
    private double peakDb = Double.NaN;
    private boolean silent;
    private double cpuShare = Double.NaN;
    private double voiceWorkMs = Double.NaN;
    private long behindMs;
    private long listenedMs;
    private long sentences;
    private long wakeWords;
    private long commands;
    private long notUnderstood;
    private long unsure;
    private long asked;
    private JSONObject lastCommand;
    private int measuredPid;
    private long measuredAtElapsed;
    private Object measuredPssKb = JSONObject.NULL;
    private String listeningPhrase;

    private VoiceManager(Context context) {
        this.context = context.getApplicationContext();
        configStore = new ConfigStore(this.context);
        interpreter = new VoiceInterpreter(configStore.getWakePhrase());
        models = new VoiceModelStore(new File(this.context.getFilesDir(), "voice"));
    }

    public static VoiceManager getInstance(Context context) {
        if (instance == null) {
            synchronized (VoiceManager.class) {
                if (instance == null) {
                    instance = new VoiceManager(context);
                }
            }
        }
        return instance;
    }

    /** The light that says when to talk, for a glass to show. Main thread only. */
    TalkLight light() {
        return light;
    }

    /** What the Mirror hears, for the panel to show while the light says to talk. Main thread only. */
    SoundMeter meter() {
        return meter;
    }

    /** Begins looking after the recogniser; called once when Mirror Home starts. */
    public synchronized void start() {
        if (started) {
            return;
        }
        started = true;
        models.recover();
        watchInstallations();
        handler.post(check);
    }

    /** Has voice step aside whenever Android installs an app; see {@link VoiceStandDown}. */
    private void watchInstallations() {
        try {
            PackageInstaller installer = context.getPackageManager().getPackageInstaller();
            installer.registerSessionCallback(new PackageInstaller.SessionCallback() {
                @Override
                public void onCreated(int sessionId) {
                    installationBegan(sessionId);
                }

                @Override
                public void onBadgingChanged(int sessionId) {
                }

                @Override
                public void onActiveChanged(int sessionId, boolean active) {
                    if (active) {
                        installationBegan(sessionId);
                    }
                }

                @Override
                public void onProgressChanged(int sessionId, float progress) {
                }

                @Override
                public void onFinished(int sessionId, boolean success) {
                    standDown.ended(sessionId);
                    evaluate();
                }
            }, handler);
            // One that was under way before Mirror Home started.
            for (PackageInstaller.SessionInfo session : installer.getAllSessions()) {
                if (session.isActive()) {
                    standDown.began(session.getSessionId(), SystemClock.elapsedRealtime());
                }
            }
        } catch (RuntimeException unavailable) {
            Log.w(TAG, "Unable to watch for installations", unavailable);
        }
    }

    private void installationBegan(int sessionId) {
        long now = SystemClock.elapsedRealtime();
        if (!standDown.active(now)) {
            Log.i(TAG, "An installation began; the recogniser steps aside");
        }
        standDown.began(sessionId, now);
        evaluate();
    }

    public void setEnabled(boolean enabled) {
        configStore.setVoiceEnabled(enabled);
        synchronized (this) {
            if (enabled) {
                // Switching it on again is also how an owner asks for another try.
                pausedUntilElapsed = 0;
                stops.clear();
            }
        }
        handler.post(this::evaluate);
    }

    public void setWakePhrase(String phrase) {
        configStore.setWakePhrase(phrase);
        refreshWakePhrase();
    }

    /** Also called when a mascot changes, so that an automatic phrase follows it immediately. */
    void refreshWakePhrase() {
        synchronized (this) {
            String wanted = configStore.getWakePhrase();
            interpreter.setWakePhrase(wanted);
            if (service != null && !wanted.equals(listeningPhrase)) {
                serviceState = "";
            }
        }
        handler.post(this::evaluate);
    }

    /**
     * Installs a speech model from a zip archive, replacing the one before.
     *
     * @throws IOException with the reason, if the archive is not a usable model
     */
    public JSONObject installModel(File archive, String sha256) throws IOException, JSONException {
        synchronized (this) {
            if (installing) {
                throw new IOException("Another speech model is being installed");
            }
            installing = true;
        }
        try {
            JSONObject installed = models.install(archive, sha256, System.currentTimeMillis());
            Log.i(TAG, "Speech model installed: " + installed.optString("name"));
            return installed;
        } finally {
            synchronized (this) {
                installing = false;
            }
            handler.post(() -> {
                // A recogniser that is running still holds the model from before.
                boolean running;
                synchronized (VoiceManager.this) {
                    running = service != null;
                }
                if (running) {
                    sendStart();
                }
                evaluate();
            });
        }
    }

    public boolean removeModel() {
        boolean removed = models.remove();
        handler.post(this::evaluate);
        return removed;
    }

    /** Takes a sentence as if the recogniser had heard it; for the validation suite. */
    void injectSentence(String text, double confidence) throws IOException {
        synchronized (this) {
            if (!VoiceService.STATE_LISTENING.equals(serviceState) || service == null) {
                throw new IOException("Voice is not listening");
            }
        }
        handler.post(() -> heard(
                new VoiceSentence(VoiceCommands.normalize(text), confidence, 0, 0),
                new SpokenSpan(-1, -1), 0, text));
    }

    /**
     * Has the recogniser hear a WAV file in place of the microphone; for the
     * validation suite, since an emulator has nothing to speak into.
     */
    void injectClip(File wav) throws IOException {
        Messenger target;
        synchronized (this) {
            target = VoiceService.STATE_LISTENING.equals(serviceState) ? service : null;
        }
        if (target == null) {
            throw new IOException("Voice is not listening");
        }
        Bundle data = new Bundle();
        data.putString(VoiceService.KEY_PATH, wav.getAbsolutePath());
        Message message = Message.obtain(null, VoiceService.MSG_CLIP);
        message.setData(data);
        try {
            target.send(message);
        } catch (RemoteException gone) {
            throw new IOException("Voice is not listening");
        }
    }

    /** Where voice stands, in brief: for the status, which the controls ask for every few seconds. */
    public synchronized JSONObject summary() throws JSONException {
        boolean enabled = configStore.isVoiceEnabled();
        boolean modelInstalled = models.installed();
        boolean permission = mayRecord();
        return new JSONObject()
                .put("enabled", enabled)
                .put("state", state(enabled, modelInstalled, permission))
                .put("detail", describeState(enabled, modelInstalled, permission))
                .put("wakePhrase", configStore.getWakePhrase())
                .put("wakePhraseDefault", configStore.getCustomWakePhrase().isEmpty());
    }

    public synchronized JSONObject snapshot() throws JSONException {
        boolean enabled = configStore.isVoiceEnabled();
        JSONObject model = models.describe();
        long left = light.leftMs(SystemClock.elapsedRealtime());
        boolean permission = mayRecord();
        JSONObject result = new JSONObject()
                .put("enabled", enabled)
                .put("state", state(enabled, model != null, permission))
                .put("detail", describeState(enabled, model != null, permission))
                .put("wakeWord", configStore.getWakePhrase())
                .put("wakePhrase", configStore.getWakePhrase())
                .put("wakePhraseDefault", configStore.getCustomWakePhrase().isEmpty())
                .put("defaultWakePhrase", configStore.getDefaultWakePhrase())
                .put("commands", VoiceCommands.describe(configStore.getWakePhrase()))
                .put("model", model == null ? JSONObject.NULL : model)
                .put("maxModelBytes", VoiceModelArchive.MAX_ARCHIVE_BYTES)
                .put("permissionGranted", permission)
                .put("process", new JSONObject()
                        .put("pid", pid == 0 ? JSONObject.NULL : pid)
                        .put("pssKb", pid == 0 ? JSONObject.NULL : processPssKb(pid))
                        .put("restarts", restarts))
                .put("recogniser", new JSONObject()
                        .put("modelLoadMs", modelLoadMs == 0 ? JSONObject.NULL : modelLoadMs)
                        .put("cpuShare", number(cpuShare, 100))
                        .put("voiceWorkMs", number(voiceWorkMs, 10))
                        .put("behindMs", behindMs)
                        .put("listenedSeconds", listenedMs / 1000))
                .put("microphone", new JSONObject()
                        .put("levelDb", number(levelDb, 10))
                        .put("peakDb", number(peakDb, 10))
                        .put("silent", silent))
                .put("light", new JSONObject()
                        .put("state", light.phase().name().toLowerCase(java.util.Locale.ROOT))
                        .put("lit", light.on() ? number(light.lit(), 100) : 0)
                        .put("leftMs", left < 0 ? JSONObject.NULL : left)
                        .put("afterNameMs", nameToLightMs < 0 ? JSONObject.NULL : nameToLightMs)
                        .put("afterWordsMs", wordsToDarkMs < 0 ? JSONObject.NULL : wordsToDarkMs)
                        .put("frames", light.frames())
                        .put("slowFrames", light.slowFrames()))
                .put("counts", new JSONObject()
                        .put("sentences", sentences)
                        .put("wakeWords", wakeWords)
                        .put("commands", commands)
                        .put("notUnderstood", notUnderstood)
                        .put("unsure", unsure)
                        .put("asked", asked))
                .put("lastCommand", lastCommand == null ? JSONObject.NULL : lastCommand)
                .put("recent", new JSONArray(recent))
                .put("testHooks", BuildConfig.DEBUG);
        return result;
    }

    /** One word for where voice stands, for the controls and the health report. */
    private String state(boolean enabled, boolean modelInstalled, boolean permission) {
        if (!enabled) {
            return "off";
        }
        if (!modelInstalled) {
            return "no-model";
        }
        if (!permission) {
            return "no-permission";
        }
        if (standDown.active(SystemClock.elapsedRealtime())) {
            return "paused";
        }
        if (SystemClock.elapsedRealtime() < pausedUntilElapsed) {
            return "error";
        }
        if (service == null || serviceState.isEmpty() || VoiceService.STATE_STOPPED.equals(serviceState)) {
            return "starting";
        }
        return serviceState;
    }

    private String describeState(boolean enabled, boolean modelInstalled, boolean permission) {
        switch (state(enabled, modelInstalled, permission)) {
            case "off":
                return "Voice commands are switched off";
            case "no-model":
                return "No speech model is installed";
            case "no-permission":
                return "Mirror Home may not use the microphone";
            case "paused":
                return "Paused while an update is installed";
            case "error":
                return SystemClock.elapsedRealtime() < pausedUntilElapsed
                        ? "The recogniser stopped " + MAX_STOPS + " times; trying again later"
                        : detail;
            case VoiceService.STATE_LOADING:
                return "Loading the speech model";
            case VoiceService.STATE_LISTENING:
                return silent ? "Listening, but the microphone is silent" : "Listening";
            default:
                return "Starting";
        }
    }

    private boolean mayRecord() {
        return context.checkSelfPermission(Manifest.permission.RECORD_AUDIO)
                == PackageManager.PERMISSION_GRANTED;
    }

    private Object processPssKb(int processId) {
        long now = SystemClock.elapsedRealtime();
        if (processId == measuredPid && now - measuredAtElapsed < MEMORY_INTERVAL_MS) {
            return measuredPssKb;
        }
        ActivityManager manager = (ActivityManager) context.getSystemService(Context.ACTIVITY_SERVICE);
        Debug.MemoryInfo[] memory = manager == null
                ? null
                : manager.getProcessMemoryInfo(new int[]{processId});
        measuredPid = processId;
        measuredAtElapsed = now;
        measuredPssKb = memory == null || memory.length == 0
                ? JSONObject.NULL
                : (Object) memory[0].getTotalPss();
        return measuredPssKb;
    }

    private static Object number(double value, int scale) throws JSONException {
        return Double.isNaN(value) || Double.isInfinite(value)
                ? JSONObject.NULL
                : (Object) (Math.round(value * scale) / (double) scale);
    }

    /** Starts or stops the recogniser to match what is wanted. Runs on the main thread. */
    private void evaluate() {
        boolean wanted;
        boolean retry;
        synchronized (this) {
            long now = SystemClock.elapsedRealtime();
            wanted = started
                    && configStore.isVoiceEnabled()
                    && !installing
                    && models.installed()
                    && mayRecord()
                    && !standDown.active(now)
                    && now >= pausedUntilElapsed;
            retry = wanted
                    && service != null
                    && VoiceService.STATE_ERROR.equals(serviceState)
                    && now - errorAtElapsed >= RETRY_AFTER_ERROR_MS;
        }
        if (wanted && !bound) {
            bound = context.bindService(
                    new Intent(context, VoiceService.class), connection, Context.BIND_AUTO_CREATE);
            if (!bound) {
                Log.e(TAG, "Unable to start the recogniser's process");
            }
        } else if (!wanted && bound) {
            unbind();
        } else if (retry) {
            sendStart();
        } else if (wanted && service != null && !configStore.getWakePhrase().equals(listeningPhrase)) {
            sendStart();
        }
    }

    private void unbind() {
        if (!bound) {
            return;
        }
        Messenger target;
        synchronized (this) {
            target = service;
            service = null;
            serviceState = "";
            pid = 0;
            levelDb = Double.NaN;
            peakDb = Double.NaN;
            cpuShare = Double.NaN;
            silent = false;
        }
        if (target != null) {
            try {
                target.send(Message.obtain(null, VoiceService.MSG_STOP));
            } catch (RemoteException gone) {
                // It has stopped already.
            }
        }
        context.unbindService(connection);
        bound = false;
        stopListening();
    }

    private void sendStart() {
        Messenger target;
        String phrase;
        synchronized (this) {
            target = service;
            phrase = configStore.getWakePhrase();
            listeningPhrase = phrase;
            interpreter.setWakePhrase(phrase);
            interpreter.reset();
            serviceState = "";
            // Listening that starts afresh counts its sound from nothing again.
            requestEnd = -1;
        }
        stopListening();
        if (target == null) {
            return;
        }
        Bundle data = new Bundle();
        data.putString(VoiceService.KEY_MODEL, models.directory().getAbsolutePath());
        data.putString(VoiceService.KEY_GRAMMAR, VoiceCommands.grammar(phrase));
        data.putString(VoiceService.KEY_WAKE_PHRASE, phrase);
        data.putInt(VoiceService.KEY_SESSION, ++session);
        Message message = Message.obtain(null, VoiceService.MSG_START);
        message.setData(data);
        message.replyTo = incoming;
        try {
            target.send(message);
        } catch (RemoteException gone) {
            recogniserStopped();
        }
    }

    /** The recogniser's process ended by itself. Android starts it again while it is wanted. */
    private void recogniserStopped() {
        boolean giveUp;
        synchronized (this) {
            service = null;
            serviceState = "";
            pid = 0;
            restarts++;
            long now = SystemClock.elapsedRealtime();
            stops.addLast(now);
            while (!stops.isEmpty() && now - stops.peekFirst() > STOPS_WINDOW_MS) {
                stops.removeFirst();
            }
            giveUp = stops.size() >= MAX_STOPS;
            if (giveUp) {
                pausedUntilElapsed = now + STOPS_WINDOW_MS;
                stops.clear();
            }
        }
        stopListening();
        Log.w(TAG, "The recogniser's process stopped" + (giveUp ? "; leaving it for a while" : ""));
        if (giveUp) {
            handler.post(this::evaluate);
        }
    }

    private void handleMessage(Message message) {
        Bundle data = message.getData();
        if (message.what != VoiceService.MSG_CUT_DONE && data.getInt(VoiceService.KEY_SESSION, 0) != session) {
            // From listening that has been started anew since: its places in the sound mean nothing now.
            return;
        }
        switch (message.what) {
            case VoiceService.MSG_STATE:
                if (!configStore.getWakePhrase().equals(data.getString(VoiceService.KEY_WAKE_PHRASE))) {
                    break;
                }
                synchronized (this) {
                    serviceState = data.getString(VoiceService.KEY_STATE, "");
                    detail = data.getString(VoiceService.KEY_DETAIL, "");
                    pid = data.getInt(VoiceService.KEY_PID, 0);
                    long loadMs = data.getLong(VoiceService.KEY_LOAD_MS, 0);
                    if (loadMs > 0) {
                        modelLoadMs = loadMs;
                    }
                    if (VoiceService.STATE_ERROR.equals(serviceState)) {
                        errorAtElapsed = SystemClock.elapsedRealtime();
                    }
                    // What the process held while it loaded says nothing about now.
                    measuredPid = 0;
                }
                break;
            case VoiceService.MSG_STATS:
                synchronized (this) {
                    levelDb = data.getDouble(VoiceService.KEY_LEVEL_DB, Double.NaN);
                    peakDb = data.getDouble(VoiceService.KEY_PEAK_DB, Double.NaN);
                    silent = data.getBoolean(VoiceService.KEY_SILENT, false);
                    cpuShare = data.getDouble(VoiceService.KEY_CPU_SHARE, Double.NaN);
                    voiceWorkMs = data.getDouble(VoiceService.KEY_VOICE_WORK_MS, voiceWorkMs);
                    behindMs = data.getLong(VoiceService.KEY_BEHIND_MS, 0);
                    listenedMs = data.getLong(VoiceService.KEY_LISTENED_MS, 0);
                }
                break;
            case VoiceService.MSG_SENTENCE:
                try {
                    if (!configStore.getWakePhrase().equals(data.getString(VoiceService.KEY_WAKE_PHRASE))) {
                        break;
                    }
                    VoiceSentence sentence = VoiceSentence.parse(
                            data.getString(VoiceService.KEY_JSON, "{}"), configStore.getWakePhrase());
                    if (sentence != null && Double.isNaN(sentence.nameConfidence)
                            && !data.getBoolean(VoiceService.KEY_SPOKEN, true)) {
                        // Words made of a quiet room or a noise, which would otherwise pass for a request where none needs a name.
                        light.passOver(SystemClock.elapsedRealtime());
                    } else if (sentence != null) {
                        heard(
                                sentence,
                                new SpokenSpan(
                                        data.getLong(VoiceService.KEY_FROM, -1),
                                        data.getLong(VoiceService.KEY_TO, -1)),
                                data.getLong(VoiceService.KEY_AGE_MS, sentence.endMs - sentence.startMs),
                                null);
                    }
                } catch (JSONException malformed) {
                    Log.w(TAG, "The recogniser reported something unreadable", malformed);
                }
                break;
            case VoiceService.MSG_EAR:
                hears(
                        data.getInt(VoiceService.KEY_HEARING, Ear.NOTHING),
                        data.getFloatArray(VoiceService.KEY_LOUDNESS),
                        data.getBoolean(VoiceService.KEY_VOICE, false),
                        data.getInt(VoiceService.KEY_QUIET_MS, 0));
                break;
            case VoiceService.MSG_CUT_DONE:
                String written = data.getString(VoiceService.KEY_PATH, "");
                if (cuts.containsKey(written)) {
                    requestEnd = Math.max(requestEnd, data.getLong(VoiceService.KEY_TO, -1));
                    wordsToDarkMs = data.getInt(VoiceService.KEY_QUIET_MS, -1);
                }
                cutDone(written, data.getInt(VoiceService.KEY_SAMPLES, 0));
                break;
            default:
                break;
        }
    }

    /**
     * Has the recogniser's process write a request to a file: what it heard
     * from its first word, past the last one so far, until whoever spoke has
     * finished. The listener is told on the main thread, also when nothing could be
     * written. Until then, and up to where the request ended, the
     * recogniser's sentences are taken as the request's own words.
     */
    void cut(SpokenSpan span, File file, CutListener listener) {
        Messenger target;
        synchronized (this) {
            target = service;
        }
        String path = file.getAbsolutePath();
        cuts.put(path, listener);
        if (target == null) {
            handler.post(() -> cutDone(path, 0));
            return;
        }
        Bundle data = new Bundle();
        data.putLong(VoiceService.KEY_NAME_FROM, span.nameFrom);
        data.putLong(VoiceService.KEY_NAME_TO, span.nameTo);
        data.putLong(VoiceService.KEY_FROM, span.from);
        data.putLong(VoiceService.KEY_TO, span.to);
        data.putInt(VoiceService.KEY_SESSION, session);
        data.putString(VoiceService.KEY_PATH, path);
        Message message = Message.obtain(null, VoiceService.MSG_CUT);
        message.setData(data);
        message.replyTo = incoming;
        try {
            target.send(message);
        } catch (RemoteException gone) {
            handler.post(() -> cutDone(path, 0));
            return;
        }
        handler.postDelayed(() -> cutDone(path, 0), CUT_TIMEOUT_MS);
    }

    /** Runs on the main thread, once per request whichever comes first: the file or the wait's end. */
    private void cutDone(String path, int samples) {
        CutListener listener = cuts.remove(path);
        if (listener != null) {
            if (cuts.isEmpty()) {
                // The Mirror has the request: from here on whoever spoke waits.
                stopListening();
            }
            listener.written(samples);
        }
    }

    /**
     * The assistant has answered: what is said next needs no name. Main thread.
     *
     * @param question whether it asked something
     * @return for how long somebody may begin, in milliseconds; 0 if the Mirror does not listen
     */
    long awaitAnswer(boolean question) {
        long now = SystemClock.elapsedRealtime();
        synchronized (this) {
            // Somebody who is speaking to it already is not interrupted by an answer to what was before.
            if (!VoiceService.STATE_LISTENING.equals(serviceState) || !cuts.isEmpty()) {
                return 0;
            }
            if (interpreter.windowOpen(now)) {
                // It has just been called again, and waits for that request.
                saysListening = false;
                return interpreter.openUntil() - now;
            }
            interpreter.awaitAnswer(now, question);
        }
        // An answer gives way to "Hearing you" when somebody speaks on; a question stays while it is answered.
        saysListening = question;
        light.waitFor(now, interpreter.openUntil(), false);
        chime(false);
        follow();
        return VoiceInterpreter.awaitedMs(question);
    }

    /**
     * The name was said and, as it turned out, nothing after it: the Mirror
     * listens for what follows, as when it hears the name alone. Main thread.
     */
    void called() {
        long now = SystemClock.elapsedRealtime();
        synchronized (this) {
            if (!VoiceService.STATE_LISTENING.equals(serviceState) || !cuts.isEmpty()) {
                return;
            }
            interpreter.called(now);
        }
        listenOn(now, KIND_LISTENING);
    }

    /** Whether the Mirror listens for a request, or takes one down. Main thread. */
    boolean attends() {
        return light.attends();
    }

    /** What the microphone hears, from moment to moment while it matters. */
    private void hears(int hearing, float[] loudness, boolean voice, int quietMs) {
        long now = SystemClock.elapsedRealtime();
        boolean dark = !light.on();
        meter.hear(now, loudness, voice, quietMs);
        light.hear(now, hearing, voice, quietMs);
        if (dark && light.on()) {
            lightOnAt = now;
        }
        if (!light.on()) {
            chimed = false;
        } else if (!chimed && light.phase() == TalkLight.Phase.MAYBE
                && hearing == Ear.NAME && quietMs >= CHIME_AFTER_MS) {
            chimed = true;
            chime(false);
        }
        sayListening(now);
        stopIfOver();
        follow();
    }

    /** Plays the chime though it may be switched off, for whoever sets it. Any thread. */
    boolean chime() {
        return chime(true);
    }

    /**
     * Chimes: it is somebody's turn to speak. Only ever while nobody does,
     * for the microphones hear the speakers louder than a voice.
     */
    private boolean chime(boolean asked) {
        if (!SoundManager.getInstance(context).chime(asked)) {
            return false;
        }
        tell(Message.obtain(null, VoiceService.MSG_CHIME, (int) SoundManager.CHIME_HEARD_MS, 0));
        return true;
    }

    /**
     * Rings once for a timer, if nobody is being listened to.
     *
     * @param anyway whether it is the first ring, which waits for nobody
     * @return whether it rang, or would have with the sound on
     */
    boolean ring(boolean anyway) {
        if (!anyway && light.on()) {
            return false;
        }
        if (SoundManager.getInstance(context).ring()) {
            tell(Message.obtain(null, VoiceService.MSG_CHIME, (int) SoundManager.RING_HEARD_MS, 0));
        }
        return true;
    }

    /** The Mirror speaks for as long as this from now, and what the microphones hear is nobody. Any thread. */
    void speaking(long millis) {
        tell(Message.obtain(null, VoiceService.MSG_SPEAKING, (int) millis, 0));
    }

    private void tell(Message message) {
        Messenger target;
        synchronized (this) {
            target = service;
        }
        if (target != null) {
            try {
                target.send(message);
            } catch (RemoteException gone) {
                // Its end is reported by itself.
            }
        }
    }

    /** Has the panel say that the Mirror listens, once somebody is plainly speaking to it. */
    private void sayListening(long now) {
        if (!saysListening && light.spokenTo(now)) {
            saysListening = true;
            show(KIND_LISTENING, LISTENING_MILLIS);
        }
    }

    /** Has the recogniser's process say what it hears for as long as the light is on. */
    private void follow() {
        boolean wanted = light.on();
        handler.removeCallbacks(lookAgain);
        if (wanted) {
            // Whatever becomes of that process, the light goes out in time.
            handler.postDelayed(lookAgain, LOOK_AGAIN_MS);
        }
        if (wanted == followed) {
            return;
        }
        followed = wanted;
        tell(Message.obtain(null, VoiceService.MSG_FOLLOW, wanted ? 1 : 0, 0));
    }

    private void stopIfOver() {
        if (light.over(SystemClock.elapsedRealtime())) {
            stopListening();
        }
    }

    /**
     * The light goes out, the panel no longer says that the Mirror listens,
     * and nothing said from here on is for it without its name. Main thread.
     */
    private void stopListening() {
        boolean attended = attends();
        synchronized (this) {
            interpreter.reset();
        }
        light.end(SystemClock.elapsedRealtime());
        name = null;
        saysListening = false;
        follow();
        if (attended) {
            show(KIND_RESTING, 0L);
        }
    }

    /** The Mirror was called and listens for what follows. */
    private void listenOn(long now, String kind) {
        long until;
        synchronized (this) {
            until = interpreter.openUntil();
        }
        light.waitFor(now, until, true);
        if (!chimed) {
            chime(false);
        }
        chimed = false;
        saysListening = true;
        show(kind, KIND_LISTENING.equals(kind) ? LISTENING_MILLIS : until - now);
        follow();
    }

    /**
     * Decides what a sentence means and acts on it. Runs on the main thread.
     *
     * @param span where the sentence lies in what the recogniser's process heard
     * @param ageMs how long ago it began
     * @param injected the words as a debug build was handed them, or null
     */
    private void heard(VoiceSentence sentence, SpokenSpan span, long ageMs, String injected) {
        if (injected == null && (!cuts.isEmpty() || (span.known() && span.to <= requestEnd))) {
            // More of a request that is being taken down, or has been.
            synchronized (this) {
                sentences++;
            }
            return;
        }
        // Timed by when it arrives, less how old it is by then: the
        // recogniser's own clock starts afresh with each start.
        long now = SystemClock.elapsedRealtime();
        long began = now - Math.max(0, ageMs);
        AssistantManager assistant = AssistantManager.getInstance(context);
        VoiceInterpreter.Outcome outcome;
        synchronized (this) {
            outcome = interpreter.heard(
                    sentence.text,
                    sentence.lowestConfidence,
                    sentence.nameConfidence,
                    began,
                    now,
                    assistant.available());
            sentences++;
        }
        if (outcome.kind != VoiceInterpreter.Kind.OTHER && outcome.kind != VoiceInterpreter.Kind.UNSURE) {
            // Whoever speaks to the Mirror has heard its timer, whatever they say.
            TimerBell.getInstance(context).answer();
        }
        String caption = null;
        switch (outcome.kind) {
            case COMMAND:
                caption = carryOut(outcome.command, wordingOf(sentence.text));
                synchronized (this) {
                    commands++;
                    try {
                        lastCommand = new JSONObject()
                                .put("id", outcome.command.id)
                                .put("at", System.currentTimeMillis())
                                .put("shown", caption);
                    } catch (JSONException impossible) {
                        lastCommand = null;
                    }
                }
                stopListening();
                GlassCaption.show(KIND_COMMAND, caption, 0L, moodOf(outcome.command));
                break;
            case WAKE:
                synchronized (this) {
                    wakeWords++;
                }
                assistant.cancelAfterShown();
                AutomationManager.getInstance(context).wakeForVoice();
                if (light.phase() == TalkLight.Phase.MAYBE) {
                    nameToLightMs = Math.max(0, lightOnAt - began);
                }
                listenOn(now, KIND_LISTENING);
                name = span;
                break;
            case NOT_UNDERSTOOD:
                synchronized (this) {
                    notUnderstood++;
                }
                assistant.cancelAfterShown();
                listenOn(now, KIND_NOT_UNDERSTOOD);
                break;
            case UNSURE:
                synchronized (this) {
                    unsure++;
                }
                light.passOver(now);
                follow();
                break;
            case ASK:
                synchronized (this) {
                    asked++;
                }
                assistant.cancelAfterShown();
                boolean called = VoiceInterpreter.AFTER_NAME.equals(outcome.addressed);
                SpokenSpan request = called ? span.after(name) : span;
                name = null;
                saysListening = called;
                if (request.known()) {
                    light.take(now);
                    follow();
                } else {
                    stopListening();
                }
                assistant.heardRequest(
                        this,
                        request,
                        request.hasName() ? VoiceInterpreter.BY_NAME : outcome.addressed,
                        injected);
                break;
            default:
                light.passOver(now);
                follow();
                break;
        }
        if (outcome.kind != VoiceInterpreter.Kind.OTHER) {
            remember(sentence, outcome, caption);
        }
    }

    private synchronized void remember(
            VoiceSentence sentence, VoiceInterpreter.Outcome outcome, String shown) {
        try {
            // Only what was said to the Mirror is kept, and only its words from the command list.
            recent.addLast(new JSONObject()
                    .put("at", System.currentTimeMillis())
                    .put("heard", VoiceCommands.withoutOtherWords(sentence.text, configStore.getWakePhrase()))
                    .put("confidence", number(sentence.lowestConfidence, 100))
                    .put("outcome", outcome.kind.name().toLowerCase(java.util.Locale.ROOT).replace('_', '-'))
                    .put("command", outcome.command == null ? JSONObject.NULL : outcome.command.id)
                    .put("shown", shown == null ? JSONObject.NULL : shown));
        } catch (JSONException impossible) {
            return;
        }
        while (recent.size() > MAX_RECENT) {
            recent.removeFirst();
        }
    }

    /**
     * Carries a command out the way the controls would.
     *
     * @return what to show on the glass
     */
    private String carryOut(VoiceCommands.Command command, String wording) {
        AutomationManager automation = AutomationManager.getInstance(context);
        AssistantManager assistant = AssistantManager.getInstance(context);
        assistant.cancelAfterShown();
        if (command == VoiceCommands.Command.SLEEP) {
            automation.setManualSleeping(true);
            return command.caption;
        }
        if (command == VoiceCommands.Command.GOOD_NIGHT) {
            if (assistant.available() && !automation.isSleeping()) {
                // Told what tomorrow holds first; then the Mirror goes dark.
                assistant.shortcut(command.id, wording, () -> automation.setManualSleeping(true));
            } else {
                automation.setManualSleeping(true);
            }
            return command.caption;
        }
        // Whoever speaks to the Mirror stands before it: anything but "sleep"
        // wakes a dark Mirror, and keeps a lit one awake as being seen does.
        boolean wasSleeping = automation.isSleeping();
        automation.wakeForPresence();
        switch (command) {
            case BRIGHTER:
                return wasSleeping
                        ? VoiceCommands.Command.WAKE.caption
                        : changeBrightness(automation, BRIGHTNESS_STEP, command.caption, "Brightest");
            case DIMMER:
                return wasSleeping
                        ? VoiceCommands.Command.WAKE.caption
                        : changeBrightness(automation, -BRIGHTNESS_STEP, command.caption, "Dimmest");
            case LOUDER:
                return volume(SoundManager.getInstance(context).step(1));
            case QUIETER:
                return volume(SoundManager.getInstance(context).step(-1));
            case NEXT_VIDEO:
                return nextVideo(command.caption);
            default:
                if (command.greets() && assistant.available()) {
                    assistant.shortcut(command.id, wording, null);
                }
                return command.caption;
        }
    }

    /** How the caption of a command is meant: a greeting is returned, and sleep is sleep. */
    private static String moodOf(VoiceCommands.Command command) {
        if (command == VoiceCommands.Command.SLEEP || command == VoiceCommands.Command.GOOD_NIGHT) {
            return GlassCaption.MOOD_SLEEP;
        }
        return command.greets() ? GlassCaption.MOOD_GREET : "";
    }

    /** A sentence without the Mirror's name before it: the words of the command themselves. */
    private String wordingOf(String sentence) {
        return WakePhrase.withoutLeading(sentence, configStore.getWakePhrase());
    }

    private static String volume(int inForce) {
        return inForce == 0 ? "Sound off" : inForce == SoundLevel.LOUDEST ? "Loudest" : "Volume " + inForce;
    }

    private static String changeBrightness(
            AutomationManager automation, int step, String caption, String atLimit) {
        int before = automation.awakeBrightness();
        int after = automation.stepWakeBrightness(step);
        if (after == AutomationManager.BRIGHTNESS_FOLLOWS_LIGHT) {
            return "Set by the room\u2019s light";
        }
        return after == before ? atLimit : caption;
    }

    private String nextVideo(String caption) {
        if (!"video".equals(configStore.getDashboardLayout().backgroundMode())
                || !configStore.getDashboardUrl().isEmpty()) {
            return "No video to change";
        }
        try {
            BackgroundVideoLibrary library = BackgroundVideoLibrary.getInstance(context);
            JSONObject document = library.document();
            JSONArray videos = document.getJSONArray("videos");
            if (videos.length() < 2) {
                return "No other video";
            }
            String showing = document.optString("effectiveId", "");
            int index = -1;
            for (int position = 0; position < videos.length(); position++) {
                if (videos.getJSONObject(position).getString("id").equals(showing)) {
                    index = position;
                }
            }
            String next = videos.getJSONObject((index + 1) % videos.length()).getString("id");
            if (!library.activate(next)) {
                return "No other video";
            }
            Intent changed = new Intent(ControlServerService.ACTION_CONFIGURATION_CHANGED);
            changed.setPackage(context.getPackageName());
            context.sendBroadcast(changed);
            return caption;
        } catch (IOException | JSONException | IllegalArgumentException error) {
            Log.w(TAG, "Unable to change the background video", error);
            return "No other video";
        }
    }

    private static void show(String kind, long millis) {
        GlassCaption.show(kind, "", millis);
    }
}
