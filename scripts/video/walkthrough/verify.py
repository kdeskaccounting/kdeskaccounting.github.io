"""Verification of a composed walkthrough: run(out_mp4, events, segments, spec, mask, ...).

Checks (each failure is a short string starting with its check name):
- sync: each recorded action's re-timed start (the output time retime maps its
  actual_start to) is within TOL_S (3 frames at 30 fps) of its target_t.
- motion: per output frame, the camera's window box never moves zero-then-jump.
- mask: for every body frame, the account rect mapped to output pixels (camera.window_box,
  the compositor's own geometry) is a flat fill (variance below MASK_VAR_MAX). Frame numbers
  are output-video frame indices. R13: this scan and the contact sheet are the backstop for
  any in-window bar.
- loudness: ffmpeg ebur128 integrated -16 +/- 0.5 LUFS, true peak <= -1.5 dBTP.
- numbers: every digit token in captions and narration appears in frozen values or in the
  workbook read-back (numeric compare; percent forms accepted). Spelled-out numbers are not
  checked.
- contact sheet: a PNG with one labelled frame per action.

`keys`/`segments` are on the narration timeline; video time = t + `offset`.
Module top is stdlib-only; PIL and numpy are imported inside functions.
"""
import math
import pathlib
import re
import subprocess

from . import camera, retime

FPS = 30
TOL_S = 3 / FPS
LUFS_TARGET, LUFS_TOL = -16.0, 0.5
TRUE_PEAK_MAX = -1.5
MASK_VAR_MAX = 6.0           # per-channel pixel variance; a flat fill is ~0
MASK_INSET_PX = 2            # stay clear of the antialiased rect edge
JUMP_PX = 8.0                # a step this big straight after a standstill is a jump
STILL_PX = 0.05
CONTACT_W = 480
CONTACT_COLS = 3


class VerifyError(RuntimeError):
    pass


def _ffmpeg(args, **kw):
    return subprocess.run(["ffmpeg", "-hide_banner", "-nostats", *args],
                          capture_output=True, **kw)


def _probe(path):
    res = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height:format=duration", "-of", "default=nw=1", str(path)],
                         capture_output=True, text=True)
    vals = dict(l.split("=", 1) for l in res.stdout.split() if "=" in l)
    if res.returncode or "width" not in vals:
        raise VerifyError(f"cannot probe {path}: {res.stderr.strip()[-200:]}")
    return int(vals["width"]), int(vals["height"]), float(vals.get("duration") or 0.0)


# ---- sync -------------------------------------------------------------------------------------

def dst_of_src(segments, a):
    """Output (narration-timeline) time at which source time `a` is shown."""
    for s in segments:
        span = s["src_end"] - s["src_start"]
        if span > 1e-9 and s["src_start"] - 1e-9 <= a <= s["src_end"] + 1e-9:
            return s["dst_start"] + (a - s["src_start"]) / span * (s["dst_end"] - s["dst_start"])
    return None


def check_sync(events, segments, tol_s=TOL_S):
    """Checks the re-timed PLAN (retime segments), not decoded pixels: where each action's
    recorded start lands on the target timeline versus its target_t."""
    fails = []
    for ev in events:
        i = ev["event_index"]
        got = dst_of_src(segments, float(ev["actual_start"]))
        if got is None:
            fails.append(f"sync: event {i} start {ev['actual_start']}s is outside the re-timed capture")
            continue
        err = got - float(ev["target_t"])
        if abs(err) > tol_s + 1e-9:
            fails.append(f"sync: event {i} starts at {got:.3f}s, target {float(ev['target_t']):.3f}s "
                         f"({err * FPS:+.1f} frames, tolerance 3)")
    return fails


# ---- motion -----------------------------------------------------------------------------------

def check_motion(keys, win_w, win_h, seconds, fps=FPS):
    """Zero-then-jump: a standstill frame followed by a large step. Smooth eases start small."""
    fails = []
    prev_box, prev_d = None, None
    for n in range(camera.frame_count(seconds, fps) + 1):
        box = camera.window_box(camera.at(keys, n / fps), win_w, win_h)
        if prev_box is not None:
            d = max(abs(a - b) for a, b in zip(box, prev_box))
            if prev_d is not None and prev_d < STILL_PX and d > JUMP_PX:
                fails.append(f"motion: camera jumps {d:.1f}px at frame {n} (t={n / fps:.3f}s) "
                             "straight after standing still")
            prev_d = d
        prev_box = box
    return fails


# ---- mask scan --------------------------------------------------------------------------------

def mask_rect_out(mask, cam, win_w, win_h):
    """The account rect in output pixels, via the compositor's window_box geometry."""
    x0, y0, x1, y1 = camera.window_box(cam, win_w, win_h)
    sx, sy = (x1 - x0) / win_w, (y1 - y0) / win_h
    x, y, w, h = (float(v) for v in mask["rect"])
    return (x0 + x * sx, y0 + y * sy, x0 + (x + w) * sx, y0 + (y + h) * sy)


