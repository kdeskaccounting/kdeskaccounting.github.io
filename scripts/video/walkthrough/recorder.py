"""Live run and rehearsal: drive real Excel through kdrec, keyed to timeline event times.

run(events, excel=, kdrec=, out_dir=) takes the injected `excel` module (excel.py) and
`kdrec` module (kdrec.py) so tests use fakes.

Live (record): start `kdrec record` on the temp workbook's window, then for each event wait
until first_pts + event t. Shortly before each action (CHECK_LEAD s) it checks:
  - the kill file (default build/walkthrough/STOP) is absent;
  - `kdrec front`: the frontmost app is Excel and its frontmost layer-0 window is the temp
    workbook (title == its name, with or without extension), at the bounds it started at;
  - excel.dialog_present() is None (no other Excel window at any layer);
  - excel.grid_signature() is unchanged (R11: an in-window bar such as Protected View or
    "update links" shrinks the grid area and would shift every calibrated cell rect).
Those checks can run up to ~1 s before the input lands (a glide, a settle, a typed string),
so every click, `type` and `key` also passes kdrec `--bundle com.microsoft.Excel`: kdrec checks
the frontmost app immediately before EACH posted mouse-down/up and key-down/up and exits
nonzero without posting on a mismatch (a KdrecError, so the take aborts). The kill file is
checked again right before each click and before the Return that follows a `type`.
Any failure raises RunAborted and writes ABORTED (the reason) into out_dir: the partial
capture is invalid. Each action appends {event_index, target_t, actual_start, actual_end}
to events.jsonl, on the kdrec host clock relative to the first captured frame (first_pts).
It also writes record.json (kdrec start/stop info) and rects.json (R6/R15): every ref the
spec uses -> [{from_t, rect}] in captured-window PIXELS, measured before capture for the
starting sheet, when a sheet is first activated, and after any action that changed the
active window's scroll row/column (explicit scroll or a side effect such as Enter).

Rehearse: no capture, no waits (a short settle between actions). Returns {beat_id: {ref: value}}
for every expect, read after that beat's actions (R14). Same safety checks.

Stdlib only.
"""
import json
import os
import time

from . import kdrec as _kdrec_mod

EXCEL_BUNDLE = "com.microsoft.Excel"
CAPTURE_FPS = 60
CHECK_LEAD = 0.35        # s before an event's target time to run the safety checks
MOVE_MS = 420            # pointer travel for tab/select/move
CLICK_SETTLE = 0.12      # s between the end of a glide and the click (R22)
SHEET_SWITCH_TIMEOUT = 2.0   # s for a tab click to activate its sheet (R22)
SHEET_POLL = 0.05
REHEARSE_SETTLE = 0.3    # s after each rehearsal action and before reading values
BOUNDS_TOL = 1.0         # pt
SIG_TOL = 0.5            # pt


class RunAborted(RuntimeError):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


# ---- pure helpers ---------------------------------------------------------------------------

def to_pixels(rect, frame, scale):
    """Global screen points (x, y, w, h) -> captured-window pixels {x, y, w, h}."""
    x, y, w, h = (float(v) for v in rect)
    s = float(scale)
    return {"x": (x - float(frame["x"])) * s, "y": (y - float(frame["y"])) * s,
            "w": w * s, "h": h * s}


def centre(rect):
    x, y, w, h = rect
    return x + w / 2.0, y + h / 2.0


def values_match(want, got, rel=1e-9):
    if want is None or got is None:
        return want is got
    if isinstance(want, bool) or isinstance(got, bool):
        return want == got
    if isinstance(want, (int, float)) and isinstance(got, (int, float)):
        return abs(float(want) - float(got)) <= rel * max(1.0, abs(float(want)))
    return str(want) == str(got)


def _sheet_of(ref):
    return ref.split("!", 1)[0].strip("'").replace("''", "'") if "!" in ref else None


def _first_cell(ref):
    if ":" not in ref:
        return ref
    sheet, _, cells = ref.rpartition("!")
    first = cells.split(":", 1)[0]
    return f"{sheet}!{first}" if sheet else first


