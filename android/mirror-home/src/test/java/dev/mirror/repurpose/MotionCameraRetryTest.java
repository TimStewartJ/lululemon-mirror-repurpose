package dev.mirror.repurpose;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

public final class MotionCameraRetryTest {
    @Test
    public void aCameraThatKeepsFailingIsTriedThreeTimesThenLeftAlone() {
        assertEquals(0L, MotionCameraRetry.delayMs(0));
        assertEquals(30_000L, MotionCameraRetry.delayMs(1));
        assertEquals(120_000L, MotionCameraRetry.delayMs(2));
        assertEquals(-1L, MotionCameraRetry.delayMs(3));
        assertEquals(-1L, MotionCameraRetry.delayMs(40));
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
