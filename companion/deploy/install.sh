#!/usr/bin/env bash
# Installs what the companion needs on Linux: the Node packages, a Python
# environment for speech-to-text under the state directory, and the speech
# model. Safe to run again; it only adds what is missing. With --voice it also
# installs the voice in which a mirror speaks its answers.
#
#   deploy/install.sh [--state DIR] [--model NAME] [--no-gpu] [--voice]

state="${MIRROR_COMPANION_STATE:-$HOME/.local/state/mirror-companion}"
model="small.en"
gpu=1
voice=0
while [ $# -gt 0 ]; do
  case "$1" in
    --state) state="$2"; shift 2 ;;
    --model) model="$2"; shift 2 ;;
    --no-gpu) gpu=0; shift ;;
    --voice) voice=1; shift ;;
    *)
      echo "Unknown option $1. Usage: install.sh [--state DIR] [--model NAME] [--no-gpu] [--voice]" >&2
      exit 2
      ;;
  esac
done

# A system may have an older Node.js without npm on the path, and the one that
# is wanted in nvm, which a shell that is not a login shell has not loaded.
lacks_node() {
  ! command -v node >/dev/null 2>&1 || ! command -v npm >/dev/null 2>&1 ||
    [ "$(node -p 'process.versions.node.split(".")[0]' 2>/dev/null || echo 0)" -lt 24 ]
}
# nvm.sh reads unset variables, so it is loaded before the strict mode below.
if lacks_node && [ -s "${NVM_DIR:-$HOME/.nvm}/nvm.sh" ]; then
  . "${NVM_DIR:-$HOME/.nvm}/nvm.sh"
fi
set -euo pipefail

if lacks_node; then
  echo "Node.js 24 with npm was not found. Install it, for example with nvm, and run this again." >&2
  exit 1
fi
echo "Using Node.js $(node --version) at $(command -v node)."
if ! command -v python3 >/dev/null 2>&1; then
  echo "python3 was not found. Install Python 3.10 or later and run this again." >&2
  exit 1
fi

here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

echo "Installing the Node packages."
(cd "$here" && npm ci --omit=dev --no-audit --no-fund)

mkdir -p "$state"
chmod 700 "$state"
python="$state/venv/bin/python"
if [ ! -x "$python" ]; then
  echo "Creating the Python environment in $state/venv."
  python3 -m venv "$state/venv"
fi

echo "Installing the speech packages. The first time this downloads about 1.5 GB."
"$python" -m pip install --quiet --upgrade pip
"$python" -m pip install --quiet -r "$here/deploy/requirements.txt"
if [ "$gpu" = 1 ]; then
  "$python" -m pip install --quiet -r "$here/deploy/requirements-gpu.txt"
fi

echo "Fetching the speech model $model into $state/models."
"$python" - "$model" "$state/models" <<'PY'
import sys
from faster_whisper import download_model

download_model(sys.argv[1], cache_dir=sys.argv[2])
PY

if [ "$voice" = 1 ]; then
  echo "Installing the voices and fetching them into $state/models/voice, about 75 MB."
  "$python" -m pip install --quiet -r "$here/deploy/requirements-voice.txt"
  HF_HOME="$state/models/voice" "$python" "$here/src/tts_worker.py" Everly 2 "$(cd "$here" && node -e 'import("./src/voices.js").then(({ VOICES }) => console.log(VOICES.map(({ name }) => name).join(",")))')" </dev/null
fi

echo "Done. The speech-to-text Python is $python."
