package dev.mirror.repurpose.updater;

import java.util.regex.Pattern;

/**
 * The firmware this supervisor installs updates on: the factory MIRROR image,
 * Silvering (silvering/ in this repository), and clean-source AOSP 6.0.1
 * (MMB29M) recovery builds from Onemoremichael/lulu-mirror-software-only.
 * Both rebuilt systems keep the factory boot image and are built from CAF
 * Android 6.0.1 (build ID MMB29M) for msm8916_64, so the package installer
 * and device-owner calls the supervisor relies on behave the same.
 */
final class SupportedFirmware {
    static final String FACTORY = BuildConfig.SUPPORTED_FINGERPRINT;
    private static final String MMB29M_MSM8916_PATTERN =
            ":6\\.0\\.1/MMB29M/[0-9A-Za-z._-]+:(user|userdebug)/(release-keys|dev-keys|test-keys)";
    static final String SILVERING_PATTERN =
            "mirror/silvering/msm8916_64" + MMB29M_MSM8916_PATTERN;
    static final String RECOVERED_AOSP_PATTERN =
            "Android/msm8916_64/msm8916_64" + MMB29M_MSM8916_PATTERN;

    private static final Pattern SILVERING = Pattern.compile(SILVERING_PATTERN);
    private static final Pattern RECOVERED_AOSP = Pattern.compile(RECOVERED_AOSP_PATTERN);

    private SupportedFirmware() {
    }

    static boolean supports(String fingerprint) {
        if (fingerprint == null) {
            return false;
        }
        return FACTORY.equals(fingerprint)
                || SILVERING.matcher(fingerprint).matches()
                || RECOVERED_AOSP.matcher(fingerprint).matches();
    }
}
