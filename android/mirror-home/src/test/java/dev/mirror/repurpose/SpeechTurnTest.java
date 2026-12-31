package dev.mirror.repurpose;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertThrows;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

import java.io.IOException;
import java.util.ArrayList;
import java.util.List;

public final class SpeechTurnTest {
    /** The main thread, on a clock that the test moves. */
    private static final class Main implements SpeechTurn.Later {
        private final List<Runnable> waiting = new ArrayList<>();
        private final List<Long> due = new ArrayList<>();
        private long now;

        @Override
        public void run(Runnable what, long delayMs) {
            waiting.add(what);
            due.add(now + delayMs);
        }

        void pass(long millis) {
            long until = now + millis;
            while (true) {
                int next = -1;
                for (int index = 0; index < due.size(); index++) {
                    if (due.get(index) <= until && (next < 0 || due.get(index) < due.get(next))) {
                        next = index;
                    }
                }
                if (next < 0) {
                    now = until;
                    return;
                }
                now = Math.max(now, due.remove(next));
                waiting.remove(next).run();
            }
        }
    }

    private final Main main = new Main();
    private final List<String> happened = new ArrayList<>();
    private final SpeechTurn turn = new SpeechTurn(
            main,
            () -> happened.add("says " + main.now),
            () -> happened.add("listens " + main.now),
            () -> happened.add("dropped " + main.now));

    @Test
    public void theMirrorListensOnlyOnceItHasSpokenAndTheRoomIsQuiet() {
        main.pass(200);
        assertTrue(turn.begin());
        main.pass(4_000);
        assertEquals("[says 200]", happened.toString());
        turn.end();
        assertFalse(turn.wanted());
        main.pass(SpeechTurn.ECHO_MS - 1);
        assertEquals(1, happened.size());
        main.pass(200_000);
        assertEquals("[says 200, listens 4700]", happened.toString());
    }

    @Test
    public void aSoundThatDoesNotComeIsNotWaitedFor() {
        main.pass(SpeechTurn.ARRIVE_MS);
        assertEquals("[listens 2000]", happened.toString());
        assertFalse("Too late to be heard", turn.begin());
        turn.end();
        main.pass(200_000);
        assertEquals(1, happened.size());
    }

    @Test
    public void aSoundThatFailsIsNotWaitedForAtAll() {
        main.pass(100);
        turn.end();
        main.pass(1);
        assertEquals("[listens 100]", happened.toString());
    }

    @Test
    public void nothingFollowsAnAnswerThatSomethingNewerReplaced() {
        turn.begin();
        main.pass(1_000);
        turn.drop();
        assertFalse(turn.wanted());
        turn.end();
        main.pass(200_000);
        assertEquals("[says 0, dropped 1000]", happened.toString());
    }

    @Test
    public void alsoNotWhileTheRoomStillEchoes() {
        turn.begin();
        turn.end();
        main.pass(100);
        turn.drop();
        main.pass(200_000);
        assertEquals("[says 0, dropped 100]", happened.toString());
    }

    @Test
    public void aSoundThatNeverEndsIsCutOff() {
        turn.begin();
        main.pass(200_000);
        assertEquals("[says 0, listens " + (SpeechTurn.LONGEST_MS + SpeechTurn.ECHO_MS) + "]", happened.toString());
    }

    @Test
    public void theSoundSaysHowFastItIs() throws Exception {
        assertEquals(24_000, Speaker.rate("audio/pcm;rate=24000"));
        for (String other : new String[]{null, "text/html", "audio/pcm", "audio/pcm;rate=96000"}) {
            assertThrows(IOException.class, () -> Speaker.rate(other));
        }
    }
}
