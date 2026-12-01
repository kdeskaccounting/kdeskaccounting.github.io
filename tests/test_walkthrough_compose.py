"""Compositor, account mask, cards and audio graph - synthetic frames only (R16)."""
import json
import shutil
import subprocess

import pytest

from walkthrough import audio, camera, cards, compose, retime

WIN = (480, 300)


def _pattern(size=WIN):
    np = pytest.importorskip("numpy")
    Image = pytest.importorskip("PIL.Image")
    w, h = size
    y, x = np.mgrid[0:h, 0:w]
    arr = np.stack([(x * 7) % 256, (y * 5) % 256, ((x + y) * 3) % 256], -1).astype("uint8")
    return Image.fromarray(arr, "RGB")


@pytest.fixture(scope="module")
def stage():
    pytest.importorskip("numpy")
    pytest.importorskip("PIL")
    return compose.Stage(*WIN, photo=None)


def test_affine_subpixel_differs_for_quarter_pixel_shift(stage):
    np = pytest.importorskip("numpy")
    win = _pattern()
    a = np.asarray(stage.frame(win, (1.4, 240.0, 150.0))).astype(int)
    b = np.asarray(stage.frame(win, (1.4, 240.25, 150.0))).astype(int)
    assert a.shape == (1080, 1920, 3)
    assert np.abs(a - b).sum() > 0
    # and it is a shift, not a re-render: small per-pixel differences
    assert np.abs(a - b).mean() < 20


def test_mask_applied_before_transform(stage):
    np = pytest.importorskip("numpy")
    win = _pattern()
    grey = (201, 206, 212)
    # the "account" area: a red block at the title bar's right end
    win.paste((255, 0, 0), (400, 0, 480, 24))
    win.paste(grey, (0, 0, 400, 24))
    mask = compose.calibrate_mask(win, 1.0)
    assert mask["fill"] == list(grey)
    assert mask["rect"][0] == int(round(480 * compose.MASK_X_FRAC))
    assert mask["rect"][3] == 24
    compose.apply_mask(win, mask)
    cam = (1.8, 440.0, 12.0)          # zoomed hard onto the masked corner
    out = np.asarray(stage.frame(win, cam)).astype(int)
    # where the masked window rect lands in the output
    mx, my, mw, mh = mask["rect"]
    x0, y0 = _to_out(cam, mx, my)
    x1, y1 = _to_out(cam, mx + mw, my + mh)
    region = out[max(0, int(y0)) + 2:int(y1) - 2, int(x0) + 2:min(1920, int(x1)) - 2]
    assert region.size
    red = (region[..., 0] > 200) & (region[..., 1] < 60) & (region[..., 2] < 60)
    assert not red.any(), "account area visible after the transform"
    # the masked region lands where the camera maps window (440, 12): title-bar grey
    ax, ay = camera.anchor()
    px, py = int(ax), int(ay)
    assert np.abs(out[py, px] - np.array(grey)).max() <= 3
    # sanity: unmasked, the same render shows red
    raw = _pattern()
    raw.paste((255, 0, 0), (400, 0, 480, 24))
    out2 = np.asarray(stage.frame(raw, cam)).astype(int)
    r2 = out2[max(0, int(y0)) + 2:int(y1) - 2, int(x0) + 2:min(1920, int(x1)) - 2]
    assert ((r2[..., 0] > 200) & (r2[..., 1] < 60)).any()


def _to_out(cam, wx, wy):
    s = camera.base_scale(*WIN) * cam[0]
    ax, ay = camera.anchor()
    return ax + (wx - cam[1]) * s, ay + (wy - cam[2]) * s


def test_mask_moves_with_window_not_frame():
    Image = pytest.importorskip("PIL.Image")
    img = Image.new("RGB", (100, 50), (0, 0, 0))
    compose.apply_mask(img, {"rect": [60.2, 0, 39.8, 10.5], "fill": [9, 9, 9]})
    assert img.getpixel((60, 0)) == (9, 9, 9) and img.getpixel((99, 10)) == (9, 9, 9)
    assert img.getpixel((59, 0)) == (0, 0, 0) and img.getpixel((60, 11)) == (0, 0, 0)


