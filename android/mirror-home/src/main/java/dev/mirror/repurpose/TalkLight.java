package dev.mirror.repurpose;

import java.util.ArrayList;
import java.util.List;

/**
 * The light around the edge of the glass that says when to talk: on means
 * talk, off means wait. How much of it is left is the time left to talk and
 * nothing else: it runs down, a voice fills it and holds it still, and a
 * noise does nothing to it. What is heard is for the {@link SoundMeter} to
 * show. It keeps no time of its own for how long the Mirror listens: it is
 * told until when, and by whoever decides it.
 *
 * <p>It knows nothing of Android and reads no clock, so that a test sees what
 * the glass shows. All of it runs on the main thread; times are milliseconds
 * on one clock.
 */
final class TalkLight {
    enum Phase {
        /** The Mirror does not listen for a request: wait. */
        OFF,
        /** What is being said may have begun with the name: a faint light, at once. */
        MAYBE,
        /** The Mirror listens for somebody to begin. */
        WAITING,
        /** Somebody is speaking to it, and it is taking that down. */
        TAKING
    }

    /** How bright the light is before the name is certain. */
    static final float FAINT = 0.42f;
    /** How bright it is while it waits for more after an answer, beside which it stands. */
    static final float OPEN = 0.8f;
    /** A name that the recogniser has held for this long, with words after it, is as good as certain. */
    static final long HELD_MS = 500L;
    /** So much quiet belongs to speech: the light stands still through it. */
    static final int GAP_MS = 200;
    /** The light has run out when the request is taken; see {@link RequestEnd}. */
    static final int PAUSE_MS = 900;
    /** What stays lit until the request really is taken. */
    static final float LEAST = 0.05f;
    /** A voice that has been over for this long, and of which the recogniser made no words, said nothing to the Mirror. */
    static final int NO_SPEECH_MS = 1_200;
    /** So much quiet is the end of whatever the recogniser still makes of it. */
    static final int SILENCE_MS = 2_500;
    /** A request may begin at the last moment, and then takes its time. */
    private static final long LONGEST_MS = 13_000L;
    /** Speech has to last this long before the glass says that it is being taken. */
    private static final long SPEAKING_MS = 300L;
    private static final long TAKING_MS = 150L;
    /** How long after speech begins the recogniser may have no word of it yet. */
    private static final long WORDS_LATE_MS = 700L;

    /** How quickly the light follows, as the milliseconds to cover two thirds of the way. */
    private static final float ON_MS = 25f;
    private static final float OFF_MS = 45f;
    private static final float FILL_MS = 60f;
    /** The microphone is heard ten times a second; in between, quiet goes on for no longer than this. */
    private static final long BETWEEN_MS = 150L;
    /** The longest step of time taken at once; a glass that stood still for longer does not jump. */
    private static final long LONGEST_FRAME_MS = 100L;
    /** A frame that comes later than this can be seen to. */
    private static final long SLOW_FRAME_MS = 70L;

    private volatile Phase phase = Phase.OFF;
    private long since;
    private volatile long until;
    private float waitingBrightness;
    /** When somebody began to speak while it waited; -1 for nobody. */
    private long speechAt = -1;
    private int hearing;
    private boolean voice;
    private int quietMs;
    private long heardAt;

    private volatile float lit = 1f;
    private float brightness;
    private long frameAt = -1;
    private volatile long frames;
    private volatile long slowFrames;
    private final List<Runnable> watchers = new ArrayList<>();

    /** Has part of a glass told whenever there may be something new to show. */
    void watch(Runnable glass) {
        watchers.add(glass);
        glass.run();
    }

    void unwatch(Runnable glass) {
        watchers.remove(glass);
    }

    Phase phase() {
        return phase;
    }

    /** Whether the Mirror can be talked to now. */
    boolean on() {
        return phase != Phase.OFF;
    }

    /** Whether the Mirror listens for a request, or takes one down. */
    boolean attends() {
        return phase == Phase.WAITING || phase == Phase.TAKING;
    }

    /** Whether it hears somebody who may be speaking to it. */
    boolean hearsVoice() {
        return phase == Phase.TAKING || (phase == Phase.WAITING && speechAt >= 0);
    }

    /** For how long somebody may still begin to speak, in milliseconds; -1 when it does not wait for that. */
    long leftMs(long now) {
        return phase == Phase.WAITING ? Math.max(0, until - now) : -1;
    }

    // ---- what the Mirror does

    /**
     * What the microphone hears now.
     *
     * @param hearing what the recogniser makes of it, as an {@link Ear} has it
     * @param voice whether somebody is speaking, as {@link VoiceWatch} has it
     * @param quietMs for how long nobody has been
     */
    void hear(long now, int hearing, boolean voice, int quietMs) {
        this.hearing = hearing;
        this.voice = voice;
        this.quietMs = quietMs;
        heardAt = now;
        switch (phase) {
            case OFF:
                if (hearing >= Ear.NAME && quietMs < SILENCE_MS) {
                    enter(Phase.MAYBE, now);
                }
                break;
            case MAYBE:
                if (hearing < Ear.NAME || quietMs >= SILENCE_MS) {
                    // The recogniser thought better of it.
                    enter(Phase.OFF, now);
                }
                break;
            case WAITING:
                if (speechAt < 0) {
                    if (voice && now <= until) {
                        speechAt = now;
                    }
                } else if (quietMs >= (hearing == Ear.NOTHING ? NO_SPEECH_MS : SILENCE_MS)) {
                    speechAt = -1;
                }
                break;
            default:
                break;
        }
        changed();
    }

