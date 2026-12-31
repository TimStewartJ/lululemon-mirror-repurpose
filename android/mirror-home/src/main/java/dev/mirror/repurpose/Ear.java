package dev.mirror.repurpose;

import java.util.Arrays;

/**
 * What the microphone hears from one tenth of a second to the next: whether
 * somebody is speaking, how loudly, for how long it has been quiet, and
 * whether the recogniser takes the words under way for the Mirror's name.
 * It is what the {@link TalkLight} follows, and it decides nothing: a name
 * is only certain once the recogniser has ended its sentence.
 */
final class Ear {
    /** What the recogniser makes of the words that are under way. */
    static final int NOTHING = 0;
    /** Words that do not begin with the name. */
    static final int WORDS = 1;
    /** The whole name and nothing after it yet. */
    static final int NAME = 2;
    /** The name and more words after it. */
    static final int NAME_AND_WORDS = 3;

    /** The room's quiet is known from this many tenths of a second. */
    private static final int ROOM = 80;
    /** The speaker's loudness is known from the last of them. */
    private static final int SPEECH = 20;
    /** Speech after this much quiet is speech that begins anew. */
    private static final long ANEW_SAMPLES = VoiceService.SAMPLE_RATE * 12L / 10;
    /** How far above the room's quiet movement begins, and over how much it grows to its fullest, in decibels. */
    private static final double LEAST_DB = 8;
    private static final double RANGE_DB = 24;

    /** Which sounds are remembered: as many as the {@link SoundRing} holds tenths of a second. */
    private static final int SOUNDS = VoiceService.RING_SECONDS * 10;
    /** Less sound than this is no speech. */
    private static final int LEAST_SOUNDS = 2;
    /**
     * What stands out of the room at all, in decibels, and the level of a
     * microphone that delivers nothing. Far less than the light needs: a
     * voice in a noisy room must not be taken for silence.
     */
    private static final double SOUND_DB = 3;
    private static final double LEAST_LEVEL = 10;

    private final double[] levels = new double[ROOM];
    /** Where the last tenths of a second ended in which something was heard. */
    private final long[] sounds = new long[SOUNDS];
    private int soundCount;
    private int count;
    private long heard;
    private long loudAt;
    private long speechFrom;
    private float loudness;

    /** Takes a tenth of a second in which the Mirror's own chime is heard: it is nobody's voice, nor the room. */
    void hearChime(int samples) {
        heard += samples;
        loudness = 0;
    }

    /**
     * Puts the room's own quiet in the place of a sound that is not to be
     * heard: neither a word nor the end of one, and no other room than before.
     */
    void hush(short[] sound, int count) {
        double most = RequestEnd.quiet(Arrays.copyOf(levels, Math.min(this.count, ROOM))) * Math.sqrt(3);
        for (int index = 0; index < count; index++) {
            sound[index] = (short) Math.round((Math.random() * 2 - 1) * most);
        }
    }

    /** Takes the next tenth of a second or so, as {@link RequestEnd#level} measures it. */
    void hear(double level, int samples) {
        heard += samples;
        levels[count % ROOM] = level;
        count++;
        double[] room = Arrays.copyOf(levels, Math.min(count, ROOM));
        double[] speech = new double[Math.min(count, SPEECH)];
        for (int index = 0; index < speech.length; index++) {
            speech[index] = levels[(count - 1 - index) % ROOM];
        }
        if (level >= RequestEnd.threshold(room, speech)) {
            if (heard - samples - loudAt >= ANEW_SAMPLES) {
                speechFrom = heard - samples;
            }
            loudAt = heard;
        }
        double above = 20 * Math.log10(Math.max(1, level) / RequestEnd.quiet(room));
        if (above >= SOUND_DB && level >= LEAST_LEVEL) {
            sounds[soundCount++ % SOUNDS] = heard;
        }
        loudness = (float) Math.max(0, Math.min(1, (above - LEAST_DB) / RANGE_DB));
    }

    /** How loud it is just now, from 0 in the room's own quiet to 1 for a voice close by. */
    float loudness() {
        return loudness;
    }

    /**
     * Where speech that ended there began, in samples heard. The recogniser
     * gives a first word it is not sure of the quiet before it as well, by
     * as much as seven seconds; no word begins before the first sound.
     */
    long began(long from, long to) {
        return speechFrom <= to ? Math.max(from, speechFrom) : from;
    }

    /**
     * Whether anything was heard there at all: now and then the recogniser
     * makes a word of a quiet room.
     */
    boolean spoken(long from, long to) {
        int found = 0;
        for (int back = 1; back <= Math.min(soundCount, SOUNDS) && found < LEAST_SOUNDS; back++) {
            long end = sounds[(soundCount - back) % SOUNDS];
            if (end <= from) {
                break;
            }
            // The tenth of a second in which the last word ends counts.
            if (end <= to + RequestEnd.WINDOW_SAMPLES) {
                found++;
            }
        }
        return found >= LEAST_SOUNDS;
    }

    /** For how long nothing louder than the room was heard, in milliseconds. */
    int quietMs() {
        return (int) Math.min(Integer.MAX_VALUE, (heard - loudAt) * 1000 / VoiceService.SAMPLE_RATE);
    }

    /** What the words under way are, by the recogniser's guess at them so far. */
    static int hearing(String wordsUnderWay, String wakePhrase) {
        String words = VoiceCommands.normalize(wordsUnderWay);
        if (words.isEmpty()) {
            return NOTHING;
        }
        if (WakePhrase.leadingWords(words, wakePhrase) == 0) {
            return WORDS;
        }
        return WakePhrase.withoutLeading(words, wakePhrase).isEmpty() ? NAME : NAME_AND_WORDS;
    }
}