def test_wide_shot_matches_approved_composition(stage):
    np = pytest.importorskip("numpy")
    win = _pattern()
    out = np.asarray(stage.frame(win, camera.wide(*WIN))).astype(int)
    x0, y0, x1, y1 = camera.window_box(camera.wide(*WIN), *WIN)
    assert (y1 - y0) == pytest.approx(1080 * camera.WIDE_H_FRAC, rel=1e-6)   # height-limited
    assert (x0 + x1) / 2 == pytest.approx(960)
    # backdrop corners are navy, darker than the centre's inner colour
    assert tuple(out[2, 2]) == pytest.approx(compose.BACKDROP_OUTER, abs=3)


def test_end_card_price_comes_from_argument_not_spec():
    spec = {"product": "ASC 842 Lease Accounting Workbook", "price": "$999",
            "end_card": {"price_from_gumroad": "phxigq", "price": "$888",
                         "url": "kdeskaccounting.com/templates/asc842"}}
    doc = cards.end_html(spec, "$249")
    assert "$249" in doc
    assert "$999" not in doc and "$888" not in doc
    assert "kdeskaccounting.com/templates/asc842" in doc
    with pytest.raises(ValueError):
        cards.end_png(spec, "", "/nonexistent/x.png")


def test_card_html_escapes_and_has_brand():
    doc = cards.title_html({"product": "A <b> & Co"})
    assert "A &lt;b&gt; &amp; Co" in doc
    assert "IBM+Plex+Sans" in doc and "<svg" in doc
    assert "#0F1E33" not in doc          # ink recoloured for the navy ground
    cap = cards.caption_html("One rate drives every lease")
    assert "background:transparent" in cap
    for doc in (cards.title_html({"product": "x"}), cap):
        assert "CPA" not in doc and "audit-ready" not in doc.lower()


def _playwright_ok():
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            try:
                p.chromium.launch().close()
            except Exception:
                exe = cards._executable()
                if not exe:
                    return False
                p.chromium.launch(executable_path=exe).close()
        return True
    except Exception:
        return False


@pytest.mark.skipif(not _playwright_ok(), reason="playwright/chromium unavailable")
def test_cards_render_1920x1080(tmp_path):
    Image = pytest.importorskip("PIL.Image")
    spec = {"product": "ASC 842 Lease Accounting Workbook",
            "end_card": {"url": "kdeskaccounting.com/templates/asc842"}}
    t = Image.open(cards.title_png(spec, tmp_path / "t.png"))
    e = Image.open(cards.end_png(spec, "$249", tmp_path / "e.png"))
    c = Image.open(cards.caption_png("One rate drives every lease", tmp_path / "c.png"))
    assert t.size == e.size == c.size == (1920, 1080)
    a = c.convert("RGBA").getchannel("A")
    assert a.getpixel((5, 5)) == 0                       # transparent around the plate
    box = a.getbbox()
    assert box and box[3] > 900 and abs((box[0] + box[2]) / 2 - 960) < 4   # bottom-centre


def test_audio_graph_voice_only_and_bed():
    graph, idx = audio.audio_graph(3, 20.0, 2.5, None)
    assert idx is None
    assert "concat=n=3" in graph and "adelay=2500|2500" in graph
    assert "loudnorm=I=-16:TP=-1.5" in graph and graph.endswith("[aout]")
    import make_short
    bed = make_short.Bed(src="bed.mp3", lufs=-14.0)
    graph, idx = audio.audio_graph(2, 20.0, 2.5, bed)
    assert idx == 3
    assert "[3:a]" in graph and "sidechaincompress" in graph and "[voice]aformat" in graph
    assert "loudnorm=I=-16:TP=-1.5" in graph


def test_load_bed_optional(tmp_path):
    assert audio.load_bed(tmp_path / "absent.yaml") is None
    pytest.importorskip("yaml")
    p = tmp_path / "a.yaml"
    p.write_text("licence: x\n")
    assert audio.load_bed(p) is None
    p.write_text(f"bed: {{src: {tmp_path / 'nope.mp3'}, lufs: -14}}\n")
    with pytest.raises(audio.AudioError, match="does not exist"):
        audio.load_bed(p)


def _audio_dir(tmp_path):
    d = tmp_path / "audio"
    d.mkdir()
    (d / "durations.json").write_text(json.dumps({"0": 1.0, "1": 1.0}))
    (d / "scene_00.words.json").write_text(json.dumps(
        [{"text": "One", "start": 0.1, "end": 0.3}, {"text": "rate.", "start": 0.4, "end": 0.8}]))
    (d / "scene_01.words.json").write_text(json.dumps(
        [{"text": "Then", "start": 0.1, "end": 0.4}]))
    return d


