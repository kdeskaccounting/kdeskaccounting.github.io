"""recorder: live run safety checks, actions, event log, rects; rehearsal read-back; the
record CLI's refusals. FAKE kdrec and excel only: nothing here touches the screen or Excel.
"""
import json
import os

import pytest

from walkthrough import recorder, spec as spec_mod

WB = "kdesk-wt-abc123-Book.xlsx"
FRAME = {"x": 36.0, "y": 60.0, "w": 1440.0, "h": 900.0}


class Clock:
    def __init__(self, t=1000.0):
        self.t = t
        self.sleeps = []

    def now(self):
        return self.t

    def sleep(self, d):
        self.sleeps.append(d)
        self.t += max(0.0, d)


class FakeRecording:
    def __init__(self, owner, title, fps, out, bundle=None):
        self.owner, self.title, self.fps, self.out = owner, title, fps, out
        self.bundle = bundle
        self.stopped = False

    def start(self):
        self.owner.log.append(("record-start", self.title, self.fps))
        c = self.owner.clock.t
        return {"first_pts": c, "started_host_time": c + 0.011, "fps": self.fps,
                "width": 2880, "height": 1800, "scale": 2.0, "window_frame": dict(FRAME),
                "title": WB, "app": "com.microsoft.Excel"}

    def stop(self):
        self.stopped = True
        self.owner.log.append(("record-stop",))
        return {"stopped_host_time": self.owner.clock.t, "frames": 100, "dropped": 0,
                "max_shift_slots": 0}


class FakeKdrec:
    """kdrec module stand-in: run(*args), now(), Recording(...)."""

    def __init__(self, clock, fronts=None, on_action=None):
        self.clock = clock
        self.log = []
        self.fronts = list(fronts or [])
        self.on_action = on_action
        self.recordings = []
        self.actions = 0

    def front_ok(self):
        return {"app": "com.microsoft.Excel", "title": WB,
                "bounds": {"x": 36, "y": 60, "w": 1440, "h": 900},
                "windows": [{"title": WB, "layer": 0, "bounds": dict(FRAME)}]}

    def now(self):
        return self.clock.t

    def Recording(self, title, fps, out, bundle=None):
        r = FakeRecording(self, title, fps, out, bundle)
        self.recordings.append(r)
        return r

    def run(self, *args):
        cmd = args[0]
        self.log.append(args)
        if cmd == "front":
            return self.fronts.pop(0) if self.fronts else self.front_ok()
        if cmd in ("move", "click", "type", "key"):
            if self.on_action:
                self.on_action(self, args)
            t0 = self.clock.t
            self.clock.t += 0.2
            return {"start_host_time": t0, "end_host_time": self.clock.t}
        raise AssertionError(f"unexpected kdrec {args}")


class FakeExcel:
    def __init__(self, dialogs=None, sigs=None, values=None, active="Setup"):
        self.log = []
        self.dialogs = list(dialogs or [])
        self.sigs = list(sigs or [])
        self.values = values or {}
        self.active = active

    def workbook_name(self):
        return WB

    def dialog_present(self):
        self.log.append(("dialog",))
        return self.dialogs.pop(0) if self.dialogs else None

    def grid_signature(self):
        return self.sigs.pop(0) if self.sigs else (1400.0, 700.0)

    def scroll_state(self):
        self.log.append(("scroll_state",))
        return (1, 1)

    def dialog_from_front(self, front, name):
        from walkthrough import excel
        return excel.dialog_from_front(front, name)

    switch_after = 0          # polls of active_sheet() before a tab click lands; None: never
    pending = None

    def active_sheet(self):
        self.log.append(("active_sheet",))
        if self.pending is not None and self.switch_after is not None:
            if self.polls_left <= 0:
                self.active, self.pending = self.pending, None
            else:
                self.polls_left -= 1
        return self.active

    def cell_rect(self, ref):
        self.log.append(("rect", ref))
        return (100.0, 200.0, 64.0, 20.0)

    def tab_rect(self, sheet):
        self.log.append(("tab", sheet))
        self.pending, self.polls_left = sheet, self.switch_after
        return (300.0, 930.0, 60.0, 20.0)

    def value(self, ref):
        self.log.append(("value", ref))
        return self.values.get(ref)

    def select(self, ref, home=False):
        self.log.append(("select", ref))

    def scroll_to(self, ref):
        self.log.append(("scroll", ref))


EVENTS = [
    {"t": 1.0, "beat": "b1", "index": 0, "do": "tab", "sheet": "Setup"},
    {"t": 2.0, "beat": "b1", "index": 1, "do": "select", "cell": "Setup!C11"},
    {"t": 3.5, "beat": "b2", "index": 0, "do": "type", "text": "5.25", "enter": True},
]


def live(tmp_path, kd=None, ex=None, events=EVENTS, **kw):
    clock = kd.clock if kd else Clock()
    kd = kd or FakeKdrec(clock)
    ex = ex or FakeExcel()
    kw.setdefault("kill_file", str(tmp_path / "STOP"))
    res = recorder.run(events, excel=ex, kdrec=kd, out_dir=str(tmp_path / "out"),
                       clock=clock.now, sleep=clock.sleep, refs=["Setup!C11"], **kw)
    return res, kd, ex


def read_events(tmp_path):
    p = tmp_path / "out" / "events.jsonl"
    return [json.loads(l) for l in p.read_text().splitlines() if l.strip()]


# ---- the six named tests --------------------------------------------------------------------

