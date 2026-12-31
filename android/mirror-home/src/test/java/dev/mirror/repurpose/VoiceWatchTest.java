package dev.mirror.repurpose;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.util.Arrays;
import java.util.Random;

/** The voice detector on real sound, and the rule that makes voices of what it says. */
public final class VoiceWatchTest {
    private static final int RATE = VoiceService.SAMPLE_RATE;
    private static final int TENTH = VoiceService.CHUNK_SAMPLES;
    /** What Silero's own model, silero_vad_16k_op15.onnx, says of the clip, piece by piece. */
    private static final float[] REFERENCE = {
            0.0108f, 0.0137f, 0.0121f, 0.0130f, 0.0174f, 0.0215f, 0.0239f, 0.0266f, 0.0296f, 0.3854f,
            0.7721f, 0.8691f, 0.9989f, 0.9971f, 0.9983f, 0.9992f, 0.9990f, 0.9975f, 0.9967f, 0.9841f,
            0.9509f, 0.9008f, 0.9349f, 0.8969f, 0.8957f, 0.8864f, 0.9877f, 0.9947f, 0.9983f, 0.9987f,
            0.9996f, 0.9991f, 0.9999f, 0.9999f, 0.9999f, 0.9999f, 0.9997f, 0.9994f, 0.9998f, 0.9999f,
            0.9998f, 0.9996f, 0.9999f, 0.9999f, 0.9999f, 0.9998f, 0.9997f, 0.9999f, 0.9999f, 0.9999f,
            0.9998f, 0.9998f, 0.9998f, 0.9997f, 0.9998f, 0.9998f, 0.9998f, 0.9991f, 0.9947f, 0.9504f,
            0.7345f, 0.9855f, 0.9968f, 0.9999f, 0.9997f, 0.9996f, 0.9998f, 0.9999f, 1.0000f, 1.0000f,
            0.9999f, 0.9999f, 0.9998f, 0.9996f, 0.9998f, 0.9996f, 0.9996f, 0.9438f, 0.0687f, 0.0057f,
            0.0006f, 0.0003f, 0.0002f, 0.0001f, 0.0002f, 0.0002f, 0.0003f, 0.0004f, 0.0005f, 0.0005f
    };

    private static File file(String path) {
        File here = new File("").getAbsoluteFile();
        while (!new File(here, "settings.gradle").isFile()) {
            here = here.getParentFile();
        }
        return new File(here, path);
    }

    private static SileroVad detector() throws IOException {
        try (InputStream weights = new FileInputStream(
                file("android/mirror-home/src/main/assets/" + SileroVad.ASSET_NAME))) {
            return new SileroVad(weights);
        }
    }

    private static short[] clip() throws IOException {
        return VoiceClip.read(file("tools/validation-clips/mirror-what-is-the-weather.wav"));
    }

    /** Dishes: hits that ring at many pitches at once. */
    private static short[] clatter(double seconds) {
        Random random = new Random(4);
        double[] sound = new double[(int) (seconds * RATE)];
        for (int hit = 0; hit < sound.length; hit += (int) ((0.12 + 0.2 * random.nextDouble()) * RATE)) {
            for (int ring = 0; ring < 7; ring++) {
                double turn = 2 * Math.PI * (1_700 + 5_100 * random.nextDouble()) / RATE;
                double fades = (7 + 15 * random.nextDouble()) / RATE;
                double strength = 0.1 + 0.2 * random.nextDouble();
                for (int index = hit; index < sound.length; index++) {
                    sound[index] += strength * Math.sin(turn * (index - hit)) * Math.exp(-fades * (index - hit));
                }
            }
            for (int index = hit; index < Math.min(sound.length, hit + RATE / 20); index++) {
                sound[index] += 0.5 * random.nextGaussian() * Math.exp(-90.0 / RATE * (index - hit));
            }
        }
        short[] samples = new short[sound.length];
        for (int index = 0; index < samples.length; index++) {
            samples[index] = (short) Math.max(-32_000, Math.min(32_000, 9_000 * sound[index]));
        }
        return samples;
    }

    private static short[] join(short[]... parts) {
        int length = 0;
        for (short[] part : parts) {
            length += part.length;
        }
        short[] whole = new short[length];
        int at = 0;
        for (short[] part : parts) {
            System.arraycopy(part, 0, whole, at, part.length);
            at += part.length;
        }
        return whole;
    }

    @Test
    public void itSaysWhatTheModelItWasMadeFromSays() throws IOException {
        SileroVad detector = detector();
        short[] clip = clip();
        assertEquals(REFERENCE.length, clip.length / SileroVad.CHUNK);
        for (int pass = 0; pass < 2; pass++) {
            for (int index = 0; index < REFERENCE.length; index++) {
                float likely = detector.hear(
                        Arrays.copyOfRange(clip, index * SileroVad.CHUNK, (index + 1) * SileroVad.CHUNK));
                // Half precision moves it by as much where a voice sets in, and hardly anywhere else.
                assertEquals("Piece " + index, REFERENCE[index], likely, 0.02f);
            }
            detector.reset();
        }
    }