def test_srt_from_words(tmp_path):
    d = _audio_dir(tmp_path)
    out = audio.write_srt(str(d), tmp_path / "x.srt", offset=2.5)
    text = open(out).read()
    assert "00:00:02,600 --> 00:00:03,300\nOne rate." in text
    assert "00:00:03,600 --> 00:00:03,900\nThen" in text


needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
                                  reason="ffmpeg absent")


def _synthetic_mov(path, seconds=2.0, size=WIN):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                    f"testsrc2=size={size[0]}x{size[1]}:rate=60:duration={seconds}",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)], check=True)


@needs_ffmpeg
def test_render_end_to_end_synthetic(tmp_path):
    pytest.importorskip("numpy")
    Image = pytest.importorskip("PIL.Image")
    mov = tmp_path / "capture.mov"
    _synthetic_mov(mov)
    for name, colour in (("title.png", (20, 40, 80)), ("end.png", (80, 40, 20))):
        Image.new("RGB", (1920, 1080), colour).save(tmp_path / name)
    cap = Image.new("RGBA", (1920, 1080), (0, 0, 0, 0))
    cap.paste((37, 48, 65, 240), (760, 900, 1160, 1000))
    cap.save(tmp_path / "cap.png")
    segs = retime.plan([{"event_index": 0, "target_t": 0.5, "actual_start": 0.7,
                         "actual_end": 0.9}], duration=2.0)
    keys = camera.plan([{"start": 0.0, "end": 1.6, "first_action": 0.5,
                         "rect": (300, 200, 40, 20), "zoom": 1.6}], *WIN, end_t=1.6)
    res = compose.render(str(mov), segs, keys, [(0.4, 1.6, str(tmp_path / "cap.png"))],
                         {"product": "x"}, tmp_path / "out.mp4", mask=None, photo=None,
                         title_png=tmp_path / "title.png", end_png=tmp_path / "end.png",
                         duration=1.6, log=lambda *_: None)
    n = 75 + 48 + 90
    assert res["frames"] == n
    assert res["offset"] == pytest.approx(75 / 30)       # the title card, exactly
    info = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-count_frames", "-show_entries",
         "stream=codec_type,codec_name,nb_read_frames,width,height,pix_fmt,r_frame_rate",
         "-of", "json", str(tmp_path / "out.mp4")], capture_output=True, text=True).stdout)
    v = [s for s in info["streams"] if s["codec_type"] == "video"][0]
    a = [s for s in info["streams"] if s["codec_type"] == "audio"]
    assert (v["codec_name"], v["width"], v["height"], v["pix_fmt"]) == ("h264", 1920, 1080,
                                                                        "yuv420p")
    assert v["r_frame_rate"] == "30/1" and int(v["nb_read_frames"]) == n
    assert a and a[0]["codec_name"] == "aac"
    assert not (tmp_path / "out.video.mp4").exists()


@needs_ffmpeg
def test_render_with_narration_is_loudnormed(tmp_path):
    pytest.importorskip("numpy")
    pytest.importorskip("PIL")
    mov = tmp_path / "capture.mov"
    _synthetic_mov(mov, seconds=2.2)
    d = _audio_dir(tmp_path)
    for i in range(2):
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                        "sine=frequency=220:duration=1.0", "-ar", "48000",
                        str(d / f"scene_{i:02d}.wav")], check=True)
    segs = retime.plan([], duration=2.2)
    keys = [(0.0,) + camera.wide(*WIN)]
    res = compose.render(str(mov), segs, keys, [], {"product": "x"}, tmp_path / "n.mp4",
                         photo=None, audio_dir=str(d), log=lambda *_: None)
    assert res["frames"] == 60
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                          "-of", "csv=p=0", str(tmp_path / "n.mp4")],
                         capture_output=True, text=True).stdout
    assert float(out) == pytest.approx(2.0, abs=0.05)


# ---- CLI: compose / proof -------------------------------------------------------------------

