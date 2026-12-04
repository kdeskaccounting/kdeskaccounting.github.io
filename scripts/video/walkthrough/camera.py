"""Eased camera: keyframes (t, scale, cx, cy) on the narration timeline, sampled per frame.

`scale` is a zoom multiplier over the wide shot (1.0 = the whole window floating on the
backdrop, the approved still); (cx, cy) is the point of the captured window, in window
PIXELS, that sits at the wide shot's anchor (WIDE_CX_FRAC, WIDE_CY_FRAC of the frame).
compose.py turns that into one affine per frame, so every value here is a float and nothing
is ever rounded to a whole pixel (the zoompan stair-step the spec forbids).

Per beat (keyframes / plan):
  - the camera is WIDE at the beat's start;
  - when the beat has a `camera.focus` ref (not `window`), it eases in to that ref's rect
    at `camera.zoom` (DEFAULT_ZOOM), starting IN_LEAD_S before the beat's first action
    (never before the beat starts) and arriving FOCUS_BY_S after it - "within 0.6 s of its
    first action";
  - it holds the focus, then eases back to wide over OUT_S, arriving at the beat's end (the
    next beat's start), so the next beat starts wide. If the zoom arrives too late for
    that, the zoom is held into the next beat and eases out there - never a snap.
Interpolation is smootherstep in time, geometric in scale and linear in centre.

The focus rect comes from rects.json (R15: {ref: [{from_t, rect}]} on the CAPTURE clock):
the entry in force at the focus keyframe's SOURCE time, mapped through
retime.src_time(segments, t).

Stdlib only.
"""
import bisect
import math
import sys

FRAME_W, FRAME_H = 1920, 1080
# The approved still (docs/superpowers/specs/assets/2026-11-23-walkthrough-frame-b.png):
# the window spans 82% of the width and 81.7% of the height, centred at x 0.50, y 0.469.
WIDE_W_FRAC = 0.82
WIDE_H_FRAC = 0.817
WIDE_CX_FRAC = 0.50
WIDE_CY_FRAC = 0.469

DEFAULT_ZOOM = 1.6
IN_LEAD_S = 0.4      # the move in starts this long before the beat's first action
FOCUS_BY_S = 0.6     # ... and arrives this long after it
OUT_S = 0.8          # ease back to wide, ending at the beat's end
MIN_IN_S = 0.5       # the shortest move in (an action at the very start of a beat)


class CameraError(ValueError):
    pass


def anchor():
    return FRAME_W * WIDE_CX_FRAC, FRAME_H * WIDE_CY_FRAC


def base_scale(win_w, win_h):
    """Output pixels per window pixel in the wide shot."""
    return min(FRAME_W * WIDE_W_FRAC / float(win_w), FRAME_H * WIDE_H_FRAC / float(win_h))


def wide(win_w, win_h):
    return (1.0, win_w / 2.0, win_h / 2.0)


def clamp_centre(scale, cx, cy, win_w, win_h):
    """Keep a zoomed shot inside the window where the window is larger than the frame, so a
    focus near an edge never pulls the backdrop into view; centre it on an axis that fits."""
    s = base_scale(win_w, win_h) * scale
    ax, ay = anchor()
    out = []
    for c, ext, a, frame in ((cx, win_w, ax, FRAME_W), (cy, win_h, ay, FRAME_H)):
        lo, hi = a / s, ext - (frame - a) / s
        if ext * s <= frame or lo > hi:
            c = ext / 2.0 if ext * s <= frame else (lo + hi) / 2.0
        else:
            c = min(max(c, lo), hi)
        out.append(float(c))
    return float(scale), out[0], out[1]


def smootherstep(u):
    u = 0.0 if u <= 0 else 1.0 if u >= 1 else u
    return u * u * u * (u * (u * 6.0 - 15.0) + 10.0)


