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


def _mask_out_rect():
    """The mask rect in output pixels at the constant camera."""
    cam = camera.at(KEYS, 0.0)
    x0, y0, x1, y1 = camera.window_box(cam, *WIN)
    s = (x1 - x0) / WIN[0]
    r = MASK["rect"]
    return (int(x0 + r[0] * s), int(y0 + r[1] * s), int(x0 + (r[0] + r[2]) * s),
            int(y0 + (r[1] + r[3]) * s))


def _make_video(path, audio, unmasked_frames=()):
    np = pytest.importorskip("numpy")
    w, h = camera.FRAME_W, camera.FRAME_H
    rx0, ry0, rx1, ry1 = _mask_out_rect()
    rng = np.random.default_rng(1)
    p = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}",
         "-r", str(FPS), "-i", "-", "-i", str(audio), "-c:v", "libx264", "-crf", "12",
         "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)],
        stdin=subprocess.PIPE)
    for i in range(FRAMES):
        f = np.zeros((h, w, 3), "uint8")
        f[:] = FRAME_BG
        f[ry0:ry1, rx0:rx1] = MASK["fill"]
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