def test_gumroad_price_from_live_listing():
    import build_walkthrough as bw
    seen = {}

    def fetch(url, params):
        seen.update(params)
        return {"products": [
            {"id": "x", "short_url": "https://kdeskaccounting.gumroad.com/l/other", "price": 100},
            {"id": "y", "short_url": "https://kdeskaccounting.gumroad.com/l/phxigq",
             "price": 24900, "formatted_price": "$249"}]}
    assert bw.gumroad_price("phxigq", fetch=fetch, token="t") == "$249"
    assert seen["access_token"] == "t"
    assert bw.gumroad_price("other", fetch=fetch, token="t") == "$1"
    with pytest.raises(bw.PriceError):
        bw.gumroad_price("missing", fetch=fetch, token="t")


def test_proof_requires_mac_free():
    import build_walkthrough as bw
    called = []
    assert bw.main(["proof"], proof=lambda *a, **k: called.append(k)) == 2
    assert not called
    assert bw.main(["proof", "--compose-only"], proof=lambda *a, **k: called.append(k) or 0) == 0
    assert called and called[0]["compose_only"] is True


def test_proof_events_are_the_scripted_sequence():
    import build_walkthrough as bw
    evs = bw.PROOF_EVENTS
    assert [e["do"] for e in evs] == ["tab", "select", "type", "tab"]
    assert evs[1]["cell"] == "Setup!C11" and evs[2]["text"] == "5.25"
    assert evs[3]["sheet"] == "Lease Schedule"
    assert all(e["t"] < bw.PROOF_END_T for e in evs) and bw.PROOF_END_T == 15.0


def test_compose_refuses_without_mask(tmp_path, monkeypatch):
    import build_walkthrough as bw
    from walkthrough import spec as spec_mod
    monkeypatch.setattr(spec_mod, "load", lambda p: {"slug": "s", "product": "p", "beats": []})
    assert bw.compose_stage("x.yaml", out_root=tmp_path, mask_path=tmp_path / "none.json") == 2


@needs_ffmpeg
def test_proof_compose_synthetic_capture(tmp_path):
    pytest.importorskip("numpy")
    pytest.importorskip("PIL")
    import build_walkthrough as bw
    rec = tmp_path / "proof" / "record"
    rec.mkdir(parents=True)
    _synthetic_mov(rec / "capture.mov", seconds=15.5)
    with open(rec / "events.jsonl", "w") as f:
        for i, e in enumerate(bw.PROOF_EVENTS):
            f.write(json.dumps({"event_index": i, "target_t": e["t"],
                                "actual_start": e["t"] + 0.05, "actual_end": e["t"] + 0.3})
                    + "\n")
    (rec / "rects.json").write_text(json.dumps({
        "window": {"width": WIN[0], "height": WIN[1], "scale": 1.0},
        "refs": {"Setup!C11": [{"from_t": 1.2, "rect": [300, 150, 60, 15]}]}, "missing": []}))
    keys = bw.proof_keys(bw._segments(rec), json.loads((rec / "rects.json").read_text()))
    assert camera.at(keys, 0.0)[0] == 1.0 and camera.at(keys, 14.0)[0] == 1.0
    assert camera.at(keys, 5.0)[0] == pytest.approx(bw.PROOF_ZOOM)
    res = bw.proof_compose(dict(bw.PROOF_SPEC), "$249", out_root=tmp_path,
                           mask_path=tmp_path / "mask.json", cards_on=False, photo="")
    assert res["frames"] == 450
    assert (tmp_path / "proof" / "proof.mp4").exists()
    mask = json.loads((tmp_path / "mask.json").read_text())
    assert len(mask["rect"]) == 4 and len(mask["fill"]) == 3
    print(f"synthetic proof composite: {res['fps']:.1f} fps")


def test_mip_weight_is_continuous():
    assert compose.mip_weight(0.3) == 1.0 and compose.mip_weight(1.0) == 0.0
    assert compose.mip_weight(compose.MIP_LO) == pytest.approx(1.0)
    assert compose.mip_weight(compose.MIP_HI) == pytest.approx(0.0)
    xs = [0.4 + k * 0.001 for k in range(500)]
    ws = [compose.mip_weight(x) for x in xs]
    assert max(abs(b - a) for a, b in zip(ws, ws[1:])) < 0.01
    assert all(b <= a for a, b in zip(ws, ws[1:]))


