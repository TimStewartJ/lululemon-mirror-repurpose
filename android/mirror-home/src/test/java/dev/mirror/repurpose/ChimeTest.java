package dev.mirror.repurpose;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

public final class ChimeTest {
    private static final int RATE = VoiceService.SAMPLE_RATE;
    private static final int TENTH = RATE / 10;

    private static short[] voice(double loudest) {
        // A vowel: a low voice's many overtones.
        short[] sound = new short[TENTH];
        for (int index = 0; index < sound.length; index++) {
            double value = 0;
            for (int overtone = 1; overtone <= 20; overtone++) {
                value += Math.sin(2 * Math.PI * 131 * overtone * index / RATE) / overtone;
            }
            sound[index] = (short) (loudest / 2 * value);
        }
        return sound;
    }

    @Test
    public void theMirrorKnowsItsOwnChimeAndNoVoiceIsTakenForIt() {
        for (short[] sound : new short[][] {Chime.samples(RATE), Chime.ring(RATE)}) {
            int own = 0;
            // The microphone's tenths of a second begin anywhere in it.
            int looks = 0;
            for (int from = 0; from + TENTH <= sound.length; from += TENTH / 8) {
                own += Chime.heardIn(java.util.Arrays.copyOfRange(sound, from, from + TENTH), TENTH, RATE) ? 1 : 0;
                looks++;
            }
            assertEquals("All of it", looks, own);
        }
        assertFalse(Chime.heardIn(voice(5_000), TENTH, RATE));
        assertFalse("Silence is nothing", Chime.heardIn(new short[TENTH], TENTH, RATE));
    }

    @Test
    public void aVoiceOverTheChimeIsAVoice() {
        short[] both = voice(9_000);
        short[] chime = Chime.samples(RATE);
        for (int index = 0; index < TENTH; index++) {
            both[index] += chime[TENTH + index] / 4;
        }
        assertFalse(Chime.heardIn(both, TENTH, RATE));
    }

    @Test
    public void theChimeIsShortAndSoft() {
        short[] chime = Chime.samples(48_000);
        int loudest = 0;
        for (short sample : chime) {
            loudest = Math.max(loudest, Math.abs(sample));
        }
        assertTrue(chime.length <= 48_000 / 2);
        assertEquals("A quarter of full", Short.MAX_VALUE / 4, loudest, 2);
        assertEquals("It ends without a click", 0, chime[chime.length - 1], 40);
    }

    @Test
    public void theEarTakesTheChimeForNobody() {
        Ear ear = new Ear();
        for (int index = 0; index < 80; index++) {
            ear.hear(tone(40), TENTH);
        }
        for (int index = 0; index < 4; index++) {
            ear.hearChime(TENTH);
        }
        assertEquals("The meter does not show it", 0f, ear.loudness()[0], 0f);
        assertFalse(ear.spoken(80L * TENTH, 84L * TENTH));
        ear.hear(tone(2_000), TENTH);
        assertTrue(ear.loudness()[0] > 0.8f);
    }

    private static short[] tone(int level) {
        short[] sound = new short[TENTH];
        for (int index = 0; index < TENTH; index++) {
            sound[index] = (short) (index % 2 == 0 ? level : -level);
        }
        return sound;
    }
}