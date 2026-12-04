"""Render the BSS-MVNO launch film (#624) from the Playwright capture.

usage: render.py <promo-dir> <dist-dir> <out-dir>

promo-dir holds timing.json (plan.py), vo/ (tts.py, align.py), and the capture of
e2e-promo/promo.spec.ts: timeline.json, results.json and frames/. dist-dir is the built UI,
whose fonts set the captions. Writes into out-dir:

  bss-mvno-launch.mp4            the film, 1920x1080, 30 fps, H.264/AAC
  bss-mvno-launch-captioned.mp4  the same with burned-in captions
  bss-mvno-launch.srt            the captions
  VOICE-OVER.md, CUE-SHEET.md    the timestamped voice-over script and sound-cue sheet
  report.json, report.txt        loudness, voice over music, beat accuracy, the MCP results

The capture ran SLOW times slower than the film; it is played back at speed with the logged
camera moves. The score (score.py) follows the same beat grid as the picture.
"""

# ffmpeg and ffprobe from PATH, with fixed argument lists and our own file paths:
# ruff: noqa: S603, S607

import json
import os
import re
import subprocess
import sys
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import pyloudnorm
import soundfile as sf
from fontTools.ttLib import TTFont
from PIL import Image
from scipy.signal import resample_poly
from score import SR, Score, hp, lp

promo, dist, out = (Path(a) for a in sys.argv[1:4])
out.mkdir(parents=True, exist_ok=True)
timing = json.loads((promo / "timing.json").read_text())
tl = json.loads((promo / "timeline.json").read_text())
results = json.loads((promo / "results.json").read_text())
FPS, W, H = 30, 1920, 1080
LENGTH, BEAT, SLOW = timing["length"], timing["beat"], tl["slow"]
NAME = "bss-mvno-launch"
VOICE_OVER_MUSIC = 11.0  # dB, the middle of the brief's 10-12
TARGET_LUFS, CEILING_DBTP = -14.0, -2.0


def film(t: float) -> float:
    """Capture time -> film time."""
    return (t - tl["origin"]) / SLOW


def stamp(s: float, sep: str = ",") -> str:
    h, rem = divmod(max(s, 0), 3600)
    m, sec = divmod(rem, 60)
    return f"{int(h):02d}:{int(m):02d}:{sec:06.3f}".replace(".", sep)


def mmss(s: float) -> str:
    return f"{int(s // 60)}:{s % 60:05.2f}"


# ------------------------------------------------------------------ picture

FRAMES = sorted((film(f["t"]), str(promo / f["file"])) for f in tl["frames"])
FRAME_T = np.array([t for t, _ in FRAMES])
MOVES = sorted(tl["camera"], key=lambda m: m["t"])


def ease(k: float) -> float:
    k = min(1.0, max(0.0, k))
    return 4 * k**3 if k < 0.5 else 1 - (-2 * k + 2) ** 3 / 2


def camera(t: float) -> tuple[float, float, float]:
    state = (1.0, 800.0, 450.0)
    for i, m in enumerate(MOVES):
        if m["t"] > t:
            break
        nxt = MOVES[i + 1]["t"] if i + 1 < len(MOVES) else float("inf")
        e = ease((min(t, nxt) - m["t"]) / max(m["dur"], 1e-3))
        target = (m["scale"], m["cx"], m["cy"])
        state = tuple(a + (b - a) * e for a, b in zip(state, target, strict=True))
    return state


_cache: dict = {}


def frame_at(i: int) -> bytes:
    t = i / FPS
    idx = max(0, int(np.searchsorted(FRAME_T, t, side="right")) - 1)
    path = FRAMES[idx][1]
    if path not in _cache:
        _cache.clear()
        _cache[path] = Image.open(path).convert("RGB")
    img = _cache[path]
    k = img.width / 1600
    s, cx, cy = camera(t)
    vw, vh = 1600 / s, 900 / s
    x0 = min(max(cx - vw / 2, 0), 1600 - vw)
    y0 = min(max(cy - vh / 2, 0), 900 - vh)
    box = (x0 * k, y0 * k, (x0 + vw) * k, (y0 + vh) * k)
    return img.resize((W, H), Image.Resampling.LANCZOS, box=box).tobytes()


