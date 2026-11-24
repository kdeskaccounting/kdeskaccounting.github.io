# Premium Walkthroughs Implementation Plan (pipeline + ASC 842)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a pipeline that records scripted real Excel on this Mac, synced to Stephen's
cloned voice, and composites it into the approved option-B frame. Use it to produce the ASC 842
walkthrough for Stephen's review. The other seven videos come in a later plan, after he
approves.

**Architecture:**
- **A Swift command-line helper (`kdrec`)** owns everything macOS-specific:
  - ScreenCaptureKit window capture;
  - CGEvent mouse and keyboard input;
  - frontmost-window checks.
- **Python** owns everything else:
  - the per-video `walkthrough.yaml`;
  - the global timeline built from narration word times;
  - Excel control through `osascript`;
  - the recording run, with its event log;
  - re-timing the recording onto the narration;
  - a frame-by-frame compositor with sub-pixel affine transforms, so it doesn't use ffmpeg
    `zoompan`;
  - verification.
- **Narration** reuses `scripts/video/narrate.py` unchanged.

**Tech Stack:**
- Swift 5 (Command Line Tools `swiftc`) with ScreenCaptureKit, CoreGraphics and AppKit, on
  macOS 26.3.
- Python 3 in the main checkout's venv, `~/kdeskaccounting.github.io/scripts/video/.venv-tts/bin/python`
  (call it `$V`). It has PIL 12.3, numpy 2.5, PyYAML and Playwright.
- ffmpeg, from `/opt/homebrew/bin`.
- AppleScript, via `osascript`, for Microsoft Excel.

**Spec:** `docs/superpowers/specs/2026-11-23-premium-walkthroughs-design.md` (approved 2026-11-23)

## Global Constraints

- **Output:** 1920×1080, 30 fps, H.264 yuv420p, AAC. Capture at 60 fps.
- **Loudness:** −16 LUFS integrated and −1.5 dBTP. Reuse the `make_short.audio_steps` chain
  for bed, duck and master.
- **Backdrop:** a radial gradient from #24406A to #0E1B2E.
- **Fonts:** IBM Plex Sans for captions and cards, plus the brand SVGs in `static/images/brand/`.
- **Photo bubble:** bottom-left, about 9% of frame height, with a white ring and a shadow.
  Source: `~/kdesk-analytics/private/linkedin-photo.jpg`. Copy it there once from
  `~/Downloads/Linkedin Profile Picture.jpeg`.
- **Captions:** one key-point caption per beat, bottom-centre on a dark plate, appearing on
  its word. Also write an `.srt` of the full narration.
- **Sync:** an action starts on its trigger word's start time, within ±3 frames at 30 fps
  (±0.1 s) in the final video.
- **Copy rules:** prices are never spoken, and appear only on the end card, checked against
  live Gumroad. Never "CPA" and never "audit-ready".
- **Voice:**
  - Use ElevenLabs "Stephen – Park Detective", with its id resolved by name at runtime.
  - Pass the id with `narrate.py --voice`, and never write it into a tracked file.
  - Always use `--require-provider elevenlabs`.
  - On a quota error (401 `quota_exceeded` or 402), stop and report the characters remaining.
- **Source files:** open only a temp copy of the pinned source, and close it without saving.
  Never open an original.
- **Privacy:**
  - Nothing private goes in git: no voice id, photo, customer data or recordings.
  - Build output goes under `scripts/video/build/walkthrough/<slug>/`, which is already
    gitignored under `scripts/video/build/`.
- **Tests:** the suite is `uv run --with pytest pytest tests/ -q`, with only the standard
  library at module top. Import yaml, PIL and numpy inside functions.
- **Separation:** no imports from or links to `~/kdesk-shorts` or any ParkSheet repo.
- **Stephen's gates:** nothing past a gate proceeds without his explicit OK in chat.
  - G1: proof clip.
  - G2: script, with actions and frozen numbers.
  - G3: pronunciation test.
  - G4: final ASC 842 cut.
  - Publishing is outside this plan.
- **macOS permissions:** Screen Recording and Accessibility for the terminal app that runs
  `kdrec`. Stephen clicks Allow, and Claude never changes those settings.

## Review Focus

