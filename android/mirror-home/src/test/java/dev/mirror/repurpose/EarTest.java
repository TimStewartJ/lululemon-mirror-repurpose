package dev.mirror.repurpose;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

public final class EarTest {
    private static final int TENTH = VoiceService.SAMPLE_RATE / 10;
    private final Ear ear = new Ear();

    private void hear(int tenths, double level) {
        for (int index = 0; index < tenths; index++) {
            ear.hear(level, TENTH);
        }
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
    public void aVoiceIsHeardAndSoIsItsEnd() {
        hear(80, 40);
        assertEquals("A room by itself is quiet", 0f, ear.loudness(), 0.01f);
        hear(10, 2_000);
        assertEquals(0, ear.quietMs());
        assertTrue("It moves with a voice: " + ear.loudness(), ear.loudness() > 0.8f);
        hear(3, 45);
        assertEquals(300, ear.quietMs());
        assertEquals(0f, ear.loudness(), 0.01f);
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
        assertEquals(0, ear.quietMs());
        assertTrue(ear.loudness() > 0f);
        hear(4, 320);
        assertEquals(400, ear.quietMs());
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
            ear.hear(index % 10 == 0 ? 4_000 : 60, TENTH);
        }
        short[] own = new short[TENTH];
        java.util.Arrays.fill(own, (short) 20_000);
        ear.hush(own, TENTH);
        assertEquals("As loud as the room, so that a request after it still ends", 60, RequestEnd.level(own, 0, TENTH), 6);
    }
}