def render_video(path: Path):
    n = int(LENGTH * FPS)
    enc = subprocess.Popen(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            f"{W}x{H}",
            "-r",
            str(FPS),
            "-i",
            "-",
            "-c:v",
            "libx264",
            "-preset",
            "slow",
            "-crf",
            "16",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(path),
        ],
        stdin=subprocess.PIPE,
    )
    with Pool(max(1, (os.cpu_count() or 2) - 2)) as pool:
        for i, data in enumerate(pool.imap(frame_at, range(n), chunksize=15)):
            enc.stdin.write(data)
            if i % 450 == 0:
                print(f"  video {i / FPS:5.1f}/{LENGTH:.0f}s", flush=True)
    enc.stdin.close()
    if enc.wait():
        raise SystemExit("render: ffmpeg failed to encode the picture")


# ------------------------------------------------------------------ score and effects

score = Score(LENGTH, BEAT)
score.tension(38)
score.breath(38, 40)
score.drop(40)
score.groove(40, 134, light=(56, 64))
score.fill(120, 124)
score.riser(130, 134)
score.sting(134)
SECTION_SFX = {"tension", "breath", "drop", "sting"}
effects = [s for s in tl["sfx"] if s["kind"] not in SECTION_SFX]
for s in effects:
    score.effect(s["kind"], s["t"], s.get("dur", 0.0))
music = score.hall(score.music, wet=0.3)
fx = score.hall(score.fx, 2.0, wet=0.22)
bed = music + fx
# the breath: a hard stop, reverb tails included (30 ms fade), until the drop
g0, g1 = int((score.at(38) + 0.03) * SR), int(score.at(40) * SR)
bed[int(score.at(38) * SR) : g0] *= np.linspace(1, 0, g0 - int(score.at(38) * SR))[:, None]
bed[g0:g1] = 0
bed += score.air

# ------------------------------------------------------------------ voice

N = score.n
voice = np.zeros(N)
spans = []
for cid, cue in timing["cues"].items():
    v, rate = sf.read(promo / "vo" / f"{cid}.wav")
    if v.ndim > 1:
        v = v.mean(1)
    if rate != SR:
        v = resample_poly(v, SR, rate)
    v = hp(v, 80)
    i = int(round(cue["voStart"] * SR))
    j = min(N, i + len(v))
    voice[i:j] += v[: j - i]
    spans.append((cue["voStart"], cue["voEnd"]))

speech = np.zeros(N, bool)
for a, b in spans:
    speech[int(a * SR) : int(b * SR)] = True
meter = pyloudnorm.Meter(SR)


def lufs(x: np.ndarray) -> float:
    return float(meter.integrated_loudness(x))


voice_lufs = lufs(voice[speech])
# the music in the open sits a little above the voice; under speech it ducks to the target
bed *= 10 ** ((voice_lufs + 1.0 - lufs(bed[~speech])) / 20)
duck_db = min(0.0, max(-30.0, voice_lufs - VOICE_OVER_MUSIC - lufs(bed[speech])))
pad = np.zeros(N)
for a, b in spans:
    pad[max(0, int((a - 0.15) * SR)) : int((b + 0.25) * SR)] = 1.0
pad = np.clip(lp(pad, 5, order=1), 0, 1)
duck = 10 ** (duck_db * pad / 20)
bed_ducked = bed * duck[:, None]
voice_over_music = voice_lufs - lufs(bed_ducked[speech])
mix = bed_ducked + voice[:, None]
mix = mix[: int(LENGTH * SR)]
fade = int(1.5 * SR)
mix[-fade:] *= np.linspace(1, 0, fade)[:, None] ** 2


def true_peak_db(x: np.ndarray) -> float:
    up = resample_poly(x, 4, 1, axis=0)
    return float(20 * np.log10(np.max(np.abs(up)) + 1e-12))


def limit(x: np.ndarray, ceiling_db: float) -> np.ndarray:
    """A look-ahead peak limiter on the 4x oversampled signal (true peak)."""
    ceiling = 10 ** (ceiling_db / 20)
    up = np.max(np.abs(resample_poly(x, 4, 1, axis=0)), 1).reshape(-1, 4).max(1)[: len(x)]
    need = np.minimum(1.0, ceiling / np.maximum(up, 1e-12))
    look = int(0.003 * SR)
    need = np.minimum.reduce([np.roll(need, -k) for k in range(0, look, 8)])
    gain = np.empty_like(need)
    g, release = 1.0, np.exp(-1 / (0.08 * SR))
    for i, n in enumerate(need):  # instant attack (look-ahead), smooth release
        g = n if n < g else n + (g - n) * release
        gain[i] = g
    return x * gain[:, None]


for _ in range(4):
    mix *= 10 ** ((TARGET_LUFS - lufs(mix)) / 20)
    if true_peak_db(mix) > CEILING_DBTP:
        mix = limit(mix, CEILING_DBTP - 0.2)
