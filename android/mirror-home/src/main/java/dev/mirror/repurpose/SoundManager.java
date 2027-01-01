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
 * Keeps the Mirror as loud as its owner wants it, and plays its
 * sounds. The volume is put on Android's own media volume, through which
 * films, casts and those sounds all pass, so that nothing plays past it.
 */
public final class SoundManager {
    /** How long after it is asked for the chime may still be heard: Android is slow to begin, and rooms echo. */
    static final long CHIME_HEARD_MS = 1_200L;
    /** The same for one ring of a timer. */
    static final long RING_HEARD_MS = 1_800L;

    private static final String TAG = "SoundManager";
    private static final int STREAM = AudioManager.STREAM_MUSIC;
    private static final int CLIP_RATE = 48_000;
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
    private final Clip chime = new Clip(Chime::samples);
    private final Clip ring = new Clip(Chime::ring);
    private boolean started;
    private int chimes;
    private int rings;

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
                .put("rings", rings)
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
        if ((!asked && !configStore.getSoundLevel().chime) || !play(chime)) {
            return false;
        }
        chimes++;
        return true;
    }

    /**
     * Rings once for a timer that has run out. Whoever set it wants to hear
     * it, so this does not ask whether the chime is switched on.
     *
     * @return whether it plays
     */
    synchronized boolean ring() {
        if (!play(ring)) {
            return false;
        }
        rings++;
        return true;
    }

    private boolean play(Clip clip) {
        if (inForce() == 0) {
            return false;
        }
        apply();
        try {
            clip.play();
            return true;
        } catch (RuntimeException unavailable) {
            Log.w(TAG, "A sound could not be played", unavailable);
            clip.release();
            return false;
        }
    }

    /** One of the Mirror's own sounds. Made when it is first played and kept: making it takes longer than playing it may wait. */
    private static final class Clip {
        interface Source {
            short[] samples(int rate);
        }

        private final Source source;
        private AudioTrack track;

        Clip(Source source) {
            this.source = source;
        }

        void play() {
            if (track == null) {
                short[] sound = source.samples(CLIP_RATE);
                AudioTrack made = new AudioTrack(
                        STREAM, CLIP_RATE, AudioFormat.CHANNEL_OUT_MONO, AudioFormat.ENCODING_PCM_16BIT,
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
        }

        void release() {
            if (track != null) {
                track.release();
                track = null;
            }
        }
    }

    private int minuteOfDay(long now) {
        return configStore.getUtcOffsetTimeline().minuteOfDayAt(now);
    }
}