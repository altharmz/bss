# The BSS-MVNO launch film

A 90-second, 16:9 launch film (#624), recorded from the built UI with real MCP calls and
rendered with a synthesized score, a local voice and captions. The beats and shots are in
[STORYBOARD.md](STORYBOARD.md); the last render's voice-over script and sound-cue sheet are
[VOICE-OVER.md](VOICE-OVER.md) and [CUE-SHEET.md](CUE-SHEET.md). The design decisions are in
[docs/decisions/frontend.md](../../docs/decisions/frontend.md#launch-film-tooling-2026-12-04-624).

## Make it

```
make promo-setup    # once: venv + voice models in ~/.local/share/bss/promo (~1 GB)
make promo-video    # ~30 min: voice, record (~13 min, under the test lock), render (~5 min)
```

`promo-video` migrates and seeds the task's local stack, builds the UI, generates the voice
lines and their word timings, plans the beat grid, records, and renders into the ignored
`frontend/.promo/out/`:

| File                            | What                                                                             |
| ------------------------------- | -------------------------------------------------------------------------------- |
| `bss-mvno-launch.mp4`           | the film, 1920x1080, 30 fps, H.264/AAC                                           |
| `bss-mvno-launch-captioned.mp4` | the same with burned-in captions                                                 |
| `bss-mvno-launch.srt`           | the captions                                                                     |
| `VOICE-OVER.md`, `CUE-SHEET.md` | the timestamped voice-over script, the sound-cue sheet                           |
| `report.txt`, `report.json`     | loudness (-14 LUFS, true peak), voice over music, beat accuracy, the MCP results |

Copy `VOICE-OVER.md` and `CUE-SHEET.md` over the ones here after a render you keep.

Variables: `PROMO_HOME` (where the tools live), `PROMO_SLOW` (slow motion, default 8;
`PROMO_SLOW=1 ./scripts/promo-record.sh` is a two-minute rehearsal of the spec alone),
`PROMO_VOICE` (a Kokoro voice instead of the script's `af_heart`).

## How it works

| Step            | File                                                         | Does                                                                                 |
| --------------- | ------------------------------------------------------------ | ------------------------------------------------------------------------------------ |
| copy and timing | `script.json`                                                | tempo (96 BPM), sections, the presenter insert, every voice and type cue on a beat   |
| voice           | `post/tts.py`                                                | one WAV per cue with Kokoro (local), cached by text                                  |
| word timings    | `post/align.py`                                              | faster-whisper word times, mapped onto the script's words                            |
| plan            | `post/plan.py`                                               | each line's key word on its beat, type on the nearest half-beat; refuses overlaps    |
| record          | `promo.spec.ts`, `stage.ts`, `../playwright.promo.config.ts` | drives the UI and the agent console beat by beat, captures CDP frames and a timeline |
| token           | `../../scripts/promo-record.sh`                              | a temporary local write MCP token, revoked on any exit                               |
| render          | `post/render.py`, `post/score.py`                            | picture with camera moves, score and effects, mix, captions, report                  |

- **Real calls only.** The console shows each tool's real answer; a failure is red with the
  server's message and the spec stops. The run writes demo data (an offering, an order) and
  ends the previous take's (a delete order, then retires the offering).
- **Slow motion.** A CPU-only headless browser paints ~3 frames/s at 2560x1440, so the
  page runs `PROMO_SLOW` times slower (CDP `Animation.setPlaybackRate`, every wait in the
  spec) and the render plays it back at speed. Page-side timers use `setTimeout` with
  `performance.now()`, never `requestAnimationFrame` timestamps.
- **The app is untouched.** The effects exist only in the recording browser (`bypassCSP`).

## Placeholders

The UI has no logo, only the "BSS Admin" wordmark: the end card sets "BSS-MVNO" in the
UI's display face inside a dashed frame labelled **Logo placeholder**. Replace it when a
logo exists (`.logo` in `stage.ts`).
