package dev.mirror.repurpose;

import org.json.JSONException;
import org.json.JSONObject;

/**
 * How loud the Mirror may be, whether it chimes, and
 * whether it says its answers aloud and in which voice: one volume for
 * everything it plays, from 0 for silence to 10, whether it is muted, and a
 * limit that holds at night. As stored, as the API has it, and as it works
 * out at a moment of the day; it knows nothing of Android.
 *
 * <p>The limit holds from the beginning of the night until somebody changes
 * the volume: whoever turns it up for a film at eleven means it, and
 * tomorrow night the limit is back.
 */
final class SoundLevel {
    static final int LOUDEST = 10;
    /** Quiet: a Mirror's speakers are loud in a room. */
    static final SoundLevel FIRST = new SoundLevel(3, false, 0L, true, 22 * 60, 7 * 60, 1, false, false, "");

    private static final int DAY_MINUTES = 24 * 60;
    /**
     * Android's steps for the volumes 0 to 10, of 15: one by one where it is
     * quiet, since a Mirror is too loud for its room from the middle on.
     */
    private static final int[] STEPS = {0, 1, 2, 3, 4, 5, 6, 8, 10, 12, 15};

    final int volume;
    final boolean muted;
    /** When somebody last set the volume. */
    final long setAt;
    final boolean nightOn;
    final int nightFrom;
    final int nightUntil;
    final int nightVolume;
    final boolean chime;
    /** Whether the assistant's answers are said aloud. */
    final boolean speak;
    /** The name of the companion's voice that says them; empty for the companion's own choice. */
    final String voice;

    private SoundLevel(
            int volume, boolean muted, long setAt,
            boolean nightOn, int nightFrom, int nightUntil, int nightVolume, boolean chime,
            boolean speak, String voice) {
        this.volume = volume;
        this.muted = muted;
        this.setAt = setAt;
        this.nightOn = nightOn;
        this.nightFrom = nightFrom;
        this.nightUntil = nightUntil;
        this.nightVolume = nightVolume;
        this.chime = chime;
        this.speak = speak;
        this.voice = voice;
    }

    /** Reads what {@link #stored} wrote; what it usually is at first where that cannot be read. */
    static SoundLevel parse(String stored) {
        try {
            JSONObject value = new JSONObject(stored);
            return FIRST.with(value, value.optLong("setAt", 0L));
        } catch (JSONException | IllegalArgumentException unreadable) {
            return FIRST;
        }
    }

    String stored() {
        try {
            return toJson().put("setAt", setAt).toString();
        } catch (JSONException impossible) {
            return "";
        }
    }

    /** The settings, as the API has them. */
    JSONObject toJson() throws JSONException {
        return new JSONObject()
                .put("volume", volume)
                .put("muted", muted)
                .put("chime", chime)
                .put("speak", speak)
                .put("voice", voice)
                .put("night", new JSONObject()
                        .put("enabled", nightOn)
                        .put("from", time(nightFrom))
                        .put("until", time(nightUntil))
                        .put("volume", nightVolume));
    }

    /**
     * These settings with those that {@code body} names changed. A volume
     * that is asked for is to be heard, so it ends a mute unless the body
     * says otherwise.
     *
     * @throws IllegalArgumentException with the reason, if one of them cannot be
     */
    SoundLevel with(JSONObject body, long now) {
        JSONObject night = body.optJSONObject("night");
        if (body.has("night") && night == null) {
            throw new IllegalArgumentException("night has enabled, from, until and volume");
        }
        if (night == null) {
            night = new JSONObject();
        }
        int from = night.has("from") ? minutes(night, "from") : nightFrom;
        int until = night.has("until") ? minutes(night, "until") : nightUntil;
        if (from == until) {
            throw new IllegalArgumentException("night.from and night.until must differ");
        }
        return new SoundLevel(
                level(body, "volume", volume),
                flag(body, "muted", muted && !body.has("volume")),
                body.has("volume") ? now : setAt,
                flag(night, "enabled", nightOn),
                from,
                until,
                level(night, "volume", nightVolume),
                flag(body, "chime", chime),
                flag(body, "speak", speak),
                name(body, "voice", voice));
    }

    /** One step up or down from what is heard now. Louder ends a mute, and is then as loud as it was before. */
    SoundLevel step(int by, long now, int minuteOfDay) {
        if (muted && by < 0) {
            return this;
        }
        int next = Math.max(0, Math.min(LOUDEST, unmuted(now, minuteOfDay) + (muted ? 0 : by)));
        return new SoundLevel(
                muted && next == 0 ? 1 : next, false, now, nightOn, nightFrom, nightUntil, nightVolume, chime,
                speak, voice);
    }

    /** The volume that holds at a moment. */
    int inForce(long now, int minuteOfDay) {
        return muted ? 0 : unmuted(now, minuteOfDay);
    }

    private int unmuted(long now, int minuteOfDay) {
        return limited(now, minuteOfDay) ? Math.min(volume, nightVolume) : volume;
    }

    /** Whether it is night and the limit holds. */
    boolean limited(long now, int minuteOfDay) {
        if (!nightOn) {
            return false;
        }
        int sinceItBegan = Math.floorMod(minuteOfDay - nightFrom, DAY_MINUTES);
        boolean night = sinceItBegan < Math.floorMod(nightUntil - nightFrom, DAY_MINUTES);
        long began = now - now % 60_000L - sinceItBegan * 60_000L;
        return night && !(setAt >= began && setAt <= now);
    }

    /** The step of Android's own volume, of {@code most}, that a volume stands for. */
    static int systemStep(int volume, int most) {
        return volume <= 0 ? 0 : Math.max(1, Math.round(STEPS[Math.min(volume, LOUDEST)] * most / 15f));
    }

    private static int level(JSONObject body, String name, int fallback) {
        if (!body.has(name)) {
            return fallback;
        }
        Object value = body.opt(name);
        double number = value instanceof Number ? ((Number) value).doubleValue() : Double.NaN;
        if (number != Math.rint(number) || number < 0 || number > LOUDEST) {
            throw new IllegalArgumentException(name + " must be a whole number from 0 to " + LOUDEST);
        }
        return (int) number;
    }

    private static boolean flag(JSONObject body, String name, boolean fallback) {
        if (!body.has(name)) {
            return fallback;
        }
        Object value = body.opt(name);
        if (!(value instanceof Boolean)) {
            throw new IllegalArgumentException(name + " must be true or false");
        }
        return (Boolean) value;
    }

    /** Which voices there are is for the companion to say; here it only has to be a name that fits in a header. */
    private static String name(JSONObject body, String name, String fallback) {
        if (!body.has(name)) {
            return fallback;
        }
        Object value = body.opt(name);
        if (!(value instanceof String) || !((String) value).matches("([A-Za-z][A-Za-z '-]{0,38}[A-Za-z])?")) {
            throw new IllegalArgumentException(name + " must be the name of a voice, or empty");
        }
        return (String) value;
    }

    private static int minutes(JSONObject night, String name) {
        int minutes = InputValidator.parseTimeMinutes(night.optString(name, ""));
        if (minutes < 0) {
            throw new IllegalArgumentException("night." + name + " must be a time such as 22:00");
        }
        return minutes;
    }

    private static String time(int minutes) {
        return String.format(java.util.Locale.US, "%02d:%02d", minutes / 60, minutes % 60);
    }
}