package dev.mirror.repurpose;

/**
 * The Mirror's one sound of its own: two soft notes, a fifth apart, that say
 * "your turn". It is worked out here and not kept as a file, so that the
 * recogniser's process knows the very notes it has to tell from a voice.
 */
final class Chime {
    private static final double LOW = 783.99;
    private static final double HIGH = 1_174.66;
    private static final double SECONDS = 0.42;
    /** When the higher note joins, how quickly a note comes and how slowly it dies away, in seconds. */
    private static final double HIGH_AT = 0.085;
    private static final double ATTACK = 0.006;
    private static final double DECAY = 0.085;
    private static final double RELEASE = 0.03;
    /** How loud its loudest moment is, of what the speakers can: the volume does the rest. */
    private static final double PEAK = 0.25;
    /** How much of a sound's strength lies on the two notes for it to be the chime. Speech stays below a ninth. */
    private static final double OWN_SHARE = 0.5;

    private Chime() {
    }

    /** The chime as sound of one channel. */
    static short[] samples(int rate) {
        double[] sound = new double[(int) (SECONDS * rate)];
        double loudest = 0;
        for (int index = 0; index < sound.length; index++) {
            double at = index / (double) rate;
            double end = Math.min(1, (SECONDS - at) / RELEASE);
            sound[index] = end * (0.8 * note(LOW, at) + note(HIGH, at - HIGH_AT));
            loudest = Math.max(loudest, Math.abs(sound[index]));
        }
        short[] samples = new short[sound.length];
        for (int index = 0; index < samples.length; index++) {
            samples[index] = (short) Math.round(sound[index] / loudest * PEAK * Short.MAX_VALUE);
        }
        return samples;
    }

    private static double note(double hertz, double since) {
        if (since < 0) {
            return 0;
        }
        double turn = 2 * Math.PI * hertz * since;
        return Math.min(1, since / ATTACK) * Math.exp(-since / DECAY)
                * (Math.sin(turn) + 0.08 * Math.sin(2 * turn));
    }

    /** Whether what the microphone hears is the chime, and no voice over it that is as loud. */
    static boolean heardIn(short[] sound, int count, int rate) {
        double whole = 0;
        for (int index = 0; index < count; index++) {
            whole += (double) sound[index] * sound[index];
        }
        return whole > 0 && (strength(sound, count, rate, LOW) + strength(sound, count, rate, HIGH)) / whole >= OWN_SHARE;
    }

    /** How much of a sound's strength lies on one note, by Goertzel's method. */
    private static double strength(short[] sound, int count, int rate, double hertz) {
        double factor = 2 * Math.cos(2 * Math.PI * hertz / rate);
        double before = 0;
        double last = 0;
        for (int index = 0; index < count; index++) {
            double next = sound[index] + factor * last - before;
            before = last;
            last = next;
        }
        return 2 * (last * last + before * before - factor * last * before) / count;
    }
}