def test_recorder_aborts_on_focus_loss(tmp_path):
    clock = Clock()
    kd = FakeKdrec(clock)
    lost = {"app": "com.apple.finder", "title": "Downloads", "windows": []}
    kd.fronts = [kd.front_ok(), kd.front_ok(), lost]   # start check, event 0, event 1
    with pytest.raises(recorder.RunAborted, match="com.apple.finder"):
        live(tmp_path, kd=kd)
    assert (tmp_path / "out" / "ABORTED").read_text().find("com.apple.finder") >= 0
    assert kd.recordings and kd.recordings[0].stopped           # partial capture closed
    assert [e["event_index"] for e in read_events(tmp_path)] == [0]


def test_recorder_aborts_on_unexpected_window(tmp_path):
    ex = FakeExcel(dialogs=[None, None, "Microsoft AutoRecover"])
    with pytest.raises(recorder.RunAborted, match="Microsoft AutoRecover"):
        live(tmp_path, ex=ex)
    assert "Microsoft AutoRecover" in (tmp_path / "out" / "ABORTED").read_text()
    assert len(read_events(tmp_path)) == 1


def test_kill_file_aborts(tmp_path):
    kill = tmp_path / "STOP"

    def touch_after_first(kd, args):
        if args[0] == "click":
            kill.write_text("stop")

    kd = FakeKdrec(Clock(), on_action=touch_after_first)
    with pytest.raises(recorder.RunAborted, match="kill file"):
        live(tmp_path, kd=kd)
    assert (tmp_path / "out" / "ABORTED").exists()
    assert len(read_events(tmp_path)) == 1
    assert kd.recordings[0].stopped
    assert kd.recordings[0].bundle == "com.microsoft.Excel"   # never a same-titled browser tab


def test_kill_file_present_before_start_aborts_without_capture(tmp_path):
    (tmp_path / "STOP").write_text("")
    kd = FakeKdrec(Clock())
    with pytest.raises(recorder.RunAborted, match="kill file"):
        live(tmp_path, kd=kd)
    assert kd.recordings == []


def test_events_logged_in_order_with_actuals(tmp_path):
    res, kd, ex = live(tmp_path)
    rows = read_events(tmp_path)
    assert [r["event_index"] for r in rows] == [0, 1, 2]
    assert [r["target_t"] for r in rows] == [1.0, 2.0, 3.5]
    for r in rows:
        # relative to the first captured frame (first_pts), on the kdrec clock
        assert r["actual_start"] == pytest.approx(r["target_t"], abs=0.06)
        assert r["actual_end"] > r["actual_start"]
    # tab: move to the tab centre, then click; select: move to the cell centre, then click;
    # type: kdrec type, then Return.
    acts = [a for a in kd.log if a[0] in ("move", "click", "type", "key")]
    assert acts[0][:5] == ("move", "--x", "330", "--y", "940")
    xl = ("--bundle", "com.microsoft.Excel")     # kdrec's frontmost guard on every input
    assert acts[1] == ("click",) + xl
    assert acts[2][:5] == ("move", "--x", "132", "--y", "210")
    assert acts[3] == ("click",) + xl
    assert acts[4][:3] == ("type", "--text", "5.25") and acts[4][-2:] == xl
    assert acts[5] == ("key", "--combo", "return") + xl
    # the type event spans type + Return
    assert rows[2]["actual_end"] - rows[2]["actual_start"] == pytest.approx(0.4)
    assert res["events"] == 3
    assert not (tmp_path / "out" / "ABORTED").exists()
    assert kd.recordings[0].title == "kdesk-wt-abc123-Book"
    assert kd.recordings[0].fps == 60


def test_rehearse_returns_expect_values(tmp_path):
    clock = Clock()
    kd = FakeKdrec(clock)
    ex = FakeExcel(values={"Setup!C11": 0.0525, "Schedule!F40": 0.0})
    expects = {"b1": {"Setup!C11": 0.05}, "b2": {"Schedule!F40": 0}}
    got = recorder.run(EVENTS, excel=ex, kdrec=kd, out_dir=str(tmp_path / "out"),
                       rehearse=True, expects=expects, kill_file=str(tmp_path / "STOP"),
                       clock=clock.now, sleep=clock.sleep)
    assert got == {"b1": {"Setup!C11": 0.0525}, "b2": {"Schedule!F40": 0.0}}
    assert kd.recordings == []                                   # no capture
    assert not any(s > 0.5 for s in clock.sleeps)                # no waits for targets
    # each beat's expects are read after that beat's actions
    order = [c for c in ex.log if c[0] in ("value", "tab", "rect")]
    i_c11 = order.index(("value", "Setup!C11"))
    assert ("rect", "Setup!C11") in order[:i_c11]                # b1's select came first
    clicks = [a for a in kd.log if a[0] == "type"]
    assert clicks                                                # b2 typed
    assert order[-1] == ("value", "Schedule!F40")


def test_rehearse_reads_expects_of_beats_without_actions(tmp_path):
    clock = Clock()
    ex = FakeExcel(values={"A!B2": 1.0, "Setup!C11": 2.0})
    expects = {"b0": {"A!B2": 1}, "b1": {"Setup!C11": 2}}
    got = recorder.run(EVENTS[:2], excel=ex, kdrec=FakeKdrec(clock),
                       out_dir=str(tmp_path / "out"), rehearse=True, expects=expects,
                       kill_file=str(tmp_path / "STOP"), clock=clock.now, sleep=clock.sleep)
    assert got == {"b0": {"A!B2": 1.0}, "b1": {"Setup!C11": 2.0}}
    vals = [c for c in ex.log if c[0] == "value"]
    assert vals[0] == ("value", "A!B2")


