package dev.mirror.repurpose;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

public final class MotionCameraRetryTest {
    private static final long HOUR = 3_600_000L;

    @Test
    public void aFailingCameraIsTriedTwiceMoreWithinMinutesThenEverMoreRarely() {
        assertEquals(0L, MotionCameraRetry.delayMs(0));
        assertEquals(30_000L, MotionCameraRetry.delayMs(1));
        assertEquals(120_000L, MotionCameraRetry.delayMs(2));
        assertEquals(HOUR, MotionCameraRetry.delayMs(3));
        assertEquals(2 * HOUR, MotionCameraRetry.delayMs(4));
        assertEquals(16 * HOUR, MotionCameraRetry.delayMs(7));
        assertEquals(24 * HOUR, MotionCameraRetry.delayMs(8));
        assertEquals(24 * HOUR, MotionCameraRetry.delayMs(Integer.MAX_VALUE));
        assertFalse(MotionCameraRetry.slowed(2));
        assertTrue(MotionCameraRetry.slowed(3));
    }

    @Test
    public void failuresCountOnlyInTheBootTheyHappenedIn() {
        assertTrue(MotionCameraRetry.sameBoot("a", 5_000L, "a", 1_000L));
        assertFalse(MotionCameraRetry.sameBoot("a", 5_000L, "b", 90_000L));
    }

    @Test
    public void withoutABootIdUptimeThatWentBackMeansARestart() {
        assertTrue(MotionCameraRetry.sameBoot("", 5_000L, "", 9_000L));
        assertFalse(MotionCameraRetry.sameBoot("", 9_000L, "", 5_000L));
        assertFalse(MotionCameraRetry.sameBoot("a", 9_000L, "", 5_000L));
        assertFalse(MotionCameraRetry.sameBoot("", 0L, "", 5_000L));
    }
}