def scan_mask(out_mp4, keys, mask, offset, win_w, win_h, var_max=MASK_VAR_MAX):
    """Body frames whose account rect is not a flat fill. Skipped: the title/end card
    frames, the title crossfade (the first XFADE_S of the body when there is a title card)
    and anything past the keys' end (the end-card blend). The rect's edges that coincide
    with the window's own edges are inset by the compositor's rounded-corner radius (scaled
    by the camera) so the backdrop showing in the corner is not read as unmasked."""
    import numpy as np
    from . import compose
    w, h, _ = _probe(out_mp4)
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-i", str(out_mp4), "-f", "rawvideo",
                          "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE)
    size, bad, n = w * h * 3, [], 0
    end_t = keys[-1][0]
    n_x = camera.frame_count(compose.XFADE_S, FPS) if offset > 0 else 0
    mx, my, mw, mh = (float(v) for v in mask["rect"])
    at_right, at_top = mx + mw >= win_w - 1e-6, my <= 1e-6
    at_left, at_bottom = mx <= 1e-6, my + mh >= win_h - 1e-6
    while True:
        buf = p.stdout.read(size)
        if len(buf) < size:
            break
        k = int(round(n - offset * FPS))          # body frame index
        if 0 <= k and k >= n_x and k / FPS < end_t - 1e-6:
            cam = camera.at(keys, k / FPS)
            x0, y0, x1, y1 = mask_rect_out(mask, cam, win_w, win_h)
            corner = compose.CORNER_OUT_PX * cam[0] + MASK_INSET_PX
            pad = MASK_INSET_PX
            xa = max(0, int(math.ceil(x0 + (corner if at_left else pad))))
            ya = max(0, int(math.ceil(y0 + (corner if at_top else pad))))
            xb = min(w, int(x1 - (corner if at_right else pad)))
            yb = min(h, int(y1 - (corner if at_bottom else pad)))
            if xb > xa and yb > ya:
                crop = np.frombuffer(buf, np.uint8).reshape(h, w, 3)[ya:yb, xa:xb].astype(float)
                if crop.reshape(-1, 3).var(axis=0).max() > var_max:
                    bad.append(n)
        n += 1
    p.stdout.close()
    p.wait()
    return bad


def _ranges(frames):
    out, start = [], None
    for f in frames:
        if start is None:
            start = prev = f
        elif f == prev + 1:
            prev = f
        else:
            out.append((start, prev))
            start = prev = f
    if start is not None:
        out.append((start, prev))
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in out)


# ---- loudness ---------------------------------------------------------------------------------

def measure_loudness(path):
    """(integrated LUFS, true peak dBTP) from ffmpeg ebur128."""
    res = _ffmpeg(["-i", str(path), "-vn", "-af", "ebur128=peak=true", "-f", "null", "-"],
                  text=True)
    text = res.stderr
    tail = text[text.rfind("Summary:"):] if "Summary:" in text else ""
    i = re.search(r"\bI:\s+(-?[\d.]+|-inf)\s+LUFS", tail)
    pk = re.search(r"True peak:.*?Peak:\s+(-?[\d.]+|-inf)\s+dBFS", tail, re.S)
    if not i or not pk:
        raise VerifyError(f"no loudness summary for {path} (is there an audio stream?)")
    return float(i.group(1)), float(pk.group(1))


def check_loudness(path):
    try:
        lufs, peak = measure_loudness(path)
    except VerifyError as e:
        return [f"loudness: {e}"]
    fails = []
    if abs(lufs - LUFS_TARGET) > LUFS_TOL:
        fails.append(f"loudness: integrated {lufs:.1f} LUFS, need {LUFS_TARGET} +/- {LUFS_TOL}")
    if peak > TRUE_PEAK_MAX:
        fails.append(f"loudness: true peak {peak:.1f} dBTP, need <= {TRUE_PEAK_MAX}")
    return fails


# ---- numbers ----------------------------------------------------------------------------------

_REF = re.compile(r"\b(?:[A-Za-z_ ]+!)?\$?[A-Z]{1,3}\$?\d+(?::\$?[A-Z]{1,3}\$?\d+)?\b")
# A citation, not a value: "ASC 842", "ASC 842-20-55-11", "ASU 2016-02", or a bare 340-40.
_CITE = re.compile(r"\b(?:ASC|ASU|IFRS|IAS|FAS)\s*\d[\d\-.]*|\b\d{3,4}(?:-\d+)+\b")
_NUM = re.compile(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)(%?)(?:\s*(thousand|million|billion)\b|([kKmMbB])\b)?")
_MAG = {"thousand": 1e3, "million": 1e6, "billion": 1e9,
        "k": 1e3, "m": 1e6, "b": 1e9}


def _as_float(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).replace(",", "").replace("$", "").replace("%", "").strip())
    except ValueError:
        return None


def _flatten(node):
    if isinstance(node, dict):
        for v in node.values():
            yield from _flatten(v)
    elif isinstance(node, (list, tuple)):
        for v in node:
            yield from _flatten(v)
    else:
        yield node


