package dev.mirror.repurpose;

import static org.junit.Assert.assertEquals;

import org.junit.Test;

public class RequestEndTest {
    private static final int RATE = VoiceService.SAMPLE_RATE;
    private static final int STEP = VoiceService.CHUNK_SAMPLES;
    private static final long FROM = 3L * RATE;
    private static final long SENTENCE_END = 5L * RATE;

    private final RequestEnd end = new RequestEnd(FROM, SENTENCE_END);

    /**
     * Feeds tenths of a second from {@code from} on, with a voice up to
     * {@code voiceUntil}; returns where the request ended and when that was known.
     */
    private long[] run(long from, long voiceUntil, boolean words) {
        for (long heard = from + STEP; heard < from + 20L * RATE; heard += STEP) {
            long ended = end.heard(heard, Math.min(heard, voiceUntil), words);
            if (ended >= 0) {
                return new long[]{ended, heard};
            }
        }
        return new long[]{-1, -1};
    }

    @Test
    public void aSentenceThatEndedInQuietIsTheWholeRequest() {
        // The recogniser waited a second before it ended the sentence.
        long[] ended = run(SENTENCE_END + RATE, SENTENCE_END, false);

        assertEquals("Known with the first sound after it", SENTENCE_END + RATE + STEP, ended[1]);
        assertEquals(SENTENCE_END + RequestEnd.TAIL_SAMPLES, ended[0]);
    }

    @Test
    public void itEndsWhenNobodyHasSpokenForAsLongAsTheLightTakesToRunOut() {
        long voiceUntil = SENTENCE_END + 2L * RATE;
        long[] ended = run(SENTENCE_END, voiceUntil, true);

        assertEquals("Whatever the recogniser still makes of the noise that goes on",
                voiceUntil + RATE * TalkLight.PAUSE_MS / 1000, ended[1]);
        assertEquals(voiceUntil + RequestEnd.TAIL_SAMPLES, ended[0]);
        assertEquals(TalkLight.PAUSE_MS, end.quietMs(ended[1]));
    }

    @Test
    public void aPauseForThoughtDoesNotEndIt() {
        for (long heard = SENTENCE_END + STEP; heard <= SENTENCE_END + 8L * STEP; heard += STEP) {
            assertEquals(-1, end.heard(heard, SENTENCE_END, false));
        }
        long voiceUntil = SENTENCE_END + 20L * STEP;
        assertEquals(voiceUntil + RequestEnd.TAIL_SAMPLES, run(SENTENCE_END + 8L * STEP, voiceUntil, false)[0]);
    }

    @Test
    public void whereNoVoiceWasHeardTheRecognisersLastWordCounts() {
        long[] ended = run(SENTENCE_END, -1, false);
        assertEquals(SENTENCE_END + RequestEnd.QUIET_SAMPLES, ended[1]);
    }

    @Test
    public void whereAVoiceNeverStopsTheRecogniserDecides() {
        long[] ended = run(SENTENCE_END, Long.MAX_VALUE, false);

        assertEquals(SENTENCE_END + RequestEnd.NOTHING_SAMPLES, ended[1]);
        assertEquals(ended[1], ended[0]);
    }

    @Test
    public void nobodyIsListenedToForever() {
        long[] ended = run(SENTENCE_END, Long.MAX_VALUE, true);

        assertEquals(FROM + RequestEnd.LONGEST_SAMPLES, ended[1]);
        assertEquals(ended[1], ended[0]);
    }
}
