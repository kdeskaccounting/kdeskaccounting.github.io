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
    def __init__(self, owner, title, fps, out):
        self.owner, self.title, self.fps, self.out = owner, title, fps, out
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

    def Recording(self, title, fps, out):
        r = FakeRecording(self, title, fps, out)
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

    def active_sheet(self):
        return self.active

    def cell_rect(self, ref):
        self.log.append(("rect", ref))
        return (100.0, 200.0, 64.0, 20.0)

    def tab_rect(self, sheet):
        self.log.append(("tab", sheet))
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
    assert acts[1] == ("click",)
    assert acts[2][:5] == ("move", "--x", "132", "--y", "210")
    assert acts[3] == ("click",)
    assert acts[4][:3] == ("type", "--text", "5.25")
    assert acts[5] == ("key", "--combo", "return")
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
    assert got == {"Setup!C11": 0.0525, "Schedule!F40": 0.0}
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
    assert got == {"A!B2": 1.0, "Setup!C11": 2.0}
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
    (root / "frozen.json").write_text(json.dumps({"Setup!C11": 0.05}))
    with pytest.raises(bw.RecordRefused, match="Setup!C11"):
        bw.record_preflight(spec, root)
    (root / "frozen.json").write_text(json.dumps({"Setup!C11": 0.0525}))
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


# ---- R6: rects.json -------------------------------------------------------------------------

def test_rects_json_in_window_pixels(tmp_path):
    live(tmp_path)
    data = json.loads((tmp_path / "out" / "rects.json").read_text())
    assert data["window_frame"] == FRAME
    assert data["scale"] == 2.0
    # global points (100, 200, 64, 20) minus frame origin (36, 60), x2 Retina
    assert data["rects"]["Setup!C11"] == {"x": 128.0, "y": 280.0, "w": 128.0, "h": 40.0}
    assert data["missing"] == []


def test_rects_for_other_sheet_wait_until_it_is_active(tmp_path):
    clock = Clock()
    ex = FakeExcel(active="Intro")
    res = recorder.run(EVENTS, excel=ex, kdrec=FakeKdrec(clock), out_dir=str(tmp_path / "out"),
                       clock=clock.now, sleep=clock.sleep, kill_file=str(tmp_path / "STOP"),
                       refs=["Setup!C11", "Other!A1"])
    data = json.loads((tmp_path / "out" / "rects.json").read_text())
    assert "Setup!C11" in data["rects"]          # measured after the tab to Setup
    assert data["missing"] == ["Other!A1"]
    first_rect = ex.log.index(("rect", "Setup!C11"))
    assert ex.log.index(("tab", "Setup")) < first_rect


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

def _tab_frame(np):
    a = np.full((400, 600, 3), 255, dtype="uint8")
    green = (33, 115, 70)
    a[48:52, 100:200] = green                    # a cell selection near the top: not a tab
    a[350:360, 220:300:3] = green                # tab name text (sparse)
    a[370:374, 200:320] = green                  # the active tab's underline
    return a


def test_find_active_tab_in_bottom_band():
    np = pytest.importorskip("numpy")
    from walkthrough import excel
    assert excel.find_active_tab(_tab_frame(np), scale=2.0) == (200, 350, 320, 374)


def test_find_active_tab_none_when_no_green_in_band():
    np = pytest.importorskip("numpy")
    from walkthrough import excel
    a = np.full((400, 600, 3), 255, dtype="uint8")
    assert excel.find_active_tab(a, scale=2.0) is None


def test_tab_points_from_frame():
    np = pytest.importorskip("numpy")
    from walkthrough import excel
    frame = {"x": 36.0, "y": 60.0, "w": 300.0, "h": 200.0}
    assert excel.tab_points(_tab_frame(np), frame, 2.0) == (136.0, 235.0, 60.0, 12.0)


def test_tab_rect_needs_calibrated_tab(monkeypatch):
    from walkthrough import excel
    monkeypatch.setattr(excel, "_state", {"name": WB, "tabs": {"Setup": (1, 2, 3, 4)}})
    assert excel.tab_rect("Setup") == (1, 2, 3, 4)
    with pytest.raises(excel.ExcelError, match="Schedule"):
        excel.tab_rect("Schedule")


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
