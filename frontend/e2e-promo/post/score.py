"""The film's original score and sound effects (#624), synthesized on the beat grid.

Tension (0-25 s): a clock tick that doubles its rate, a drone and a sub pulse whose filters
open, filtered drums whose band rises and narrows, a riser; the pile of notifications on
top. The breath (beats 38-40): a hard stop, near-silence. The drop (beat 40): an impact and
the full groove in the brand's key. The workflow rides the groove; the close builds into
the end sting (beat 134), which rings out to the end. Every event is logged in `cues`, the
source of the sound-cue sheet.
"""

import re

import numpy as np
from scipy.signal import butter, fftconvolve, sosfilt

SR = 48000


def note_hz(name: str) -> float:
    names = {
        "C": 0,
        "C#": 1,
        "D": 2,
        "D#": 3,
        "E": 4,
        "F": 5,
        "F#": 6,
        "G": 7,
        "G#": 8,
        "A": 9,
        "A#": 10,
        "B": 11,
    }
    m = re.fullmatch(r"([A-G]#?)(\d)", name)
    assert m, name
    return 440.0 * 2 ** ((names[m[1]] + 12 * (int(m[2]) + 1) - 69) / 12)


def lp(x, hz, order=2):
    return sosfilt(butter(order, min(hz, SR / 2.2), "low", fs=SR, output="sos"), x, axis=0)


def hp(x, hz, order=2):
    return sosfilt(butter(order, hz, "high", fs=SR, output="sos"), x, axis=0)


def bp(x, lo, hi, order=2):
    return sosfilt(butter(order, [lo, min(hi, SR / 2.2)], "band", fs=SR, output="sos"), x, axis=0)


def ts(seconds: float) -> np.ndarray:
    return np.arange(int(seconds * SR)) / SR


def env(n: int, attack: float, release: float) -> np.ndarray:
    e = np.ones(n)
    na, nr = min(n, int(attack * SR)), min(n, int(release * SR))
    if na:
        e[:na] = np.linspace(0, 1, na) ** 2
    if nr:
        e[-nr:] *= np.linspace(1, 0, nr) ** 2
    return e


def saw(f: float, t: np.ndarray, harmonics: int = 8, phase: float = 0.0) -> np.ndarray:
    return sum(np.sin(2 * np.pi * f * h * t + phase * h) / h for h in range(1, harmonics + 1))


# F major colour after the drop: Fmaj7, C(add9), Am7, G6 - one chord a bar
CHORDS = [
    ["F2", "C3", "E3", "A3", "C4"],
    ["C3", "G3", "D4", "E4", "G4"],
    ["A2", "E3", "G3", "C4", "E4"],
    ["G2", "D3", "B3", "E4", "G4"],
]


