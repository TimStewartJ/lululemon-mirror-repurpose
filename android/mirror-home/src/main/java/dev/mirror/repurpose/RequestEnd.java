package dev.mirror.repurpose;

/**
 * Decides where a request for the assistant ends.
 *
 * <p>The recogniser knows the Mirror's commands and little else, and it ends
 * a sentence of other words where it pleases: often in the middle of one,
 * a moment after a word it could not place. Its sentence is therefore only
 * where a request begins. The request goes on until nobody has spoken for a
 * moment, whatever else is heard; or, where a voice never stops, such as a
 * television's, until the recogniser has made nothing of it for a while.
 * Positions count samples since listening began.
 */
final class RequestEnd {
    /** How long nobody may have spoken: as long as the {@link TalkLight} takes to run out. */
    static final int QUIET_SAMPLES = VoiceService.SAMPLE_RATE * TalkLight.PAUSE_MS / 1000;
    /** Where a voice never stops: how long the recogniser may have made nothing of it. */
    static final int NOTHING_SAMPLES = VoiceService.SAMPLE_RATE * 25 / 10;
    /** Nobody asks for longer than this in one breath. */
    static final int LONGEST_SAMPLES = VoiceService.SAMPLE_RATE * 12;
    /** Sound kept after the last of a request. */
    static final int TAIL_SAMPLES = VoiceService.SAMPLE_RATE / 2;

    private final long from;
    private long lastWordEnd;
    private long voiceAt;

    /**
     * @param from where the request begins
     * @param sentenceEnd where the recogniser's last word of its first sentence ended
     */
    RequestEnd(long from, long sentenceEnd) {
        this.from = from;
        lastWordEnd = sentenceEnd;
        voiceAt = sentenceEnd;
    }

    /** The recogniser ended a further sentence, whose last word ended there. */
    void sentence(long wordEnd) {
        lastWordEnd = Math.max(lastWordEnd, wordEnd);
    }

    /**
     * Takes the next tenth of a second or so.
     *
     * @param heard how many samples have been heard by now
     * @param lastVoice where the last voice ended, as {@link VoiceWatch#lastVoice} has it
     * @param wordsUnderWay whether the recogniser holds words of a sentence it has not ended
     * @return where the request ends, or -1 while it goes on
     */
    long heard(long heard, long lastVoice, boolean wordsUnderWay) {
        if (lastVoice > from) {
            voiceAt = lastVoice;
        }
        if (heard - voiceAt >= QUIET_SAMPLES) {
            return Math.min(heard, voiceAt + TAIL_SAMPLES);
        }
        if (!wordsUnderWay && heard - lastWordEnd >= NOTHING_SAMPLES) {
            return heard;
        }
        return heard - from >= LONGEST_SAMPLES ? heard : -1;
    }

    /** For how long nobody has spoken, in milliseconds. */
    int quietMs(long heard) {
        return (int) ((heard - voiceAt) * 1000 / VoiceService.SAMPLE_RATE);
    }
}