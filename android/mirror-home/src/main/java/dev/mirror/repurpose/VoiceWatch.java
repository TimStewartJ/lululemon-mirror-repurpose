package dev.mirror.repurpose;

/**
 * Tells where in the sound there was a voice, which no loudness can: a voice
 * begins once {@link SileroVad} has been sure of it for a tenth of a second,
 * and ends when it no longer thinks so. It runs only while somebody needs to
 * know, and remembers what it heard after it stopped. Positions count
 * samples since listening began.
 */
final class VoiceWatch {
    /** Says of one piece of sound after another how likely it is a voice. */
    interface Detector {
        void reset();

        /** Takes the next {@link SileroVad#CHUNK} samples. */
        float hear(short[] samples);
    }

    /** So likely a voice, so many pieces running, and it is one: dishes seldom keep that up. */
    static final float BEGINS = 0.7f;
    static final int BEGINS_CHUNKS = 3;
    /** It goes on for as long as it is at least this likely. */
    static final float GOES_ON = 0.35f;
    /**
     * A voice heard this short a while ago is believed sooner when it goes
     * on. From across an echoing room it dips in the middle of a sentence,
     * and would otherwise be thought over.
     */
    static final float RESUMES = 0.5f;
    static final int RESUMES_SAMPLES = RequestEnd.QUIET_SAMPLES;
    /** The sound before it is asked, by which it gets its bearings. */
    static final int WARM_UP_SAMPLES = VoiceService.SAMPLE_RATE;
    /** More voices than half a minute holds. */
    private static final int REMEMBERED = 128;

    private final Detector detector;
    private final short[] chunk = new short[SileroVad.CHUNK];
    private int filled;
    private boolean on;
    /** Up to where it has listened, and from where without a break. */
    private long position;
    private long knownFrom;
    private boolean voice;
    private int inARow;
    private final long[] begins = new long[REMEMBERED];
    private final long[] ends = new long[REMEMBERED];
    private int voices;

    VoiceWatch(Detector detector) {
        this.detector = detector;
    }

    boolean on() {
        return on;
    }

    /**
     * Begins to listen.
     *
     * @param before the last second or so of sound
     * @param heard where that ends
     */
    void start(short[] before, long heard) {
        detector.reset();
        filled = 0;
        inARow = 0;
        voice = false;
        on = true;
        position = heard - before.length;
        knownFrom = position;
        hear(before, before.length);
    }

    void stop() {
        on = false;
        voice = false;
    }

    /** Takes the next sound. */
    void hear(short[] samples, int count) {
        take(samples, count);
    }

    /** Takes sound of which it is known that it is nobody's voice. */
    void hearNothing(int count) {
        take(null, count);
    }

    private void take(short[] samples, int count) {
        for (int from = 0; from < count; ) {
            int part = Math.min(count - from, chunk.length - filled);
            for (int index = 0; index < part; index++) {
                chunk[filled + index] = samples == null ? 0 : samples[from + index];
            }
            filled += part;
            from += part;
            if (filled == chunk.length) {
                filled = 0;
                position += chunk.length;
                judge(detector.hear(chunk));
            }
        }
    }

    private void judge(float likely) {
        if (voice && likely >= GOES_ON) {
            ends[last()] = position;
            return;
        }
        voice = false;
        boolean lately = voices > 0 && position - ends[last()] <= RESUMES_SAMPLES;
        inARow = likely >= (lately ? RESUMES : BEGINS) ? inARow + 1 : 0;
        if (inARow >= BEGINS_CHUNKS) {
            voice = true;
            inARow = 0;
            voices++;
            begins[last()] = position - (long) BEGINS_CHUNKS * chunk.length;
            ends[last()] = position;
        }
    }

    private int last() {
        return (voices - 1) % REMEMBERED;
    }

    /** Whether somebody is speaking now. */
    boolean voice() {
        return voice;
    }

    /** Where the last voice ended: at {@code heard} if it goes on; -1 if there was none. */
    long lastVoice(long heard) {
        return voice ? heard : voices == 0 ? -1 : ends[last()];
    }

    /** For how long nobody has spoken, in milliseconds. */
    int quietMs(long heard) {
        long last = lastVoice(heard);
        return last < 0
                ? Integer.MAX_VALUE
                : (int) Math.min(Integer.MAX_VALUE, (heard - last) * 1000 / VoiceService.SAMPLE_RATE);
    }

    /** Whether it can say who spoke up to there: it was listening then. */
    boolean knows(long to) {
        return on && to > knownFrom;
    }

    /** Whether there was a voice in that stretch of sound. */
    boolean heardIn(long from, long to) {
        for (int back = 0; back < Math.min(voices, REMEMBERED); back++) {
            int index = (voices - 1 - back) % REMEMBERED;
            if (ends[index] <= from) {
                return false;
            }
            if (begins[index] < to) {
                return true;
            }
        }
        return false;
    }
}