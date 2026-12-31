"""Speaking worker for the Mirror companion.

Stays running with the voice loaded. Reads one JSON object per line on
standard input and writes one per line on standard output:

  in:   {"id": "7", "text": "Good morning.", "voice": "Everly"}
        {"stop": "7"}    nobody listens to 7 any more
  out:  {"id": "7", "pcm": "<base64 of mono 16-bit samples>"}   as they are made
        {"id": "7", "end": true, "firstMs": 31, "ms": 250}
  or:   {"id": "7", "error": "what went wrong"}

Once at the start it writes {"event": "ready", "rate": 24000, "voices": [...]}, or
{"event": "fatal", "detail": ...} before it exits; with "missing": true when
the package is not installed, which starting again would not change.

Arguments: VOICE THREADS [OTHERS], the last with commas between the names. A
voice of those that cannot be had is left out. With its input closed it ends
once it is ready, which is how install.sh fetches the voices.
"""

import base64
import json
import os
import queue
import sys
import threading
import time


def write(message):
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def one_line(error):
    return " ".join(str(error).split())[:300] or type(error).__name__


def samples(chunk):
    """What the voice made, from -1 to 1, as 16-bit samples. Its own level is kept: films and the chime are about as loud."""
    import numpy

    sound = numpy.asarray(chunk, dtype=numpy.float32).reshape(-1)
    return (numpy.clip(sound, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()


def speak(model, request, stopped):
    """Writes the sound of a text piece by piece, for as long as somebody listens."""
    began = time.monotonic()
    first = None
    with model.stream(request["text"], voice=request["voice"]) as stream:
        for chunk in stream:
            if request["id"] in stopped:
                break
            if first is None:
                first = round((time.monotonic() - began) * 1000)
            write({"id": request["id"], "pcm": base64.b64encode(samples(chunk)).decode("ascii")})
    write({"id": request["id"], "end": True, "firstMs": first, "ms": round((time.monotonic() - began) * 1000)})


def load(voice, threads):
    import ptts

    # Before the model is loaded: the threads are made once.
    ptts.set_num_threads(threads)
    try:
        # A voice that is already on disk loads without asking the network.
        os.environ["HF_HUB_OFFLINE"] = "1"
        return warm(ptts, voice)
    except Exception:
        del os.environ["HF_HUB_OFFLINE"]
        return warm(ptts, voice)


def gather(model, names):
    """Loads further voices, and fetches those that are not there yet; returns the names of those it has."""
    had = []
    for name in names:
        for offline in (True, False):
            if offline:
                os.environ["HF_HUB_OFFLINE"] = "1"
            else:
                os.environ.pop("HF_HUB_OFFLINE", None)
            try:
                model.synth("Yes.", voice=name)
                had.append(name)
                break
            except Exception as error:
                if not offline:
                    print("The voice %s is left out: %s" % (name, one_line(error)), file=sys.stderr, flush=True)
    return had


def warm(ptts, voice):
    model = ptts.TTS(lang="en", quant="q8")
    # The first words take several times as long as those that follow, and fetch the voice if it is not there yet.
    for _ in range(2):
        model.synth("Good morning, it is nine o'clock.", voice=voice)
    return model


def listen(requests, stopped):
    """Takes requests in while a text is being spoken, so that it can be stopped."""
    for line in sys.stdin:
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if "stop" in message:
            stopped.add(message["stop"])
        else:
            requests.put(message)
    requests.put(None)


def main():
    voice, threads = sys.argv[1], int(sys.argv[2])
    others = [name for name in (sys.argv[3] if len(sys.argv) > 3 else "").split(",") if name and name != voice]
    started = time.monotonic()
    try:
        model = load(voice, threads)
        voices = [voice] + gather(model, others)
    except ImportError as error:
        write({"event": "fatal", "missing": True, "detail": "No voice is installed (%s). deploy/install.sh --voice installs it." % one_line(error)})
        return 1
    except Exception as error:
        write({"event": "fatal", "detail": "The voice %s could not be loaded: %s" % (voice, one_line(error))})
        return 1
    write({"event": "ready", "rate": model.sample_rate, "voices": voices, "loadMs": round((time.monotonic() - started) * 1000)})

    requests, stopped = queue.Queue(), set()
    threading.Thread(target=listen, args=(requests, stopped), daemon=True).start()
    while True:
        request = requests.get()
        if request is None:
            return 0
        try:
            speak(model, request, stopped)
        except Exception as error:
            write({"id": request.get("id"), "error": one_line(error)})
        stopped.discard(request.get("id"))


if __name__ == "__main__":
    sys.exit(main())