sf.write(out / "mix.wav", mix, SR, subtype="PCM_24")

# ------------------------------------------------------------------ captions


def norm(word: str) -> str:
    return re.sub(r"[^a-z0-9]", "", word.lower())


def caption_words(cue: dict) -> list[dict]:
    """The caption text's words with times from the spoken words (spellings differ:
    'MVNOs' is spoken 'M V N Os')."""
    import difflib

    spoken, text = cue["words"], cue["text"].split()
    times: list = [None] * len(text)
    ops = difflib.SequenceMatcher(
        None, [norm(w) for w in text], [norm(w["w"]) for w in spoken], autojunk=False
    ).get_opcodes()
    for tag, i1, i2, j1, j2 in ops:
        if tag == "equal":
            for k in range(i2 - i1):
                times[i1 + k] = (spoken[j1 + k]["s"], spoken[j1 + k]["e"])
        elif j2 > j1:
            s0, e0 = spoken[j1]["s"], spoken[j2 - 1]["e"]
            for k in range(i2 - i1):
                n = i2 - i1
                times[i1 + k] = (s0 + (e0 - s0) * k / n, s0 + (e0 - s0) * (k + 1) / n)
    for i, t in enumerate(times):
        if t is None:
            prev = times[i - 1][1] if i else cue["voStart"]
            times[i] = (prev, prev + 0.2)
    return [{"w": w, "s": s, "e": e} for w, (s, e) in zip(text, times, strict=True)]


def chunks(words: list[dict], max_chars: int = 42) -> list[list[dict]]:
    groups, cur = [], []
    for w in words:
        if cur and len(" ".join(x["w"] for x in cur + [w])) > max_chars:
            # break after the last punctuation in the line, if there is one
            cut = max((i for i, x in enumerate(cur) if x["w"][-1] in ",.?!:"), default=len(cur) - 1)
            groups.append(cur[: cut + 1])
            cur = cur[cut + 1 :]
        cur.append(w)
        if w["w"][-1] in ".?!":
            groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)
    return groups


subs = []  # (start, end, text, section)
for cue in sorted(timing["cues"].values(), key=lambda c: c["voStart"]):
    for g in chunks(caption_words(cue)):
        subs.append(
            [g[0]["s"] - 0.08, g[-1]["e"] + 0.35, " ".join(x["w"] for x in g), cue["section"]]
        )
for a, b in zip(subs, subs[1:], strict=False):
    a[1] = min(a[1], b[0] - 0.04)
(out / f"{NAME}.srt").write_text(
    "\n".join(f"{i}\n{stamp(a)} --> {stamp(b)}\n{t}\n" for i, (a, b, t, _) in enumerate(subs, 1))
)

fonts = out / "fonts"
fonts.mkdir(exist_ok=True)
for woff in (dist / "assets").glob("schibsted-grotesk-latin-600-normal-*.woff2"):
    font = TTFont(str(woff))
    font.flavor = None
    font.save(str(fonts / "SchibstedGrotesk-SemiBold.ttf"))
if not any(fonts.glob("*.ttf")):
    raise SystemExit("render: no Schibsted Grotesk 600 in the built UI: run make web-build")


def ass_time(s: float) -> str:
    h, rem = divmod(max(s, 0), 3600)
    m, sec = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{sec:05.2f}"


# white Schibsted Grotesk 44 px on a translucent ink box (BorderStyle 3), then alignment
CAPTION_STYLE = (
    "Schibsted Grotesk,44,&H00FFFFFF,&H00FFFFFF,&H50131412,&H50131412,0,0,0,0,100,100,0.4,0,3,10,0"
)
TOP = {"friction", "cost"}  # the big type sits low in these beats: captions go up
(out / f"{NAME}.ass").write_text(
    "\n".join(
        [
            "[Script Info]",
            "ScriptType: v4.00+",
            "PlayResX: 1920",
            "PlayResY: 1080",
            "WrapStyle: 0",
            "ScaledBorderAndShadow: yes",
            "",
            "[V4+ Styles]",
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
            "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
            "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
            f"Style: Low,{CAPTION_STYLE},2,80,80,150,1",
            f"Style: Top,{CAPTION_STYLE},8,80,80,64,1",
            "",
            "[Events]",
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
            *(
                f"Dialogue: 0,{ass_time(a)},{ass_time(b)},{'Top' if sec in TOP else 'Low'},,0,0,0,,"
                rf"{{\fad(120,120)}}{t}"
                for a, b, t, sec in subs
            ),
        ]
    )
)

