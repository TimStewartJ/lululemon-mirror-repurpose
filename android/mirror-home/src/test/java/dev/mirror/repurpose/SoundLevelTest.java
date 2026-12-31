package dev.mirror.repurpose;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;
import static org.junit.Assert.fail;

import org.json.JSONObject;
import org.junit.Test;

public final class SoundLevelTest {
    private static final long MINUTE = 60_000L;
    /** Noon of some day; the night limit is 1 from 22:00 until 07:00 unless a test says otherwise. */
    private static final long NOON = 1_800_000L * MINUTE;

    private static SoundLevel with(SoundLevel level, String body, long now) throws Exception {
        return level.with(new JSONObject(body), now);
    }

    private static int minute(long now) {
        return (int) Math.floorMod((now - NOON) / MINUTE + 12 * 60, 24 * 60);
    }

    private static int heard(SoundLevel level, long now) {
        return level.inForce(now, minute(now));
    }

    @Test
    public void aMirrorBeginsQuietAndWithoutAChime() {
        assertEquals(3, heard(SoundLevel.parse(""), NOON));
        assertFalse(SoundLevel.parse("not json").chime);
        assertFalse("It speaks only when told to", SoundLevel.parse("{\"volume\": 5}").speak);
    }

    @Test
    public void theVoiceIsKeptByItsName() throws Exception {
        assertEquals("The companion's own at first", "", SoundLevel.FIRST.voice);
        SoundLevel knight = with(SoundLevel.FIRST, "{\"voice\": \"Sir Bramwell\"}", NOON);
        assertEquals("Sir Bramwell", SoundLevel.parse(knight.step(1, NOON, minute(NOON)).stored()).voice);
        assertEquals("", with(knight, "{\"voice\": \"\"}", NOON).voice);
        for (String refused : new String[]{"7", "null", "\"Eve\\nX-Other: 1\"", "\" \""}) {
            try {
                with(knight, "{\"voice\": " + refused + "}", NOON);
                fail(refused + " passes for the name of a voice");
            } catch (IllegalArgumentException expected) {
                assertTrue(expected.getMessage().startsWith("voice"));
            }
        }
    }

    @Test
    public void atNightTheLimitHolds() throws Exception {
        SoundLevel level = with(SoundLevel.FIRST, "{\"volume\": 6}", NOON);

        assertEquals(6, heard(level, NOON + 599 * MINUTE));
        assertEquals("From ten", 1, heard(level, NOON + 600 * MINUTE));
        assertEquals("Past midnight", 1, heard(level, NOON + 1_139 * MINUTE));
        assertEquals("Until seven", 6, heard(level, NOON + 1_140 * MINUTE));
        assertEquals(6, heard(with(level, "{\"night\": {\"enabled\": false}}", NOON), NOON + 700 * MINUTE));
    }

    @Test
    public void whoeverTurnsItUpAtNightIsObeyedUntilTheNextNight() throws Exception {
        SoundLevel level = with(SoundLevel.FIRST, "{\"volume\": 5}", NOON + 660 * MINUTE);

        assertEquals(5, heard(level, NOON + 661 * MINUTE));
        assertEquals("Past midnight too", 5, heard(level, NOON + 900 * MINUTE));
        assertEquals(1, heard(level, NOON + (1_440 + 660) * MINUTE));
        // What else is changed that night is no word about the volume.
        SoundLevel chiming = with(with(SoundLevel.FIRST, "{\"volume\": 5}", NOON), "{\"chime\": true}", NOON + 660 * MINUTE);
        assertEquals(1, heard(chiming, NOON + 661 * MINUTE));
    }

    @Test
    public void aVolumeSetJustBeforeTheNightDoesNotCountAsSetInIt() throws Exception {
        long night = NOON + 600 * MINUTE;
        SoundLevel before = with(SoundLevel.FIRST, "{\"volume\": 5}", night - 1_000);
        SoundLevel after = with(SoundLevel.FIRST, "{\"volume\": 5}", night);
        for (long later = 0; later < 3 * MINUTE; later += 1_000) {
            assertEquals(1, heard(before, night + later));
            assertEquals(5, heard(after, night + later));
        }
    }

    @Test
    public void aStepGoesFromWhatIsHeard() {
        long night = NOON + 660 * MINUTE;
        assertEquals(2, heard(SoundLevel.FIRST.step(1, night, minute(night)), night));
        assertEquals(4, heard(SoundLevel.FIRST.step(1, NOON, minute(NOON)), NOON));
        SoundLevel silent = SoundLevel.FIRST.step(-1, NOON, 720).step(-1, NOON, 720).step(-1, NOON, 720).step(-1, NOON, 720);
        assertEquals(0, heard(silent, NOON));
    }

    @Test
    public void aMuteEndsWithLouderOrWithAVolume() throws Exception {
        SoundLevel muted = with(with(SoundLevel.FIRST, "{\"volume\": 5}", NOON), "{\"muted\": true}", NOON);

        assertEquals(0, heard(muted, NOON));
        assertEquals("As loud as before", 5, heard(muted.step(1, NOON, 720), NOON));
        assertEquals(0, heard(muted.step(-1, NOON, 720), NOON));
        assertEquals(5, heard(with(muted, "{\"muted\": false}", NOON), NOON));
        assertEquals(4, heard(with(muted, "{\"volume\": 4}", NOON), NOON));
        assertEquals(0, heard(with(muted, "{\"volume\": 4, \"muted\": true}", NOON), NOON));
    }

    @Test
    public void itIsKeptAsItWas() throws Exception {
        SoundLevel level = with(SoundLevel.FIRST,
                "{\"volume\": 7, \"chime\": true, \"speak\": true, \"night\": {\"from\": \"21:30\", \"until\": \"06:15\", \"volume\": 2}}",
                NOON + 600 * MINUTE);

        SoundLevel read = SoundLevel.parse(level.stored());

        assertEquals(level.stored(), read.stored());
        assertEquals("Also when the volume was set", 7, heard(read, NOON + 601 * MINUTE));
        assertTrue(read.chime);
        assertTrue(read.step(1, NOON, 720).speak);
    }

    @Test
    public void whatCannotBeIsRefused() throws Exception {
        for (String body : new String[]{
                "{\"volume\": 11}", "{\"volume\": -1}", "{\"volume\": 2.5}", "{\"volume\": \"3\"}", "{\"muted\": \"yes\"}",
                "{\"chime\": 1}", "{\"speak\": \"yes\"}", "{\"night\": true}", "{\"night\": {\"from\": \"25:00\"}}",
                "{\"night\": {\"from\": \"07:00\"}}", "{\"night\": {\"volume\": 12}}"}) {
            try {
                with(SoundLevel.FIRST, body, NOON);
            } catch (IllegalArgumentException expected) {
                continue;
            }
            fail(body + " was taken");
        }
    }

    @Test
    public void theQuietVolumesAreAndroidsQuietestSteps() {
        assertEquals(0, SoundLevel.systemStep(0, 15));
        assertEquals(1, SoundLevel.systemStep(1, 15));
        assertEquals(3, SoundLevel.systemStep(3, 15));
        assertEquals(15, SoundLevel.systemStep(10, 15));
        assertEquals("Heard, on a device with few steps", 1, SoundLevel.systemStep(1, 7));
    }
}