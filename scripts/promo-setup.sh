#!/usr/bin/env bash
# make promo-setup (#624, frontend/e2e-promo/README.md): the launch film's post tools, once,
# OUTSIDE the repository: a Python 3.12 venv from the pinned requirements, the Kokoro voice
# model (checked against its SHA-256) and the faster-whisper model for the word timings.
# About 1 GB on disk. A second run only checks what is there.
set -euo pipefail
cd "$(dirname "$0")/.."
home=${1:?usage: promo-setup.sh <dir>}
requirements=frontend/e2e-promo/post/requirements.txt
release=https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0
models=(
  "kokoro-v1.0.onnx 7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5"
  "voices-v1.0.bin bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d"
)
command -v uv >/dev/null || { echo 'promo-setup: needs uv (https://docs.astral.sh/uv/)' >&2; exit 1; }
command -v ffmpeg >/dev/null || { echo 'promo-setup: needs ffmpeg with libx264 and libass' >&2; exit 1; }

mkdir -p "$home/models"
[ -x "$home/venv/bin/python" ] || uv venv --python 3.12 "$home/venv"
VIRTUAL_ENV="$home/venv" uv pip install --quiet -r "$requirements"

for entry in "${models[@]}"; do
  read -r file sum <<<"$entry"
  if ! echo "$sum  $home/models/$file" | sha256sum -c --status 2>/dev/null; then
    echo "promo-setup: downloading $file"
    curl -fL --retry 3 -o "$home/models/$file.part" "$release/$file"
    echo "$sum  $home/models/$file.part" | sha256sum -c --status \
      || { echo "promo-setup: $file does not match its SHA-256" >&2; exit 1; }
    mv "$home/models/$file.part" "$home/models/$file"
  fi
done

# faster-whisper fetches its model on first use: do it now, so the film runs offline
"$home/venv/bin/python" -c 'from faster_whisper import WhisperModel; WhisperModel("small.en", device="cpu", compute_type="int8")'
echo "promo-setup: ready in $home"
