package dev.mirror.repurpose;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

/** What the glass shows of the light, frame by frame, for what the Mirror does. */
public final class TalkLightTest {
    private final TalkLight light = new TalkLight();
    private long now = 1_000;

    /** Lets time pass at sixty frames a second. */
    private void pass(long millis) {
        for (long end = now + millis; now < end; ) {
            now = Math.min(end, now + 16);
            light.frame(now);
        }
    }

    /** What the microphone hears for a while, reported ten times a second. */
    private void hear(int tenths, int hearing, boolean voice) {
        for (int index = 0; index < tenths; index++) {
            quiet = voice ? 0 : quiet + 100;
            light.hear(now, hearing, voice, quiet);
            pass(100);
        }
    }

    private int quiet;

    @Test
    public void whatMayBeTheNameLightsTheEdgeAtOnceButFaintly() {
        light.hear(now, Ear.NAME, true, 0);
        pass(50);

        assertEquals(1f, light.lit(), 0f);
        assertTrue("Seen within three frames: " + light.brightness(), light.brightness() > 0.8f * TalkLight.FAINT);
        // It waits for the request, however long the pause.
        hear(12, Ear.NAME, false);
        assertEquals(1f, light.lit(), 0f);
        assertEquals(TalkLight.FAINT, light.brightness(), 0.01f);
    }

    @Test
    public void aNameTheRecogniserTakesBackGoesDarkAgain() {
        hear(3, Ear.NAME, true);
        light.hear(now, Ear.WORDS, true, 0);
        pass(300);

        assertFalse(light.on());
        assertTrue(light.dark());
    }

    @Test
    public void aRequestInOneBreathLightsTheEdgeFullyBeforeTheRecogniserIsDone() {
        hear(3, Ear.NAME, true);
        hear(5, Ear.NAME_AND_WORDS, true);

        assertEquals(1f, light.brightness(), 0.01f);
        assertEquals(1f, light.lit(), 0f);
    }

    @Test
    public void itRunsOutWhenTheSpeakerPausesAndFillsUpWhenTheyGoOn() {
        hear(1, Ear.NAME, true);
        light.take(now);
        hear(10, Ear.WORDS, true);
        hear(1, Ear.WORDS, false);
        assertEquals("A gap between words is no pause", 1f, light.lit(), 0.01f);
        hear(5, Ear.WORDS, false);
        assertTrue("It has begun to run out: " + light.lit(), light.lit() < 0.5f && light.lit() > 0.2f);

        hear(3, Ear.WORDS, true);
        assertTrue("It fills up at once: " + light.lit(), light.lit() > 0.95f);
    }

    @Test
    public void itStaysOnUntilTheRequestIsReallyTaken() {
        light.take(now);
        hear(5, Ear.WORDS, true);
        hear(20, Ear.WORDS, false);
        assertTrue(light.on());
        assertEquals(TalkLight.LEAST, light.lit(), 0.001f);
        assertEquals(1f, light.brightness(), 0.01f);

        light.end(now);
        pass(100);
        assertTrue("Off within a tenth of a second: " + light.brightness(), light.brightness() < 0.15f);
        pass(200);
        assertTrue(light.dark());
    }

    @Test
    public void whileItWaitsForMoreItRunsOutUntilItNoLongerListens() {
        light.waitFor(now, now + 8_000, false);
        pass(4_000);
        assertEquals(0.5f, light.lit(), 0.02f);
        assertEquals(TalkLight.OPEN, light.brightness(), 0.01f);
        assertFalse(light.over(now));

        pass(4_100);
        assertTrue(light.over(now));
        assertEquals(0f, light.lit(), 0.001f);
    }

