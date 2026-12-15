package dev.mirror.repurpose;

/**
 * When motion detection tries the camera again after it failed to open or stopped
 * delivering frames. A camera that never opens must not be retried without end: on
 * Android 6 each failed open leaks memory in mediaserver until the unit runs out.
 */
final class MotionCameraRetry {
    static final int MAX_FAILURES = 3;
    private static final long[] DELAYS_MS = {30_000L, 120_000L};

    private MotionCameraRetry() {}

    /** How long to wait after this many failures in a row: 0 for none, -1 once it should stop trying. */
    static long delayMs(int failures) {
        if (failures <= 0) {
            return 0L;
        }
        if (failures >= MAX_FAILURES) {
            return -1L;
        }
        return DELAYS_MS[failures - 1];
    }

    /**
     * Whether failures recorded at {@code storedElapsed} on boot {@code storedBoot} were
     * in this boot. Without a boot id on both sides, uptime that went back means a restart.
     */
    static boolean sameBoot(String storedBoot, long storedElapsed, String currentBoot, long nowElapsed) {
        if (!storedBoot.isEmpty() && !currentBoot.isEmpty()) {
            return storedBoot.equals(currentBoot);
        }
        return storedElapsed > 0 && storedElapsed <= nowElapsed;
    }
}