def _known(*sources):
    """Absolute values (copy says "down 3,500" for -3500); x100 too, for percent copy."""
    vals = []
    for src in sources:
        for v in _flatten(src or {}):
            f = _as_float(v)
            if f is not None:
                vals += [abs(f), abs(f) * 100.0]
    return vals


def _tokens(text):
    """[(token text, candidate values)] for the digit tokens in `text`, citations and cell
    refs removed; "12.5 million" -> 12,500,000 (and the bare 12.5 as a fallback)."""
    out = []
    for m in _NUM.finditer(_CITE.sub(" ", _REF.sub(" ", text or ""))):
        f = _as_float(m.group(1).rstrip(","))
        if f is None:
            continue
        word = (m.group(3) or m.group(4) or "").lower()
        cands = [f * _MAG[word], f] if word else [f]
        out.append((m.group(0).strip(), cands))
    return out


def check_numbers(spec, frozen, readback=None):
    known = _known(frozen, readback)
    # digits in the product / workbook name are part of the product, not a claimed value
    for key in ("product", "workbook_name"):
        known += [float(x) for x in re.findall(r"\d+", str(spec.get(key) or ""))]
    fails = []
    for beat in spec.get("beats", []):
        texts = [("narration", beat.get("narration")),
                 ("caption", (beat.get("caption") or {}).get("text"))]
        for kind, text in texts:
            for tok, cands in _tokens(text):
                if not any(math.isclose(c, k, rel_tol=1e-9, abs_tol=1e-9)
                           for c in cands for k in known):
                    fails.append(f"numbers: '{tok}' in {kind} of beat {beat.get('id')} is not in "
                                 "frozen.json or the workbook read-back")
    return fails


# ---- contact sheet ----------------------------------------------------------------------------

def contact_sheet(out_mp4, events, offset, png):
    """One frame per action (at its target time in the video), labelled; written to `png`."""
    import io
    from PIL import Image, ImageDraw
    if not events:
        return None
    w, h, dur = _probe(out_mp4)
    tiles = []
    for ev in events:
        t = min(max(0.0, float(ev["target_t"]) + offset + 1 / FPS), max(0.0, dur - 1 / FPS))
        res = _ffmpeg(["-v", "error", "-ss", f"{t:.3f}", "-i", str(out_mp4), "-frames:v", "1",
                       "-f", "image2pipe", "-vcodec", "png", "-"])
        if res.returncode or not res.stdout:
            continue
        im = Image.open(io.BytesIO(res.stdout)).convert("RGB")
        im = im.resize((CONTACT_W, int(CONTACT_W * im.height / im.width)))
        d = ImageDraw.Draw(im)
        label = f"#{ev['event_index']} {ev.get('beat', '')} {ev.get('do', '')} @{t:.2f}s"
        d.rectangle((0, 0, 8 * len(label) + 8, 16), fill=(0, 0, 0))
        d.text((4, 2), label, fill=(255, 255, 255))
        tiles.append(im)
    if not tiles:
        return None
    th = tiles[0].height
    rows = (len(tiles) + CONTACT_COLS - 1) // CONTACT_COLS
    sheet = Image.new("RGB", (CONTACT_W * CONTACT_COLS, th * rows), (0, 0, 0))
    for k, im in enumerate(tiles):
        sheet.paste(im, ((k % CONTACT_COLS) * CONTACT_W, (k // CONTACT_COLS) * th))
    pathlib.Path(png).parent.mkdir(parents=True, exist_ok=True)
    sheet.save(png)
    return str(png)


# ---- run --------------------------------------------------------------------------------------

def run(out_mp4, events, segments, spec, mask, *, keys, offset=0.0, frozen=None, readback=None,
        contact_png=None, window=None, tol_s=TOL_S):
    """Returns {ok, failures, contact_sheet}. `window` = (w, h) of the captured window in
    pixels (default: mask["window"])."""
    failures = []
    failures += check_sync(events, segments, tol_s)
    win = window or (mask or {}).get("window")
    if not mask or not win:
        failures.append("mask: no mask.json (with its calibrated window size) - cannot scan")
    else:
        ww, wh = float(win[0]), float(win[1])
        _, _, dur = _probe(out_mp4)
        failures += check_motion(keys, ww, wh, min(keys[-1][0], max(0.0, dur - offset)))
        bad = scan_mask(out_mp4, keys, mask, offset, ww, wh)
        if bad:
            failures.append(f"mask: account area not flat in {len(bad)} frame(s): {_ranges(bad)}")
    failures += check_loudness(out_mp4)
    failures += check_numbers(spec, frozen, readback)
    sheet = None
    try:
        sheet = contact_sheet(out_mp4, events, offset,
                              contact_png or pathlib.Path(out_mp4).with_suffix(".contact.png"))
    except Exception as e:      # the sheet is a review aid, not a gate
        failures.append(f"contact sheet: {e}")
    return {"ok": not failures, "failures": failures, "contact_sheet": sheet}