def test_record_refuses_without_frozen_values(tmp_path, capsys):
    import build_walkthrough as bw
    spec = {"slug": "demo", "beats": [
        {"id": "b1", "narration": "x", "expect": {"Setup!C11": 0.0525}}]}
    root = tmp_path / "demo"
    audio = root / "audio"
    audio.mkdir(parents=True)
    (audio / "durations.json").write_text('{"0": 1.0}')
    (audio / "scene_00.wav").write_bytes(b"RIFF")
    (audio / "scene_00.words.json").write_text("[]")
    with pytest.raises(bw.RecordRefused, match="frozen.json"):
        bw.record_preflight(spec, root)

    def freeze(values):
        final = {"Setup!C11": 0.0525}
        (root / "frozen.json").write_text(json.dumps(spec_mod.frozen_doc(spec, values, final)))

    freeze({"b1": {"Setup!C11": 0.05}})
    with pytest.raises(bw.RecordRefused, match="beat b1: Setup!C11"):
        bw.record_preflight(spec, root)
    freeze({"Setup!C11": 0.0525})                                # flat shape inside
    with pytest.raises(bw.RecordRefused, match="beat b1: not in frozen.json"):
        bw.record_preflight(spec, root)
    (root / "frozen.json").write_text(json.dumps({"b1": {"Setup!C11": 0.0525}}))  # old format
    with pytest.raises(bw.RecordRefused, match="re-run `rehearse`"):
        bw.record_preflight(spec, root)
    freeze({"b1": {"Setup!C11": 0.0525}})
    bw.record_preflight(spec, root)                              # all good: no raise
    (audio / "scene_00.wav").unlink()
    with pytest.raises(bw.RecordRefused, match="scene_00.wav"):
        bw.record_preflight(spec, root)


def test_record_refuses_without_mac_free(capsys):
    import build_walkthrough as bw
    called = []
    rc = bw.main(["record", "--spec", "nope.yaml"], record=lambda *a, **k: called.append(1))
    assert rc == 2 and not called
    assert "--mac-free" in capsys.readouterr().err


def test_rehearse_refuses_without_mac_free(capsys):
    import build_walkthrough as bw
    called = []
    rc = bw.main(["rehearse", "--spec", "nope.yaml"], rehearse=lambda *a, **k: called.append(1))
    assert rc == 2 and not called


def test_record_wraps_run_in_caffeinate(tmp_path, monkeypatch):
    import build_walkthrough as bw
    started = []

    class P:
        def __init__(self, cmd, **kw):
            started.append(cmd)

        def terminate(self):
            started.append("terminated")

        def wait(self, timeout=None):
            return 0

    with bw.caffeinated(popen=P):
        pass
    assert started[0] == ["caffeinate", "-dimsu", "-w", str(os.getpid())]
    assert started[-1] == "terminated"


# ---- R11: grid origin and exact title -------------------------------------------------------

def test_aborts_when_grid_origin_shifts(tmp_path):
    # baseline, event 0 ok, event 1: a Protected View / update-links bar shrank the grid
    ex = FakeExcel(sigs=[(1400.0, 700.0), (1400.0, 700.0), (1400.0, 668.0)])
    with pytest.raises(recorder.RunAborted, match="grid"):
        live(tmp_path, ex=ex)
    assert len(read_events(tmp_path)) == 1


def test_aborts_when_window_moves(tmp_path):
    clock = Clock()
    kd = FakeKdrec(clock)
    moved = kd.front_ok()
    moved["bounds"] = {"x": 80, "y": 60, "w": 1440, "h": 900}
    kd.fronts = [kd.front_ok(), moved]
    with pytest.raises(recorder.RunAborted, match="window"):
        live(tmp_path, kd=kd)


def test_aborts_when_front_title_is_another_workbook(tmp_path):
    clock = Clock()
    kd = FakeKdrec(clock)
    other = kd.front_ok()
    other["title"] = "Book.xlsx"                 # the ORIGINAL's name, not the temp copy
    kd.fronts = [other]
    with pytest.raises(recorder.RunAborted, match="Book.xlsx"):
        live(tmp_path, kd=kd)
    assert kd.recordings == []                   # start check fails before capture


def test_front_title_without_extension_is_accepted(tmp_path):
    clock = Clock()
    kd = FakeKdrec(clock)
    f = kd.front_ok()
    f["title"] = "kdesk-wt-abc123-Book"
    kd.fronts = [f] * 4
    live(tmp_path, kd=kd)


# ---- R22: tab clicks land asynchronously ---------------------------------------------------

def test_tab_waits_for_sheet_switch_before_logging_and_measuring(tmp_path):
    clock = Clock()
    ex = FakeExcel(active="Intro")
    ex.switch_after = 6                       # Excel takes 6 polls (~0.3 s) to switch
    kd = FakeKdrec(clock)
    live(tmp_path, kd=kd, ex=ex)
    rows = read_events(tmp_path)
    # actual_end is when the switch was confirmed: click end (1.52) + 6 polls x 50 ms
    assert rows[0]["actual_end"] == pytest.approx(1.52 + 6 * 0.05)
    # no rect read (or any later AppleScript) until the sheet was seen active
    i_tab = ex.log.index(("tab", "Setup"))
    polls = [k for k, c in enumerate(ex.log) if c == ("active_sheet",) and k > i_tab]
    assert len(polls) == 7
    first_rect_after = next(k for k, c in enumerate(ex.log) if c[0] == "rect" and k > i_tab)
    assert first_rect_after > polls[-1]
    data = json.loads((tmp_path / "out" / "rects.json").read_text())
    assert data["refs"]["Setup!C11"][0]["from_t"] == pytest.approx(rows[0]["actual_end"])