def _stem(name):
    return os.path.splitext(name)[0]


# While ScreenCaptureKit records, macOS adds a layer-0 window titled exactly "Window" (about
# 66x20 pt over the captured window's traffic lights), reported under Excel's pid and listed
# FIRST by `kdrec front`. It is the system capture indicator (R19).
INDICATOR_TITLE = "Window"
INDICATOR_MAX = (120.0, 40.0)    # pt, w x h
INDICATOR_STRIP = 40.0           # pt: must lie inside the workbook window's top strip


def _is_indicator(w, wb):
    if (w.get("title") or "") != INDICATOR_TITLE or wb is None:
        return False
    b, r = w.get("bounds") or {}, wb.get("bounds") or {}
    try:
        x, y, ww, hh = (float(b[k]) for k in ("x", "y", "w", "h"))
        rx, ry, rw = float(r["x"]), float(r["y"]), float(r["w"])
    except (KeyError, TypeError, ValueError):
        return False
    return (ww <= INDICATOR_MAX[0] and hh <= INDICATOR_MAX[1]
            and rx <= x and x + ww <= rx + rw and ry <= y and y + hh <= ry + INDICATOR_STRIP)


def strip_capture_indicator(front, name):
    """(front without the capture indicator, whether one was removed). When the indicator
    was the frontmost layer-0 window, the next layer-0 window supplies `title`/`bounds`.
    Anything else titled "Window" (too big, elsewhere) is kept, so it still aborts."""
    wins = front.get("windows") or []
    wb = next((w for w in wins if (w.get("title") or "") in (name, _stem(name))), None)
    kept = [w for w in wins if not _is_indicator(w, wb)]
    if len(kept) == len(wins):
        return front, False
    out = dict(front, windows=kept)
    if (front.get("title") or "") == INDICATOR_TITLE:
        top = next((w for w in kept if w.get("layer", 0) == 0), None)
        out["title"] = top.get("title") if top else ""
        out["bounds"] = top.get("bounds") if top else {}
    return out, True


def _debug(excel, msg):
    fn = getattr(excel, "debug", None)
    if callable(fn):
        fn(msg)


# ---- the run --------------------------------------------------------------------------------