1. **Excel shows a dialog mid-run** (AutoRecover, sign-in, "update links", a protected-view
   bar). Expected: the run aborts before recording the dialog and names it.
   Test: `test_recorder_aborts_on_unexpected_window` (Task 6).
2. **Stephen touches the mouse or keyboard, or another app takes focus, mid-run.** Expected:
   the next action's frontmost check fails, the run aborts, and the partial capture is marked
   invalid. Test: `test_recorder_aborts_on_focus_loss` (Task 6).
3. **A trigger word isn't in the narration, or appears twice.** Expected: the timeline build
   refuses the run, naming the beat, the word and the words available. A repeated word needs
   `nth:`. Test: `test_unknown_trigger_word_refused` and `test_ambiguous_word_requires_nth`
   (Task 2).
4. **An action takes longer in Excel than its gap before the next trigger.** Expected: the
   re-timer can stretch a hold but never reorders events. If an action overruns the next one's
   start by more than the tolerance, the build fails and names both.
   Test: `test_retime_overrun_fails` (Task 7).
5. **The account area is unmasked in any frame.** Expected: the verification fails and names
   the frame numbers. Test: `test_mask_scan_flags_unmasked_frame` (Task 9).

---

## File structure

All new files live under `scripts/video/walkthrough/`, a package with an `__init__.py`:

| File | Responsibility |
|---|---|
| `spec.py` | Load and validate `walkthrough.yaml`, and write the narrate-compatible spec |
| `timeline.py` | Global timeline from `durations.json` and `words.json`; resolve triggers; return frame times |
| `voice.py` | Resolve the ElevenLabs voice id from its name |
| `excel.py` | `osascript` wrappers: open a copy, pin window/zoom/appearance, read values, cell geometry |
| `kdrec/kdrec.swift` | The Swift helper: `record`, `move`, `click`, `type`, `key`, `front` |
| `kdrec.py` | Python wrapper and build for the Swift helper |
| `recorder.py` | Live run: safety checks, actions, event log; rehearsal mode reads values back |
| `retime.py` | Map the recorded event times onto the target timeline |
| `camera.py` | Eased keyframes, giving per-frame scale and centre |
| `compose.py` | Frame pipeline: decode, mask, affine onto backdrop, bubble, captions, cards, encode; plus the audio mix |
| `cards.py` | Title and end card, and caption-plate PNGs, via Playwright |
| `verify.py` | Contact sheet at actions, motion-step check, mask scan, loudness and duration |
| `review_doc.py` | Markdown script for Stephen with actions inline and frozen values |
| `build_walkthrough.py` (at `scripts/video/`) | CLI: `proof`, `rehearse`, `review-doc`, `say-test`, `narrate`, `record`, `compose`, `verify` |

Tests go in `tests/test_walkthrough_<module>.py`. The video spec is
`marketing/video/asc842/walkthrough.yaml`.

### `walkthrough.yaml` schema (pinned here; Task 1 validates it)

```yaml
slug: asc842
product: ASC 842 Lease Accounting Workbook
source: ~/kdeskaccountingtemplates/templates/asc842/ASC_842_Lease_Accounting_Workbook_v2.1.xlsx
source_md5: 1853a0181700af2338a61b3e67bae06f     # must equal the Gumroad-served file
window: {width: 1440, height: 900, zoom: 125}      # Excel window points; sheet zoom %
voice_name: "Stephen – Park Detective"
tts: {provider: elevenlabs, model: eleven_multilingual_v2}
end_card: {price_from_gumroad: phxigq, url: kdeskaccounting.com/templates/asc842}
beats:
  - id: setup-rate
    narration: "Everything starts on Setup. Every lease reads this one rate..."
    caption: {text: "One rate drives every lease", on: {word: rate}}
    camera: {focus: Setup!C11, zoom: 1.6}          # or focus: window (wide)
    actions:
      - {on: {word: Setup}, do: tab, sheet: Setup}
      - {on: {word: rate}, do: select, cell: Setup!C11}
      - {on: {word: rate, edge: end}, do: type, text: "5.25", enter: true}
    expect: {Setup!C11: 0.0525}                    # frozen by rehearsal (Task 6)
```

- `on:` takes `{word, nth=1, offset=0.0, edge: start|end}`.
- `do:` is one of:
  - `tab` (`sheet`);
  - `select` (`cell` or `range`);
  - `type` (`text`, `enter`);
  - `scroll` (`to` a cell);
  - `move` (`cell`);
  - `key` (`combo`).
