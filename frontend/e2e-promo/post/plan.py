"""Place the voice lines and the type on the beat grid (#624).

usage: plan.py <script.json> <vo-dir> <timing.json>

Each cue's voice line starts so that its key word lands on the cue's beat; each type
phrase gets the half-beat nearest its own key word. The result, timing.json, is what the
spec (picture) and render.py (sound, captions) read, so both follow one clock. Lines that
would overlap, or run past the film, stop the run here, before anything is recorded.
"""

import json
import re
import sys
from pathlib import Path

script_file, vo, timing_file = (Path(a) for a in sys.argv[1:4])
script = json.loads(script_file.read_text())
manifest = json.loads((vo / "manifest.json").read_text())
words = json.loads((vo / "words.json").read_text())
BEAT = 60 / script["bpm"]
GAP = 0.12  # the least silence between two voice lines


def norm(word: str) -> str:
    return re.sub(r"[^a-z0-9]", "", word.lower())


def onset(cue_id: str, key: str | None) -> float:
    spoken = words[cue_id]["words"]
    if key is None:
        return spoken[0]["s"]
    for w in spoken:
        if norm(w["w"]) == norm(key):
            return w["s"]
    raise SystemExit(f"plan: cue {cue_id}: key word {key!r} is not in its spoken line")


cues, types, problems = {}, {}, []
for cue in script["cues"]:
    cid = cue["id"]
    start = cue["beat"] * BEAT - onset(cid, cue.get("key"))
    end = start + words[cid]["words"][-1]["e"]  # the last word, not the WAV's silent tail
    cues[cid] = {
        "beat": cue["beat"],
        "voStart": round(start, 3),
        "voEnd": round(end, 3),
        "wavEnd": round(start + manifest[cid]["seconds"], 3),
        "section": cue["section"],
        "text": cue["text"],
        "words": [
            {**w, "s": round(start + w["s"], 3), "e": round(start + w["e"], 3)}
            for w in words[cid]["words"]
        ],
    }
    for n, item in enumerate(cue.get("type", [])):
        at = start + onset(cid, item.get("key"))
        types[f"{cid}.{n}"] = {"beat": round(at / BEAT * 2) / 2, "text": item["text"]}

ordered = sorted(cues.items(), key=lambda kv: kv[1]["voStart"])
for (a, ca), (b, cb) in zip(ordered, ordered[1:], strict=False):
    if ca["voEnd"] + GAP > cb["voStart"]:
        problems.append(f"{a} ends at {ca['voEnd']:.2f}s, {b} starts at {cb['voStart']:.2f}s")
first, last = ordered[0][1], ordered[-1][1]
if first["voStart"] < 0:
    problems.append(f"{ordered[0][0]} starts before the film ({first['voStart']:.2f}s)")
if last["voEnd"] > script["length"] - 0.8:
    problems.append(f"{ordered[-1][0]} ends at {last['voEnd']:.2f}s, too close to the end")

for cid, c in ordered:
    print(
        f"  {cid:7} beat {c['beat']:5}  voice {c['voStart']:6.2f} - {c['voEnd']:6.2f}s  {c['text']}"
    )
if problems:
    raise SystemExit("plan: the voice lines do not fit the grid:\n  " + "\n  ".join(problems))

timing_file.parent.mkdir(parents=True, exist_ok=True)
timing_file.write_text(
    json.dumps(
        {
            "bpm": script["bpm"],
            "beat": BEAT,
            "length": script["length"],
            "sections": script["sections"],
            "presenter": script["presenter"],
            "cues": cues,
            "type": types,
        },
        indent=1,
    )
)
