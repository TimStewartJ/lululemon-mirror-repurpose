package dev.mirror.repurpose;

import java.io.DataInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.util.Arrays;

/**
 * How likely the sound just heard is a voice, by the network of Silero VAD
 * 6.3 for 16 kHz: the strengths of its frequencies, four convolutions over
 * time, and a memory (an LSTM cell) of what came before.
 *
 * <p>It is written out here because no library that runs such networks is
 * worth its megabytes on a Mirror for one this small: some 400,000
 * multiplications for every 32 ms. Those are done over flat arrays, and
 * nothing is allocated while it runs. The weights are an asset that
 * tools/make_voice_detector.py makes.
 */
final class SileroVad implements VoiceWatch.Detector {
    static final String ASSET_NAME = "voice-detector.bin";
    /** It takes sound in pieces of this many samples. */
    static final int CHUNK = 512;
    /** What it hears again of the piece before, and mirrored after the end. */
    private static final int CONTEXT = 64;
    private static final int WINDOW = 256;
    private static final int STRIDE = 128;
    private static final int FRAMES = 4;
    private static final int BINS = WINDOW / 2 + 1;
    private static final int WIDE = 128;
    private static final int NARROW = 64;
    private static final int KERNEL = 3;

    private final float[] weight1;
    private final float[] bias1;
    private final float[] weight2;
    private final float[] bias2;
    private final float[] weight3;
    private final float[] bias3;
    private final float[] weight4;
    private final float[] bias4;
    private final float[] weightInput;
    private final float[] weightState;
    private final float[] biasGates;
    private final float[] weightOut;
    private final float biasOut;

    private final float[] sound = new float[CONTEXT + CHUNK + CONTEXT];
    private final float[] hann = new float[WINDOW];
    private final float[] cosine = new float[WINDOW / 2];
    private final float[] sine = new float[WINDOW / 2];
    private final int[] reversed = new int[WINDOW];
    private final float[] real = new float[WINDOW];
    private final float[] imaginary = new float[WINDOW];
    private final float[] spectrum = new float[FRAMES * BINS];
    private final float[] first = new float[FRAMES * WIDE];
    private final float[] second = new float[FRAMES / 2 * NARROW];
    private final float[] third = new float[NARROW];
    private final float[] fourth = new float[WIDE];
    private final float[] gates = new float[4 * WIDE];
    private final float[] state = new float[WIDE];
    private final float[] cell = new float[WIDE];

    /** Reads the weights: half floats, layer by layer. The stream is left open. */
    SileroVad(InputStream weights) throws IOException {
        DataInputStream input = new DataInputStream(weights);
        weight1 = fours(halves(input, WIDE * KERNEL * BINS), WIDE);
        bias1 = halves(input, WIDE);
        weight2 = fours(halves(input, NARROW * KERNEL * WIDE), NARROW);
        bias2 = halves(input, NARROW);
        weight3 = fours(halves(input, NARROW * KERNEL * NARROW), NARROW);
        bias3 = halves(input, NARROW);
        weight4 = fours(halves(input, WIDE * KERNEL * NARROW), WIDE);
        bias4 = halves(input, WIDE);
        weightInput = fours(halves(input, 4 * WIDE * WIDE), 4 * WIDE);
        weightState = fours(halves(input, 4 * WIDE * WIDE), 4 * WIDE);
        biasGates = halves(input, 4 * WIDE);
        float[] more = halves(input, 4 * WIDE);
        for (int index = 0; index < more.length; index++) {
            biasGates[index] += more[index];
        }
        weightOut = halves(input, WIDE);
        biasOut = halves(input, 1)[0];
        if (input.read() >= 0) {
            throw new IOException("The weights of the voice detector are not the ones expected");
        }
        for (int index = 0; index < WINDOW; index++) {
            hann[index] = (float) (0.5 - 0.5 * Math.cos(2 * Math.PI * index / WINDOW));
            reversed[index] = Integer.reverse(index) >>> 24;
        }
        for (int index = 0; index < WINDOW / 2; index++) {
            cosine[index] = (float) Math.cos(2 * Math.PI * index / WINDOW);
            sine[index] = (float) Math.sin(2 * Math.PI * index / WINDOW);
        }
    }

    private static float[] halves(DataInputStream input, int count) throws IOException {
        byte[] bytes = new byte[2 * count];
        input.readFully(bytes);
        float[] values = new float[count];
        for (int index = 0; index < count; index++) {
            values[index] = half((bytes[2 * index] & 0xFF) | (bytes[2 * index + 1] & 0xFF) << 8);
        }
        return values;
    }

    /** Puts the weights of every four outputs side by side, which is the order in which {@link #multiply} reads them. */
    private static float[] fours(float[] rows, int outputs) {
        int inputs = rows.length / outputs;
        float[] mixed = new float[rows.length];
        for (int out = 0; out < outputs; out++) {
            for (int in = 0; in < inputs; in++) {
                mixed[(out / 4 * inputs + in) * 4 + out % 4] = rows[out * inputs + in];
            }
        }
        return mixed;
    }

    /** A number of half precision, which Android can read by itself only from version 8. */
    static float half(int bits) {
        int exponent = bits >> 10 & 0x1F;
        int fraction = bits & 0x3FF;
        float value = exponent == 0
                ? fraction / 16_777_216f
                : Float.intBitsToFloat((exponent + 112) << 23 | fraction << 13);
        return (bits & 0x8000) == 0 ? value : -value;
    }

    /** Forgets what it has heard. */
    @Override
    public void reset() {
        Arrays.fill(sound, 0f);
        Arrays.fill(state, 0f);
        Arrays.fill(cell, 0f);
    }

