package dev.mirror.repurpose;

import android.content.Context;
import android.media.AudioFormat;
import android.media.AudioManager;
import android.media.AudioTrack;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.util.Log;

import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;

/**
 * Says an answer aloud. Its sound comes from the companion as it is made, and
 * is heard before the whole of it is there. It is played on the media stream,
 * on which {@link SoundManager} keeps the Mirror's one volume. When what
 * follows the answer may begin is {@link SpeechTurn}'s business.
 */
final class Speaker {
    private static final String TAG = "Speaker";
    /** Sound is written in pieces this long, so that it can be stopped between two. */
    private static final int PIECE_MS = 40;
    /** Android begins to play when this much is there; it bridges the companion's pauses as well. */
    private static final int AHEAD_MS = 200;

    private final Context context;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private Playback current;
    private volatile int said;
    private volatile long firstSoundMs = -1;

    Speaker(Context context) {
        this.context = context;
    }

    /**
     * Fetches the sound of an answer and plays it.
     *
     * @param address where the companion has it
     * @param begins told on the main thread when it is first heard
     * @param follows runs on the main thread once the answer has been said, or
     *     can not be; not if {@link #drop} comes first
     * @param dropped runs on the main thread in place of what follows
     */
    synchronized void say(String address, String key, Runnable begins, Runnable follows, Runnable dropped) {
        drop();
        Playback playback = new Playback(new SpeechTurn(handler::postDelayed, begins, follows, dropped));
        current = playback;
        new Thread(() -> playback.play(address, key), "mirror-speech").start();
    }

    /** Something newer takes the place of what is being said. */
    synchronized void drop() {
        if (current != null) {
            current.turn.drop();
            current.quiet();
            current = null;
        }
    }

    /** What is being said is not to be heard any more, and is as good as said. */
    synchronized void silence() {
        if (current != null) {
            current.turn.end();
            current.quiet();
        }
    }

    synchronized boolean speaking() {
        return current != null && current.sounding();
    }

    /** How many answers were heard since Mirror Home started. */
    int said() {
        return said;
    }

    /** From the last answer to its first sound; -1 for none yet. */
    long firstSoundMs() {
        return firstSoundMs;
    }

    private final class Playback {
        final SpeechTurn turn;
        private final long askedAt = SystemClock.elapsedRealtime();
        private AudioTrack track;
        private boolean sounding;

        Playback(SpeechTurn turn) {
            this.turn = turn;
        }

        synchronized boolean sounding() {
            return sounding;
        }

        void play(String address, String key) {
            HttpURLConnection connection = null;
            try {
                connection = (HttpURLConnection) new URL(address).openConnection();
                connection.setConnectTimeout((int) SpeechTurn.ARRIVE_MS);
                connection.setReadTimeout((int) SpeechTurn.ARRIVE_MS);
                connection.setInstanceFollowRedirects(false);
                connection.setRequestProperty("Authorization", "Bearer " + key);
                if (connection.getResponseCode() != 200) {
                    throw new IOException("The companion answered " + connection.getResponseCode());
                }
                stream(connection.getInputStream(), rate(connection.getContentType()));
            } catch (IOException | RuntimeException error) {
                Log.w(TAG, "The answer could not be said: " + error.getMessage());
            } finally {
                quiet();
                release();
                if (connection != null) {
                    connection.disconnect();
                }
                turn.end();
            }
        }

        private void stream(InputStream input, int rate) throws IOException {
            int ahead = Math.max(rate * AHEAD_MS / 1000 * 2, AudioTrack.getMinBufferSize(
                    rate, AudioFormat.CHANNEL_OUT_MONO, AudioFormat.ENCODING_PCM_16BIT));
            AudioTrack opened = open(rate, ahead);
            byte[] piece = new byte[rate * PIECE_MS / 1000 * 2];
            long frames = 0;
            int held = 0;
            boolean begun = false;
            int count;
            while (turn.wanted() && (count = input.read(piece, held, piece.length - held)) >= 0) {
                if (!begun && !begin()) {
                    return;
                }
                begun = true;
                count += held;
                int whole = count & ~1;
                opened.write(piece, 0, whole);
                frames += whole / 2;
                // The first half of a sample whose second half is still on its way.
                held = count - whole;
                piece[0] = piece[whole < piece.length ? whole : 0];
                noteFirstSound(opened);
            }
            // Android plays a short sound only once its buffer is full, so silence follows it.
            for (int left = begun ? ahead : 0; left > 0 && turn.wanted(); left -= piece.length) {
                opened.write(new byte[piece.length], 0, piece.length);
                noteFirstSound(opened);
            }
            long until = SystemClock.elapsedRealtime() + ahead * 1_000L / (rate * 2L) + 1_000L;
            while (begun && turn.wanted() && opened.getPlaybackHeadPosition() < frames
                    && SystemClock.elapsedRealtime() < until) {
                SystemClock.sleep(20);
                noteFirstSound(opened);
            }
        }

        private synchronized AudioTrack open(int rate, int bytes) {
            track = new AudioTrack(
                    AudioManager.STREAM_MUSIC, rate, AudioFormat.CHANNEL_OUT_MONO,
                    AudioFormat.ENCODING_PCM_16BIT, bytes, AudioTrack.MODE_STREAM);
            if (track.getState() != AudioTrack.STATE_INITIALIZED) {
                throw new IllegalStateException("The speakers could not be opened");
            }
            return track;
        }

        /** The first of the sound is there. False if it is not wanted any more. */
        private synchronized boolean begin() {
            if (!turn.begin()) {
                return false;
            }
            sounding = true;
            // Before anything is heard: the microphones are not to take it for somebody.
            VoiceManager.getInstance(context).speaking(SpeechTurn.LONGEST_MS);
            MediaPlaybackManager.getInstance(context).giveWay(true);
            track.play();
            said++;
            firstSoundMs = -1;
            return true;
        }

        private void noteFirstSound(AudioTrack playing) {
            if (firstSoundMs < 0 && playing.getPlaybackHeadPosition() > 0) {
                firstSoundMs = SystemClock.elapsedRealtime() - askedAt;
            }
        }

        /** Stops the sound at once. */
        synchronized void quiet() {
            if (!sounding) {
                return;
            }
            sounding = false;
            track.pause();
            track.flush();
            VoiceManager.getInstance(context).speaking(SpeechTurn.ECHO_MS);
            MediaPlaybackManager.getInstance(context).giveWay(false);
        }

        private synchronized void release() {
            if (track != null) {
                track.release();
                track = null;
            }
        }
    }

    /** The samples in a second, from a type such as audio/pcm;rate=24000. */
    static int rate(String contentType) throws IOException {
        java.util.regex.Matcher type = java.util.regex.Pattern
                .compile("audio/pcm;\\s*rate=(\\d{4,5})").matcher(contentType == null ? "" : contentType);
        int rate = type.matches() ? Integer.parseInt(type.group(1)) : 0;
        if (rate < 8_000 || rate > 48_000) {
            throw new IOException("The companion sent " + contentType);
        }
        return rate;
    }
}
