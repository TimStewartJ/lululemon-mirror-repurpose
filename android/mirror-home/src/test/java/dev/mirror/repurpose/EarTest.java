package dev.mirror.repurpose;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

public final class EarTest {
    private static final int TENTH = VoiceService.SAMPLE_RATE / 10;
    private final Ear ear = new Ear();

    private void hear(int tenths, int level) {
        short[] sound = sound(TENTH, level);
        for (int index = 0; index < tenths; index++) {
            ear.hear(sound, TENTH);
        }
    }

    private static short[] sound(int samples, int level) {
        short[] sound = new short[samples];
        for (int index = 0; index < samples; index++) {
            sound[index] = (short) (index % 2 == 0 ? level : -level);
        }
        return sound;
    }

    private float loudest() {
        float loudest = 0f;
        for (float part : ear.loudness()) {
            loudest = Math.max(loudest, part);
        }
        return loudest;
    }

    @Test
    public void theNameIsKnownWhileItIsBeingSaid() {
        assertEquals(Ear.NOTHING, Ear.hearing("", "hey mirror"));
        assertEquals(Ear.WORDS, Ear.hearing("hey", "hey mirror"));
        assertEquals(Ear.NAME, Ear.hearing("hey mirror", "hey mirror"));
        assertEquals(Ear.NAME_AND_WORDS, Ear.hearing("hey mirror what [unk]", "hey mirror"));
        assertEquals("In the middle of talk it is no name", Ear.WORDS, Ear.hearing("oh hey mirror", "hey mirror"));
    }

    @Test
    public void loudnessIsMeasuredAgainstTheRoomAndSyllableBySyllable() {
        hear(80, 40);
        assertEquals("A room by itself is quiet", 0f, loudest(), 0.01f);
        hear(10, 2_000);
        assertTrue("A voice is loud: " + loudest(), loudest() > 0.8f);
        short[] syllable = sound(TENTH, 40);
        System.arraycopy(sound(TENTH / 4, 2_000), 0, syllable, TENTH / 4, TENTH / 4);
        ear.hear(syllable, TENTH);
        float[] parts = ear.loudness();
        assertEquals(Ear.SLICES, parts.length);
        assertTrue(parts[0] < 0.01f && parts[1] > 0.8f && parts[2] < 0.01f && parts[3] < 0.01f);
        hear(1, 45);
        assertEquals(0f, loudest(), 0.01f);
    }

    @Test
    public void theThresholdLiesAboveTheRoomAndBelowTheSpeaker() {
        assertEquals(Math.sqrt(50 * 3_000.0), Ear.threshold(new double[]{50}, new double[]{3_000}), 0.01);
        // A room nearly as loud as the speaker: twice the room, so that the room alone is quiet.
        assertEquals(2_000, Ear.threshold(new double[]{1_000}, new double[]{1_500}), 0.01);
        // A microphone that delivers nothing between words.
        assertEquals(Math.sqrt(3_000.0), Ear.threshold(new double[]{0}, new double[]{3_000}), 0.01);
        assertEquals(30, Ear.threshold(new double[0], new double[0]), 0.01);
        assertEquals(0, Ear.level(new short[8], 0, 0), 0);
    }

    @Test
    public void wordsOfAQuietRoomWereNotSpoken() {
        hear(80, 40);
        hear(10, 2_000);
        hear(40, 40);
        assertTrue(ear.spoken(82L * TENTH, 88L * TENTH));
        assertFalse(ear.spoken(95L * TENTH, 125L * TENTH));
        hear(1, 2_000);
        hear(5, 40);
        assertFalse("One knock is no word", ear.spoken(110L * TENTH, 135L * TENTH));
    }

    @Test
    public void aVoiceThatHardlyStandsOutOfANoisyRoomWasSpoken() {
        hear(80, 600);
        hear(4, 950);
        assertTrue(ear.spoken(79L * TENTH, 84L * TENTH));
    }

    @Test
    public void aVoiceFromAcrossARoomWithSoundInItIsHeardToo() {
        hear(80, 300);
        hear(5, 900);
        assertTrue(loudest() > 0f);
        hear(4, 320);
        assertEquals(0f, loudest(), 0f);
    }

    @Test
    public void speechBeginsWithItsFirstSoundWhereverTheRecogniserPutsIt() {
        hear(80, 40);
        hear(10, 2_000);
        hear(5, 40);
        hear(10, 2_000);
        long to = 105L * TENTH;
        assertEquals("From the quiet before it to its first sound", 80L * TENTH, ear.began(20L * TENTH, to));
        assertEquals("A later first word stays where it is", 95L * TENTH, ear.began(95L * TENTH, to));

        // The recogniser ends a sentence late, when something else may have begun.
        hear(20, 40);
        hear(1, 2_000);
        assertEquals(20L * TENTH, ear.began(20L * TENTH, to));
    }

    @Test
    public void whatTheMirrorSaysIsReplacedByTheQuietOfItsRoom() {
        Ear ear = new Ear();
        for (int index = 0; index < 80; index++) {
            ear.hear(sound(TENTH, index % 10 == 0 ? 4_000 : 60), TENTH);
        }
        short[] own = new short[TENTH];
        java.util.Arrays.fill(own, (short) 20_000);
        ear.hush(own, TENTH);
        assertEquals("As loud as the room, so that a request after it still ends", 60, Ear.level(own, 0, TENTH), 6);
    }
}