class _Run:
    def __init__(self, excel, kdrec, out_dir, kill_file, clock, sleep, rehearse):
        self.excel, self.kdrec, self.out_dir = excel, kdrec, out_dir
        self.kill_file, self.now, self.sleep = kill_file, clock, sleep
        self.rehearse = rehearse
        self.name = excel.workbook_name()
        self.bounds = None
        self.sig = None

    # safety ------------------------------------------------------------------------------
    def check_kill(self, what):
        if self.kill_file and os.path.exists(self.kill_file):
            raise RunAborted(f"kill file {self.kill_file} present ({what})")

    def check(self, what):
        self.check_kill(what)
        raw = self.kdrec.run("front")
        # Universal Control (a shared keyboard/mouse from an iPad or another Mac) can surface
        # for a moment with no window of its own; give Excel up to UC_GRACE_S to come back.
        waited = 0.0
        while raw.get("app") == UNIVERSAL_CONTROL and waited < UC_GRACE_S:
            self.sleep(0.25)
            waited += 0.25
            raw = self.kdrec.run("front")
        _debug(self.excel, f"front ({what}): title={raw.get('title')!r} windows="
               f"{[(w.get('title'), w.get('layer')) for w in raw.get('windows') or []]}")
        f, indicator = strip_capture_indicator(raw, self.name)
        if not f.get("titles_visible", True):
            raise RunAborted(f"window titles are hidden ({what}): grant Screen Recording to "
                             "the terminal that runs kdrec (Stephen clicks Allow)")
        app = f.get("app")
        if app != EXCEL_BUNDLE:
            raise RunAborted(f"focus lost ({what}): frontmost app is {app or '?'} "
                             f"({f.get('title') or 'no title'!r}), not Excel")
        title = f.get("title") or ""
        if title not in (self.name, _stem(self.name)):
            raise RunAborted(f"unexpected window ({what}): Excel's front window is {title!r}, "
                             f"not the temp workbook {self.name!r}")
        b = f.get("bounds") or {}
        if self.bounds is None:
            self.bounds = b
        elif any(abs(float(b.get(k, 1e9)) - float(self.bounds.get(k, -1e9))) > BOUNDS_TOL
                 for k in ("x", "y", "w", "h")):
            raise RunAborted(f"workbook window moved or resized ({what}): {b}, "
                             f"started at {self.bounds}")
        dlg = self.excel.dialog_present()
        if dlg == INDICATOR_TITLE and indicator:
            # dialog_present read its own front, indicator included: judge our filtered one
            dlg = self.excel.dialog_from_front(f, self.name)
        if dlg:
            raise RunAborted(f"unexpected window ({what}): Excel shows {dlg!r}")
        sig = tuple(float(v) for v in self.excel.grid_signature())
        if self.sig is None:
            self.sig = sig
        elif len(sig) != len(self.sig) or any(abs(a - b) > SIG_TOL
                                              for a, b in zip(sig, self.sig)):
            raise RunAborted(f"grid origin changed ({what}): usable area {sig} vs calibrated "
                             f"{self.sig} - an in-window bar (Protected View, update links, "
                             f"sign-in) would shift every cell")

    # actions -----------------------------------------------------------------------------
    def _k(self, args):
        return self.kdrec.run(*args)

    def _move_click(self, rect, click=True):
        x, y = centre(rect)
        a = self._k(_kdrec_mod.args_for_move(x, y, MOVE_MS))
        if not click:
            return a, a
        self.sleep(CLICK_SETTLE)            # R22: let the pointer settle after the glide
        self.check_kill("before click")
        return a, self._k(_kdrec_mod.args_for_click(bundle=EXCEL_BUNDLE))

    def _await_sheet(self, sheet):
        """R22: Excel processes a tab click asynchronously. Poll until `sheet` is active
        before anything else talks AppleScript to it; abort if it never switches."""
        deadline = self.now() + SHEET_SWITCH_TIMEOUT
        while True:
            got = self.excel.active_sheet()
            if got == sheet:
                return self.now()
            if self.now() >= deadline:
                raise RunAborted(f"tab click did not activate sheet {sheet!r} within "
                                 f"{SHEET_SWITCH_TIMEOUT:.1f} s (active sheet is {got!r})")
            self.sleep(SHEET_POLL)

    def act(self, ev):
        do = ev["do"]
        _debug(self.excel, f"act {ev}")
        if do == "tab":
            cut_off = getattr(self.excel, "tab_truncated", lambda s: False)(ev["sheet"])
            first, _ = self._move_click(self.excel.tab_rect(ev["sheet"]))
            last = {"end_host_time": self._await_sheet(ev["sheet"])}
            self.active = ev["sheet"]
            if cut_off:                     # Excel scrolled the strip to reveal this tab
                self.sleep(0.3)
                self.excel.remeasure_tabs(ev["sheet"])
        elif do == "select":
            ref = ev.get("cell") or ev["range"]
            first, last = self._move_click(self.excel.cell_rect(_first_cell(ref)))
            if ":" in ref:
                # kdrec has no drag: click the first cell, then extend in Excel
                self.excel.select(ref)
            self.active = _sheet_of(ref) or self.active
        elif do == "move":
            first, last = self._move_click(self.excel.cell_rect(ev["cell"]), click=False)
        elif do == "type":
            first = last = self._k(_kdrec_mod.args_for_type(ev["text"], bundle=EXCEL_BUNDLE))
            if ev.get("enter"):
                self.check_kill("before Return")
                last = self._k(_kdrec_mod.args_for_key("return", bundle=EXCEL_BUNDLE))
        elif do == "key":
            first = last = self._k(_kdrec_mod.args_for_key(ev["combo"], bundle=EXCEL_BUNDLE))
        elif do == "scroll":
            t0 = self.now()
            self.excel.scroll_to(ev["to"])
            first = last = {"start_host_time": t0, "end_host_time": self.now()}
        else:
            raise RunAborted(f"unknown action {do!r}")
        return float(first["start_host_time"]), float(last["end_host_time"])