    /**
     * The Mirror listens for somebody to begin.
     *
     * @param until when it stops, unless somebody has begun by then
     * @param called whether it was called by its name just now; otherwise it has answered
     */
    void waitFor(long now, long until, boolean called) {
        enter(Phase.WAITING, now);
        since = now;
        this.until = until;
        waitingBrightness = called ? 1f : OPEN;
        speechAt = -1;
        changed();
    }

    /** What is being said is for the Mirror, which takes it down until it ends. */
    void take(long now) {
        enter(Phase.TAKING, now);
        changed();
    }

    /** What was just said was not for the Mirror: it goes on as before. */
    void passOver(long now) {
        if (phase == Phase.MAYBE) {
            enter(Phase.OFF, now);
        } else if (phase == Phase.WAITING) {
            // Whoever is still speaking may yet mean the Mirror.
            speechAt = voice && now <= until ? now : -1;
        }
        changed();
    }

    /** The Mirror has stopped listening: it has the request, or nobody began. */
    void end(long now) {
        if (phase != Phase.OFF) {
            enter(Phase.OFF, now);
            changed();
        }
    }

    /** Whether the time to begin has passed and nobody has, or nothing more is heard of what may have been the name. */
    boolean over(long now) {
        if (phase != Phase.WAITING) {
            return phase == Phase.MAYBE && now - heardAt > SILENCE_MS;
        }
        // Whoever began in time is heard out, but not for ever, and the recogniser has to have words of it by then.
        boolean speaking = speechAt >= 0 && now <= until + LONGEST_MS
                && (hearing != Ear.NOTHING || now - speechAt < WORDS_LATE_MS);
        return now > until && !speaking;
    }

    /** Whether somebody is plainly speaking to the Mirror, for the glass to say so in words. */
    boolean spokenTo(long now) {
        return phase == Phase.TAKING
                ? now - since >= TAKING_MS
                : phase == Phase.WAITING && speechAt >= 0 && hearing != Ear.NOTHING
                        && now - speechAt >= SPEAKING_MS;
    }

    private void enter(Phase next, long now) {
        if (phase != next) {
            if (phase == Phase.OFF && brightness < 0.02f) {
                // It comes on whole, wherever it had run out to.
                lit = 1f;
            }
            phase = next;
            since = now;
        }
    }

    private void changed() {
        for (Runnable watcher : new ArrayList<>(watchers)) {
            watcher.run();
        }
    }

    // ---- what the glass shows

    /** Moves the light on to this moment. Call once for each frame. */
    void frame(long now) {
        if (frameAt >= 0) {
            frames++;
            if (now - frameAt > SLOW_FRAME_MS) {
                slowFrames++;
            }
        }
        float passed = frameAt < 0 ? 16f : Math.max(0, Math.min(now - frameAt, LONGEST_FRAME_MS));
        frameAt = now;
        float wantedBrightness = wantedBrightness(now);
        brightness = follow(brightness, wantedBrightness, wantedBrightness > brightness ? ON_MS : OFF_MS, passed);
        if (phase == Phase.OFF) {
            if (brightness < 0.01f) {
                brightness = 0f;
                frameAt = -1;
            }
            // It goes out where it is, and does not fill up on the way.
            return;
        }
        float wantedLit = wantedLit(now);
        // It runs out by the clock and fills up at once.
        lit = wantedLit > lit ? follow(lit, wantedLit, FILL_MS, passed) : wantedLit;
    }

    /** Whether nothing is to be drawn, and nothing will be until something changes. */
    boolean dark() {
        return phase == Phase.OFF && brightness == 0f;
    }

    /** Whether it runs out slowly or stands still, for which every other frame is enough. */
    boolean calm() {
        return phase != Phase.OFF && Math.abs(brightness - wantedBrightness(frameAt)) < 0.01f
                && (phase == Phase.WAITING && speechAt < 0 ? lit <= wantedLit(frameAt) + 0.01f : lit > 0.99f);
    }

    /** How many frames it was drawn in, and how many of them came late. */
    long frames() {
        return frames;
    }

    long slowFrames() {
        return slowFrames;
    }

    /** How much of the edge is lit, from the middle of its foot upwards on both sides: 0 to 1. */
    float lit() {
        return lit;
    }

    float brightness() {
        return brightness;
    }

    private float wantedBrightness(long now) {
        switch (phase) {
            case MAYBE:
                return hearing == Ear.NAME_AND_WORDS && now - since >= HELD_MS ? 1f : FAINT;
            case WAITING:
                return speechAt >= 0 ? 1f : waitingBrightness;
            case TAKING:
                return 1f;
            default:
                return 0f;
        }
    }

    private float wantedLit(long now) {
        if (phase == Phase.WAITING && speechAt < 0) {
            return Math.max(0f, Math.min(1f, (until - now) / (float) Math.max(1, until - since)));
        }
        if (phase == Phase.MAYBE && hearing == Ear.NAME) {
            // A pause after the name is no end: the request is still to come.
            return 1f;
        }
        long quiet = quietMs == 0 ? 0 : quietMs + Math.max(0, Math.min(now - heardAt, BETWEEN_MS));
        return Math.max(LEAST, 1f - Math.max(0, quiet - GAP_MS) / (float) (PAUSE_MS - GAP_MS));
    }

    private static float follow(float value, float wanted, float pace, float passed) {
        return wanted + (value - wanted) * (float) Math.exp(-passed / pace);
    }
}