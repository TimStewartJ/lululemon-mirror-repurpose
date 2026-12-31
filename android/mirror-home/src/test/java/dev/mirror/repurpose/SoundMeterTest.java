package dev.mirror.repurpose;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

/** What the meter shows, frame by frame, for what is heard. */
public final class SoundMeterTest {
    private final SoundMeter meter = new SoundMeter();
    private long now = 5_000;
    private int quiet = 10_000;
    private float highest;

    private void hear(int tenths, float level, boolean voice) {
        highest = 0f;
        for (int index = 0; index < tenths; index++) {
            quiet = voice ? 0 : quiet + 100;
            // Syllables: loud and soft by turns.
            meter.hear(now, new float[]{level, level, level / 2, level / 2}, voice, quiet);
            for (int frame = 0; frame < 6; frame++) {
                now += frame % 3 == 0 ? 16 : 17;
                meter.frame(now);
                for (int bar = 0; bar < SoundMeter.BARS; bar++) {
                    highest = Math.max(highest, meter.height(bar));
                }
            }
        }
    }

    @Test
    public void aQuietRoomIsARowOfDimDotsThatStandStill() {
        hear(10, 0f, false);

        assertEquals(SoundMeter.REST, highest, 0f);
        assertEquals(0f, meter.green(), 0f);
        assertTrue(meter.brightness() < 0.6f);
        assertTrue("Nothing is drawn anew", meter.still());
    }

    @Test
    public void aNoiseStirsThemGreyAndSmall() {
        hear(10, 0.9f, false);

        assertEquals("Grey", 0f, meter.green(), 0f);
        assertTrue("They stir: " + highest, highest > 2 * SoundMeter.REST && highest < 0.25f);
    }

    @Test
    public void aVoiceIsATallGreenWave() {
        hear(10, 0.9f, true);

        assertEquals("Green", 1f, meter.green(), 0.01f);
        assertEquals(1f, meter.brightness(), 0.01f);
        assertTrue("Tall: " + highest, highest > 0.7f && highest <= 1f);
        assertTrue("Lower at the ends", meter.height(0) < 0.5f);
    }

    @Test
    public void aVoiceFromAcrossTheRoomIsAWaveToo() {
        hear(10, 0.15f, true);
        assertTrue("It stands out from any noise: " + highest, highest > 0.27f);
    }

    @Test
    public void theGreenOutlastsAGapBetweenWordsAndThenGoes() {
        hear(10, 0.9f, true);
        hear(2, 0f, false);
        assertEquals("A gap", 1f, meter.green(), 0.01f);
        hear(5, 0.9f, false);
        assertEquals("A noise after the voice is grey again", 0f, meter.green(), 0.01f);
    }

    @Test
    public void withoutNewsItComesToRest() {
        hear(10, 0.9f, true);
        for (int frame = 0; frame < 90; frame++) {
            now += 16;
            meter.frame(now);
        }
        assertTrue(meter.still());
        assertEquals(SoundMeter.REST, meter.height(12), 0f);
    }
}
