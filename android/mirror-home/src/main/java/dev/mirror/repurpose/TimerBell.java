package dev.mirror.repurpose;

import android.content.Context;
import android.content.SharedPreferences;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * Rings the timers among the {@link Moments} when they run out, whatever the
 * hour: it lights a dark display for as long as a timer rings, and rings
 * until somebody speaks to the Mirror, takes the timer down or a minute has
 * passed. It also keeps the timers across a restart. All of this is the
 * Mirror's own doing, so that a timer needs nothing else to be running.
 */
final class TimerBell {
    /** From one ring to the next: long enough between them to call the Mirror. */
    private static final long BETWEEN_RINGS_MS = 4_000L;
    /** How often it looks whether it may ring, while a timer rings. */
    private static final long LOOK_MS = 1_000L;
    /** The longest it waits for a timer without looking at the clock, which may be set meanwhile. */
    private static final long LONGEST_WAIT_MS = 10_000L;
    private static final String PREFERENCES = "mirror_home_timers";
    private static final String KEY_TIMERS = "timers";

    private static volatile TimerBell instance;

    private final Context context;
    private final SharedPreferences preferences;
    private final Moments moments = Moments.getInstance();
    private final Handler handler = new Handler(Looper.getMainLooper());
    private final Runnable look = this::look;

    private boolean ringing;
    private long rangAt;
    /** The end of the last timer that the display was lit for. */
    private long litUntil;
    private String kept;

    private TimerBell(Context context) {
        this.context = context.getApplicationContext();
        preferences = this.context.getSharedPreferences(PREFERENCES, Context.MODE_PRIVATE);
    }

    static TimerBell getInstance(Context context) {
        if (instance == null) {
            synchronized (TimerBell.class) {
                if (instance == null) {
                    instance = new TimerBell(context);
                }
            }
        }
        return instance;
    }

    /** Takes up the timers of before; called once when Mirror Home starts. */
    void start() {
        kept = preferences.getString(KEY_TIMERS, "[]");
        try {
            moments.restore(new JSONArray(kept), System.currentTimeMillis());
        } catch (JSONException unreadable) {
            kept = "";
        }
        moments.onChange(() -> handler.post(look));
        handler.post(look);
    }

    /** Somebody has heard it: what rings now is silent from here on. Any thread. */
    void answer() {
        moments.answer(System.currentTimeMillis());
    }

    private void look() {
        handler.removeCallbacks(look);
        long now = System.currentTimeMillis();
        keep(now);
        long until = moments.ringsUntil(now);
        if (until > 0) {
            ring(now, until);
        } else {
            ringing = false;
            litUntil = 0;
        }
        long next = moments.nextEnd(now);
        if (until > 0) {
            handler.postDelayed(look, LOOK_MS);
        } else if (next > 0) {
            handler.postDelayed(look, Math.min(LONGEST_WAIT_MS, next - now));
        }
    }

    private void ring(long now, long until) {
        if (until > litUntil) {
            litUntil = until;
            AutomationManager.getInstance(context).lightFor(until - now);
        }
        long elapsed = SystemClock.elapsedRealtime();
        boolean first = !ringing;
        if (!first && (elapsed - rangAt < BETWEEN_RINGS_MS || AssistantManager.getInstance(context).speaking())) {
            return;
        }
        if (VoiceManager.getInstance(context).ring(first)) {
            rangAt = elapsed;
            ringing = true;
        }
        if (first) {
            try {
                Journal.note(context, "home", "timer rang", new JSONObject()
                        .put("volume", SoundManager.getInstance(context).inForce()));
            } catch (JSONException impossible) {
                // A number always fits.
            }
        }
    }

    private void keep(long now) {
        String timers = moments.timers(now).toString();
        if (!timers.equals(kept)) {
            kept = timers;
            preferences.edit().putString(KEY_TIMERS, timers).apply();
        }
    }
}