    @Test
    public void halfFloatsAreRead() {
        assertEquals(1f, SileroVad.half(0x3C00), 0f);
        assertEquals(-2f, SileroVad.half(0xC000), 0f);
        assertEquals(65_504f, SileroVad.half(0x7BFF), 0f);
        assertEquals(1 / 16_777_216f, SileroVad.half(1), 0f);
        assertEquals(0f, SileroVad.half(0), 0f);
    }

    @Test
    public void aRequestEndsWithTheVoiceThoughDishesClatterOn() throws IOException {
        short[] before = new short[RATE];
        short[] clip = clip();
        // The clip ends in four tenths of a second of silence.
        long voiceEnd = before.length + clip.length - (long) (0.4 * RATE);
        short[] sound = join(before, Arrays.copyOf(clip, clip.length - (int) (0.3 * RATE)), clatter(4));
        VoiceWatch watch = new VoiceWatch(detector());
        watch.start(before, before.length);
        RequestEnd end = new RequestEnd(before.length, before.length);
        long known = -1;
        for (int heard = before.length + TENTH; heard <= sound.length && known < 0; heard += TENTH) {
            watch.hear(Arrays.copyOfRange(sound, heard - TENTH, heard), TENTH);
            if (watch.lastVoice(heard) >= 0 && end.heard(heard, watch.lastVoice(heard), true) >= 0) {
                known = heard;
            }
        }
        assertEquals("Seconds from the end of the voice", 0.9, (known - voiceEnd) / (double) RATE, 0.2);
        assertTrue(watch.heardIn(before.length, voiceEnd));
    }

    @Test
    public void clatterIsNobody() throws IOException {
        short[] dishes = clatter(6);
        VoiceWatch watch = new VoiceWatch(detector());
        watch.start(new short[RATE], RATE);
        for (int from = 0; from + TENTH <= dishes.length; from += TENTH) {
            watch.hear(Arrays.copyOfRange(dishes, from, from + TENTH), TENTH);
            assertFalse("After " + from / (double) RATE + " s", watch.voice());
        }
        assertTrue(watch.knows(3L * RATE));
        assertFalse(watch.heardIn(0, 7L * RATE));
        assertEquals("Nobody has ever spoken", Integer.MAX_VALUE, watch.quietMs(7L * RATE));
    }

    /** A detector that says what it is told to. */
    private static final class Scripted implements VoiceWatch.Detector {
        float likely;

        @Override
        public void reset() {
        }

        @Override
        public float hear(short[] samples) {
            return likely;
        }
    }

    private final Scripted scripted = new Scripted();
    private final VoiceWatch watch = new VoiceWatch(scripted);
    private long heard;

    private void hear(int chunks, float likely) {
        scripted.likely = likely;
        watch.hear(new short[chunks * SileroVad.CHUNK], chunks * SileroVad.CHUNK);
        heard += (long) chunks * SileroVad.CHUNK;
    }

    @Test
    public void aVoiceBeginsForSureAndGoesOnWithLess() {
        watch.start(new short[0], 0);
        hear(20, 0.6f);
        hear(2, 0.9f);
        hear(1, 0.1f);
        assertFalse("A knock", watch.voice());
        long from = heard;
        hear(3, 0.7f);
        assertTrue(watch.voice());
        hear(10, 0.36f);
        assertTrue(watch.voice());
        assertEquals(0, watch.quietMs(heard));
        long to = heard;
        hear(4, 0.3f);
        assertFalse(watch.voice());
        assertEquals(to, watch.lastVoice(heard));
        assertEquals(128, watch.quietMs(heard));
        assertTrue(watch.heardIn(to - 1, heard));
        assertFalse(watch.heardIn(to, heard));
        assertFalse(watch.heardIn(0, from));
        assertTrue(watch.heardIn(0, from + 1));
    }

    @Test
    public void aVoiceJustHeardIsBelievedSoonerWhenItGoesOn() {
        watch.start(new short[0], 0);
        hear(3, 0.9f);
        hear(10, 0.1f);
        hear(3, 0.55f);
        assertTrue("In the middle of a sentence", watch.voice());
        hear(40, 0.1f);
        hear(10, 0.55f);
        assertFalse("Long after it", watch.voice());
    }

    @Test
    public void itRemembersAcrossARest() {
        watch.start(new short[0], 0);
        hear(5, 0.9f);
        hear(1, 0.1f);
        watch.stop();
        assertFalse(watch.voice());
        scripted.likely = 0.1f;
        watch.start(new short[RATE], 10L * RATE);
        assertTrue(watch.heardIn(0, RATE));
        assertFalse("Nobody listened then", watch.knows(8L * RATE));
        assertTrue(watch.knows(10L * RATE));
    }
}