UNIVERSAL_CONTROL = "com.apple.universalcontrol"
UC_GRACE_S = 3.0


def _clock_for(kdrec):
    """Host clock (CACurrentMediaTime) via one kdrec `now` plus Python's monotonic offset."""
    off = float(kdrec.now()) - time.monotonic()
    return lambda: time.monotonic() + off


def _mark_aborted(out_dir, reason):
    with open(os.path.join(out_dir, "ABORTED"), "w", encoding="utf-8") as f:
        f.write(reason + "\n")


def run(events, *, excel, kdrec, out_dir, rehearse=False, kill_file="build/walkthrough/STOP",
        expects=None, refs=(), end_t=None, clock=None, sleep=time.sleep):
    """See the module docstring. Live returns {events, record, rects, events_path, ...};
    rehearse returns {beat_id: {ref: value}} for every beat of `expects`
    ({beat_id: {ref: expected}})."""
    os.makedirs(out_dir, exist_ok=True)
    for stale in ("ABORTED", "events.jsonl", "rects.json", "record.json"):
        p = os.path.join(out_dir, stale)
        if os.path.exists(p):
            os.remove(p)
    r = _Run(excel, kdrec, out_dir, kill_file, None, sleep, rehearse)
    rec = None
    try:
        try:
            r.check("before start")
            r.active = excel.active_sheet()
            if rehearse:
                return _rehearse(r, events, expects or {})
            r.now = clock or _clock_for(kdrec)
            refs = list(dict.fromkeys(refs))
            first_rects = _measure_points(r, refs)     # before capture: no osascript on take
            r.scroll = {r.active: tuple(excel.scroll_state())}
            rec = kdrec.Recording(_stem(r.name), CAPTURE_FPS,
                                  os.path.join(out_dir, "capture.mov"), bundle=EXCEL_BUNDLE)
            start = rec.start()
            getattr(excel, "set_live_capture", lambda m: None)(start)
            return _live(r, rec, start, events, refs, end_t, first_rects)
        except RunAborted:
            raise
        except (Exception, KeyboardInterrupt) as e:   # kdrec/Excel failure or ^C: invalid
            raise RunAborted(f"{type(e).__name__}: {e}") from e
    except RunAborted as e:
        _mark_aborted(out_dir, e.reason)
        raise
    finally:
        getattr(excel, "set_live_capture", lambda m: None)(None)
        if rec is not None and not getattr(r, "stopped", False):
            try:
                rec.stop()
            except Exception:                  # already aborting or finishing; keep the reason
                pass


def _base_time(start):
    """The host time of output frame 0 (as kdrec.frame_for_host_time defines it)."""
    first = float(start["first_pts"])
    arrived = float(start.get("started_host_time", first))
    return first if abs(arrived - first) <= _kdrec_mod.HOST_CLOCK_TOLERANCE else arrived


def _wait_until(r, host_t, what="waiting"):
    while True:
        r.check_kill(what)
        d = host_t - r.now()
        if d <= 0:
            return
        r.sleep(d if d < 0.02 else min(d - 0.005, 0.5))


def _on_sheet(ref, sheet):
    s = _sheet_of(ref)
    return s is None or s == sheet


MEASURE_RETRY_S = 1.0   # a tab click lands asynchronously: geometry may lag the switch


def _measure_points(r, refs):
    """{ref: global-point rect} for every ref on the ACTIVE sheet (sheetless refs count)."""
    out = {}
    for ref in refs:
        if not _on_sheet(ref, r.active):
            continue
        waited = 0.0
        while True:
            try:
                out[ref] = tuple(float(v) for v in r.excel.cell_rect(ref))
                break
            except Exception:
                if waited >= MEASURE_RETRY_S:
                    raise
                r.sleep(0.1)
                waited += 0.1
    return out


