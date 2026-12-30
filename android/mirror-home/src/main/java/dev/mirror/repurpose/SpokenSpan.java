package dev.mirror.repurpose;

/**
 * Where a request lies in what the recogniser's process heard, in samples
 * since listening began. A request that followed the name after a pause has
 * the name's own place as well: its sound goes along, so that whoever takes
 * the request can check for itself that the Mirror was called.
 */
final class SpokenSpan {
    /** The sound kept after the name before the pause is left out. */
    private static final long NAME_TAIL_SAMPLES = VoiceService.SAMPLE_RATE / 4;

    final long nameFrom;
    final long nameTo;
    final long from;
    final long to;

    SpokenSpan(long from, long to) {
        this(-1, -1, from, to);
    }

    private SpokenSpan(long nameFrom, long nameTo, long from, long to) {
        this.nameFrom = nameFrom;
        this.nameTo = nameTo;
        this.from = from;
        this.to = to;
    }

    /** This request with the name that was said before it; as it is, if either has no place. */
    SpokenSpan after(SpokenSpan name) {
        if (name == null || !name.known() || !known() || name.to > to) {
            return this;
        }
        return new SpokenSpan(name.from, name.to, from, to);
    }

    /** As it was handed over from another process; without the name if that part makes no sense. */
    static SpokenSpan of(long nameFrom, long nameTo, long from, long to) {
        return new SpokenSpan(from, to).after(new SpokenSpan(nameFrom, nameTo));
    }

    /** Whether the recogniser could say where the words are. */
    boolean known() {
        return from >= 0 && to >= from;
    }

    boolean hasName() {
        return nameFrom >= 0;
    }

    /** The sound of it, up to where the request ended. */
    short[] sound(SoundRing ring, long end) {
        long nameEnd = nameTo + NAME_TAIL_SAMPLES;
        if (!hasName()) {
            return ring.copy(from, end);
        }
        if (nameEnd >= from) {
            return ring.copy(nameFrom, end);
        }
        short[] name = ring.copy(nameFrom, nameEnd);
        short[] request = ring.copy(from, end);
        short[] both = java.util.Arrays.copyOf(name, name.length + request.length);
        System.arraycopy(request, 0, both, name.length, request.length);
        return both;
    }
}