# ------------------------------------------------------------------ assemble

if not (os.environ.get("AUDIO_ONLY") and (out / "video.mp4").exists()):
    print("rendering the picture…", flush=True)
    render_video(out / "video.mp4")
film_mp4, captioned = out / f"{NAME}.mp4", out / f"{NAME}-captioned.mp4"
aac = ["-c:a", "aac", "-b:a", "256k", "-ar", str(SR)]
subprocess.run(
    [
        "ffmpeg",
        "-y",
        "-loglevel",
        "error",
        "-i",
        str(out / "video.mp4"),
        "-i",
        str(out / "mix.wav"),
        "-map",
        "0:v",
        "-map",
        "1:a",
        "-c:v",
        "copy",
        *aac,
        "-movflags",
        "+faststart",
        "-shortest",
        str(film_mp4),
    ],
    check=True,
)
subprocess.run(
    [
        "ffmpeg",
        "-y",
        "-loglevel",
        "error",
        "-i",
        str(film_mp4),
        "-vf",
        f"ass={out / (NAME + '.ass')}:fontsdir={fonts}",
        "-c:v",
        "libx264",
        "-preset",
        "slow",
        "-crf",
        "17",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "copy",
        "-movflags",
        "+faststart",
        str(captioned),
    ],
    check=True,
)

# ------------------------------------------------------------------ report and documents


def measured(path: Path) -> dict:
    """The delivered file's loudness, as ffmpeg's EBU R128 meter reads it."""
    log = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-nostats",
            "-i",
            str(path),
            "-map",
            "0:a",
            "-af",
            "ebur128=peak=true",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stderr
    summary = log[log.rindex("Summary:") :]
    pick = lambda key: float(re.search(key + r":\s+(-?[\d.]+)", summary)[1])  # noqa: E731
    return {"integratedLUFS": pick("I"), "truePeakdBTP": pick("Peak"), "LRA": pick("LRA")}


probe = json.loads(
    subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_streams",
            "-show_format",
            "-of",
            "json",
            str(film_mp4),
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
)
video_stream = next(s for s in probe["streams"] if s["codec_type"] == "video")
audio_stream = next(s for s in probe["streams"] if s["codec_type"] == "audio")
loud = measured(film_mp4)
captured = [t for t, _ in FRAMES if 0 <= t <= LENGTH]
late = tl.get("late", [])
report = {
    "file": film_mp4.name,
    "duration": round(float(probe["format"]["duration"]), 2),
    "video": f"{video_stream['codec_name']} {video_stream['width']}x{video_stream['height']} "
    f"{video_stream['r_frame_rate']}",
    "audio": f"{audio_stream['codec_name']} {audio_stream['sample_rate']} Hz "
    f"{audio_stream['channels']} ch",
    "loudness": loud,
    "voiceOverMusicdB": round(voice_over_music, 1),
    "voiceLUFS": round(voice_lufs, 1),
    "duckdB": round(duck_db, 1),
    "capturedFramesPerFilmSecond": round(len(captured) / LENGTH, 1),
    "slowMotion": SLOW,
    "lateBeats": {
        "count": len(late),
        "worst": max((x["by"] for x in late), default=0.0),
        "events": late[:20],
    },
    "mcp": results,
}
(out / "report.json").write_text(json.dumps(report, indent=1))
checks = [
    ("duration 90 s", abs(report["duration"] - LENGTH) < 0.1),
    (
        "1920x1080 H.264 / AAC",
        video_stream["codec_name"] == "h264"
        and video_stream["width"] == W
        and audio_stream["codec_name"] == "aac",
    ),
    ("integrated loudness -14 LUFS (+/-0.5)", abs(loud["integratedLUFS"] - TARGET_LUFS) <= 0.5),
    ("true peak <= -1 dBTP", loud["truePeakdBTP"] <= -1.0),
    ("voice 10-12 dB over the music under speech", 10.0 <= voice_over_music <= 12.0),
    ("picture events on the beat (late by < 0.1 s)", report["lateBeats"]["worst"] < 0.1),
]
lines = [f"{NAME}: {report['video']}, {report['audio']}, {report['duration']} s", ""]
lines += [f"  [{'ok' if ok else 'NO'}] {name}" for name, ok in checks]
lines += [
    "",
    f"  loudness  I {loud['integratedLUFS']} LUFS, true peak {loud['truePeakdBTP']} dBTP, "
    f"LRA {loud['LRA']} LU",
    f"  voice     {voice_lufs:.1f} LUFS under speech, music {voice_over_music:.1f} dB below it "
    f"(ducked {duck_db:.1f} dB)",
    f"  picture   {report['capturedFramesPerFilmSecond']} captured frames per film second "
    f"(slow motion x{SLOW}), {len(late)} late beat(s), worst {report['lateBeats']['worst']} s",
    f"  MCP       {results.get('toolCount')} tools; "
    + ", ".join(
        f"{k} {v['status']}{' FAILED' if v['failed'] else ''}"
        for k, v in results.items()
        if isinstance(v, dict) and "status" in v
    ),
]
(out / "report.txt").write_text("\n".join(lines) + "\n")