def test_tab_that_never_switches_aborts(tmp_path):
    clock = Clock()
    ex = FakeExcel(active="Lease Schedule")
    ex.switch_after = None                    # the click hit the wrong tab, or nothing
    kd = FakeKdrec(clock)
    with pytest.raises(recorder.RunAborted, match="did not activate sheet 'Setup'"):
        live(tmp_path, kd=kd, ex=ex)
    assert "Lease Schedule" in (tmp_path / "out" / "ABORTED").read_text()
    assert read_events(tmp_path) == []
    assert kd.recordings[0].stopped


def test_pointer_settles_before_every_click(tmp_path):
    clock = Clock()
    kd = FakeKdrec(clock)
    marks = []
    orig = kd.run

    def run(*args):
        marks.append((args[0], clock.t))
        return orig(*args)

    kd.run = run
    live(tmp_path, kd=kd)
    pairs = [(marks[k][1], marks[k + 1][1]) for k in range(len(marks) - 1)
             if marks[k][0] == "move" and marks[k + 1][0] == "click"]
    assert len(pairs) == 2                    # the tab and the select
    for move_t, click_t in pairs:
        assert click_t - (move_t + 0.2) >= 0.12 - 1e-9      # fake move takes 0.2 s


# ---- R19: the ScreenCaptureKit capture indicator ------------------------------------------

def _recording_front(kd, extra):
    """What `kdrec front` reports during capture: `extra` windows first, then the workbook."""
    f = kd.front_ok()
    wins = list(extra) + f["windows"]
    f["windows"] = wins
    top = next(w for w in wins if w["layer"] == 0)
    f["title"], f["bounds"] = top["title"], dict(top["bounds"])
    return f


INDICATOR = {"title": "Window", "layer": 0, "bounds": {"x": 45.0, "y": 63.0, "w": 66.0, "h": 20.0}}


def _run_with_indicator(tmp_path, extra, dialogs=None):
    clock = Clock()
    kd = FakeKdrec(clock)
    kd.fronts = [kd.front_ok()] + [_recording_front(kd, extra)] * 3
    # dialog_present reads its own front: during capture it sees the indicator first
    ex = FakeExcel(dialogs=dialogs if dialogs is not None else [None] + ["Window"] * 3)
    return live(tmp_path, kd=kd, ex=ex)


def test_capture_indicator_is_ignored(tmp_path):
    res, kd, ex = _run_with_indicator(tmp_path, [INDICATOR])
    assert res["events"] == 3
    assert not (tmp_path / "out" / "ABORTED").exists()


def test_big_window_titled_window_aborts(tmp_path):
    big = {"title": "Window", "layer": 0, "bounds": {"x": 300.0, "y": 300.0, "w": 300.0, "h": 200.0}}
    with pytest.raises(recorder.RunAborted, match="'Window'"):
        _run_with_indicator(tmp_path, [big])


def test_window_outside_title_strip_aborts(tmp_path):
    low = {"title": "Window", "layer": 0, "bounds": {"x": 45.0, "y": 400.0, "w": 66.0, "h": 20.0}}
    with pytest.raises(recorder.RunAborted, match="'Window'"):
        _run_with_indicator(tmp_path, [low])


def test_indicator_plus_real_dialog_aborts(tmp_path):
    dlg = {"title": "Microsoft AutoRecover", "layer": 0,
           "bounds": {"x": 500.0, "y": 300.0, "w": 400.0, "h": 200.0}}
    with pytest.raises(recorder.RunAborted, match="Microsoft AutoRecover"):
        _run_with_indicator(tmp_path, [INDICATOR, dlg])


def test_indicator_plus_higher_layer_dialog_aborts(tmp_path):
    # a sheet/dialog on another layer: front title resolves to the workbook, the dialog check
    # (re-judged on the filtered front) still names it
    dlg = {"title": "Update Links", "layer": 8,
           "bounds": {"x": 500.0, "y": 300.0, "w": 400.0, "h": 200.0}}
    with pytest.raises(recorder.RunAborted, match="Update Links"):
        _run_with_indicator(tmp_path, [INDICATOR, dlg])


def test_strip_capture_indicator_pure():
    f = {"app": "com.microsoft.Excel", "title": "Window", "bounds": INDICATOR["bounds"],
         "windows": [INDICATOR, {"title": "kdesk-wt-abc123-Book", "layer": 0,
                                 "bounds": dict(FRAME)}]}
    out, stripped = recorder.strip_capture_indicator(f, WB)
    assert stripped and out["title"] == "kdesk-wt-abc123-Book" and out["bounds"] == FRAME
    assert [w["title"] for w in out["windows"]] == ["kdesk-wt-abc123-Book"]
    plain, stripped = recorder.strip_capture_indicator({"title": WB, "windows": []}, WB)
    assert not stripped and plain["title"] == WB


# ---- R6: rects.json -------------------------------------------------------------------------

def test_rects_json_in_window_pixels(tmp_path):
    live(tmp_path)
    data = json.loads((tmp_path / "out" / "rects.json").read_text())
    assert data["window"] == {**FRAME, "scale": 2.0, "width": 2880, "height": 1800}
    # global points (100, 200, 64, 20) minus frame origin (36, 60), x2 Retina; measured
    # before capture on the starting sheet, so in force from t=0
    assert data["refs"]["Setup!C11"] == [{"from_t": 0.0, "rect": [128.0, 280.0, 128.0, 40.0]}]
    assert data["missing"] == []


