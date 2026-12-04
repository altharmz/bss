"""Voice lines for the promo film (#624) with Kokoro, a local text-to-speech model.

usage: tts.py <script.json> <models-dir> <vo-dir>

One WAV per cue of script.json, spoken from its `say` (or `text`). A line is generated
again only when its words or the voice changed (vo-dir/manifest.json keeps a hash), so a
rerun of make promo-video costs nothing here. PROMO_VOICE overrides the script's voice.
"""

import hashlib
import json
import os
import sys
from pathlib import Path

import soundfile as sf
from kokoro_onnx import Kokoro

script_file, models, vo = (Path(a) for a in sys.argv[1:4])
script = json.loads(script_file.read_text())
voice = os.environ.get("PROMO_VOICE") or script["voice"]
vo.mkdir(parents=True, exist_ok=True)
manifest_file = vo / "manifest.json"
manifest = json.loads(manifest_file.read_text()) if manifest_file.exists() else {}
kokoro = None

for cue in script["cues"]:
    spoken = cue.get("say", cue["text"])
    digest = hashlib.sha256(f"{voice}\n{spoken}".encode()).hexdigest()[:16]
    wav = vo / f"{cue['id']}.wav"
    if manifest.get(cue["id"], {}).get("hash") == digest and wav.exists():
        continue
    if kokoro is None:
        kokoro = Kokoro(str(models / "kokoro-v1.0.onnx"), str(models / "voices-v1.0.bin"))
    samples, rate = kokoro.create(spoken, voice=voice, speed=1.0, lang="en-us")
    sf.write(wav, samples, rate)
    manifest[cue["id"]] = {"hash": digest, "seconds": round(len(samples) / rate, 3)}
    print(f"  voice {cue['id']:7} {manifest[cue['id']]['seconds']:5.2f}s  {spoken}", flush=True)

manifest_file.write_text(json.dumps(manifest, indent=1))
