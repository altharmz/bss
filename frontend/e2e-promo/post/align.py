"""Word timings for each voice line (#624): faster-whisper's word timestamps, mapped onto
the line's own spoken words (whisper's transcript only supplies the times).

usage: align.py <script.json> <vo-dir>

Writes vo-dir/words.json: {cue id: [{"w": word, "s": start, "e": end}, ...]} in seconds
from the start of the cue's WAV. Lines whose WAV did not change keep their timings.
"""

import difflib
import json
import re
import sys
from pathlib import Path

import numpy as np
import soundfile as sf
from faster_whisper import WhisperModel
from scipy.signal import resample_poly

script_file, vo = Path(sys.argv[1]), Path(sys.argv[2])
script = json.loads(script_file.read_text())
manifest = json.loads((vo / "manifest.json").read_text())
words_file = vo / "words.json"
known = json.loads(words_file.read_text()) if words_file.exists() else {}


def load16k(path: Path) -> np.ndarray:
    x, sr = sf.read(path, dtype="float32")
    if x.ndim > 1:
        x = x.mean(1)
    return resample_poly(x, 16000, sr).astype(np.float32)


def norm(word: str) -> str:
    return re.sub(r"[^a-z0-9]", "", word.lower())


model = None
out = {}
for cue in script["cues"]:
    key, spoken = cue["id"], cue.get("say", cue["text"])
    digest = manifest[key]["hash"]
    if known.get(key, {}).get("hash") == digest:
        out[key] = known[key]
        continue
    if model is None:
        model = WhisperModel("small.en", device="cpu", compute_type="int8")
    segments, _ = model.transcribe(load16k(vo / f"{key}.wav"), word_timestamps=True, language="en")
    heard = [w for s in segments for w in s.words]
    words = spoken.split()
    a, b = [norm(w) for w in words], [norm(w.word) for w in heard]
    times: list = [None] * len(words)
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                times[i1 + k] = (heard[j1 + k].start, heard[j1 + k].end)
        elif tag == "replace" and j2 > j1:
            # spoken differently from how whisper spells it: spread the heard span
            start, end, n = heard[j1].start, heard[j2 - 1].end, i2 - i1
            for k in range(n):
                times[i1 + k] = (start + (end - start) * k / n, start + (end - start) * (k + 1) / n)
    for i, t in enumerate(times):  # a word whisper missed sits between its neighbours
        if t is None:
            prev = next((times[j][1] for j in range(i - 1, -1, -1) if times[j]), 0.0)
            nxt = next((times[j][0] for j in range(i + 1, len(times)) if times[j]), prev + 0.3)
            times[i] = (prev, max(prev + 0.05, nxt))
    out[key] = {
        "hash": digest,
        "words": [
            {"w": w, "s": round(s, 3), "e": round(e, 3)}
            for w, (s, e) in zip(words, times, strict=True)
        ],
    }
    print(f"  words {key:7} {len(words)} spoken, {len(heard)} heard", flush=True)

words_file.write_text(json.dumps(out, indent=1))
