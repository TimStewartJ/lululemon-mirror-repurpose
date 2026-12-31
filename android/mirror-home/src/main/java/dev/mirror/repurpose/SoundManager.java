package dev.mirror.repurpose;

import android.content.Context;
import android.media.AudioFormat;
import android.media.AudioManager;
import android.media.AudioTrack;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;

import org.json.JSONException;
import org.json.JSONObject;

/**
 * Keeps the Mirror as loud as its owner wants it, and plays its chime. The
 * volume is put on Android's own media volume, through which films, casts
 * and the chime all pass, so that nothing plays past it.
 */
public final class SoundManager {
    /** How long after it is asked for the chime may still be heard: Android is slow to begin, and rooms echo. */
    static final long CHIME_HEARD_MS = 1_200L;

    private static final String TAG = "SoundManager";
    private static final int STREAM = AudioManager.STREAM_MUSIC;
    private static final int CHIME_RATE = 48_000;
    /** The night begins and ends within this of its time. */
    private static final long CHECK_INTERVAL_MS = 30_000L;
    private static volatile SoundManager instance;

    private final Context context;
    private final ConfigStore configStore;
    private final AudioManager audio;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private final Runnable check = new Runnable() {
        @Override
        public void run() {
            apply();
            handler.postDelayed(this, CHECK_INTERVAL_MS);
        }
    };
    /** Made for the first chime and kept: making it takes longer than playing it may wait. */
    private AudioTrack track;
    private boolean started;
    private int chimes;

    private SoundManager(Context context) {
        this.context = context.getApplicationContext();
        configStore = new ConfigStore(this.context);
        audio = (AudioManager) this.context.getSystemService(Context.AUDIO_SERVICE);
    }

    public static SoundManager getInstance(Context context) {
        if (instance == null) {
            synchronized (SoundManager.class) {
                if (instance == null) {
                    instance = new SoundManager(context);
                }
            }
        }
        return instance;
    }

    /** Begins looking after the volume; called once when Mirror Home starts. */
    public synchronized void start() {
        if (!started) {
            started = true;
            handler.post(check);
        }
    }

    /**
     * Changes the settings that {@code body} names.
     *
     * @throws IllegalArgumentException with the reason, if one of them cannot be
     */
    public synchronized JSONObject update(JSONObject body) throws JSONException {
        boolean spoke = configStore.getSoundLevel().speak;
        configStore.setSoundLevel(configStore.getSoundLevel().with(body, System.currentTimeMillis()));
        apply();
        // Only when it is switched off: a voice can be tried although answers are not spoken.
        if (spoke && !configStore.getSoundLevel().speak) {
            silence();
        }
        return snapshot();
    }

    /**
     * A step louder or quieter than it is heard now.
     *
     * @return the volume that holds from now on
     */
    synchronized int step(int by) {
        long now = System.currentTimeMillis();
        configStore.setSoundLevel(configStore.getSoundLevel().step(by, now, minuteOfDay(now)));
        apply();
        return inForce();
    }

    synchronized int inForce() {
        long now = System.currentTimeMillis();
        return configStore.getSoundLevel().inForce(now, minuteOfDay(now));
    }

    /** Whether answers are said aloud: somebody switched that on, and it would be heard. */
    synchronized boolean speaks() {
        return configStore.getSoundLevel().speak && inForce() > 0;
    }

    /** The name of the voice that was chosen for them; empty for the companion's own. */
    synchronized String voice() {
        return configStore.getSoundLevel().voice;
    }

    public synchronized JSONObject snapshot() throws JSONException {
        long now = System.currentTimeMillis();
        SoundLevel level = configStore.getSoundLevel();
        return level.toJson()
                .put("inForce", level.inForce(now, minuteOfDay(now)))
                .put("chimes", chimes)
                .put("nightLimitHolds", level.limited(now, minuteOfDay(now)))
                .put("system", new JSONObject()
                        .put("step", audio.getStreamVolume(STREAM))
                        .put("steps", audio.getStreamMaxVolume(STREAM)));
    }

    /** Puts the volume that holds now on Android's own. */
    private synchronized void apply() {
        try {
            int wanted = SoundLevel.systemStep(inForce(), audio.getStreamMaxVolume(STREAM));
            if (audio.getStreamVolume(STREAM) != wanted) {
                audio.setStreamVolume(STREAM, wanted, 0);
            }
        } catch (RuntimeException refused) {
            Log.w(TAG, "Android did not take the volume", refused);
        }
        if (inForce() == 0) {
            silence();
        }
    }

    private void silence() {
        handler.post(() -> AssistantManager.getInstance(context).silence());
    }

    /**
     * Plays the chime, if it is to be heard.
     *
     * @param asked whether somebody asked to hear it, though it is switched off
     * @return whether it plays
     */
    synchronized boolean chime(boolean asked) {
        if ((!asked && !configStore.getSoundLevel().chime) || inForce() == 0) {
            return false;
        }
        apply();
        try {
            if (track == null) {
                short[] sound = Chime.samples(CHIME_RATE);
                AudioTrack made = new AudioTrack(
                        STREAM, CHIME_RATE, AudioFormat.CHANNEL_OUT_MONO, AudioFormat.ENCODING_PCM_16BIT,
                        sound.length * 2, AudioTrack.MODE_STATIC);
                if (made.write(sound, 0, sound.length) != sound.length) {
                    made.release();
                    throw new IllegalStateException("The speakers could not be opened");
                }
                track = made;
            } else {
                track.stop();
                track.reloadStaticData();
            }
            track.play();
            chimes++;
            return true;
        } catch (RuntimeException unavailable) {
            Log.w(TAG, "The chime could not be played", unavailable);
            if (track != null) {
                track.release();
                track = null;
            }
            return false;
        }
    }

    private int minuteOfDay(long now) {
        return configStore.getUtcOffsetTimeline().minuteOfDayAt(now);
    }
}