def test_zoom_through_mip_band_has_no_pop():
    """Fine detail (a ~3 px stripe, like Retina text) through the band: its contrast must
    change gradually. A hard full/half switch measured a 43-level jump here; the blend 3."""
    np = pytest.importorskip("numpy")
    Image = pytest.importorskip("PIL.Image")
    st = compose.Stage(960, 600, photo=None)
    row = (128 + 120 * np.sin(np.arange(960) * 2 * np.pi / 3.3)).astype("uint8")
    win = Image.fromarray(np.repeat(np.repeat(row[None, :, None], 600, 0), 3, 2))
    base = camera.base_scale(960, 600)
    contrast = []
    for k in range(41):
        s_out = compose.MIP_LO - 0.02 + k * (compose.MIP_HI - compose.MIP_LO + 0.04) / 40
        f = np.asarray(st.frame(win, (s_out / base, 480.0, 300.0)))[400:680, 800:1120, 0]
        contrast.append(f.astype(float).std())
    assert np.abs(np.diff(contrast)).max() < 8


@needs_ffmpeg
def test_video_intermediate_removed_on_mux_failure(tmp_path, monkeypatch):
    pytest.importorskip("numpy")
    pytest.importorskip("PIL")
    mov = tmp_path / "capture.mov"
    _synthetic_mov(mov, seconds=0.5)

    def boom(video, out_mp4, *a, **k):
        out_mp4.write_bytes(b"partial")          # ffmpeg got as far as creating it
        raise audio.AudioError("mux failed")
    monkeypatch.setattr(audio, "mux", boom)
    segs = retime.plan([], duration=0.5)
    with pytest.raises(audio.AudioError):
        compose.render(str(mov), segs, [(0.0,) + camera.wide(*WIN)], [], {"product": "x"},
                       tmp_path / "o.mp4", photo=None, duration=0.3, workers=0,
                       log=lambda *_: None)
    assert not (tmp_path / "o.video.mp4").exists()
    assert not (tmp_path / "o.mp4").exists()


@needs_ffmpeg
def test_size_mismatches_refused(tmp_path):
    pytest.importorskip("PIL")
    mov = tmp_path / "capture.mov"
    _synthetic_mov(mov, seconds=0.3)
    with pytest.raises(compose.ComposeError, match="rects.json window"):
        compose.check_rects({"window": {"width": 2880, "height": 1800}}, mov)
    assert compose.check_rects({"window": {"width": WIN[0], "height": WIN[1]}}, mov) == WIN
    segs = retime.plan([], duration=0.3)
    with pytest.raises(compose.ComposeError, match="mask.json"):
        compose.render(str(mov), segs, [(0.0,) + camera.wide(*WIN)], [], {"product": "x"},
                       tmp_path / "o.mp4", photo=None, duration=0.3, workers=0,
                       mask={"rect": [0, 0, 1, 1], "fill": [0, 0, 0], "window": [2880, 1800]},
                       log=lambda *_: None)


def test_compose_refuses_without_photo(tmp_path, monkeypatch):
    import build_walkthrough as bw
    from walkthrough import spec as spec_mod
    monkeypatch.setattr(spec_mod, "load", lambda p: {"slug": "s", "product": "p", "beats": []})
    rec = tmp_path / "s" / "record"
    rec.mkdir(parents=True)
    for f in ("capture.mov", "events.jsonl", "rects.json"):
        (rec / f).write_text("")
    (tmp_path / "mask.json").write_text("{}")
    assert bw.compose_stage("x.yaml", out_root=tmp_path, mask_path=tmp_path / "mask.json",
                            photo=str(tmp_path / "no-photo.jpg")) == 2


def test_proof_spec_window_is_r17():
    import build_walkthrough as bw
    assert bw.PROOF_SPEC["window"] == {"width": 1440, "height": 860, "zoom": 125}


def test_proof_spec_carries_clean_workbook_name_r20():
    import build_walkthrough as bw
    assert bw.PROOF_SPEC["workbook_name"] == "ASC 842 Lease Accounting Workbook.xlsx"


def test_open_and_pin_passes_workbook_name_r20(monkeypatch):
    import build_walkthrough as bw
    from walkthrough import excel
    seen = {}
    monkeypatch.setattr(excel, "open_copy", lambda src, md5, **k: seen.update(k) or "/x")
    monkeypatch.setattr(excel, "pin", lambda *a, **k: None)
    bw._open_and_pin(dict(bw.PROOF_SPEC))
    assert seen["name"] == "ASC 842 Lease Accounting Workbook.xlsx"