def test_starting_sheet_rects_measured_before_capture_starts(tmp_path):
    clock = Clock()
    kd = FakeKdrec(clock)
    started_at_first_rect = []

    class Ex(FakeExcel):
        def cell_rect(self, ref):
            if not started_at_first_rect:
                started_at_first_rect.append(bool(kd.recordings))
            return super().cell_rect(ref)

    live(tmp_path, kd=kd, ex=Ex())
    assert started_at_first_rect == [False]


def test_rects_for_other_sheet_wait_until_it_is_active(tmp_path):
    clock = Clock()
    ex = FakeExcel(active="Intro")
    res = recorder.run(EVENTS, excel=ex, kdrec=FakeKdrec(clock), out_dir=str(tmp_path / "out"),
                       clock=clock.now, sleep=clock.sleep, kill_file=str(tmp_path / "STOP"),
                       refs=["Setup!C11", "Other!A1"])
    data = json.loads((tmp_path / "out" / "rects.json").read_text())
    entries = data["refs"]["Setup!C11"]          # measured after the tab to Setup
    # move 0.2 + pointer settle 0.12 + click 0.2, switch confirmed on the first poll
    assert len(entries) == 1 and entries[0]["from_t"] == pytest.approx(1.52)
    assert data["missing"] == ["Other!A1"]
    first_rect = ex.log.index(("rect", "Setup!C11"))
    assert ex.log.index(("tab", "Setup")) < first_rect


