#!/usr/bin/env python3
"""Make voice-detector.bin, by which the Mirror tells a voice from a noise.

The weights are those of Silero VAD 6.3 for 16 kHz (MIT licence, see NOTICE).
Mirror Home computes the network itself (SileroVad.java), so all it needs of
the package is numbers, and half precision is enough for them:

    python -m pip download silero-vad==6.3 --no-deps -d build
    python tools/make_voice_detector.py build/silero_vad-6.3-py3-none-any.whl

The result is the same bytes every time. The first layer is left out: it is
a Fourier transform behind a Hann window, which SileroVad.java works out.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import struct
import zipfile
from pathlib import Path

VERSION = "6.3"
WEIGHTS = "silero_vad/data/silero_vad_16k.safetensors"
WEIGHTS_SHA256 = "64cf7fecff23d5f1c4053940a94290b21959efae78b32b6e535f69758591797d"
ASSET = Path(__file__).resolve().parent.parent / "android/mirror-home/src/main/assets/voice-detector.bin"
# In the order in which SileroVad.java reads them.
LAYERS = (
    "conv1.weight", "conv1.bias", "conv2.weight", "conv2.bias", "conv3.weight", "conv3.bias",
    "conv4.weight", "conv4.bias", "lstm_cell.weight_ih", "lstm_cell.weight_hh",
    "lstm_cell.bias_ih", "lstm_cell.bias_hh", "final_conv.weight", "final_conv.bias",
)


def tensor(data: bytes, name: str) -> tuple[list[int], tuple[float, ...]]:
    """One array of a safetensors file: its shape and its numbers."""
    size = struct.unpack_from("<Q", data)[0]
    entry = json.loads(data[8:8 + size])[name]
    begin, end = entry["data_offsets"]
    if entry["dtype"] != "F32":
        raise SystemExit(f"{name} is {entry['dtype']}, not F32")
    return entry["shape"], struct.unpack_from(f"<{(end - begin) // 4}f", data, 8 + size + begin)


def convert(data: bytes) -> bytes:
    found = hashlib.sha256(data).hexdigest()
    if found != WEIGHTS_SHA256:
        raise SystemExit(f"These are not the weights of Silero VAD {VERSION}: SHA-256 {found}")
    halves = bytearray()
    for name in LAYERS:
        shape, values = tensor(data, name)
        if len(shape) == 3:
            # Output, input, time becomes output, time, input: what is multiplied together lies together.
            outputs, inputs, times = shape
            values = [
                values[(out * inputs + into) * times + time]
                for out in range(outputs) for time in range(times) for into in range(inputs)
            ]
        halves += struct.pack(f"<{len(values)}e", *values)
    return bytes(halves)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("wheel", type=Path, help=f"the wheel of silero-vad {VERSION}")
    parser.add_argument("--output", type=Path, default=ASSET)
    arguments = parser.parse_args()
    with zipfile.ZipFile(arguments.wheel) as wheel:
        asset = convert(wheel.read(WEIGHTS))
    arguments.output.write_bytes(asset)
    print(f"{arguments.output}: {len(asset)} bytes, SHA-256 {hashlib.sha256(asset).hexdigest()}")


if __name__ == "__main__":
    main()