# the timestamped voice-over script
sections = {s["id"]: s for s in timing["sections"]}
pres = timing["presenter"]
vo_lines = [
    "# BSS-MVNO launch film: voice-over script",
    "",
    "Generated by `e2e-promo/post/render.py` from `script.json` and the voice lines' word",
    f"timings (#624). Tempo {timing['bpm']} BPM: a beat is {BEAT:.3f} s, a bar {4 * BEAT:.1f} s.",
    "Times are film time (m:ss.ss); a line starts so that its key word lands on its beat.",
    "",
]
for sid, sec in sections.items():
    vo_lines += [
        f"## {sec['title']} ({mmss(sec['from'])} - {mmss(sec['to'])})",
        "",
        "| Time | Beat | Voice-over | On screen |",
        "|---|---|---|---|",
    ]
    for cid, cue in timing["cues"].items():
        if cue["section"] != sid:
            continue
        shown = " / ".join(t["text"] for k, t in timing["type"].items() if k.startswith(cid + "."))
        vo_lines.append(
            f"| {mmss(cue['voStart'])} - {mmss(cue['voEnd'])} | {cue['beat']} | "
            f"{cue['text']} | {shown or '—'} |"
        )
    if pres["from"] >= sec["from"] and pres["from"] < sec["to"]:
        vo_lines.append(
            f"| **{mmss(pres['from'])} - {mmss(pres['to'])}** | "
            f"{pres['from'] / BEAT:.0f} | **Presenter insert point** (optional). "
            f"{pres['framing']} | — |"
        )
    vo_lines.append("")
(out / "VOICE-OVER.md").write_text("\n".join(vo_lines))

# the sound-cue sheet: score layers, then the effects (a run of notifications is one row)
rows = [(a, b, layer, what) for a, b, layer, what in score.cues]
labels = {
    "whoosh": "whoosh",
    "notify": "notification ping",
    "glitch": "glitch (links break)",
    "tick": "UI tick",
    "hit": "impact (type lands)",
    "click": "cursor click",
    "ok": "UI tick (call answered)",
    "error": "error tone (call failed)",
    "chime": "chime (result shown)",
    "typing": "typing",
}
i = 0
while i < len(effects):
    s = effects[i]
    j = i
    while j + 1 < len(effects) and effects[j + 1]["kind"] == s["kind"] == "notify":
        j += 1
    what = labels.get(s["kind"], s["kind"])
    if j > i:
        rows.append((s["t"], effects[j]["t"], "sfx", f"{what} x{j - i + 1}, accelerating"))
    else:
        end = s["t"] + s.get("dur", 0.0)
        rows.append((s["t"], end if end > s["t"] else s["t"], "sfx", what))
    i = j + 1
rows.append(
    (pres["from"], pres["to"], "insert", "PRESENTER INSERT POINT (optional): " + pres["framing"])
)
rows.sort(key=lambda r: (r[0], r[2]))
cue_lines = [
    "# BSS-MVNO launch film: sound-cue sheet",
    "",
    "Generated by `e2e-promo/post/render.py` (#624). The score is synthesized on the film's",
    f"beat grid ({timing['bpm']} BPM, beat {BEAT:.3f} s); every picture event waits for its",
    "beat, so the cues below land on the cuts, the type, the cards and the clicks.",
    "",
    "| Start | End | Beat | Layer | Cue |",
    "|---|---|---|---|---|",
]
for a, b, layer, what in rows:
    end = mmss(b) if b > a + 0.01 else ""
    cue_lines.append(f"| {mmss(a)} | {end} | {a / BEAT:g} | {layer} | {what} |")
(out / "CUE-SHEET.md").write_text("\n".join(cue_lines) + "\n")

print((out / "report.txt").read_text())
print("done:", film_mp4, captioned, out / f"{NAME}.srt")