- Dropdowns are forbidden. Validation refuses any `key` combo of `alt+down`.

---

### Task 1: Walkthrough spec loader

**Files:** create `scripts/video/walkthrough/__init__.py` and `spec.py`, and the test
`tests/test_walkthrough_spec.py`.

**Interfaces:**
- **Produces:**
  - `load(path: str) -> dict`, which validates and returns the spec with `~` expanded.
  - `narrate_spec(spec: dict, out_path: str) -> str`. It writes a YAML with
    `scenes: [{narration}]`, one per beat in order, and `tts:` without `voice`. It returns the
    path.
  - `class SpecError(ValueError)`.

- [ ] **Step 1. Failing tests:**
  - `test_valid_minimal_spec_loads`;
  - `test_unknown_action_refused` (`do: drag`);
  - `test_dropdown_combo_refused`;
  - `test_price_in_narration_refused`, where narration containing `$249` or "249 dollars"
    raises `SpecError` naming the beat;
  - `test_cpa_and_audit_ready_refused`;
  - `test_voice_id_key_refused`, where any key named `voice` or `voice_id` raises;
  - `test_narrate_spec_has_no_voice`.
- [ ] **Step 2.** Run `uv run --with pytest pytest tests/test_walkthrough_spec.py -q`.
  Expected: FAIL (module missing).
- [ ] **Step 3.** Implement it. Import yaml inside `load`. Price detection is the regex
  `\$\s?\d|\b\d+\s+dollars\b`, case-insensitive. CPA and audit detection is
  `\bCPA\b|audit[- ]ready`.
- [ ] **Step 4.** Expected: PASS.
- [ ] **Step 5.** Commit: `feat(walkthrough): spec loader`.

### Task 2: Global timeline

**Files:** create `scripts/video/walkthrough/timeline.py`, and the test
`tests/test_walkthrough_timeline.py` with fixture dirs built in `tmp_path`.

**Interfaces:**
- **Consumes:** the output directory of `narrate.py`, holding `durations.json` (seconds per
  scene in order) and `scene_NN.words.json` (`[{text,start,end}]`, per scene, lead-in
  included).
- **Produces:**
  - `build(spec: dict, audio_dir: str) -> list[dict]`. It returns events sorted by `t`. Each
    event is `{t, beat, index, do, ...action fields}`, where `t` is absolute seconds in the
    narration track.
  - `caption_spans(spec, audio_dir) -> list[(start, end, text)]`.
  - `beat_bounds(audio_dir) -> list[(start, end)]`.
  - `class TimelineError(ValueError)`.

- [ ] **Step 1. Failing tests.** Two scenes with durations [2.0, 3.0]. Scene 1's words
  include `rate` at 0.8.
  - `test_offsets_accumulate`: the action on `rate` in beat 2 has `t == 2.8`.
  - `test_edge_end_and_offset`.
  - `test_unknown_trigger_word_refused`: the message contains the beat id, the word, and the
    beat's word list.
  - `test_ambiguous_word_requires_nth`: when a word appears twice and there's no `nth`, raise.
    `nth: 2` resolves.
  - `test_punctuation_insensitive`: "rate." matches `rate`.
  - `test_events_sorted_and_stable`.
- [ ] **Step 2.** Run it. Expected: FAIL.
- [ ] **Step 3.** Implement it. Match words case-insensitively with end punctuation stripped,
  the same rule as `illustrate.resolve_times`. Re-implement it here and don't import
  illustrate.
- [ ] **Step 4.** Expected: PASS.
- [ ] **Step 5.** Commit: `feat(walkthrough): global timeline`.

### Task 3: Voice lookup and the narrate stage

**Files:**
- create `scripts/video/walkthrough/voice.py`;
- create `scripts/video/build_walkthrough.py` with the `narrate` and `say-test` subcommands;
- test: `tests/test_walkthrough_voice.py`.