    /** Takes the next {@link #CHUNK} samples; gives how likely they are a voice, from 0 to 1. */
    @Override
    public float hear(short[] samples) {
        System.arraycopy(sound, CHUNK, sound, 0, CONTEXT);
        for (int index = 0; index < CHUNK; index++) {
            sound[CONTEXT + index] = samples[index] / 32768f;
        }
        int end = CONTEXT + CHUNK;
        for (int index = 0; index < CONTEXT; index++) {
            sound[end + index] = sound[end - 2 - index];
        }
        transform(0);
        transform(2);
        convolve(spectrum, FRAMES, BINS, weight1, bias1, 1, first);
        convolve(first, FRAMES, WIDE, weight2, bias2, 2, second);
        convolve(second, FRAMES / 2, NARROW, weight3, bias3, 2, third);
        convolve(third, 1, NARROW, weight4, bias4, 1, fourth);
        remember();
        float sum = biasOut;
        for (int index = 0; index < WIDE; index++) {
            sum += weightOut[index] * Math.max(0f, state[index]);
        }
        return sigmoid(sum);
    }

    /** The strengths of the frequencies in a frame and the one after it, both with one Fourier transform. */
    private void transform(int frame) {
        float[] re = real;
        float[] im = imaginary;
        int from = frame * STRIDE;
        for (int index = 0; index < WINDOW; index++) {
            int to = reversed[index];
            re[to] = sound[from + index] * hann[index];
            im[to] = sound[from + STRIDE + index] * hann[index];
        }
        for (int half = 1, turn = WINDOW / 2; half < WINDOW; half *= 2, turn /= 2) {
            for (int step = 0; step < half; step++) {
                float c = cosine[step * turn];
                float s = sine[step * turn];
                for (int low = step; low < WINDOW; low += 2 * half) {
                    int high = low + half;
                    float r = re[high] * c + im[high] * s;
                    float i = im[high] * c - re[high] * s;
                    re[high] = re[low] - r;
                    im[high] = im[low] - i;
                    re[low] += r;
                    im[low] += i;
                }
            }
        }
        int row = frame * BINS;
        for (int bin = 0; bin < BINS; bin++) {
            int mirrored = WINDOW - bin & WINDOW - 1;
            float sumRe = re[bin] + re[mirrored];
            float differenceIm = im[bin] - im[mirrored];
            float sumIm = im[bin] + im[mirrored];
            float differenceRe = re[bin] - re[mirrored];
            spectrum[row + bin] = 0.5f * (float) Math.sqrt(sumRe * sumRe + differenceIm * differenceIm);
            spectrum[row + BINS + bin] = 0.5f * (float) Math.sqrt(sumIm * sumIm + differenceRe * differenceRe);
        }
    }

    /** A convolution over three frames with nothing before the first and after the last; what is negative becomes 0. */
    private static void convolve(
            float[] input, int frames, int inputs, float[] weight, float[] bias, int stride, float[] output) {
        int outputs = bias.length;
        int at = 0;
        for (int middle = 0; middle < frames; middle += stride) {
            int firstTime = middle == 0 ? 1 : 0;
            int lastTime = middle == frames - 1 ? 1 : 2;
            System.arraycopy(bias, 0, output, at, outputs);
            multiply(weight, KERNEL * inputs, firstTime * inputs, input, (middle + firstTime - 1) * inputs,
                    (lastTime - firstTime + 1) * inputs, output, at, outputs);
            for (int out = 0; out < outputs; out++, at++) {
                if (output[at] < 0f) {
                    output[at] = 0f;
                }
            }
        }
    }

    private void remember() {
        System.arraycopy(biasGates, 0, gates, 0, gates.length);
        multiply(weightInput, WIDE, 0, fourth, 0, WIDE, gates, 0, gates.length);
        multiply(weightState, WIDE, 0, state, 0, WIDE, gates, 0, gates.length);
        for (int index = 0; index < WIDE; index++) {
            float kept = sigmoid(gates[WIDE + index]) * cell[index]
                    + sigmoid(gates[index]) * tanh(gates[2 * WIDE + index]);
            cell[index] = kept;
            state[index] = sigmoid(gates[3 * WIDE + index]) * tanh(kept);
        }
    }

    /**
     * Adds to each output what it makes of the inputs; nearly all the time
     * goes here. Four outputs at once share the reading of an input, and the
     * processor need not wait for one sum before it adds to the next.
     *
     * @param columns how many inputs an output has weights for
     * @param column the first of them that is used
     */
    private static void multiply(
            float[] weight, int columns, int column, float[] input, int from, int count,
            float[] output, int at, int outputs) {
        for (int out = 0; out < outputs; out += 4) {
            float sum0 = 0f;
            float sum1 = 0f;
            float sum2 = 0f;
            float sum3 = 0f;
            int next = (out / 4 * columns + column) * 4;
            for (int index = from; index < from + count; index++) {
                float value = input[index];
                sum0 += weight[next] * value;
                sum1 += weight[next + 1] * value;
                sum2 += weight[next + 2] * value;
                sum3 += weight[next + 3] * value;
                next += 4;
            }
            output[at + out] += sum0;
            output[at + out + 1] += sum1;
            output[at + out + 2] += sum2;
            output[at + out + 3] += sum3;
        }
    }

    private static float sigmoid(float value) {
        return (float) (1 / (1 + Math.exp(-value)));
    }

    private static float tanh(float value) {
        return (float) (2 / (1 + Math.exp(-2 * value)) - 1);
    }
}