    @Test
    public void aNoiseNeitherFillsItNorHoldsItUp() {
        TalkLight undisturbed = new TalkLight();
        light.waitFor(now, now + 6_000, true);
        undisturbed.waitFor(now, now + 6_000, true);
        for (int tenth = 0; tenth < 59; tenth++) {
            // Dishes, of which the recogniser makes a word now and then.
            quiet += 100;
            light.hear(now, tenth % 9 < 4 ? Ear.WORDS : Ear.NOTHING, false, quiet);
            for (int frame = 0; frame < 5; frame++) {
                now += 20;
                light.frame(now);
                undisturbed.frame(now);
                assertEquals(undisturbed.lit(), light.lit(), 0f);
                assertEquals(undisturbed.brightness(), light.brightness(), 0f);
            }
            assertFalse(light.hearsVoice());
        }
        assertFalse(light.over(now));
        pass(200);
        assertTrue("Its time is up, dishes or no dishes", light.over(now));
    }

    @Test
    public void aVoiceFillsItAtOnceHoldsItStillAndLetsItRunOut() {
        light.waitFor(now, now + 6_000, true);
        pass(4_000);
        assertEquals(1f / 3, light.lit(), 0.02f);
        hear(2, Ear.NOTHING, true);
        assertTrue("Full after two tenths of a second: " + light.lit(), light.lit() > 0.95f);
        for (int tenth = 0; tenth < 20; tenth++) {
            hear(1, Ear.WORDS, true);
            assertTrue("It stands still", light.lit() > 0.98f);
        }
        hear(5, Ear.WORDS, false);
        assertTrue("It runs out: " + light.lit(), light.lit() < 0.7f && light.lit() > 0.3f);
        hear(4, Ear.WORDS, false);
        assertEquals(TalkLight.LEAST, light.lit(), 0.02f);
    }

    @Test
    public void whoeverBeginsInTimeIsHeardOut() {
        long until = now + 8_000;
        light.waitFor(now, until, false);
        pass(7_500);
        hear(10, Ear.WORDS, true);
        assertTrue(now > until);
        assertFalse("Somebody is speaking", light.over(now));
        assertTrue(light.spokenTo(now));
        assertTrue(light.lit() > 0.95f);

        light.passOver(now);
        assertTrue("What was said was for somebody else, and the time is over", light.over(now));
    }

    @Test
    public void aTelevisionDoesNotHoldItForEver() {
        light.waitFor(now, now + 6_000, true);
        hear(185, Ear.WORDS, true);
        assertFalse(light.over(now));
        hear(10, Ear.WORDS, true);
        assertTrue(light.over(now));
    }

    @Test
    public void aVoiceWithoutWordsIsForgotten() {
        light.waitFor(now, now + 8_000, true);
        hear(5, Ear.NOTHING, true);
        assertTrue("The meter says that there is a voice", light.hearsVoice());
        assertFalse("No answer gives way to it", light.spokenTo(now));
        hear(13, Ear.NOTHING, false);

        assertFalse(light.hearsVoice());
        assertEquals("Back to where the time stands", 1f - 1_800f / 8_000f, light.lit(), 0.03f);
        assertEquals(8_000 - 1_800, light.leftMs(now), 1);
    }

    @Test
    public void whatWasPassedOverWhileSomebodySpeaksOnDoesNotMakeItJump() {
        light.waitFor(now, now + 8_000, true);
        pass(3_000);
        hear(5, Ear.WORDS, true);
        light.passOver(now);
        pass(90);
        assertTrue("Still full: " + light.lit(), light.lit() > 0.95f);
    }

    @Test
    public void calledAgainItWaitsAsLongAsTheFirstTime() {
        light.waitFor(now, now + 6_000, true);
        pass(3_000);
        light.waitFor(now, now + 6_000, true);
        pass(200);

        assertTrue("Filled up: " + light.lit(), light.lit() > 0.9f);
        assertEquals(1f, light.brightness(), 0.01f);
    }

    @Test
    public void wordsTheRecogniserMakesOfSilenceDoNotKeepItLit() {
        light.waitFor(now, now + 3_000, true);
        hear(5, Ear.WORDS, true);
        hear(26, Ear.WORDS, false);
        assertTrue(light.over(now));

        light.end(now);
        hear(3, Ear.NAME, false);
        assertFalse(light.on());
    }
}