**Interfaces:**
- **Produces:**
  - `voice_id(name: str, fetch=None) -> str`. It reads the key from `ELEVENLABS_API_KEY` or
    `~/kdesk-analytics/elevenlabs-api-key.txt` and GETs `/v2/voices?search=<name>`. It needs
    an exact name match, and raises `LookupError` if there are zero matches or more than one.
    `fetch` is injectable for tests.
  - **CLI** `build_walkthrough.py narrate --spec S`:
    1. writes `build/walkthrough/<slug>/narrate.yaml` via `spec.narrate_spec`;
    2. runs `narrate.py --dry-run` and prints the characters;
    3. runs `narrate.py --spec … --out build/walkthrough/<slug>/audio --voice <id> --require-provider elevenlabs`.
    Exit code 3 with "quota" in stderr means a quota stop. The CLI then prints
    `QUOTA: N characters still to narrate` and exits 3.
  - **CLI** `say-test`: narrates a fixed one-scene spec. The text: "This is the ASC 842 lease
    workbook. The ASC 340-40 kit. Your IBR. Twelve thousand four hundred fifty dollars and
    sixty cents." Output goes to `build/walkthrough/say-test/`, and the WAV is opened with
    `afplay`.

- [ ] **Step 1. Failing tests:** `test_exact_name_match` (en dash preserved),
  `test_no_match_raises` and `test_two_matches_raise`, all with a fake `fetch`.
- [ ] **Step 2.** FAIL. **Step 3.** Implement it. Never print the key, and never write the id
  to disk outside `build/`. **Step 4.** PASS.
- [ ] **Step 5.** Commit: `feat(walkthrough): voice lookup + narrate stage`.

### Task 4: The kdrec Swift helper

**Files:**
- create `scripts/video/walkthrough/kdrec/kdrec.swift`;
- create `scripts/video/walkthrough/kdrec.py`;
- test: `tests/test_walkthrough_kdrec.py`. It is skipped unless `KDESK_LIVE_MAC=1`, apart from
  argument-building tests.

**Interfaces (CLI, all JSON on stdout):**
- `kdrec front`: `{"app": bundleId, "title": windowTitle, "windows": [titles of all on-screen
  windows of that app]}`.
- `kdrec record --title-contains T --fps 60 --out F.mov`:
  - ScreenCaptureKit `SCStream` on the single matching window, at Retina scale with the cursor
    shown;
  - writes HEVC or ProRes with AVAssetWriter;
  - stops on SIGINT;
  - prints `{"started_host_time": s}` at the first frame. Use `CACurrentMediaTime` at the first
    sample, and include the sample's presentation timestamp.
- `kdrec move --x --y --ms D`: an eased glide using cubic in-out at 120 Hz CGEvent
  `mouseMoved`.
- `kdrec click`.
- `kdrec type --text S --cps 9`, with ±25% jitter from a fixed seed.
- `kdrec key --combo cmd+opt+r`.
- `kdrec now`: prints `CACurrentMediaTime`, so Python logs on the same clock.

**Python side:**
- `kdrec.build() -> str` compiles with
  `swiftc -O -framework ScreenCaptureKit -framework AVFoundation -framework AppKit` into
  `build/walkthrough/bin/kdrec`, and returns the path.
- `kdrec.run(*args) -> dict`.

- [ ] **Step 1. Failing tests:**
  - `test_args_for_move` (pure);
  - **live:** `test_front_reports_finder_when_frontmost`;
  - **live:** `test_record_two_seconds_of_textedit_window`, where the .mov exists, lasts
    about 2 s at ±0.2, and is 60 fps;
  - **live:** `test_now_monotonic`.
- [ ] **Step 2.** FAIL. **Step 3.** Implement it.
- [ ] **Step 4.** Run the live tests once with `KDESK_LIVE_MAC=1`.
  - **Stephen action:** grant Screen Recording and Accessibility to the terminal app when
    macOS prompts. Tell him in one line and wait.
  - Expected: PASS.
- [ ] **Step 5.** Commit: `feat(walkthrough): kdrec capture/input helper`.

### Task 5: Excel control

**Files:** create `scripts/video/walkthrough/excel.py`, and the test
`tests/test_walkthrough_excel.py` (pure tests, plus live ones gated by `KDESK_LIVE_MAC`).