class ScrollingExcel(FakeExcel):
    """cell_rect depends on scroll state: scrolling to row N moves every cell up."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.scroll_row = 1

    def cell_rect(self, ref):
        self.log.append(("rect", ref))
        row = int("".join(ch for ch in ref.split("!")[-1] if ch.isdigit()))
        return (100.0, 200.0 + 20.0 * (row - self.scroll_row), 64.0, 20.0)

    def scroll_to(self, ref):
        self.log.append(("scroll", ref))
        self.scroll_row = int("".join(ch for ch in ref.split("!")[-1] if ch.isdigit()))

    def scroll_state(self):
        self.log.append(("scroll_state",))
        return (self.scroll_row, 1)


def test_rects_remeasured_after_scroll(tmp_path):
    clock = Clock()
    ex = ScrollingExcel()
    events = [{"t": 1.0, "beat": "b1", "index": 0, "do": "select", "cell": "Setup!C11"},
              {"t": 3.0, "beat": "b2", "index": 0, "do": "scroll", "to": "Setup!A31"}]
    recorder.run(events, excel=ex, kdrec=FakeKdrec(clock), out_dir=str(tmp_path / "out"),
                 clock=clock.now, sleep=clock.sleep, kill_file=str(tmp_path / "STOP"),
                 refs=["Setup!C11", "Setup!C40"])
    data = json.loads((tmp_path / "out" / "rects.json").read_text())
    c11 = data["refs"]["Setup!C11"]
    assert [e["from_t"] for e in c11] == [0.0, pytest.approx(3.0)]
    assert c11[0]["rect"][1] == (200.0 + 200.0 - 60.0) * 2      # row 11, scroll row 1
    assert c11[1]["rect"][1] == (200.0 - 400.0 - 60.0) * 2      # row 11, scroll row 31
    c40 = data["refs"]["Setup!C40"]
    assert c40[1]["rect"][1] == (200.0 + 180.0 - 60.0) * 2      # row 40 after the scroll
    # the scroll's own target is measured after the scroll, even if no beat names it
    assert data["refs"]["Setup!A31"] == [{"from_t": pytest.approx(3.0),
                                          "rect": [128.0, 280.0, 128.0, 40.0]}]
    rows = read_events(tmp_path)
    assert rows[1]["actual_end"] == pytest.approx(c11[1]["from_t"])


def test_side_effect_scroll_is_remeasured_and_still_view_is_not(tmp_path):
    clock = Clock()
    ex = ScrollingExcel()

    def enter_scrolls(kd, args):
        if args[0] == "key" and args[2] == "return":
            ex.scroll_row = 5                        # Enter moved the selection off-screen

    kd = FakeKdrec(clock, on_action=enter_scrolls)
    events = [{"t": 1.0, "beat": "b1", "index": 0, "do": "select", "cell": "Setup!C11"},
              {"t": 2.0, "beat": "b1", "index": 1, "do": "type", "text": "5", "enter": True},
              {"t": 3.0, "beat": "b1", "index": 2, "do": "key", "combo": "cmd+c"}]
    recorder.run(events, excel=ex, kdrec=kd, out_dir=str(tmp_path / "out"),
                 clock=clock.now, sleep=clock.sleep, kill_file=str(tmp_path / "STOP"),
                 refs=["Setup!C11"])
    rows = read_events(tmp_path)
    c11 = json.loads((tmp_path / "out" / "rects.json").read_text())["refs"]["Setup!C11"]
    assert [e["from_t"] for e in c11] == [0.0, pytest.approx(rows[1]["actual_end"])]
    assert c11[1]["rect"][1] == (200.0 + 120.0 - 60.0) * 2      # row 11 with scroll row 5
    # no scroll on the select or the key: no measuring rect call after those actions
    rect_calls = [c for c in ex.log if c[0] == "rect"]
    assert len(rect_calls) == 3      # before capture, the select's own target, after Enter
    assert ex.log.count(("scroll_state",)) == 4                  # baseline + one per action


def test_no_scroll_no_extra_rect_calls(tmp_path):
    clock = Clock()
    ex = ScrollingExcel()
    events = [{"t": 1.0, "beat": "b1", "index": 0, "do": "move", "cell": "Setup!D5"},
              {"t": 2.0, "beat": "b1", "index": 1, "do": "key", "combo": "cmd+c"}]
    recorder.run(events, excel=ex, kdrec=FakeKdrec(clock), out_dir=str(tmp_path / "out"),
                 clock=clock.now, sleep=clock.sleep, kill_file=str(tmp_path / "STOP"),
                 refs=["Setup!C11"])
    assert [c for c in ex.log if c[0] == "rect"] == [("rect", "Setup!C11"), ("rect", "Setup!D5")]


def test_script_scroll_state_reads_row_and_column():
    from walkthrough import excel
    s = excel.script_scroll_state(WB)
    assert "scroll row of active window" in s and "scroll column of active window" in s


# ---- minors: kill file during waits, hidden titles, rehearse_stage abort ---------------------

def test_kill_file_during_end_hold_aborts(tmp_path):
    clock = Clock()
    kill = tmp_path / "STOP"
    orig = clock.sleep

    def sleep(d):
        orig(d)
        if clock.t > clock_start + 5.0:
            kill.write_text("")

    clock_start = clock.t
    kd = FakeKdrec(clock)
    with pytest.raises(recorder.RunAborted, match="end hold"):
        recorder.run(EVENTS, excel=FakeExcel(), kdrec=kd, out_dir=str(tmp_path / "out"),
                     clock=clock.now, sleep=sleep, kill_file=str(kill), refs=[], end_t=30.0)
    assert kd.recordings[0].stopped
    assert len(read_events(tmp_path)) == 3
    assert clock.t < clock_start + 6.0                   # stopped promptly, not at 30 s


def test_hidden_window_titles_abort_with_screen_recording_hint(tmp_path):
    clock = Clock()
    kd = FakeKdrec(clock)
    f = kd.front_ok()
    f.update(titles_visible=False, title="")
    kd.fronts = [f]
    with pytest.raises(recorder.RunAborted, match="Screen Recording"):
        live(tmp_path, kd=kd)


def test_rehearse_stage_reports_abort(tmp_path, monkeypatch, capsys):
    import build_walkthrough as bw
    from walkthrough import excel, kdrec
    monkeypatch.setattr(spec_mod, "load", lambda p: {"slug": "demo", "beats": [
        {"id": "b1", "narration": "x", "actions": [], "expect": {"A!B2": 1}}],
        "source": "s", "source_md5": "m"})
    monkeypatch.setattr(kdrec, "build", lambda: None)
    closed = []
    monkeypatch.setattr(excel, "open_copy", lambda *a, **k: None)
    monkeypatch.setattr(excel, "pin", lambda *a, **k: None)
    monkeypatch.setattr(excel, "close_no_save", lambda: closed.append(1))

    def boom(*a, **k):
        raise recorder.RunAborted("focus lost: frontmost app is com.apple.finder")

    monkeypatch.setattr(recorder, "run", boom)
    rc = bw.rehearse_stage("x.yaml", out_root=str(tmp_path))
    assert rc == 4 and closed == [1]
    assert "ABORTED: focus lost" in capsys.readouterr().err
    assert not (tmp_path / "demo" / "frozen.json").exists()


def test_record_preflight_compares_per_beat(tmp_path):
    import build_walkthrough as bw
    # the same ref is expected to hold different values before and after an edit
    spec = {"slug": "demo", "beats": [
        {"id": "before", "narration": "x", "expect": {"Setup!C11": 0.05}},
        {"id": "after", "narration": "y", "expect": {"Setup!C11": 0.0525}}]}
    root = tmp_path / "demo"
    audio = root / "audio"
    audio.mkdir(parents=True)
    (audio / "durations.json").write_text('{"0": 1.0, "1": 1.0}')
    for i in range(2):
        (audio / f"scene_{i:02d}.wav").write_bytes(b"RIFF")
        (audio / f"scene_{i:02d}.words.json").write_text("[]")
    final = {"Setup!C11": 0.0525}
    (root / "frozen.json").write_text(json.dumps(spec_mod.frozen_doc(
        spec, {"before": {"Setup!C11": 0.05}, "after": {"Setup!C11": 0.0525}}, final)))
    bw.record_preflight(spec, root)
    (root / "frozen.json").write_text(json.dumps(spec_mod.frozen_doc(
        spec, {"before": {"Setup!C11": 0.0525}, "after": {"Setup!C11": 0.0525}}, final)))
    with pytest.raises(bw.RecordRefused, match=r"beat before: Setup!C11 expect 0\.05"):
        bw.record_preflight(spec, root)


def test_rehearse_same_ref_in_two_beats_kept_apart(tmp_path):
    clock = Clock()

    class Changing(FakeExcel):
        def value(self, ref):
            self.log.append(("value", ref))
            return 0.0525 if any(a[0] == "type" for a in kd.log) else 0.05

    ex = Changing()
    kd = FakeKdrec(clock)
    events = [{"beat": "before", "index": 0, "do": "select", "cell": "Setup!C11"},
              {"beat": "after", "index": 0, "do": "type", "text": "5.25", "enter": True}]
    got = recorder.run(events, excel=ex, kdrec=kd, out_dir=str(tmp_path / "out"),
                       rehearse=True, kill_file=str(tmp_path / "STOP"),
                       expects={"before": {"Setup!C11": 0.05}, "after": {"Setup!C11": 0.0525}},
                       clock=clock.now, sleep=clock.sleep)
    assert got == {"before": {"Setup!C11": 0.05}, "after": {"Setup!C11": 0.0525}}


def test_pixel_rect_conversion():
    assert recorder.to_pixels((36.0, 60.0, 10.0, 5.0), FRAME, 2.0) == {
        "x": 0.0, "y": 0.0, "w": 20.0, "h": 10.0}


# ---- spec helpers ---------------------------------------------------------------------------

SPEC = {"beats": [
    {"id": "b1", "narration": "x", "camera": {"focus": "Setup!C11", "zoom": 1.6},
     "actions": [{"on": {"word": "rate"}, "do": "select", "cell": "Setup!C11"},
                 {"on": {"word": "x"}, "do": "tab", "sheet": "Schedule"}],
     "expect": {"Setup!C11": 0.0525}},
    {"id": "b2", "narration": "y", "camera": {"focus": "window"},
     "actions": [{"on": {"word": "y"}, "do": "scroll", "to": "Schedule!A40"},
                 {"on": {"word": "y"}, "do": "select", "range": "Schedule!B2:C4"},
                 {"on": {"word": "y"}, "do": "move", "cell": "Schedule!D5"}]},
]}


def test_actions_in_order_keeps_spec_order_without_timing():
    ev = spec_mod.actions_in_order(SPEC)
    assert [(e["beat"], e["index"], e["do"]) for e in ev] == [
        ("b1", 0, "select"), ("b1", 1, "tab"), ("b2", 0, "scroll"), ("b2", 1, "select"),
        ("b2", 2, "move")]
    assert all("t" not in e and "on" not in e for e in ev)


def test_refs_in_spec():
    assert spec_mod.refs_in(SPEC) == ["Setup!C11", "Schedule!A40", "Schedule!B2:C4",
                                     "Schedule!D5"]


def test_expects_by_beat():
    assert spec_mod.expects(SPEC) == {"b1": {"Setup!C11": 0.0525}}


def test_values_match():
    assert recorder.values_match(0.0525, 0.0525000000001)
    assert not recorder.values_match(0.0525, 0.05)
    assert recorder.values_match("Total", "Total")
    assert recorder.values_match(0, 0.0)
    assert not recorder.values_match(None, 0)


# ---- R5 and the excel helpers the recorder uses (pure parts) --------------------------------

TAB_STRIP = os.path.join(os.path.dirname(__file__), "fixtures", "excel-tab-strip.png")
TAB_SHEETS = ["Instructions", "Setup", "Lease Data", "Payment Schedule", "Lease Schedule",
              "JE Generator", "Rollforward", "Reconciliation", "Dashboard"]


def test_tab_blocks_on_real_colour_coded_strip():
    # A real capture (ASC 842 proof run), cropped to the bottom 200 px of a 2880 px wide
    # window and downscaled x0.5, so scale 1.0 here. Tabs are colour-coded and the ACTIVE
    # one (Lease Schedule) is pale green: colour cannot identify a tab, segmentation must.
    pytest.importorskip("numpy")
    pytest.importorskip("PIL")
    from walkthrough import excel
    blocks = excel.find_tab_blocks(TAB_STRIP, scale=1.0)
    assert len(blocks) == 9
    xs = [(x0 + x1) / 2 for x0, _, x1, _ in blocks]
    assert xs == sorted(xs)
    # "Setup" is the blue tab at about x 164-236 (328-472 at full size)
    x0, y0, x1, y1 = blocks[1]
    assert 155 <= x0 <= 172 and 228 <= x1 <= 245
    assert 190 < (x0 + x1) / 2 < 210
    assert 45 <= y0 <= 52 and 64 <= y1 <= 72                     # the tab row, not status
    # the active (pale) tab is found too: Lease Schedule ~ 478-607
    lx0, _, lx1, _ = blocks[4]
    assert 470 <= lx0 <= 485 and 600 <= lx1 <= 615
    # nothing right of Dashboard (the "+" at ~ 1040 is a glyph, not a tab)
    assert blocks[-1][2] < 1030


def test_tabs_from_frame_maps_blocks_to_visible_sheets_in_order():
    pytest.importorskip("numpy")
    pytest.importorskip("PIL")
    from walkthrough import excel
    frame = {"x": 36.0, "y": 33.0, "w": 1440.0, "h": 860.0}
    tabs = excel.tabs_from_frame(TAB_STRIP, frame, 1.0, TAB_SHEETS)
    assert list(tabs) == TAB_SHEETS
    x, y, w, h = tabs["Setup"]
    assert 36 + 190 < x + w / 2 < 36 + 210


def test_tabs_from_frame_refuses_count_mismatch():
    pytest.importorskip("numpy")
    pytest.importorskip("PIL")
    from walkthrough import excel
    frame = {"x": 0.0, "y": 0.0, "w": 1440.0, "h": 860.0}
    with pytest.raises(excel.ExcelError, match="9 sheet tab"):
        excel.tabs_from_frame(TAB_STRIP, frame, 1.0, TAB_SHEETS[:8])


def test_lone_border_row_below_strip_is_not_the_strip():
    # live frame 3 s into the proof take: a single tab-border row under the strip qualified
    # as "lowest block" and produced 2 bogus tabs; a strip must be TAB_MIN_H_PT tall
    np = pytest.importorskip("numpy")
    from PIL import Image
    from walkthrough import excel
    a = np.asarray(Image.open(TAB_STRIP).convert("RGB")).copy()
    a[80] = a[60]                                   # one strip-like row in the status bar
    blocks = excel.find_tab_blocks(a, scale=1.0)
    assert len(blocks) == 9 and blocks[1][3] <= 72


def test_tab_blocks_none_on_blank_frame():
    np = pytest.importorskip("numpy")
    from walkthrough import excel
    assert excel.find_tab_blocks(np.full((200, 600, 3), 238, dtype="uint8"), 2.0) == []


def test_tab_rect_needs_calibrated_tab(monkeypatch):
    from walkthrough import excel
    monkeypatch.setattr(excel, "_state", {"name": WB, "tabs": {"Setup": (1, 2, 3, 4)}})
    assert excel.tab_rect("Setup") == (1, 2, 3, 4)
    with pytest.raises(excel.ExcelError, match="Schedule"):
        excel.tab_rect("Schedule")


def test_per_action_scripts_never_activate_anything():
    # Root cause of live attempt 5: grid_signature (run in every pre-action check) did
    # `activate object workbook`, which flipped Excel back to pin()'s starting sheet after
    # the recorder's tab click, so the next cell_rect hit "Setup is not the active sheet".
    # Every script the recorder issues between actions must be read-only.
    from walkthrough import excel
    scripts = [excel.script_grid_signature(WB), excel.script_scroll_state(WB),
               excel.script_active_sheet_name(WB), excel.script_geometry("Setup!C11", WB),
               excel.script_value("Setup!C11", WB), excel.script_scroll_to("Setup!A40", WB)]
    for sc in scripts:
        assert "activate" not in sc, sc


def test_script_grid_signature_reads_usable_area():
    from walkthrough import excel
    s = excel.script_grid_signature(WB)
    assert "usable width of active window" in s and "usable height of active window" in s


def test_script_scroll_to_sets_scroll_row_and_column():
    from walkthrough import excel
    s = excel.script_scroll_to("Schedule!AB40", WB)
    assert "set scroll row of active window to 40" in s
    assert "set scroll column of active window to 28" in s
    assert "is not the active sheet" in s


def test_workbook_name(monkeypatch):
    from walkthrough import excel
    monkeypatch.setattr(excel, "_state", {"name": WB})
    assert excel.workbook_name() == WB


def test_universal_control_blip_is_tolerated_then_aborts_if_it_stays():
    from walkthrough import recorder
    excel_front = {"app": recorder.EXCEL_BUNDLE, "title": "Book.xlsx", "titles_visible": True,
                   "bounds": {"x": 0, "y": 0, "w": 10, "h": 10}, "windows": []}
    uc = {"app": recorder.UNIVERSAL_CONTROL, "title": "", "titles_visible": True, "windows": []}

    class K:
        def __init__(self, seq): self.seq = list(seq)
        def run(self, *a): return self.seq.pop(0) if len(self.seq) > 1 else self.seq[0]

    class E:
        def workbook_name(self): return "Book.xlsx"
        def dialog_present(self): return None
        def grid_signature(self): return (1.0,)

    r = recorder._Run(E(), K([uc, uc, excel_front]), "/tmp", None, None, lambda s: None, True)
    r.name = "Book.xlsx"
    try:
        r.check("blip")
    except recorder.RunAborted as e:
        assert "focus lost" not in str(e), e
    r2 = recorder._Run(E(), K([uc]), "/tmp", None, None, lambda s: None, True)
    r2.name = "Book.xlsx"
    with pytest.raises(recorder.RunAborted, match="focus lost"):
        r2.check("stuck")


# ---- final review, Important 3: focus/kill checked immediately before every input ----------

def test_every_click_type_and_key_carries_excel_bundle_guard(tmp_path):
    _, kd, _ = live(tmp_path)
    inputs = [a for a in kd.log if a[0] in ("click", "type", "key")]
    assert [a[0] for a in inputs] == ["click", "click", "type", "key"]
    for a in inputs:
        assert a[a.index("--bundle") + 1] == "com.microsoft.Excel"


def test_kill_file_between_glide_and_click_stops_before_click(tmp_path):
    clock = Clock()
    kill = tmp_path / "STOP"

    def on_action(kd, args):
        if args[0] == "move":
            kill.write_text("")

    kd = FakeKdrec(clock, on_action=on_action)
    with pytest.raises(recorder.RunAborted, match="kill file"):
        live(tmp_path, kd=kd)
    assert not [a for a in kd.log if a[0] == "click"]


def test_kill_file_during_typing_stops_before_return(tmp_path):
    clock = Clock()
    kill = tmp_path / "STOP"

    def on_action(kd, args):
        if args[0] == "type":
            kill.write_text("")

    kd = FakeKdrec(clock, on_action=on_action)
    with pytest.raises(recorder.RunAborted, match="kill file"):
        live(tmp_path, kd=kd)
    assert [a for a in kd.log if a[0] == "type"]
    assert not [a for a in kd.log if a[0] == "key"]


def test_kdrec_guard_exit_aborts_the_take(tmp_path):
    from walkthrough import kdrec as kdrec_mod
    clock = Clock()

    def on_action(kd, args):
        if args[0] == "click":
            raise kdrec_mod.KdrecError("frontmost app is com.apple.Terminal, not "
                                       "com.microsoft.Excel: input not posted")

    kd = FakeKdrec(clock, on_action=on_action)
    with pytest.raises(recorder.RunAborted, match="input not posted"):
        live(tmp_path, kd=kd)
    assert kd.recordings[0].stopped
