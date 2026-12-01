"""verify.run: sync, motion, mask scan, loudness, numbers, contact sheet - tiny synthetic
videos (a few frames via ffmpeg), nothing live."""
import copy
import subprocess

import pytest

from walkthrough import camera, retime, verify

WIN = (480, 300)
MASK = {"rect": [300, 0, 180, 30], "fill": [40, 40, 40], "window": list(WIN)}
KEYS = [(0.0, 1.0, 240.0, 150.0), (10.0, 1.0, 240.0, 150.0)]
FRAMES, FPS = 6, 30
FRAME_BG = (30, 60, 100)


def _events():
    return [{"event_index": 0, "target_t": 0.0, "actual_start": 0.0, "actual_end": 0.1,
             "beat": "b", "do": "tab"},
            {"event_index": 1, "target_t": 0.1, "actual_start": 0.1, "actual_end": 0.15,
             "beat": "b", "do": "select"}]


def _spec(caption="One rate", narration="The rate is 5.25 percent."):
    return {"beats": [{"id": "b", "narration": narration, "caption": {"text": caption}}]}


def _mask_out_rect(mask=MASK):
    """The mask rect in output pixels at the constant camera."""
    cam = camera.at(KEYS, 0.0)
    x0, y0, x1, y1 = camera.window_box(cam, *WIN)
    s = (x1 - x0) / WIN[0]
    r = mask["rect"]
    return (int(x0 + r[0] * s), int(y0 + r[1] * s), int(x0 + (r[0] + r[2]) * s),
            int(y0 + (r[1] + r[3]) * s))


WIDE_MASK = {"rect": [400, 0, 80, 12], "fill": [40, 40, 40], "window": list(WIN)}


def _make_video(path, audio, unmasked_frames=(), mask=MASK, lead=0, nframes=FRAMES,
                corner_px=0):
    """`lead` title-card frames (flat) first; `unmasked_frames` are video frame indices;
    `corner_px`: the rect's top-right corner shows backdrop-like noise (rounded window)."""
    np = pytest.importorskip("numpy")
    w, h = camera.FRAME_W, camera.FRAME_H
    rx0, ry0, rx1, ry1 = _mask_out_rect(mask)
    rng = np.random.default_rng(1)
    p = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}",
         "-r", str(FPS), "-i", "-", "-i", str(audio), "-c:v", "libx264", "-crf", "12",
         "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)],
        stdin=subprocess.PIPE)
    for i in range(lead + nframes):
        f = np.zeros((h, w, 3), "uint8")
        f[:] = FRAME_BG
        if i >= lead:
            f[ry0:ry1, rx0:rx1] = mask["fill"]
            if corner_px:                   # backdrop noise outside the rounded corner arc
                r = corner_px
                x0f, y0f, x1f, _ = camera.window_box(camera.at(KEYS, 0.0), *WIN)
                ys, xs = np.mgrid[ry0:ry0 + r, rx1 - r:rx1 + 1]
                out = np.hypot(xs + .5 - (x1f - r), ys + .5 - (y0f + r)) > r
                blk = f[ry0:ry0 + r, rx1 - r:rx1 + 1]
                blk[out] = rng.integers(0, 256, (int(out.sum()), 3), "uint8")
        if i in unmasked_frames:
            f[ry0:ry1, rx0:rx1] = rng.integers(0, 256, (ry1 - ry0, rx1 - rx0, 3), "uint8")
        p.stdin.write(f.tobytes())
    p.stdin.close()
    assert p.wait() == 0


@pytest.fixture(scope="module")
def audio(tmp_path_factory):
    """A sine tuned to -16 LUFS."""
    d = tmp_path_factory.mktemp("aud")
    raw, fixed = d / "raw.wav", d / "a.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                    "sine=frequency=300:duration=5", "-ar", "48000", "-ac", "2", str(raw)],
                   check=True)
    lufs, _ = verify.measure_loudness(raw)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(raw), "-af",
                    f"volume={-16.0 - lufs:.3f}dB", str(fixed)], check=True)
    return fixed


@pytest.fixture(scope="module")
def clean(tmp_path_factory, audio):
    d = tmp_path_factory.mktemp("clean")
    out = d / "w.mp4"
    _make_video(out, audio)
    return out