**Interfaces:**
- **Produces:**
  - `open_copy(src: str, md5: str) -> str`. It checks the source MD5 (mismatch raises),
    copies to a fresh temp dir, opens it in Excel, and returns the copy's path. It refuses any
    path that isn't under the temp dir.
  - `pin(width:int, height:int, zoom:int)`: sets the window bounds and the zoom on every sheet, and checks the
    appearance is light (if it's dark, it raises and asks Stephen, and never changes system
    settings), collapses the ribbon (`cmd+opt+r` via kdrec if it's expanded), and
    hides the formula-bar toggle state differences.
  - `value(ref: str)`.
  - `cell_rect(ref: str) -> (x, y, w, h)`, in global screen points.
  - `close_no_save()`.
  - `dialog_present() -> str | None`: the title of any Excel window other than the workbook.

- [ ] **Step 1. Failing tests:**
  - `test_md5_mismatch_raises` (pure);
  - `test_refuses_original_path` (pure; the guard function `assert_temp(path)`);
  - **live:** `test_cell_rect_matches_selection_border`. Select B5, grab one window frame with
    kdrec, and find the green selection rectangle. It must be within 2 px of `cell_rect`.
- [ ] **Step 2.** FAIL. **Step 3.** Implement it.
  - Compute `cell_rect` from the AppleScript range `left`/`top`/`width`/`height` × zoom/100,
    plus a grid origin.
  - Calibrate the grid origin once per run, by selecting A1 and finding its selection border
    in a frame.
- [ ] **Step 4.** PASS (live).
- [ ] **Step 5.** Commit: `feat(walkthrough): excel control`.

### Task 6: Recorder and rehearsal

**Files:** create `scripts/video/walkthrough/recorder.py`, add `rehearse` and `record` to
`build_walkthrough.py`, and the test `tests/test_walkthrough_recorder.py`. The tests use fake
kdrec and excel objects.

**Interfaces:**
- **Consumes:** `timeline.build`, `excel.*` and `kdrec.run`.
- **Produces:**
  - `run(events, *, excel, kdrec, out_dir, rehearse=False, kill_file="build/walkthrough/STOP") -> dict`.
    - **Live:** it starts the capture, then for each event waits until its target time,
      measured from capture start. Before each action it checks the kill file,
      `kdrec front` (the app must be `com.microsoft.Excel` and the title must contain the
      workbook name) and `excel.dialog_present()`. Then it performs the action and appends
      `{event_index, target_t, actual_start, actual_end}` to `events.jsonl`, on the kdrec
      clock relative to the first captured frame.
    - **Rehearse:** no capture and no waits. It returns `{ref: value}` for every `expect:` key,
      read after the beat's actions.
  - `class RunAborted(RuntimeError)`. It carries the reason, and writes `ABORTED` into
    `out_dir`.
- **CLI behaviour:**
  - `rehearse` writes the read-back values into a `frozen.json` beside the spec's build dir.
  - `record` refuses unless `frozen.json` exists, matches every `expect:`, and narration audio
    exists.
  - `record` wraps the run in `caffeinate -dimsu -w <pid>`.
  - `record` also refuses without `--mac-free`. Pass it only after Stephen confirms in chat
    that the Mac is free and no other session is driving it.

- [ ] **Step 1. Failing tests:**
  - `test_recorder_aborts_on_focus_loss`;
  - `test_recorder_aborts_on_unexpected_window`;
  - `test_kill_file_aborts`;
  - `test_events_logged_in_order_with_actuals`;
  - `test_rehearse_returns_expect_values`;
  - `test_record_refuses_without_frozen_values`.
- [ ] **Step 2.** FAIL. **Step 3.** Implement it.
  - `select` is `kdrec move` to the cell's centre, then `click`.
  - `tab` is a move to the sheet tab, then a click. Get the tab rect from the calibrated tab
    strip, or from `cell_rect`'s window origin plus the AppleScript sheet index.
  - `type` is `kdrec type` (and Return if `enter`).
- [ ] **Step 4.** PASS. **Step 5.** Commit: `feat(walkthrough): recorder + rehearsal`.

### Task 7: Re-timer

**Files:** create `scripts/video/walkthrough/retime.py`, and the test
`tests/test_walkthrough_retime.py`.

**Interfaces:**
- **Produces:** `plan(events_log: list[dict], tolerance_s=0.1) -> list[dict]`. It returns
  segments `{src_start, src_end, dst_start, dst_end}` that cover the recording. Within a
  segment, time maps linearly. Each action's actual start maps to its `target_t`. Holds
  between actions stretch or shrink, and action spans themselves play at 1×.
- `class RetimeError(ValueError)`.

- [ ] **Step 1. Failing tests:**
  - `test_identity_when_on_time`;
  - `test_late_action_pulled_onto_word`, where an actual start of 3.4 against a target of 3.0
    maps to 3.0;
  - `test_action_span_not_stretched`;
  - `test_retime_overrun_fails`, where an action ends after the next target by more than the
    tolerance, and the error names both indices;
  - `test_segments_contiguous_monotonic`.
- [ ] **Step 2.** FAIL. **Step 3.** Implement it. **Step 4.** PASS.
- [ ] **Step 5.** Commit: `feat(walkthrough): retime`.

### Task 8: Camera, cards and compositor

**Files:**
- create `scripts/video/walkthrough/camera.py`, `cards.py` and `compose.py`;
- add `compose` and `proof` to the CLI;
- tests: `tests/test_walkthrough_camera.py` and `tests/test_walkthrough_compose.py` (small
  synthetic frames).

**Interfaces:**
- **camera.py:**
  - `keyframes(spec, audio_dir, rects: dict[str,(x,y,w,h)]) -> list[(t, scale, cx, cy)]`.
    It goes wide at each beat start and eases to the beat's focus within 0.6 s of its first
    action.
  - `at(keys, t) -> (scale, cx, cy)`, using smootherstep easing and float output.
- **cards.py:** `title_png(spec, out)`, `end_png(spec, price: str, out)` and
  `caption_png(text, out)`. They render HTML through Playwright at 1920×1080 with transparent
  captions.
- **compose.py:** `render(rec_mov, segments, keys, captions, spec, out_mp4)`.
  - It decodes the .mov via an ffmpeg rawvideo pipe at the re-timed 30 fps. Re-time by
    choosing a source frame per output frame from `segments`, using nearest-frame selection on
    the 60 fps source.
  - It applies the account mask in window coordinates, then a PIL `Image.transform` AFFINE
    with BICUBIC onto the backdrop. The window gets rounded corners and a shadow. The photo
    bubble and active caption go on top.
  - It pipes the result to ffmpeg libx264 (CRF 18, `-preset slow`).
  - It prepends the title card and appends the end card, at most 3 s each.
- **Account mask:** one rect in window coordinates, from the title bar's right side to the
  window edge, filled with the title-bar colour sampled at the left of the title bar. It is
  calibrated in the proof stage and saved to `build/walkthrough/mask.json`.
- **Audio:** narration WAVs concatenated with the bed via `make_short.audio_steps`. Import
  make_short inside the function.
  - `bed.src` and `bed.lufs` come from `marketing/video/walkthrough-audio.yaml`.
  - The task fetches one non-editorial track and records its licence and measured LUFS there.
  - `.srt` comes from the words.json files.
- **proof CLI:** no narration. A 15 s scripted Excel sequence: open ASC 842, select Setup!C11,
  type 5.25, switch to Lease Schedule. It is composited with one camera move in and out and
  written to `build/walkthrough/proof/proof.mp4`.

- [ ] **Step 1. Failing tests:**
  - `test_camera_continuous_no_steps`: sample `at()` every 1/30 s across a move. There must
    be no run of more than one identical value followed by a jump bigger than 2× the median
    step.
  - `test_camera_wide_at_beat_start`.
  - `test_affine_subpixel_differs_for_quarter_pixel_shift`: rendering at `cx` and `cx+0.25`
    gives different frames.
  - `test_mask_applied_before_transform`.
  - `test_end_card_price_comes_from_argument_not_spec`.
- [ ] **Step 2.** FAIL. **Step 3.** Implement it. **Step 4.** PASS.
- [ ] **Step 5.** Run `$V scripts/video/build_walkthrough.py proof`. Look at the result
  frame by frame (a contact sheet every 0.5 s), then send it to Stephen with SendUserFile.
- [ ] **Step 6. GATE G1:** Stephen signs off on the proof clip. His notes adjust window size,
  zoom, ribbon, camera speed or bubble size, in the pinned constants only, before anything else
  proceeds.
- [ ] **Step 7.** Commit: `feat(walkthrough): camera, cards, compositor, proof`.

### Task 9: Verification

**Files:** create `scripts/video/walkthrough/verify.py`, add `verify` to the CLI, and the test
`tests/test_walkthrough_verify.py`.

**Interfaces:**
- **Produces:** `run(out_mp4, events, segments, spec, mask) -> dict`. It checks:
  - **Sync:** each action's re-timed start is within ±3 frames of its target.
  - **Motion:** per-frame camera deltas from `keys` have no zero-then-jump.
  - **Mask scan:** for every frame, the account rect in output coordinates has a variance
    below the threshold, meaning it is the flat fill.
  - **Loudness:** via `ffmpeg ebur128`, −16 ±0.5 LUFS and true peak ≤ −1.5.
  - **Numbers:** every number token in captions and narration appears in `frozen.json` or in
    the workbook's read-back.
  - **Contact sheet:** a PNG of one frame per action, labelled.
- It returns `{ok, failures: [...]}`. The CLI exits 1 on any failure.

- [ ] **Step 1. Failing tests:**
  - `test_mask_scan_flags_unmasked_frame`;
  - `test_sync_outside_tolerance_fails`;
  - `test_unknown_number_in_caption_fails`;
  - `test_clean_synthetic_passes`.
- [ ] **Step 2.** FAIL. **Step 3.** Implement it. **Step 4.** PASS.
- [ ] **Step 5.** Commit: `feat(walkthrough): verification`.

### Task 10: The ASC 842 script and Stephen's script review

**Files:**
- create `marketing/video/asc842/walkthrough.yaml`;
- create `scripts/video/walkthrough/review_doc.py`, with the `review-doc` CLI;
- test: `tests/test_walkthrough_review_doc.py`.

- [ ] **Step 1.** Verify the source. MD5 of `ASC_842_Lease_Accounting_Workbook_v2.1.xlsx`
  must equal `1853a0181700af2338a61b3e67bae06f`, the file Gumroad served on 2026-11-17.
- [ ] **Step 2.** Draft `walkthrough.yaml` from `marketing/video/asc842/scenes.yaml`'s tour,
  rewritten for v2.1 (`content/templates/asc842/index.md` is the reference for tab names).
  - The tour: Instructions, Setup, Lease Data, Payment Schedule (escalation and free rent
    shown being typed), Lease Schedule, JE Generator, Rollforward (with the weighted-average
    remaining term and discount rate), Reconciliation (ties to $0), Dashboard.
  - First person, plain words, no prices spoken.
  - Use the workbook's own sample leases.
- [ ] **Step 3.** Test `test_review_doc_marks_actions_inline`: output contains
  `[on "rate": select Setup!C11, type 5.25]` and a frozen-value line. Implement
  `review_doc.render(spec, frozen) -> str`.
- [ ] **Step 4.** Run `rehearse`, which writes `frozen.json` and fills the `expect:` values,
  then `review-doc`. Ask Stephen to grant the Mac for the rehearsal, which takes about
  2 minutes.
- [ ] **Step 5. GATE G2:** send Stephen the review doc. Edit until he approves the narration,
  the actions and the numbers.
- [ ] **Step 6.** Commit: `feat(walkthrough): ASC 842 script`.

### Task 11: Narrate, record, compose and verify ASC 842

- [ ] **Step 1.** `say-test`, then **GATE G3**: Stephen listens. If a term is misread, add a
  `tts.say` respelling to the generated narrate spec through `walkthrough.yaml` `say:`, and
  re-test that line only.
- [ ] **Step 2.** `narrate` (paid). Expected: `audio/durations.json` and all `words.json`
  files; provider_used is elevenlabs in every meta.
- [ ] **Step 3.** Stephen books the Mac. Run `record`, which takes about 5 to 10 minutes.
  Expected: `capture.mov`, `events.jsonl` and no `ABORTED`.
- [ ] **Step 4.** `compose`, then `verify`. Expected: `ok: true`. Look at the contact sheet
  and at three random 10-second stretches yourself.
- [ ] **Step 5. GATE G4:** send Stephen the mp4 and contact sheet. Record his notes in the
  daily vault note. Fixes go back through the stage they belong to, and narration is never
  re-synthesised unless its text changed.
- [ ] **Step 6.** Commit the spec changes, then append a `KDesk-Blog.md` log line in the vault
  and push the vault.

**After G4:** a separate plan covers the other seven videos, the posters and publishing.
