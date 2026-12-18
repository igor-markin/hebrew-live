#!/bin/sh
# The Russian voice of the core server (silero_tts.py, T-737, 18.12): its own Python with torch, and the Silero model.
#   venv : $SILERO_VENV (default ~/Dev/assistant/.venv-silero), Python 3.12, torch 2.16.0 + numpy  (~610 MB)
#   model: $SILERO_MODEL (default ~/.cache/tirgum/silero/v5_6_ru.pt), snakers4/silero-models v5_6_ru, checked by SHA-256
#          (148 MB). Licence CC BY-NC 4.0: non-commercial use only.
# Nothing it fetches is committed. To undo: rm -rf "$SILERO_VENV" "$(dirname "$SILERO_MODEL")".
set -eu
VENV=${SILERO_VENV:-$HOME/Dev/assistant/.venv-silero}
MODEL=${SILERO_MODEL:-$HOME/.cache/tirgum/silero/v5_6_ru.pt}
SHA=04cc9b1d08ce38bcaa9d02c488d80d3e6806d17f7eaa7c95982f36a3cbf50b2e
PY=${SILERO_BASE_PY:-python3.12}

[ -x "$VENV/bin/python" ] || "$PY" -m venv "$VENV"
"$VENV/bin/python" -c "import torch, numpy" 2>/dev/null || "$VENV/bin/pip" install -q torch==2.16.0 numpy
if [ ! -f "$MODEL" ] || ! echo "$SHA  $MODEL" | shasum -a 256 -c - >/dev/null 2>&1; then
    mkdir -p "$(dirname "$MODEL")"
    curl -fsSL -o "$MODEL.part" https://models.silero.ai/models/tts/ru/v5_6_ru.pt
    echo "$SHA  $MODEL.part" | shasum -a 256 -c - >/dev/null || { echo "SHA-256 mismatch: v5_6_ru.pt" >&2; rm -f "$MODEL.part"; exit 1; }
    mv "$MODEL.part" "$MODEL"
fi
echo "Silero ready: SILERO_PY=$VENV/bin/python SILERO_MODEL=$MODEL"