def _run(out, **kw):
    ev = kw.pop("events", _events())
    segs = kw.pop("segments", retime.plan(ev, duration=0.2))
    args = dict(keys=KEYS, offset=0.0, frozen={"b": {"Setup!C11": 0.0525}},
                contact_png=str(out) + ".png")
    args.update(kw)
    spec = args.pop("spec", _spec())
    return verify.run(str(out), ev, segs, spec, kw.get("mask", MASK), **{
        k: v for k, v in args.items() if k != "mask"})


def test_clean_synthetic_passes(clean):
    res = _run(clean)
    assert res["failures"] == [] and res["ok"] is True
    import os
    assert os.path.getsize(res["contact_sheet"]) > 0


def test_mask_scan_flags_unmasked_frame(tmp_path, audio):
    out = tmp_path / "bad.mp4"
    _make_video(out, audio, unmasked_frames=(2, 3))
    res = _run(out)
    assert not res["ok"]
    msg = [f for f in res["failures"] if f.startswith("mask")]
    assert msg and "2" in msg[0] and "3" in msg[0]
    assert not any("0," in m or "[0" in m for m in msg)


def test_sync_outside_tolerance_fails(clean):
    ev = _events()
    shifted = copy.deepcopy(ev)
    shifted[0]["target_t"] = 0.4
    shifted[1]["target_t"] = 0.5
    res = _run(clean, events=ev, segments=retime.plan(shifted, duration=0.8))
    assert not res["ok"]
    assert any(f.startswith("sync") for f in res["failures"])


def test_unknown_number_in_caption_fails(clean):
    res = _run(clean, spec=_spec(caption="Rate is 7.77"))
    assert not res["ok"]
    assert any(f.startswith("numbers") and "7.77" in f for f in res["failures"])


def test_rounded_corner_backdrop_is_not_a_mask_failure(tmp_path, audio):
    out = tmp_path / "corner.mp4"
    _make_video(out, audio, mask=WIDE_MASK, corner_px=16)
    res = _run(out, mask=WIDE_MASK)
    assert not [f for f in res["failures"] if f.startswith("mask")]


def test_title_crossfade_frames_are_skipped(tmp_path, audio):
    out = tmp_path / "xfade.mp4"
    lead = 15                               # offset 0.5 s of title card
    # video frame lead+3 is inside the 12-frame crossfade; lead+14 is not
    _make_video(out, audio, unmasked_frames=(lead + 3,), lead=lead, nframes=20)
    res = _run(out, offset=0.5)
    assert not [f for f in res["failures"] if f.startswith("mask")]
    out2 = tmp_path / "xfade2.mp4"
    _make_video(out2, audio, unmasked_frames=(lead + 14,), lead=lead, nframes=20)
    res = _run(out2, offset=0.5)
    assert any(f.startswith("mask") and "29" in f for f in res["failures"])


def test_bright_element_in_top_right_band_is_flagged(tmp_path, audio):
    """Outside the corner disc, the title bar's right end is scanned (Share/avatar)."""
    np = pytest.importorskip("numpy")
    out = tmp_path / "band.mp4"
    _make_video(out, audio, mask=WIDE_MASK)
    # re-encode frame 2 with a bright block ~60 px left of the corner, in the top 14 px
    x0, y0, x1, _ = camera.window_box(camera.at(KEYS, 0.0), *WIN)
    raw = tmp_path / "band.mp4"
    bad = tmp_path / "band2.mp4"
    w, h = camera.FRAME_W, camera.FRAME_H
    rx0, ry0, rx1, ry1 = _mask_out_rect(WIDE_MASK)
    p = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}",
         "-r", "30", "-i", "-", "-i", str(audio), "-c:v", "libx264", "-crf", "12",
         "-pix_fmt", "yuv420p", "-c:a", "aac", str(bad)], stdin=subprocess.PIPE)
    for i in range(FRAMES):
        f = np.zeros((h, w, 3), "uint8")
        f[:] = FRAME_BG
        f[ry0:ry1, rx0:rx1] = WIDE_MASK["fill"]
        if i == 2:
            f[ry0 + 3:ry0 + 17, rx1 - 120:rx1 - 60] = 255
        p.stdin.write(f.tobytes())
    p.stdin.close()
    assert p.wait() == 0
    res = _run(bad, mask=WIDE_MASK)
    msg = [f for f in res["failures"] if f.startswith("mask")]
    assert msg and "2" in msg[0]


def _spec_with(narration="", caption="", product="ASC 842 Lease Accounting Workbook"):
    return {"product": product, "workbook_name": "ASC 842 Lease Accounting Workbook.xlsx",
            "beats": [{"id": "b", "narration": narration, "caption": {"text": caption}}]}