def test_open_and_pin_homes_the_first_sheet_the_script_uses(monkeypatch):
    import build_walkthrough as bw
    from walkthrough import excel
    seen = []
    monkeypatch.setattr(excel, "open_copy", lambda src, md5, **k: "/x")
    monkeypatch.setattr(excel, "pin", lambda *a, **k: None)
    monkeypatch.setattr(excel, "select", lambda ref, home=False: seen.append((ref, home)))
    spec = {"source": "s", "source_md5": "m", "beats": [
        {"id": "intro", "camera": {"focus": "window"},
         "actions": [{"do": "move", "cell": "Instructions!B12"}]}]}
    bw._open_and_pin(spec)
    assert seen == [("Instructions!A1", True)]


def test_start_sheet_prefers_camera_focus_then_tab():
    import build_walkthrough as bw
    assert bw.start_sheet({"beats": [{"camera": {"focus": "Lease Data!H4:P9"}}]}) == "Lease Data"
    assert bw.start_sheet({"beats": [{"camera": {"focus": "window"},
                                      "actions": [{"do": "tab", "sheet": "Setup"}]}]}) == "Setup"
    assert bw.start_sheet({"beats": [{"camera": {"focus": "window"}}]}) is None


def test_page_price_reads_public_product_meta():
    import build_walkthrough as bw
    html = '<meta property="product:price:amount" content="249.0">'
    assert bw.page_price("phxigq", get=lambda url: html) == "$249"
    assert bw.page_price("x", get=lambda url: html.replace("249.0", "12.5")) == "$12.50"
    assert bw.page_price("x", get=lambda url: html.replace("249.0", "0")) == "Free"
    assert bw.page_price("x", get=lambda url: html.replace("249.0", "0.0")) == "Free"
    with pytest.raises(bw.PriceError):
        bw.page_price("x", get=lambda url: "<html></html>")


def test_audio_graph_ends_in_an_oversampled_true_peak_limiter():
    from walkthrough import audio
    g, _ = audio.audio_graph(2, 10.0, 2.5, None)
    assert g.endswith("aresample=192000,alimiter=limit=0.75:attack=1:release=50:level=0,"
                      "aresample=48000[aout]")
    assert g.count("[aout]") == 1


# ---- final review, Important 4: one price formatter, never Gumroad's raw "$0+" ---------------

@pytest.mark.parametrize("raw,want", [("$0+", "Free"), ("$0", "Free"), ("$49", "$49"),
                                      ("$49+", "$49"), ("$1,997", "$1,997"), ("$12.50", "$12.50"),
                                      ("0", "Free"), ("0.0", "Free"), ("249.0", "$249"),
                                      (0, "Free"), (49.0, "$49"), ("$0.00+", "Free")])
def test_format_price(raw, want):
    import build_walkthrough as bw
    assert bw.format_price(raw) == want


@pytest.mark.parametrize("raw", ["", "free", "EUR 49", "$-5", None, "$49++"])
def test_format_price_refuses_unknown_shapes(raw):
    import build_walkthrough as bw
    with pytest.raises(bw.PriceError):
        bw.format_price(raw)


def test_gumroad_price_normalises_formatted_price():
    import build_walkthrough as bw

    def fetch(url, params):
        return {"products": [
            {"id": "a", "custom_permalink": "free-one", "price": 0, "formatted_price": "$0+"},
            {"id": "b", "custom_permalink": "pwyw", "price": 4900, "formatted_price": "$49+"},
            {"id": "c", "custom_permalink": "nofmt", "price": 0}]}
    assert bw.gumroad_price("free-one", fetch=fetch, token="t") == "Free"
    assert bw.gumroad_price("pwyw", fetch=fetch, token="t") == "$49"
    assert bw.gumroad_price("nofmt", fetch=fetch, token="t") == "Free"


def test_api_and_page_agree_on_the_same_listing():
    import build_walkthrough as bw
    page = '<meta property="product:price:amount" content="{}">'
    for fmt, amount in (("$0+", "0.0"), ("$49+", "49.0"), ("$249", "249.0")):
        api = bw.gumroad_price("p", token="t", fetch=lambda u, p, f=fmt: {"products": [
            {"id": "x", "custom_permalink": "p", "price": 1, "formatted_price": f}]})
        assert api == bw.page_price("p", get=lambda url, a=amount: page.format(a))
