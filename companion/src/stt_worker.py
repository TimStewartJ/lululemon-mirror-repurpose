"""Speech-to-text worker for the Mirror companion.

Stays running with the model loaded. Reads one JSON object per line on
standard input and writes one per line on standard output:

  in:   {"id": "7", "pcm": "<base64 of 16 kHz mono 16-bit samples>"}
  out:  {"id": "7", "text": "go to sleep", "ms": 412, "device": "cuda"}
  or:   {"id": "7", "error": "what went wrong"}

Once at the start it writes {"event": "ready", "device": ..., "detail": ...},
or {"event": "fatal", "detail": ...} before it exits.

Arguments: MODEL DEVICE MODELS_DIR, where DEVICE is auto, cuda or cpu.
"""

import base64
import json
import sys
import time
import zlib

RATE = 16000
# Whisper always looks at 30 seconds, most of them silence it was padded with.
# Half of that is enough for nearly every request and takes half the time.
# The sound must fit with room to spare: a word cut off by the end is guessed.
SHORT_WINDOW_SECONDS = 15
SHORT_SOUND_SECONDS = 14
FRAMES_PER_SECOND = 100
# More than anyone says in that time; a text that needs more has gone round in circles.
SHORT_WINDOW_TOKENS = 120
# When Whisper's own way tries again; the same limits as the library's.
MOST_REPETITIVE = 2.4
LEAST_LIKELY = -1.0
# What Whisper writes when it hears next to nothing.
WRITTEN_FOR_SILENCE = "you"
# Whisper's list of marks and sounds that are not speech.
NOT_SPEECH = -1

def write(message):
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def open_model(name, device, models_dir):
    from faster_whisper import WhisperModel

    compute = "float16" if device == "cuda" else "int8"
    try:
        # A model that is already on disk loads without asking the network.
        model = WhisperModel(
            name, device=device, compute_type=compute, download_root=models_dir, local_files_only=True
        )
    except Exception:
        model = WhisperModel(name, device=device, compute_type=compute, download_root=models_dir)
    # The GPU libraries are loaded only when sound is first decoded, so a
    # broken installation shows here and not at the first request.
    transcribe(model, b"\x00\x00" * 16000)
    return model


def transcribe(model, pcm):
    import numpy

    # The samples are handed over as an array: the library's own file
    # decoder (PyAV) does not work on the server this was built for.
    sound = numpy.frombuffer(pcm, dtype="<i2").astype(numpy.float32) / 32768.0
    if len(sound) <= SHORT_SOUND_SECONDS * RATE:
        try:
            text = transcribe_short(model, sound)
        except Exception as error:
            # What the library keeps inside may differ from one version to the next; its own way still works then.
            sys.stderr.write("the short window failed: %s\n" % one_line(error))
            text = None
        if text:
            return text
    return transcribe_long(model, sound)


def transcribe_long(model, sound):
    """The library's own way: 30 seconds at a time, and again with more freedom when the text looks wrong."""
    # No words are given to Whisper beforehand: on unclear sound it hands them
    # back as if they had been said.
    segments, _ = model.transcribe(
        sound,
        language="en",
        beam_size=1,
        without_timestamps=True,
        condition_on_previous_text=False,
    )
    return " ".join(segment.text.strip() for segment in segments).strip()


def transcribe_short(model, sound):
    """One look at a window half as long. None when the long way should decide.

    The library pads every window to 30 seconds, whatever length it is asked
    for, so its steps are taken here one by one.
    """
    from faster_whisper.audio import pad_or_trim
    from faster_whisper.tokenizer import Tokenizer
    from faster_whisper.transcribe import get_suppressed_tokens

    features = pad_or_trim(model.feature_extractor(sound), SHORT_WINDOW_SECONDS * FRAMES_PER_SECOND)
    tokenizer = Tokenizer(model.hf_tokenizer, model.model.is_multilingual, task="transcribe", language="en")
    prompt = model.get_prompt(tokenizer, [], without_timestamps=True)
    result = model.model.generate(
        model.encode(features),
        [prompt],
        beam_size=1,
        max_length=len(prompt) + SHORT_WINDOW_TOKENS,
        return_scores=True,
        suppress_blank=True,
        suppress_tokens=get_suppressed_tokens(tokenizer, [NOT_SPEECH]),
    )[0]
    tokens = result.sequences_ids[0]
    text = tokenizer.decode(tokens).strip()
    # The score is the mean over the tokens; the library counts the end mark as one more.
    likely = result.scores[0] * len(tokens) / (len(tokens) + 1)
    return judge(text, len(tokens), likely)


def judge(text, tokens, likely):
    """The text of a short window, or None when it cannot be trusted or is empty: the long way may still find quiet words."""
    if text.lower().strip(" .!?") in ("", WRITTEN_FOR_SILENCE) or likely < LEAST_LIKELY or tokens >= SHORT_WINDOW_TOKENS or repetitive(text):
        return None
    return text


def repetitive(text):
    raw = text.encode("utf-8")
    return len(raw) / len(zlib.compress(raw)) > MOST_REPETITIVE

def load(name, wanted, models_dir):
    """Returns (model, device, detail). The GPU is tried first unless the CPU was asked for."""
    if wanted != "cpu":
        try:
            return open_model(name, "cuda", models_dir), "cuda", ""
        except Exception as error:
            if wanted == "cuda":
                raise
            detail = "The GPU could not be used (%s), so speech is recognised on the CPU, which is slower." % one_line(error)
            return open_model(name, "cpu", models_dir), "cpu", detail
    return open_model(name, "cpu", models_dir), "cpu", ""


def one_line(error):
    return " ".join(str(error).split())[:300] or type(error).__name__


def main():
    name, wanted, models_dir = sys.argv[1], sys.argv[2], sys.argv[3]
    started = time.monotonic()
    try:
        model, device, detail = load(name, wanted, models_dir)
    except Exception as error:
        write({"event": "fatal", "detail": "The speech model %s could not be loaded: %s" % (name, one_line(error))})
        return 1
    write({"event": "ready", "device": device, "detail": detail, "loadMs": round((time.monotonic() - started) * 1000)})

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        request_id = None
        try:
            request = json.loads(line)
            request_id = request["id"]
            pcm = base64.b64decode(request["pcm"])
            began = time.monotonic()
            try:
                text = transcribe(model, pcm)
            except Exception as error:
                if device != "cuda" or wanted == "cuda":
                    raise
                # A GPU that fails after loading, for example for lack of
                # memory, is given up for the CPU until the worker restarts.
                detail = "The GPU failed (%s), so speech is recognised on the CPU, which is slower." % one_line(error)
                model, device = open_model(name, "cpu", models_dir), "cpu"
                write({"event": "ready", "device": device, "detail": detail, "loadMs": 0})
                text = transcribe(model, pcm)
            write({"id": request_id, "text": text, "ms": round((time.monotonic() - began) * 1000), "device": device})
        except Exception as error:
            write({"id": request_id, "error": one_line(error)})
    return 0


if __name__ == "__main__":
    sys.exit(main())