@pytest.mark.parametrize("text", [
    "This is the ASC 842 workbook",
    "Cite ASC 842-20-55-11 and ASC 340-40 here",
    "The 340-40 guidance",
    "Cash is down 3,500 this month",
    "About 12.5 million of liability",
    "Costs of 3 thousand and 1.2 billion",
])
def test_legit_numbers_pass(text):
    frozen = {"b": {"A!B1": -3500, "A!B2": 12500000, "A!B3": 3000, "A!B4": 1.2e9}}
    assert verify.check_numbers(_spec_with(narration=text), frozen) == []


def test_unknown_magnitude_number_fails():
    f = verify.check_numbers(_spec_with(narration="About 99 million"), {"b": {"A!B1": 12500000}})
    assert f and "99 million" in f[0]


# ---- CLI ---------------------------------------------------------------------------------

def _cli_env(tmp_path, monkeypatch, audio, spec):
    import json
    import build_walkthrough as bw
    from walkthrough import camera as cam_mod, spec as spec_mod
    root = tmp_path / "build" / spec["slug"]
    (root / "record").mkdir(parents=True)
    (root / "audio").mkdir()
    monkeypatch.setattr(bw, "BUILD", tmp_path / "build")
    monkeypatch.setattr(spec_mod, "load", lambda p: spec)
    monkeypatch.setattr(bw, "_segments", lambda rec: retime.plan(_events(), duration=0.2))
    monkeypatch.setattr(bw, "_read_events", lambda p: _events())
    monkeypatch.setattr(cam_mod, "keyframes", lambda *a, **k: KEYS)
    mask = tmp_path / "mask.json"
    mask.write_text(json.dumps(MASK))
    return bw, root, mask


def test_cli_missing_inputs_exit_2(tmp_path, monkeypatch, audio):
    spec = dict(_spec(), slug="t")
    bw, root, mask = _cli_env(tmp_path, monkeypatch, audio, spec)
    assert bw.verify_stage("spec.yaml", mask_path=mask) == 2


def test_cli_exit_codes(tmp_path, monkeypatch, audio, clean):
    import json
    import shutil
    spec = dict(_spec(), slug="t")
    spec["beats"][0]["narration"] = "The rate is 5.25 percent."
    bw, root, mask = _cli_env(tmp_path, monkeypatch, audio, spec)
    shutil.copy(clean, root / "t.mp4")
    (root / "t.offset.json").write_text(json.dumps({"offset": 0.0}))
    for n in ("events.jsonl", "rects.json"):
        (root / "record" / n).write_text("{}")
    (root / "frozen.json").write_text(json.dumps({"b": {"Setup!C11": 0.0525}}))
    assert bw.verify_stage("spec.yaml", mask_path=mask) == 0
    spec["beats"][0]["caption"] = {"text": "Rate is 7.77"}
    assert bw.verify_stage("spec.yaml", mask_path=mask) == 1


@pytest.mark.parametrize("text", [
    "That is 842 dollars",                 # product digits are not a free-standing value
    "Between 2024-2025 it grew",           # a year range is not a citation
    "On 2026-11-23 we shipped",
    "The 340-40 amount",                   # bare NNN-NN without a standard word
])
def test_citation_pattern_not_too_loose(text):
    assert verify.check_numbers(_spec_with(narration=text), {"b": {"A!B1": 1}})


def test_scaled_number_needs_scaled_value():
    # a cell holding 99 must not vouch for "99 million"
    assert verify.check_numbers(_spec_with(narration="About 99 million"), {"b": {"A!B1": 99}})
    assert verify.check_numbers(_spec_with(narration="About 99 million"),
                                {"b": {"A!B1": 99_000_000}}) == []


def test_product_name_and_citations_still_pass():
    assert verify.check_numbers(
        _spec_with(narration="The ASC 842 Lease Accounting Workbook cites paragraph 842-20-55-11 "
                             "and Subtopic 340-40"), {}) == []


def test_check_numbers_reads_format_2_frozen_and_ignores_its_metadata():
    from walkthrough import spec as spec_mod
    spec = _spec_with(narration="Rate is 2 percent")
    doc = spec_mod.frozen_doc(spec, {"b": {"A!B1": 12500000}}, {"A!B1": 12500000})
    # "format": 2 must not count as a workbook value
    assert verify.check_numbers(spec, doc)
    ok = _spec_with(narration="About 12.5 million")
    assert verify.check_numbers(ok, spec_mod.frozen_doc(ok, {"b": {"A!B1": 12500000}}, {})) == []