def at(keys, t):
    """(scale, cx, cy) at time t: smootherstep between neighbouring keys, floats."""
    if not keys:
        raise CameraError("no keyframes")
    if t <= keys[0][0]:
        return tuple(float(v) for v in keys[0][1:])
    if t >= keys[-1][0]:
        return tuple(float(v) for v in keys[-1][1:])
    i = bisect.bisect_right([k[0] for k in keys], t) - 1
    (t0, s0, x0, y0), (t1, s1, x1, y1) = keys[i], keys[i + 1]
    if t1 - t0 <= 1e-12:
        return float(s1), float(x1), float(y1)
    e = smootherstep((t - t0) / (t1 - t0))
    scale = s0 * (s1 / s0) ** e if s0 > 0 and s1 > 0 else s0 + (s1 - s0) * e
    return float(scale), float(x0 + (x1 - x0) * e), float(y0 + (y1 - y0) * e)


def plan(beats, win_w, win_h, end_t=None, warn=None):
    """beats: [{start, end, first_action (t or None), rect, zoom}]. `rect` is (x,y,w,h) in
    window px, None (stay wide), or a callable arrive_t -> rect, so the rect is the one in
    force when the zoom actually lands. Returns sorted keys [(t, scale, cx, cy)].

    Every transition takes at least MIN_IN_S (in) or OUT_S (out), and no two keys share a
    time with different values, so the camera never snaps. When a beat's zoom arrives too
    close to the beat's end to ease out before it, the zoom is held into the next beat and
    eases out there (that beat starts slightly late on wide, never with a jump).

    With end_t the camera is exactly wide at end_t (the end card crossfades from a still
    wide shot): a zoom that cannot finish by then is compressed (moving in earlier, within
    its beat, at MIN_IN_S) so it lands by end_t - OUT_S and is wide again at end_t; when
    even MIN_IN_S + OUT_S does not fit after the beat starts, it is dropped with a warning."""
    if warn is None:
        def warn(msg):
            print(f"camera: {msg}", file=sys.stderr)
    w = wide(win_w, win_h)
    keys = [(0.0,) + w]

    def add(t, cam):
        k = (float(t),) + tuple(float(v) for v in cam)
        last = keys[-1]
        if k[0] < last[0] - 1e-9:
            raise CameraError(f"internal: key at {k[0]} before {last[0]}")
        if abs(k[0] - last[0]) <= 1e-9:
            if k[1:] != last[1:]:
                raise CameraError(f"internal: two different camera keys at {k[0]}")
            return
        keys.append(k)

    for b in beats:
        start, end = float(b["start"]), float(b["end"])
        cursor = keys[-1][0]                     # the camera is wide from here on
        if start > cursor:
            add(start, w)
        rect = b.get("rect")
        if rect is None:
            continue
        ta = b.get("first_action")
        ta = start if ta is None else float(ta)
        move = max(start, ta - IN_LEAD_S, keys[-1][0])
        arrive = max(ta + FOCUS_BY_S, move + MIN_IN_S)
        out_start = max(arrive, end - OUT_S)
        out_end = out_start + OUT_S
        if end_t is not None and out_end > end_t + 1e-9:
            earliest = max(start, keys[-1][0])
            if earliest + MIN_IN_S + OUT_S <= end_t + 1e-9:
                # compress: start the move earlier if need be, land by end_t - OUT_S
                out_start, out_end = end_t - OUT_S, float(end_t)
                arrive = min(arrive, out_start)
                move = min(move, arrive - MIN_IN_S)
            else:
                warn(f"zoom for the beat at {start:.2f}s dropped: no room to ease in and back "
                     f"out by the end ({end_t:.2f}s)")
                continue
        if callable(rect):
            rect = rect(arrive)
        x, y, rw, rh = (float(v) for v in rect)
        focus = clamp_centre(float(b.get("zoom") or DEFAULT_ZOOM), x + rw / 2.0, y + rh / 2.0,
                             win_w, win_h)
        add(move, w)
        add(arrive, focus)
        add(out_start, focus)
        add(out_end, w)
    if end_t is not None and end_t > keys[-1][0]:
        add(end_t, w)
    return keys


