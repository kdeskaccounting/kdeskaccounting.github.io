"""Final-review fixes: frozen.json is tied to its source and script (Important 2a), `record`
reads the final state back before closing (2b), a failed close never masks the abort (minor
8). FAKES only: nothing here touches Excel, the screen or the network."""
import json

import pytest

from walkthrough import recorder, spec as spec_mod

SPEC = {"slug": "demo", "source": "s.xlsx", "source_md5": "abc123", "beats": [
    {"id": "before", "narration": "x", "actions": [{"do": "select", "cell": "Setup!C11"}],
     "expect": {"Setup!C11": 0.05}},
    {"id": "after", "narration": "y",
     "actions": [{"do": "type", "text": "5.25", "enter": True}],
     "expect": {"Setup!C11": 0.0525, "Sched!B2": 100.0}}]}
VALUES = {"before": {"Setup!C11": 0.05}, "after": {"Setup!C11": 0.0525, "Sched!B2": 100.0}}
FINAL = {"Setup!C11": 0.0525, "Sched!B2": 100.0}


def _copy(spec):
    return json.loads(json.dumps(spec))


def _audio(root, n=2):
    audio = root / "audio"
    audio.mkdir(parents=True, exist_ok=True)
    (audio / "durations.json").write_text(json.dumps({str(i): 1.0 for i in range(n)}))
    for i in range(n):
        (audio / f"scene_{i:02d}.wav").write_bytes(b"RIFF")
        (audio / f"scene_{i:02d}.words.json").write_text("[]")
    return audio


def _freeze(root, spec=SPEC, values=VALUES, final=FINAL):
    root.mkdir(parents=True, exist_ok=True)
    (root / "frozen.json").write_text(json.dumps(spec_mod.frozen_doc(spec, values, final)))


# ---- spec helpers ---------------------------------------------------------------------------

def test_beats_hash_is_stable_and_covers_narration_actions_expects():
    h = spec_mod.beats_hash(SPEC)
    assert h == spec_mod.beats_hash(_copy(SPEC)) and len(h) == 64
    for change in (lambda s: s["beats"][0].update(narration="z"),
                   lambda s: s["beats"][1]["actions"][0].update(text="6"),
                   lambda s: s["beats"][1]["expect"].update({"Sched!B2": 101.0}),
                   lambda s: s["beats"].pop()):
        s = _copy(SPEC)
        change(s)
        assert spec_mod.beats_hash(s) != h


def test_beats_hash_ignores_camera_and_captions():
    s = _copy(SPEC)
    s["beats"][0]["camera"] = {"focus": "Setup!C11", "zoom": 1.4}
    s["beats"][0]["caption"] = {"text": "x"}
    assert spec_mod.beats_hash(s) == spec_mod.beats_hash(SPEC)


def test_frozen_doc_and_values_read_both_formats():
    doc = spec_mod.frozen_doc(SPEC, VALUES, FINAL)
    assert doc["source_md5"] == "abc123" and doc["beats_sha256"] == spec_mod.beats_hash(SPEC)
    assert doc["final"] == FINAL
    assert spec_mod.frozen_values(doc) == VALUES
    assert spec_mod.frozen_values(VALUES) == VALUES          # old {beat: {ref: v}} shape
    assert spec_mod.frozen_values(None) == {}


def test_final_refs_unique_in_spec_order():
    assert spec_mod.final_refs(SPEC) == ["Setup!C11", "Sched!B2"]


# ---- record_preflight (2a) ------------------------------------------------------------------

def test_preflight_accepts_matching_frozen(tmp_path):
    import build_walkthrough as bw
    root = tmp_path / "demo"
    _audio(root)
    _freeze(root)
    assert bw.record_preflight(SPEC, root) == root / "audio"


def test_preflight_refuses_old_format_frozen(tmp_path):
    import build_walkthrough as bw
    root = tmp_path / "demo"
    _audio(root)
    (root / "frozen.json").write_text(json.dumps(VALUES))
    with pytest.raises(bw.RecordRefused, match="re-run `rehearse`"):
        bw.record_preflight(SPEC, root)


def test_preflight_refuses_when_source_changed(tmp_path):
    import build_walkthrough as bw
    root = tmp_path / "demo"
    _audio(root)
    _freeze(root)
    bumped = _copy(SPEC)
    bumped["source_md5"] = "def456"
    with pytest.raises(bw.RecordRefused, match="source_md5.*re-run `rehearse`"):
        bw.record_preflight(bumped, root)


def test_preflight_refuses_when_script_changed(tmp_path):
    import build_walkthrough as bw
    root = tmp_path / "demo"
    _audio(root)
    _freeze(root)
    edited = _copy(SPEC)
    edited["beats"][1]["actions"][0]["text"] = "6.00"       # expects unchanged
    with pytest.raises(bw.RecordRefused, match="beats.*re-run `rehearse`"):
        bw.record_preflight(edited, root)


def test_preflight_refuses_frozen_without_final_values(tmp_path):
    import build_walkthrough as bw
    root = tmp_path / "demo"
    _audio(root)
    _freeze(root, final={"Setup!C11": 0.0525})                # Sched!B2 missing
    with pytest.raises(bw.RecordRefused, match="Sched!B2"):
        bw.record_preflight(SPEC, root)


# ---- stage harness --------------------------------------------------------------------------