def _live(r, rec, start, events, refs, end_t, first_rects):
    """rects.json (R15): {"window": {x, y, w, h (points), scale, width, height (pixels)},
    "refs": {ref: [{"from_t", "rect": [x, y, w, h] pixels}]}, "missing": [...]}. A ref's
    entry is re-measured when its sheet is first activated and after every scroll; from_t is
    on the events.jsonl clock (seconds from the first captured frame)."""
    out = r.out_dir
    base = _base_time(start)
    frame, scale = start["window_frame"], float(start["scale"])
    rects = {ref: [] for ref in refs}
    seen = {r.active}

    def add(found, t):
        for ref, pts in found.items():
            px = to_pixels(pts, frame, scale)
            rects.setdefault(ref, []).append(
                {"from_t": t, "rect": [px["x"], px["y"], px["w"], px["h"]]})

    add(first_rects, 0.0)
    path = os.path.join(out, "events.jsonl")
    log = open(path, "a", encoding="utf-8")
    try:
        for i, ev in enumerate(events):
            what = f"event {i} ({ev.get('beat')} #{ev.get('index')} {ev['do']})"
            target = float(ev["t"])
            _wait_until(r, base + target - CHECK_LEAD, f"before {what}")
            r.check(f"before {what}")
            _wait_until(r, base + target, f"before {what}")
            a0, a1 = r.act(ev)
            log.write(json.dumps({"event_index": i, "beat": ev.get("beat"),
                                  "index": ev.get("index"), "do": ev["do"],
                                  "target_t": target, "actual_start": a0 - base,
                                  "actual_end": a1 - base}) + "\n")
            log.flush()
            # Re-measure the active sheet's refs when it is first activated, or when its
            # scroll position changed: an explicit scroll, or a side effect (Enter after
            # type, arrow/PageDown keys, extending a range selection). One osascript per
            # non-tab action; a tab only reads it on a sheet's first activation.
            new_sheet = r.active not in seen
            if ev["do"] != "tab" or new_sheet:
                st = tuple(r.excel.scroll_state())
                if new_sheet or ev["do"] == "scroll" or st != r.scroll.get(r.active):
                    seen.add(r.active)
                    want = refs + ([ev["to"]] if ev["do"] == "scroll" and ev["to"] not in refs
                                   else [])
                    add(_measure_points(r, want), a1 - base)
                r.scroll[r.active] = st
        if end_t is not None:
            _wait_until(r, base + float(end_t), "during the end hold")
    finally:
        log.close()
        missing = [ref for ref in refs if not rects.get(ref)]
        with open(os.path.join(out, "rects.json"), "w", encoding="utf-8") as f:
            json.dump({"window": {"x": frame["x"], "y": frame["y"], "w": frame["w"],
                                  "h": frame["h"], "scale": scale,
                                  "width": start.get("width"), "height": start.get("height")},
                       "refs": rects, "missing": missing}, f, indent=2)
    stop = rec.stop()
    r.stopped = True
    with open(os.path.join(out, "record.json"), "w", encoding="utf-8") as f:
        json.dump({"start": start, "stop": stop, "base_host_time": base}, f, indent=2)
    return {"events": len(events), "events_path": path, "record": start, "stop": stop,
            "rects": os.path.join(out, "rects.json"), "missing_rects": missing}


def _rehearse(r, events, expects):
    """`expects` is {beat_id: {ref: expected}} in SPEC order (beats without expects may map
    to {}). A beat's values are read once every action of it has run: before the first action
    of any later beat, or at the end. Returns {beat_id: {ref: value}} (R14)."""
    r.now = time.monotonic
    values, order, done = {}, list(expects), set()

    def read_through(k):
        for b in order[:k]:
            if b in done:
                continue
            done.add(b)
            if expects[b]:
                r.sleep(REHEARSE_SETTLE)
            if expects[b]:
                values[b] = {ref: r.excel.value(ref) for ref in expects[b]}

    for i, ev in enumerate(events):
        if ev["beat"] in order:
            read_through(order.index(ev["beat"]))
        r.check(f"rehearsal event {i} ({ev.get('beat')} #{ev.get('index')} {ev['do']})")
        r.act(ev)
        r.sleep(REHEARSE_SETTLE)
    read_through(len(order))
    return values
