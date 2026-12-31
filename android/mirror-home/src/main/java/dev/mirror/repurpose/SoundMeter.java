package dev.mirror.repurpose;

/**
 * The meter in the panel: a row of bars that shows what the Mirror hears.
 * In a quiet room they are dots, a noise stirs them, grey and small, and a
 * voice makes a tall green wave of them. The edge of the glass is the time
 * to talk and this is the sound, so that neither is taken for the other.
 *
 * <p>Like the {@link TalkLight}, in whose company it appears, it knows
 * nothing of Android, reads no clock and belongs to the main thread. Heights
 * are shares of the tallest a bar may be.
 */
final class SoundMeter {
    static final int BARS = 25;
    /** A bar at rest is as high as it is wide: a dot. */
    static final float REST = 0.056f;
    private static final float VOICE = 1f - REST;
    private static final float NOISE = 0.19f;
    /** How bright a bar is of which nothing is to be seen but that it is there. */
    private static final float DIM = 0.55f;
    /** The length of sound in one of the parts that {@link Ear#loudness} gives. */
    static final long SLICE_MS = 100L / Ear.SLICES;
    /** How long the sound takes from the middle to the ends. */
    private static final float RUN_MS = 160f;
    /** What is left of a loud moment after the next slice. */
    private static final float FADES = 0.73f;
    /** What is played may wait for this long before it is dropped for what is heard now. */
    private static final long BEHIND_MS = 150L;
    /** The green outlasts the voice, or it would flicker between words. */
    private static final int LINGERS_MS = 250;
    /** A recogniser that says nothing for this long hears nobody. */
    private static final long SILENT_MS = 400L;
    private static final float GREEN_MS = 45f;
    private static final float GREY_MS = 70f;
    private static final int KEPT = 32;

    private final float[] slices = new float[KEPT];
    private int count;
    /** When the next slice begins to be shown: they are played one after another as they were heard. */
    private long nextAt;
    private boolean voice;
    private long heardAt;
    private long frameAt = -1;
    private float green;

    /**
     * What the microphone heard in the last tenth of a second, to be shown over the next one.
     *
     * @param loudness its parts, as {@link Ear#loudness} gives them
     * @param quietMs for how long nobody has spoken
     */
    void hear(long now, float[] loudness, boolean voice, int quietMs) {
        if (nextAt > now + BEHIND_MS) {
            long dropped = (nextAt - now) / SLICE_MS;
            count -= dropped;
            nextAt -= dropped * SLICE_MS;
        }
        nextAt = Math.max(nextAt, now - KEPT * SLICE_MS);
        while (nextAt < now) {
            add(0f);
        }
        for (float part : loudness) {
            add(part);
        }
        this.voice = voice || quietMs <= LINGERS_MS;
        heardAt = now;
    }

    private void add(float level) {
        float before = count == 0 ? 0f : slices[(count - 1) % KEPT];
        slices[count++ % KEPT] = Math.max(level, before * FADES);
        nextAt += SLICE_MS;
    }

    /** Moves the meter on to this moment. Call once for each frame. */
    void frame(long now) {
        float passed = frameAt < 0 ? 16f : Math.max(0, Math.min(now - frameAt, 100));
        frameAt = now;
        float wanted = voice && now - heardAt < SILENT_MS ? 1f : 0f;
        green = wanted + (green - wanted) * (float) Math.exp(-passed / (wanted > green ? GREEN_MS : GREY_MS));
        if (Math.abs(green - wanted) < 0.01f) {
            green = wanted;
        }
    }

    /** Whether all bars are at rest and stay so until something is heard. */
    boolean still() {
        if (green > 0f) {
            return false;
        }
        for (long at = frameAt - (long) RUN_MS - SLICE_MS; at < nextAt + SLICE_MS; at += SLICE_MS) {
            if (level(at) >= 0.01f) {
                return false;
            }
        }
        return true;
    }

    /** How far the bars are from the grey of a noise to the green of a voice, 0 to 1. */
    float green() {
        return green;
    }

    /** How bright the bars are, 0 to 1. */
    float brightness() {
        return green + (1f - green) * (DIM + (1f - DIM) * Math.min(1f, 2f * level(frameAt)));
    }

    /** How high a bar is, counted from the left. */
    float height(int bar) {
        int middle = BARS / 2;
        float off = Math.abs(bar - middle) / (float) middle;
        float level = level(frameAt - Math.round(off * RUN_MS));
        if (level < 0.01f) {
            return REST;
        }
        double seconds = (frameAt % 3_600_000L) / 1000.0;
        double wave = 0.30 + 0.70 * (1 - Math.pow(off, 1.6)) * (0.62 + 0.38 * Math.sin(bar * 2.3 + seconds * 9));
        double stir = 0.25 + 0.65 * Math.abs(Math.sin(bar * 1.9 + seconds * 13));
        // A voice from across the room is to be a wave as well.
        return (float) (REST + VOICE * Math.sqrt(level) * wave * green + NOISE * level * stir * (1 - green));
    }

    /** How loud it is to look at a moment, between the slices on either side of it. */
    private float level(long at) {
        float place = count - (nextAt - at) / (float) SLICE_MS;
        int before = (int) Math.floor(place);
        float part = place - before;
        return slice(before) * (1f - part) + slice(before + 1) * part;
    }

    private float slice(int index) {
        return index < 0 || index >= count || index < count - KEPT ? 0f : slices[index % KEPT];
    }
}