def rect_at(entries, src_t):
    """The rect in force at source time src_t. `entries` is a rect (x,y,w,h) or R15's
    [{from_t, rect}] list (the latest from_t <= src_t; the first one before it)."""
    if not entries:
        return None
    if isinstance(entries[0], dict):
        chosen = entries[0]
        for e in sorted(entries, key=lambda e: float(e["from_t"])):
            if float(e["from_t"]) <= src_t + 1e-9:
                chosen = e
        return tuple(float(v) for v in chosen["rect"])
    return tuple(float(v) for v in entries)


def _window_size(rects, window):
    if window is not None:
        return float(window[0]), float(window[1])
    win = (rects or {}).get("window") or {}
    if win.get("width") and win.get("height"):
        return float(win["width"]), float(win["height"])
    raise CameraError("window pixel size unknown: pass window=(w, h) or rects.json's window")


def beats_for(spec, bounds, events, rects, segments=None):
    """camera.plan's beat list from a spec, beat bounds, timeline events and rects."""
    from . import retime
    refs = rects.get("refs", rects) if isinstance(rects, dict) else {}
    first = {}
    for ev in events:
        first.setdefault(ev["beat"], float(ev["t"]))
    out = []
    for (start, end), beat in zip(bounds, spec["beats"]):
        cam = beat.get("camera") or {}
        focus = cam.get("focus")
        b = {"start": start, "end": end, "first_action": first.get(beat["id"]),
             "zoom": cam.get("zoom") or DEFAULT_ZOOM, "rect": None}
        if focus and focus != "window":
            entries = refs.get(focus)
            if not entries:
                raise CameraError(f"beat {beat['id']!r}: no rect measured for camera focus "
                                  f"{focus!r}")

            def lookup(t_arrive, entries=entries):
                # the rect in force at the SOURCE time shown when the zoom actually lands
                src = retime.src_time(segments, t_arrive) if segments else t_arrive
                return rect_at(entries, src)
            b["rect"] = lookup
        out.append(b)
    return out


def keyframes(spec, audio_dir, rects, segments=None, window=None):
    """[(t, scale, cx, cy)] for a spec on its narration timeline. `rects` is rects.json (or
    {ref: (x,y,w,h)} with window=(w, h)); `segments` (retime.plan) maps each focus keyframe
    to the source time whose rect is used."""
    from . import timeline
    bounds = timeline.beat_bounds(audio_dir)
    if len(bounds) != len(spec["beats"]):
        raise CameraError(f"{len(bounds)} narrated scenes but {len(spec['beats'])} beats")
    events = timeline.build(spec, audio_dir)
    win_w, win_h = _window_size(rects if isinstance(rects, dict) else None, window)
    return plan(beats_for(spec, bounds, events, rects, segments), win_w, win_h,
                end_t=bounds[-1][1] if bounds else None)


def affine(cam, win_w, win_h, origin=(0.0, 0.0)):
    """PIL AFFINE data mapping OUTPUT pixel (x, y) (offset by `origin`) back to window
    pixels for camera (scale, cx, cy). Floats throughout: sub-pixel motion."""
    scale, cx, cy = cam
    s = base_scale(win_w, win_h) * scale
    ax, ay = anchor()
    ox, oy = origin
    inv = 1.0 / s
    return (inv, 0.0, cx + (ox - ax) * inv, 0.0, inv, cy + (oy - ay) * inv)


def window_box(cam, win_w, win_h):
    """The window's float bounds in output pixels: (x0, y0, x1, y1)."""
    scale, cx, cy = cam
    s = base_scale(win_w, win_h) * scale
    ax, ay = anchor()
    return (ax - cx * s, ay - cy * s, ax + (win_w - cx) * s, ay + (win_h - cy) * s)


def frame_count(seconds, fps=30):
    return int(math.floor(seconds * fps + 1e-6))
