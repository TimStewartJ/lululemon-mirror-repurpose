package dev.mirror.repurpose;

/**
 * One answer that is said aloud, from when its sound is asked for until what
 * follows the answer may begin. The Mirror's microphones hear nobody over its
 * speakers, so whoever is to speak next waits for that. What follows begins
 * once, whatever becomes of the sound: when it has been said and the room has
 * stopped echoing, at once if there is none, and never if something newer has
 * taken the answer's place.
 *
 * <p>It knows nothing of Android. The sound is played on a thread of its own,
 * so any thread may tell it something.
 */
final class SpeechTurn {
    /** A sound that is not there by now comes too late: the answer has been read. */
    static final long ARRIVE_MS = 2_000L;
    /** How long a room may still echo the last word, and Android still play it. */
    static final long ECHO_MS = 500L;
    /** No answer takes longer to say, and nothing waits longer for the end of one. */
    static final long LONGEST_MS = 75_000L;

    /** Does something later, on the main thread. */
    interface Later {
        void run(Runnable what, long delayMs);
    }

    private enum State {
        /** Its sound has been asked for. */
        AWAITED,
        SAYING,
        /** The sound is over, and the room may echo. */
        ENDING,
        OVER
    }

    private final Later later;
    private final Runnable begins;
    private final Runnable follows;
    private final Runnable dropped;
    private State state = State.AWAITED;

    /**
     * @param begins told when the first word is said
     * @param follows what follows the answer
     * @param dropped what happens in place of that when something newer comes
     */
    SpeechTurn(Later later, Runnable begins, Runnable follows, Runnable dropped) {
        this.later = later;
        this.begins = begins;
        this.follows = follows;
        this.dropped = dropped;
        later.run(() -> endFrom(State.AWAITED), ARRIVE_MS);
    }

    /** The sound is there. Whether it is still wanted; only then may it be heard. */
    synchronized boolean begin() {
        if (state != State.AWAITED) {
            return false;
        }
        state = State.SAYING;
        later.run(begins, 0);
        later.run(() -> endFrom(State.SAYING), LONGEST_MS);
        return true;
    }

    /** Whether the sound is still wanted. */
    synchronized boolean wanted() {
        return state == State.AWAITED || state == State.SAYING;
    }

    /** Nothing more is heard of it: it has been said, there was no sound, or it was silenced. */
    synchronized void end() {
        endFrom(state);
    }

    /** Something newer takes the answer's place, and nothing follows it. */
    synchronized void drop() {
        if (state != State.OVER) {
            state = State.OVER;
            later.run(dropped, 0);
        }
    }

    private synchronized void endFrom(State expected) {
        if (state != expected || !wanted()) {
            return;
        }
        boolean heard = state == State.SAYING;
        state = State.ENDING;
        later.run(this::follow, heard ? ECHO_MS : 0);
    }

    private void follow() {
        synchronized (this) {
            if (state != State.ENDING) {
                return;
            }
            state = State.OVER;
        }
        follows.run();
    }
}
