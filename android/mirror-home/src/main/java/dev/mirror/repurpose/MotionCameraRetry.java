package dev.mirror.repurpose;

/**
 * When motion detection tries the camera again after it failed to open or stopped
 * delivering frames. On Android 6 each failed open leaks memory in mediaserver, so a
 * camera that never opens (Silvering has no camera daemon) is tried twice more within
 * minutes and then ever more rarely, up to once a day, while a camera that was only
 * busy still comes back without a restart.
 */
final class MotionCameraRetry {
    static final int QUICK_TRIES = 3;
    private static final long HOUR_MS = 60L * 60L * 1000L;
    private static final long[] QUICK_DELAYS_MS = {30_000L, 120_000L};
    private static final long LONGEST_DELAY_MS = 24L * HOUR_MS;

    private MotionCameraRetry() {}

    /** How long to wait after this many failures in a row: 0 for none. */
    static long delayMs(int failures) {
        if (failures <= 0) {
            return 0L;
        }
        if (failures < QUICK_TRIES) {
            return QUICK_DELAYS_MS[failures - 1];
        }
        int doublings = failures - QUICK_TRIES;
        return doublings >= 5 ? LONGEST_DELAY_MS : Math.min(LONGEST_DELAY_MS, HOUR_MS << doublings);
    }

    /** Whether the quick tries are spent and the camera is only tried rarely. */
    static boolean slowed(int failures) {
        return failures >= QUICK_TRIES;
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