class Score:
    def __init__(self, length: float, beat: float, seed: int = 7):
        self.length = length
        self.B = beat
        self.n = int((length + 1.0) * SR)
        self.rng = np.random.default_rng(seed)
        self.music = np.zeros((self.n, 2))
        self.fx = np.zeros((self.n, 2))
        self.air = np.zeros((self.n, 2))  # the breath: added after the gate, dry
        self.cues: list[tuple[float, float, str, str]] = []  # (start, end, layer, what)

    # ---------------------------------------------------------------- helpers

    def at(self, beat: float) -> float:
        return beat * self.B

    def place(self, bus, sig, t: float, gain: float = 1.0, pan: float = 0.0):
        i = int(round(t * SR))
        if sig.ndim == 1:
            left, right = np.cos((pan + 1) * np.pi / 4), np.sin((pan + 1) * np.pi / 4)
            sig = np.stack([sig * left * 1.414, sig * right * 1.414], 1)
        if i >= self.n or i + len(sig) <= 0:
            return
        j = min(self.n, i + len(sig))
        bus[max(i, 0) : j] += gain * sig[max(0, -i) : j - i]

    def cue(self, start: float, end: float, layer: str, what: str):
        self.cues.append((round(start, 3), round(end, 3), layer, what))

    def noise(self, seconds: float) -> np.ndarray:
        return self.rng.standard_normal(int(seconds * SR))

    # ---------------------------------------------------------------- instruments

    def kick(self, punch: float = 1.0) -> np.ndarray:
        t = ts(0.5)
        body = np.sin(2 * np.pi * (44 + 110 * np.exp(-t * 28)) * t) * np.exp(-t * 7.5)
        click = hp(self.noise(0.5), 2000) * np.exp(-t * 220) * 0.4
        return np.tanh((body + click) * 1.6 * punch)

    def snare(self) -> np.ndarray:
        t = ts(0.35)
        tone = np.sin(2 * np.pi * 185 * t) * np.exp(-t * 22)
        rattle = bp(self.noise(0.35), 1500, 9000) * np.exp(-t * 16)
        return 0.6 * tone + 0.9 * rattle

    def clap(self) -> np.ndarray:
        t = ts(0.3)
        e = sum(np.exp(-np.clip(t - d, 0, None) * 60) * (t >= d) for d in (0, 0.011, 0.022))
        return bp(self.noise(0.3), 900, 4000) * (e + np.exp(-t * 14) * 0.6) * 0.7

    def hat(self, open_: bool = False) -> np.ndarray:
        t = ts(0.4 if open_ else 0.08)
        return hp(self.noise(len(t) / SR), 7500) * np.exp(-t * (11 if open_ else 70))

    def tick(self, high: bool) -> np.ndarray:
        t = ts(0.06)
        f = 3200 if high else 2500
        return (np.sin(2 * np.pi * f * t) * 0.6 + bp(self.noise(0.06), 1800, 6000)) * np.exp(
            -t * 90
        )

    def crash(self, seconds: float = 3.0) -> np.ndarray:
        t = ts(seconds)
        return hp(self.noise(seconds), 3500) * np.exp(-t * 1.6) * 0.5

    def boom(self) -> np.ndarray:
        t = ts(3.0)
        sub = np.sin(2 * np.pi * (30 + 70 * np.exp(-t * 5)) * t) * np.exp(-t * 1.3)
        thud = lp(self.noise(3.0), 900) * np.exp(-t * 6) * 0.5
        return np.tanh((sub + thud) * 1.4)

    def bell(self, notes: list[str], seconds: float = 3.0, decay: float = 2.0) -> np.ndarray:
        t = ts(seconds)
        out = np.zeros(len(t))
        for name in notes:
            f = note_hz(name)
            for ratio, amp in ((1, 1.0), (2.76, 0.35), (5.4, 0.12)):
                out += amp * np.sin(2 * np.pi * f * ratio * t) * np.exp(-t * decay * ratio**0.5)
        return out / len(notes)

    # ---------------------------------------------------------------- sections

    def tension(self, stop: float):
        """0 - beat 38: tick, drone, sub pulse, filtered drums, riser."""
        B, end = self.B, self.at(stop)
        # clock: quarters, then eighths from beat 8, sixteenths from beat 28
        b = 0.0
        while b < stop:
            step = 1.0 if b < 8 else 0.5 if b < 28 else 0.25
            gain = 0.04 + 0.12 * (b / stop) ** 1.5
            self.place(
                self.music,
                self.tick(int(b / step) % 2 == 0),
                self.at(b),
                gain,
                pan=0.25 if int(b / step) % 2 else -0.25,
            )
            b += step
        self.cue(0, self.at(8), "tension", "clock tick, quarter notes")
        self.cue(self.at(8), self.at(28), "tension", "clock tick doubles to eighths")
        self.cue(self.at(28), end, "tension", "clock tick in sixteenths")
        # drone: A1/E2/A2 swelling, its filter opening
        t = ts(end)
        drone = sum(saw(note_hz(n), t, 6, k) for k, n in enumerate(("A1", "E2", "A2")))
        rise = (t / end) ** 1.6
        drone = 0.5 * lp(drone, 260) * (1 - rise) + 0.5 * lp(drone, 1100) * rise
        drone *= (0.02 + 0.24 * rise) * (1 + 0.15 * np.sin(2 * np.pi * 3 / B * t))
        self.place(self.music, drone * env(len(t), 1.5, 0.01), 0)
        self.cue(0, end, "tension", "drone on A, swelling, low-pass opening")
        # sub pulse in eighths from beat 8, its filter opening
        for k in range(int((stop - 8) * 2)):
            b = 8 + k / 2
            f = note_hz("A1") * (2 if k % 8 == 7 else 1)
            note = saw(f, ts(B / 2), 10) * env(int(B / 2 * SR), 0.004, 0.08)
            cut = 150 + 1500 * ((b - 8) / (stop - 8)) ** 1.7
            self.place(
                self.music, lp(note, cut, 4), self.at(b), 0.05 + 0.2 * ((b - 8) / (stop - 8)) ** 1.4
            )
        self.cue(self.at(8), end, "tension", "sub pulse in eighths, filter rising")
        # filtered drums from beat 20: the band climbs and narrows; a snare roll at the end
        for k in range(int((stop - 20) * 4)):
            b = 20 + k / 4
            x = (b - 20) / (stop - 20)
            centre, width = 250 * 10 ** (x * 1.0), 2.0 - 1.6 * x  # octaves
            lo, hi = centre / 2 ** (width / 2), centre * 2 ** (width / 2)
            hits = []
            if k % 8 == 0 or (b >= 32 and k % 4 == 0):
                hits.append((self.kick(0.8), 0.5))
            if k % 8 == 4:
                hits.append((self.snare(), 0.35))
            if b >= 34 and k % (2 if b < 36 else 1) == 0:
                hits.append((self.snare(), 0.10 + 0.25 * (b - 34) / (stop - 34)))
            for sig, g in hits:
                self.place(self.music, bp(sig, lo, hi) * 1.6, self.at(b), g)
        self.cue(self.at(20), self.at(32), "tension", "filtered drums: band rising and narrowing")
        self.cue(self.at(32), self.at(34), "tension", "filtered kick on every beat")
        self.cue(self.at(34), end, "tension", "snare roll, eighths then sixteenths")
        # riser: noise and a rising tone into the stop
        r0 = self.at(26)
        t = ts(end - r0)
        k = t / (end - r0)
        riser = hp(self.noise(end - r0), 700) * k**2.4 * 0.22
        riser += np.sin(2 * np.pi * (180 + 1400 * k**2) * t) * k**3 * 0.06
        self.place(self.music, riser, r0)
        self.cue(r0, end, "tension", "riser (noise and rising tone)")

    def breath(self, start: float, drop: float):
        """Near-silence, then a soft reversed swell into the drop."""
        a, b = self.at(start), self.at(drop)
        air = hp(self.noise(b - a), 2000) * 0.0025
        self.place(self.air, air, a)
        rev = self.crash(0.8)[::-1] * 0.2
        self.place(self.air, hp(rev, 4000), b - 0.8)
        self.cue(a, b, "breath", "hard stop: near-silence, a faint reversed swell into the drop")

    def drop(self, beat: float):
        t = self.at(beat)
        self.place(self.fx, self.boom(), t, 0.9)
        self.place(self.fx, self.crash(3.5), t, 0.7)
        self.cue(t, t + 3.5, "drop", "impact: sub boom and crash, the full groove starts")

    def groove(self, start: float, stop: float, light: tuple[float, float]):
        """The groove from `start` to `stop` beats; `light` is a stretch without snare."""
        B = self.B
        for bar in range(int(start // 4), int(np.ceil(stop / 4))):
            chord = CHORDS[bar % 4]
            b0 = bar * 4
            if b0 >= stop:
                break
            bar_len = min(4, stop - b0) * B
            # pad: the chord across the bar, through a hall later
            t = ts(bar_len + 0.6)
            e = env(len(t), 0.25, 0.6)
            for k, name in enumerate(chord[1:]):
                for det in (-0.07, 0.07):
                    wave = saw(note_hz(name) * 2 ** (det / 12), t, 6, k)
                    self.place(self.music, lp(wave, 2400) * e, self.at(b0), 0.035, pan=det * 6)
            # bass: root eighths with an octave lift
            root = note_hz(chord[0])
            for k in range(8):
                b = b0 + k / 2
                if b >= stop:
                    break
                f = root * (2 if k in (3, 7) else 1)
                note = saw(f, ts(B / 2), 8) * env(int(B / 2 * SR), 0.004, 0.06)
                self.place(self.music, lp(note, 700, 4), self.at(b), 0.16)
            # drums: kick 1, the and of 2, 3; snare 2 and 4; sixteenth hats
            for k in range(16):
                b = b0 + k / 4
                if b >= stop:
                    break
                if k in (0, 6, 8):
                    self.place(self.music, self.kick(), self.at(b), 0.55)
                if k in (4, 12) and not (light[0] <= b < light[1]):
                    self.place(self.music, self.snare(), self.at(b), 0.32)
                    self.place(self.music, self.clap(), self.at(b), 0.22)
                accent = 0.06 if k % 2 else 0.1
                self.place(
                    self.music,
                    self.hat(open_=k in (2, 10)),
                    self.at(b),
                    accent,
                    pan=0.3 if k % 2 else -0.15,
                )
            # pluck: sixteenth arpeggio over the chord, from the workflow on
            if b0 >= light[0]:
                order = [1, 2, 3, 4, 3, 2, 4, 3]
                for k in range(16):
                    b = b0 + k / 4
                    if b >= stop:
                        break
                    f = note_hz(chord[order[k % 8]]) * 2
                    t2 = ts(0.5)
                    sig = (np.sin(2 * np.pi * f * t2) + 0.3 * np.sin(4 * np.pi * f * t2)) * np.exp(
                        -t2 * 9
                    )
                    self.place(self.music, sig, self.at(b), 0.045, pan=0.45 * np.sin(k))
        self.cue(
            self.at(start),
            self.at(stop),
            "groove",
            "96 BPM groove: kick, snare and clap on 2 and 4, sixteenth hats, bass, pad "
            "(Fmaj7 - C(add9) - Am7 - G6)",
        )
        self.cue(
            self.at(light[0]),
            self.at(light[1]),
            "groove",
            "workflow intro: snare out, sixteenth pluck arpeggio in",
        )

    def fill(self, start: float, stop: float):
        for k in range(int((stop - start) * 4)):
            b = start + k / 4
            self.place(self.music, self.snare(), self.at(b), 0.08 + 0.2 * k / ((stop - start) * 4))
        self.cue(self.at(start), self.at(stop), "fill", "snare fill into the close")

    def riser(self, start: float, stop: float, gain: float = 0.16):
        a, b = self.at(start), self.at(stop)
        t = ts(b - a)
        k = t / (b - a)
        self.place(self.music, hp(self.noise(b - a), 900) * k**2.2 * gain, a)
        self.cue(a, b, "riser", "noise riser into the end card")

    def sting(self, beat: float):
        t = self.at(beat)
        chord = ["F3", "C4", "E4", "G4", "A4"]
        tt = ts(self.length - t + 0.5)
        stab = np.zeros(len(tt))
        for k, name in enumerate(chord):
            stab += lp(saw(note_hz(name), tt, 8, k), 3000) * np.exp(-tt * 0.9)
        self.place(self.music, stab, t, 0.07)
        self.place(self.music, self.bell(["C6", "G6", "E7"], 5.0, 0.9), t, 0.12)
        self.place(self.fx, self.boom(), t, 0.6)
        self.place(self.fx, self.crash(4.0), t, 0.45)
        self.cue(t, self.length, "sting", "end sting: Fmaj9 stab, bells and impact, ringing out")

    # ---------------------------------------------------------------- sound effects

    def effect(self, kind: str, t: float, dur: float = 0.0):
        rng = self.rng
        if kind == "whoosh":
            n = 0.8
            tt = ts(n)
            w = bp(self.noise(n), 300, 4000) * np.sin(np.pi * tt / n) ** 2
            left = w * np.linspace(1, 0.3, len(w))
            right = w * np.linspace(0.3, 1, len(w))
            self.place(self.fx, np.stack([left, right], 1), t - 0.35, 0.16)
        elif kind == "notify":
            f = note_hz(rng.choice(["E5", "G5", "A5", "C6", "D6"]))
            tt = ts(0.35)
            ping = (np.sin(2 * np.pi * f * tt) + 0.4 * np.sin(2 * np.pi * f * 2.01 * tt)) * np.exp(
                -tt * 16
            )
            self.place(self.fx, ping, t, 0.05, pan=float(rng.uniform(-0.7, 0.7)))
        elif kind == "glitch":
            tt = ts(0.5)
            g = np.sign(np.sin(2 * np.pi * 90 * tt)) * bp(self.noise(0.5), 400, 3000)
            g *= (np.sin(2 * np.pi * 14 * tt) > 0) * np.exp(-tt * 4)
            self.place(self.fx, g, t, 0.08)
        elif kind == "tick":
            self.place(self.fx, self.tick(True), t, 0.12, pan=0.2)
        elif kind == "hit":
            tt = ts(0.6)
            thump = np.sin(2 * np.pi * (48 + 60 * np.exp(-tt * 25)) * tt) * np.exp(-tt * 6)
            self.place(self.fx, thump + lp(self.noise(0.6), 3000) * np.exp(-tt * 30) * 0.4, t, 0.45)
        elif kind == "click":
            n = 0.03
            self.place(self.fx, hp(self.noise(n), 2500) * np.exp(-ts(n) * 260), t, 0.2)
        elif kind == "ok":
            tt = ts(0.18)
            self.place(self.fx, np.sin(2 * np.pi * 1760 * tt) * np.exp(-tt * 40), t, 0.06)
        elif kind == "error":
            for k, f in enumerate((440, 330)):
                tt = ts(0.2)
                self.place(
                    self.fx, np.sin(2 * np.pi * f * tt) * np.exp(-tt * 14), t + k * 0.12, 0.08
                )
        elif kind == "chime":
            self.place(self.fx, self.bell(["E6", "B6"], 2.0, 3.0), t, 0.08)
        elif kind == "typing":
            k = t
            while k < t + dur:
                n = 0.025
                key = bp(self.noise(n), 1500, 7000) * np.exp(-ts(n) * 300)
                self.place(
                    self.fx,
                    key,
                    k,
                    float(rng.uniform(0.03, 0.06)),
                    pan=float(rng.uniform(-0.3, 0.3)),
                )
                k += float(rng.uniform(0.03, 0.06))
        # tension, breath, drop and sting are score sections, placed by render.py

    # ---------------------------------------------------------------- mix down

    def hall(self, x: np.ndarray, seconds: float = 2.6, wet: float = 0.35) -> np.ndarray:
        n = int(seconds * SR)
        ir = np.stack([self.rng.standard_normal(n), self.rng.standard_normal(n)], 1)
        ir *= np.exp(-np.arange(n) / SR * 2.6)[:, None]
        ir = lp(ir, 6500)
        ir /= np.sqrt(np.sum(ir**2, 0))
        wet_sig = np.stack([fftconvolve(x[:, c], ir[:, c])[: len(x)] for c in (0, 1)], 1)
        return x + wet * wet_sig
