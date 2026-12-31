package dev.mirror.repurpose;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

public final class SpokenSpanTest {
    private static final int RATE = VoiceService.SAMPLE_RATE;

    /** Ten seconds in which each sample says which second it belongs to. */
    private static SoundRing ring() {
        SoundRing ring = new SoundRing(RATE * 30);
        for (int second = 0; second < 10; second++) {
            short[] sound = new short[RATE];
            java.util.Arrays.fill(sound, (short) second);
            ring.write(sound, sound.length);
        }
        return ring;
    }

    @Test
    public void aRequestThatFollowsTheNameAfterAPauseBringsItsSoundWithoutThePause() {
        SpokenSpan request = new SpokenSpan(6L * RATE, 8L * RATE).after(new SpokenSpan(RATE, 2L * RATE));
        assertTrue(request.hasName());

        short[] sound = request.sound(ring(), 9L * RATE);

        assertEquals(RATE + RATE / 4 + 3 * RATE, sound.length);
        assertEquals(1, sound[0]);
        assertEquals("A little is kept after the name", 2, sound[RATE + RATE / 4 - 1]);
        assertEquals(6, sound[RATE + RATE / 4]);
        assertEquals(8, sound[sound.length - 1]);
    }

    @Test
    public void whereTheRequestFollowsAtOnceNothingIsHeardTwice() {
        SpokenSpan request = new SpokenSpan(2L * RATE, 4L * RATE).after(new SpokenSpan(RATE, 2L * RATE));

        assertEquals(4 * RATE, request.sound(ring(), 5L * RATE).length);
    }

    @Test
    public void withoutAPlaceForBothTheRequestStandsAlone() {
        SpokenSpan request = new SpokenSpan(6L * RATE, 8L * RATE);
        assertFalse(request.after(null).hasName());
        assertFalse(request.after(new SpokenSpan(-1, -1)).hasName());
        assertFalse(new SpokenSpan(-1, -1).after(new SpokenSpan(0, RATE)).known());
        assertEquals(3 * RATE, request.sound(ring(), 9L * RATE).length);
        // As it comes from the other process, where -1 stands for no name.
        assertFalse(SpokenSpan.of(-1, -1, 6L * RATE, 8L * RATE).hasName());
        assertTrue(SpokenSpan.of(RATE, 2L * RATE, 6L * RATE, 8L * RATE).hasName());
    }
}