class FakeExcelMod:
    def __init__(self, values=None, close_raises=None):
        self.values = dict(values or {})
        self.close_raises = close_raises
        self.log = []

    def open_copy(self, *a, **k):
        self.log.append("open")

    def pin(self, *a, **k):
        self.log.append("pin")

    def select(self, *a, **k):
        pass

    def parse_ref(self, ref):
        from walkthrough import excel
        return excel.parse_ref(ref)

    def value(self, ref):
        self.log.append(("value", ref))
        return self.values.get(ref)

    def close_no_save(self):
        self.log.append("close")
        if self.close_raises:
            raise self.close_raises


@pytest.fixture
def stage(monkeypatch, tmp_path):
    import build_walkthrough as bw
    from walkthrough import excel, kdrec, timeline
    import contextlib

    def setup(spec=SPEC, values=FINAL, close_raises=None, run=None):
        fx = FakeExcelMod(values, close_raises)
        monkeypatch.setattr(spec_mod, "load", lambda p: _copy(spec))
        monkeypatch.setattr(kdrec, "build", lambda: None)
        for name in ("open_copy", "pin", "select", "value", "close_no_save"):
            monkeypatch.setattr(excel, name, getattr(fx, name))
        monkeypatch.setattr(timeline, "build", lambda s, a: [])
        monkeypatch.setattr(timeline, "beat_bounds", lambda a: [(0.0, 1.0), (1.0, 2.0)])
        monkeypatch.setattr(bw, "caffeinated", contextlib.nullcontext)
        monkeypatch.setattr(bw, "BUILD", tmp_path / "build")
        monkeypatch.setattr(recorder, "run", run or (lambda *a, **k: {
            "events": 0, "stop": {}, "missing_rects": []}))
        return fx

    return setup


# ---- rehearse writes the tied frozen.json ---------------------------------------------------

def test_rehearse_writes_source_hash_and_final_values(stage, tmp_path):
    import build_walkthrough as bw
    stage(run=lambda *a, **k: {b: dict(v) for b, v in VALUES.items()})
    assert bw.rehearse_stage("x.yaml", out_root=str(tmp_path)) == 0
    doc = json.loads((tmp_path / "demo" / "frozen.json").read_text())
    assert doc["format"] == spec_mod.FROZEN_FORMAT
    assert doc["source_md5"] == "abc123"
    assert doc["beats_sha256"] == spec_mod.beats_hash(SPEC)
    assert doc["beats"] == VALUES and doc["final"] == FINAL


# ---- record reads the final state back (2b) ---------------------------------------------------

def _ready(tmp_path):
    root = tmp_path / "demo"
    _audio(root)
    _freeze(root)
    return root


def test_record_reads_back_final_values_before_close(stage, tmp_path, capsys):
    import build_walkthrough as bw
    root = _ready(tmp_path)
    fx = stage()
    assert bw.record_stage("x.yaml", out_root=str(tmp_path)) == 0
    reads = [i for i, c in enumerate(fx.log) if isinstance(c, tuple)]
    assert {fx.log[i][1] for i in reads} == set(FINAL)
    assert max(reads) < fx.log.index("close")
    assert not (root / "record" / "ABORTED").exists()


def test_record_aborts_on_final_value_mismatch(stage, tmp_path, capsys):
    import build_walkthrough as bw
    root = _ready(tmp_path)
    (root / "record").mkdir()
    fx = stage(values={"Setup!C11": 0.0525, "Sched!B2": 99.0})   # a typed input misfired
    assert bw.record_stage("x.yaml", out_root=str(tmp_path)) == 4
    err = capsys.readouterr().err
    assert "ABORTED" in err and "Sched!B2" in err and "99.0" in err
    assert "close" in fx.log
    assert "Sched!B2" in (root / "record" / "ABORTED").read_text()


def test_record_final_check_uses_rehearse_tolerance(stage, tmp_path):
    import build_walkthrough as bw
    _ready(tmp_path)
    stage(values={"Setup!C11": 0.0525 * (1 + 1e-12), "Sched!B2": 100.0})
    assert bw.record_stage("x.yaml", out_root=str(tmp_path)) == 0


# ---- a failed close never masks the abort (minor 8) -----------------------------------------

def _abort(*a, **k):
    raise recorder.RunAborted("focus lost: frontmost app is com.apple.finder")


def test_rehearse_abort_survives_failed_close(stage, tmp_path, capsys):
    import build_walkthrough as bw
    from walkthrough import excel
    stage(run=_abort, close_raises=excel.ExcelError("still open after close; temp copy kept"))
    assert bw.rehearse_stage("x.yaml", out_root=str(tmp_path)) == 4
    err = capsys.readouterr().err
    assert "ABORTED: focus lost" in err and "temp copy kept" in err


def test_record_abort_survives_failed_close(stage, tmp_path, capsys):
    import build_walkthrough as bw
    from walkthrough import excel
    _ready(tmp_path)
    stage(run=_abort, close_raises=excel.ExcelError("osascript timed out"))
    assert bw.record_stage("x.yaml", out_root=str(tmp_path)) == 4
    err = capsys.readouterr().err
    assert "ABORTED: focus lost" in err and "osascript timed out" in err


def test_record_failed_close_after_good_take_is_reported(stage, tmp_path, capsys):
    import build_walkthrough as bw
    from walkthrough import excel
    _ready(tmp_path)
    stage(close_raises=excel.ExcelError("still open after close"))
    rc = bw.record_stage("x.yaml", out_root=str(tmp_path))
    assert rc != 0
    assert "still open after close" in capsys.readouterr().err
