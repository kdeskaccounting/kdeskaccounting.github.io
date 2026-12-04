#!/usr/bin/env python3
"""Walkthrough pipeline CLI. Subcommands so far: narrate, say-test, rehearse, record, compose,
proof."""
import argparse
import contextlib
import json
import os
import pathlib
import re
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

BUILD = HERE / "build" / "walkthrough"
NARRATE = HERE / "narrate.py"
SAY_TEXT = ("This is my ASC eight forty-two lease accounting workbook. The ASC 340-40 kit. Your IBR. "
            "Twelve thousand four hundred fifty dollars and sixty cents.")


def _remaining_chars(dry_out, audio_dir):
    """Characters in scenes with no cached wav+json yet (dry-run total if undeterminable)."""
    total, todo, any_scene = 0, 0, False
    for m in re.finditer(r"scene (\d+):\s+(\d+) characters", dry_out):
        any_scene = True
        i, n = int(m.group(1)), int(m.group(2))
        total += n
        w = pathlib.Path(audio_dir) / f"scene_{i:02d}"
        if not (w.with_suffix(".wav").exists() and w.with_suffix(".json").exists()):
            todo += n
    if any_scene:
        return todo
    m = re.search(r"total: (\d+) characters", dry_out)
    return int(m.group(1)) if m else 0


def narrate_stage(spec_path, run=subprocess.run, resolve=None, out_root=None):
    from walkthrough import spec as spec_mod, voice
    spec = spec_mod.load(spec_path)
    root = pathlib.Path(out_root or BUILD) / spec["slug"]
    root.mkdir(parents=True, exist_ok=True)
    nspec = spec_mod.narrate_spec(spec, str(root / "narrate.yaml"))
    audio = root / "audio"
    base = [sys.executable, str(NARRATE), "--spec", str(nspec)]
    vid = (resolve or voice.voice_id)(spec["voice_name"])
    dry = run(base + ["--dry-run", "--voice", vid], capture_output=True, text=True)
    print(dry.stdout.replace(vid, "<voice>"), end="")
    if dry.returncode != 0:
        print(dry.stderr.replace(vid, "<voice>"), end="", file=sys.stderr)
        return dry.returncode
    res = run(base + ["--out", str(audio), "--voice", vid, "--require-provider", "elevenlabs"],
              capture_output=True, text=True)
    print((res.stdout or "").replace(vid, "<voice>"), end="")
    err = res.stderr or ""
    if res.returncode == 0:
        return 0
    if res.returncode == 2 and ("quota_exceeded" in err or "402" in err):
        print(f"QUOTA: {_remaining_chars(dry.stdout, audio)} characters still to narrate")
        return 3
    print(err.replace(vid, "<voice>"), end="", file=sys.stderr)
    return res.returncode


def say_test(run=subprocess.run, resolve=None, out_root=None, play=True):
    import yaml
    from walkthrough import voice
    root = pathlib.Path(out_root or BUILD) / "say-test"
    root.mkdir(parents=True, exist_ok=True)
    sp = root / "say-test.yaml"
    sp.write_text(yaml.safe_dump({"scenes": [{"narration": SAY_TEXT}],
                                  "tts": {"provider": "elevenlabs",
                                          "model": "eleven_v4"}},
                                 allow_unicode=True), encoding="utf-8")
    vid = (resolve or voice.voice_id)("Stephen – Park Detective")
    res = run([sys.executable, str(NARRATE), "--spec", str(sp), "--out", str(root),
               "--voice", vid, "--require-provider", "elevenlabs"],
              capture_output=True, text=True)
    print((res.stdout or "").replace(vid, "<voice>"), end="")
    if res.returncode:
        print((res.stderr or "").replace(vid, "<voice>"), end="", file=sys.stderr)
        return res.returncode
    if play:
        run(["afplay", str(root / "scene_00.wav")])
    return 0


MAC_FREE_MSG = ("refusing: pass --mac-free only after Stephen confirms in chat that the Mac is "
                "free and no other session is driving it (this moves the pointer and types "
                "into Excel)")


class RecordRefused(RuntimeError):
    pass


def _expects(spec):
    from walkthrough import spec as spec_mod
    return spec_mod.expects(spec)


RERUN = "re-run `rehearse` (and re-approve the numbers at G2)"


def record_preflight(spec, root):
    """Refuse a record unless frozen.json is the current format, was frozen from this spec's
    source_md5 and these beats (narration, actions, expects), holds every expect: value and
    a final read-back value for every expect ref, and narration audio (durations.json + each
    scene's wav and words.json) exists. Returns the audio dir."""
    from walkthrough import recorder, spec as spec_mod
    root = pathlib.Path(root)
    frozen_path = root / "frozen.json"
    if not frozen_path.exists():
        raise RecordRefused(f"{frozen_path} missing: run `rehearse` first (G2 freezes the numbers)")
    doc = json.loads(frozen_path.read_text(encoding="utf-8"))
    if not spec_mod.is_current_frozen(doc):
        raise RecordRefused(f"{frozen_path} is an old-format freeze with no source md5 or "
                            f"script hash, so it cannot be tied to this spec: {RERUN}")
    if doc.get("source_md5") != spec.get("source_md5"):
        raise RecordRefused(f"frozen.json was rehearsed against source_md5 "
                            f"{doc.get('source_md5')!r}, the spec now pins "
                            f"{spec.get('source_md5')!r}: {RERUN}")
    if doc.get("beats_sha256") != spec_mod.beats_hash(spec):
        raise RecordRefused("the spec's beats (narration, actions or expects) changed since "
                            f"frozen.json was rehearsed: {RERUN}")
    frozen = spec_mod.frozen_values(doc)
    final = doc.get("final")
    if not isinstance(final, dict):
        raise RecordRefused(f"frozen.json has no final values: {RERUN}")
    no_final = [ref for ref in spec_mod.final_refs(spec) if ref not in final]
    if no_final:
        raise RecordRefused(f"frozen.json has no final value for {', '.join(no_final)}: {RERUN}")
    bad = []
    for beat, exp in _expects(spec).items():
        got = frozen.get(beat)
        if not isinstance(got, dict):
            bad.append(f"beat {beat}: not in frozen.json")
            continue
        for ref, want in exp.items():
            if ref not in got:
                bad.append(f"beat {beat}: {ref} not in frozen.json")
            elif not recorder.values_match(want, got[ref]):
                bad.append(f"beat {beat}: {ref} expect {want!r}, rehearsal read {got[ref]!r}")
    if bad:
        raise RecordRefused("frozen.json does not match the spec's expect values: "
                            + "; ".join(bad))
    audio = root / "audio"
    need = [audio / "durations.json"]
    for i in range(len(spec["beats"])):
        need += [audio / f"scene_{i:02d}.wav", audio / f"scene_{i:02d}.words.json"]
    missing = [p.name for p in need if not p.exists()]
    if missing:
        raise RecordRefused(f"narration audio missing in {audio}: {', '.join(missing)} "
                            "(run `narrate` first)")
    return audio


@contextlib.contextmanager
def caffeinated(popen=subprocess.Popen):
    """Keep display, disk and system awake for this process's lifetime (caffeinate -w)."""
    p = popen(["caffeinate", "-dimsu", "-w", str(os.getpid())])
    try:
        yield p
    finally:
        p.terminate()
        p.wait(timeout=5)


def _open_and_pin(spec):
    from walkthrough import excel
    # R20: the copy carries the spec's clean workbook name (it is on camera in the title bar)
    excel.open_copy(spec["source"], spec["source_md5"], name=spec.get("workbook_name"))
    w = spec.get("window") or {}
    excel.pin(w.get("width", 1440), w.get("height", 860), w.get("zoom", 125))
    # The saved file may open on any tab: start on the first sheet the script uses, homed,
    # so the opening beat's actions find their sheet active (before capture starts).
    start = start_sheet(spec)
    if start:
        excel.select(f"{start}!A1", home=True)
    return excel


def start_sheet(spec):
    """The sheet the video opens on: the first sheet named by the first beat's camera focus
    or actions (a `tab` action names `sheet`; others name a `cell`/`range` ref)."""
    from walkthrough import excel
    beat = (spec.get("beats") or [{}])[0]
    refs = [(beat.get("camera") or {}).get("focus")]
    for act in beat.get("actions") or []:
        if act.get("do") == "tab":
            return act.get("sheet")
        refs += [act.get("cell"), act.get("range")]
    for r in refs:
        if r and r != "window":
            sheet, _ = excel.parse_ref(r)
            if sheet:
                return sheet
    return None


def _close_quietly(excel):
    """close_no_save without letting its failure replace the outcome being reported (an
    abort reason, an exit code, a traceback already in flight). Returns the error or None."""
    try:
        excel.close_no_save()
        return None
    except Exception as e:
        print(f"WARNING: closing the temp workbook failed ({type(e).__name__}: {e}); the temp "
              "copy may still be open in Excel - close it there without saving",
              file=sys.stderr)
        return e


def read_final(excel, spec):
    """{ref: value} for every expect ref, read now (after the last action)."""
    from walkthrough import spec as spec_mod
    return {ref: excel.value(ref) for ref in spec_mod.final_refs(spec)}


def final_mismatches(want, got):
    from walkthrough import recorder
    return [f"{ref}: rehearsal froze {want[ref]!r}, the take ended on {got.get(ref)!r}"
            for ref in want if not recorder.values_match(want[ref], got.get(ref))]


def rehearse_stage(spec_path, out_root=None):
    from walkthrough import kdrec, recorder, spec as spec_mod
    spec = spec_mod.load(spec_path)
    root = pathlib.Path(out_root or BUILD) / spec["slug"]
    root.mkdir(parents=True, exist_ok=True)
    kdrec.build()
    expects = {b["id"]: dict(b.get("expect") or {}) for b in spec["beats"]}
    from walkthrough import excel
    try:
        _open_and_pin(spec)
        values = recorder.run(spec_mod.actions_in_order(spec), excel=excel, kdrec=kdrec,
                              out_dir=str(root / "rehearse"), rehearse=True, expects=expects,
                              kill_file=str(BUILD / "STOP"))
        final = read_final(excel, spec)
    except recorder.RunAborted as e:
        print(f"ABORTED: {e.reason}", file=sys.stderr)
        _close_quietly(excel)
        return 4
    except BaseException:
        _close_quietly(excel)
        raise
    close_err = _close_quietly(excel)
    (root / "frozen.json").write_text(
        json.dumps(spec_mod.frozen_doc(spec, values, final), indent=2, sort_keys=True) + "\n",
        encoding="utf-8")
    diffs = [f"beat {b}: {ref} spec {want!r} vs read {values.get(b, {}).get(ref)!r}"
             for b, exp in expects.items() for ref, want in exp.items()
             if not recorder.values_match(want, values.get(b, {}).get(ref))]
    n = sum(len(v) for v in values.values())
    print(f"frozen.json: {n} values in {len(values)} beats -> {root / 'frozen.json'}")
    for d in diffs:
        print(f"DIFFERS {d}")
    return 1 if diffs or close_err else 0


def record_stage(spec_path, out_root=None):
    from walkthrough import kdrec, recorder, spec as spec_mod, timeline
    spec = spec_mod.load(spec_path)
    root = pathlib.Path(out_root or BUILD) / spec["slug"]
    try:
        audio = record_preflight(spec, root)
    except RecordRefused as e:
        print(f"refusing: {e}", file=sys.stderr)
        return 2
    events = timeline.build(spec, str(audio))
    end_t = timeline.beat_bounds(str(audio))[-1][1]
    want_final = json.loads((root / "frozen.json").read_text(encoding="utf-8"))["final"]
    kdrec.build()
    from walkthrough import excel
    rec_dir = root / "record"
    with caffeinated():
        try:
            _open_and_pin(spec)
            res = recorder.run(events, excel=excel, kdrec=kdrec, out_dir=str(rec_dir),
                               kill_file=str(BUILD / "STOP"), refs=spec_mod.refs_in(spec),
                               end_t=end_t)
            # Capture has stopped: read the final state back before closing (Important 2b).
            # A typed input that landed in the wrong cell recalculates to numbers nobody
            # approved; the take is invalid if anything differs from the rehearsal.
            try:
                got = read_final(excel, spec)
            except Exception as e:
                raise recorder.RunAborted(f"final read-back failed: {type(e).__name__}: {e}")
            bad = final_mismatches({r: want_final[r] for r in spec_mod.final_refs(spec)}, got)
            if bad:
                raise recorder.RunAborted("final values differ from rehearsal: "
                                          + "; ".join(bad))
        except recorder.RunAborted as e:
            rec_dir.mkdir(parents=True, exist_ok=True)
            (rec_dir / "ABORTED").write_text(e.reason + "\n", encoding="utf-8")
            print(f"ABORTED: {e.reason}", file=sys.stderr)
            _close_quietly(excel)
            return 4
        except BaseException:
            _close_quietly(excel)
            raise
        close_err = _close_quietly(excel)
    print(f"recorded {res['events']} events -> {rec_dir}; stop: {res['stop']}; "
          f"final values match rehearsal ({len(got)})")
    if res["missing_rects"]:
        print(f"WARNING: no rect measured for {res['missing_rects']}")
    return 1 if close_err else 0


# ---- compose / proof (Task 8) ----------------------------------------------------------------

MASK_PATH = BUILD / "mask.json"
GUMROAD_ENV = pathlib.Path("~/kdeskaccountingtemplates/.env").expanduser()
GUMROAD_PRODUCTS = "https://api.gumroad.com/v2/products"


class PriceError(RuntimeError):
    pass


def _gumroad_token():
    tok = os.environ.get("GUMROAD_ACCESS_TOKEN")
    if tok:
        return tok
    if GUMROAD_ENV.exists():
        for line in GUMROAD_ENV.read_text(encoding="utf-8").splitlines():
            if line.startswith("GUMROAD_ACCESS_TOKEN="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return None


def _get_json(url, params):
    import urllib.parse
    import urllib.request
    try:
        with urllib.request.urlopen(f"{url}?{urllib.parse.urlencode(params)}", timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as e:      # never echo the URL: it carries the token
        raise PriceError(f"Gumroad request failed: {type(e).__name__}") from None


_PRICE_SHAPE = re.compile(r"\$?\s*([0-9][0-9,]*(?:\.[0-9]+)?)\s*\+?")


def format_price(raw):
    """The one end-card price format, for the API's formatted_price ("$249", "$0+", "$49+"),
    its cents (passed as dollars) and the public page's meta amount ("249.0", "0").
    A zero price, pay-what-you-want or not, is "Free" (Gumroad's "$0+" is never shown). A
    non-zero pay-what-you-want minimum drops the "+": the page meta cannot say whether a
    listing is pay-what-you-want, so both sources show the minimum the same way. Anything
    else (another currency, text) refuses rather than print something unchecked."""
    if isinstance(raw, bool) or raw is None:
        raise PriceError(f"unrecognised price {raw!r}")
    m = _PRICE_SHAPE.fullmatch(str(raw).strip())
    if not m:
        raise PriceError(f"unrecognised price {raw!r}")
    amount = float(m.group(1).replace(",", ""))
    if amount == 0:
        return "Free"
    return f"${amount:,.0f}" if amount == int(amount) else f"${amount:,.2f}"


def gumroad_price(permalink, fetch=None, token=None):
    """The live price of the Gumroad product whose permalink (or id) is `permalink`, through
    format_price ("$249", or "Free" for a $0 / "$0+" listing). Prices are never stored in
    the spec."""
    token = token or _gumroad_token()
    if not token:
        raise PriceError("GUMROAD_ACCESS_TOKEN not set (env or ~/kdeskaccountingtemplates/.env)")
    data = (fetch or _get_json)(GUMROAD_PRODUCTS, {"access_token": token})
    for p in data.get("products") or []:
        short = str(p.get("short_url") or "").rstrip("/")
        if permalink in (p.get("custom_permalink"), p.get("id")) or short.endswith("/" + permalink):
            if p.get("formatted_price"):
                return format_price(p["formatted_price"])
            return format_price(int(p["price"]) / 100)
    raise PriceError(f"no Gumroad product with permalink {permalink!r}")


GUMROAD_PAGE = "https://kdeskaccounting.gumroad.com/l/{}"


def _get_text(url):
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.read().decode("utf-8", "replace")
    except Exception as e:
        raise PriceError(f"Gumroad page request failed: {type(e).__name__}") from None


def page_price(permalink, get=None):
    """The live price from the product's public Gumroad page (its product:price:amount meta),
    through the same format_price as the API ("$249", "$12.50", "Free")."""
    html = (get or _get_text)(GUMROAD_PAGE.format(permalink))
    m = re.search(r'product:price:amount"\s+content="([0-9.]+)"', html)
    if not m:
        raise PriceError(f"no price on the Gumroad page for {permalink!r}")
    return format_price(m.group(1))


def live_price(permalink):
    """API first; the public product page if the API can't find the product."""
    try:
        return gumroad_price(permalink)
    except PriceError:
        return page_price(permalink)


def _read_events(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _segments(record_dir):
    """retime.plan over a record dir's events.jsonl, covering the whole capture."""
    from walkthrough import compose, retime
    events = _read_events(pathlib.Path(record_dir) / "events.jsonl")
    _, _, dur = compose.probe(pathlib.Path(record_dir) / "capture.mov")
    last = max((float(e["actual_end"]) for e in events), default=0.0)
    return retime.plan(events, duration=max(dur, last))


def _first_frame(mov):
    """The capture's first frame as a PIL image (one ffmpeg call)."""
    import io
    from PIL import Image
    png = subprocess.run(["ffmpeg", "-v", "error", "-i", str(mov), "-frames:v", "1",
                          "-f", "image2pipe", "-vcodec", "png", "-"],
                         capture_output=True, check=True).stdout
    return Image.open(io.BytesIO(png)).convert("RGB")


def _caption_pngs(spans, out_dir, render=True):
    from walkthrough import cards
    out = []
    for i, (s, e, text) in enumerate(spans):
        if render:
            out.append((s, e, cards.caption_png(text, pathlib.Path(out_dir) / f"caption_{i:02d}.png")))
    return out


def _card_pngs(spec, price, out_dir, render=True):
    if not render:
        return None, None
    from walkthrough import cards
    out_dir = pathlib.Path(out_dir)
    return (cards.title_png(spec, out_dir / "title.png"),
            cards.end_png(spec, price, out_dir / "end.png"))


def compose_stage(spec_path, out_root=None, fetch_price=None, mask_path=None, cards_on=True,
                  photo=None):
    """build/walkthrough/<slug>/{record,audio} -> <slug>.mp4 + <slug>.srt."""
    from walkthrough import audio as audio_mod, camera, compose, spec as spec_mod, timeline
    spec = spec_mod.load(spec_path)
    root = pathlib.Path(out_root or BUILD) / spec["slug"]
    rec, audio = root / "record", root / "audio"
    mask_path = pathlib.Path(mask_path or MASK_PATH)
    if not mask_path.exists():
        print(f"refusing: {mask_path} missing - run `proof` first (it calibrates the account "
              "mask)", file=sys.stderr)
        return 2
    for need in (rec / "capture.mov", rec / "events.jsonl", rec / "rects.json"):
        if not need.exists():
            print(f"refusing: {need} missing - run `record` first", file=sys.stderr)
            return 2
    if (rec / "ABORTED").exists():
        print(f"refusing: {rec} is an aborted capture", file=sys.stderr)
        return 2
    photo = photo or compose.PHOTO
    if not os.path.exists(photo):
        print(f"refusing: the photo bubble source {photo} is missing (copy it there once from "
              "~/Downloads; it never goes in the repo)", file=sys.stderr)
        return 2
    price = None
    if cards_on:
        try:
            price = (fetch_price or live_price)(spec["end_card"]["price_from_gumroad"])
        except (PriceError, KeyError) as e:
            print(f"refusing: no live price for the end card ({e})", file=sys.stderr)
            return 2
    segs = _segments(rec)
    rects = json.loads((rec / "rects.json").read_text(encoding="utf-8"))
    compose.check_rects(rects, rec / "capture.mov")
    keys = camera.keyframes(spec, str(audio), rects, segments=segs)
    cards_dir = root / "cards"
    caps = _caption_pngs(timeline.caption_spans(spec, str(audio)), cards_dir, cards_on)
    title, end = _card_pngs(spec, price, cards_dir, cards_on)
    out = root / f"{spec['slug']}.mp4"
    res = compose.render(str(rec / "capture.mov"), segs, keys, caps, spec, out,
                         mask=json.loads(mask_path.read_text(encoding="utf-8")), photo=photo,
                         title_png=title, end_png=end, audio_dir=str(audio),
                         bed=audio_mod.load_bed())
    # the .srt uses the offset render actually applied to the narration (one source)
    srt = audio_mod.write_srt(str(audio), root / f"{spec['slug']}.srt", offset=res["offset"])
    print(f"wrote {out} and {srt}")
    return 0


# The proof (G1): no narration; a fixed 15 s scripted Excel sequence on a temp copy of the
# ASC 842 workbook, composited with one camera move in (onto Setup!C11) and back out.
PROOF_SPEC = {
    "slug": "proof",
    "product": "ASC 842 Lease Accounting Workbook",
    "source": os.path.expanduser("~/kdeskaccountingtemplates/templates/asc842/"
                                 "ASC_842_Lease_Accounting_Workbook_v2.1.xlsx"),
    "source_md5": "1853a0181700af2338a61b3e67bae06f",
    "workbook_name": "ASC 842 Lease Accounting Workbook.xlsx",
    "window": {"width": 1440, "height": 860, "zoom": 125},   # R17: Excel picks top/height
    "end_card": {"price_from_gumroad": "phxigq", "url": "kdeskaccounting.com/templates/asc842"},
}
PROOF_END_T = 15.0
PROOF_FOCUS = "Setup!C11"
PROOF_ZOOM = 1.6
PROOF_EVENTS = [
    # make Setup active first: the workbook may open on another sheet
    {"t": 1.0, "beat": "lead", "index": 0, "do": "tab", "sheet": "Setup"},
    {"t": 2.5, "beat": "setup", "index": 0, "do": "select", "cell": PROOF_FOCUS},
    {"t": 4.0, "beat": "setup", "index": 1, "do": "type", "text": "5.25", "enter": True},
    {"t": 10.0, "beat": "schedule", "index": 0, "do": "tab", "sheet": "Lease Schedule"},
]
PROOF_BEATS = [  # (id, start, end, camera)
    ("lead", 0.0, 2.0, None),
    ("setup", 2.0, 9.6, {"focus": PROOF_FOCUS, "zoom": PROOF_ZOOM}),
    ("schedule", 9.6, PROOF_END_T, None),
]
PROOF_CAPTION = (2.5, 9.6, "One rate drives every lease")


def _proof_spec(spec_path=None):
    if not spec_path:
        return dict(PROOF_SPEC)
    from walkthrough import spec as spec_mod
    s = spec_mod.load(spec_path)
    out = dict(PROOF_SPEC)
    for k in ("product", "source", "source_md5", "workbook_name", "window", "end_card"):
        if s.get(k):
            out[k] = s[k]
    return out


def proof_keys(segments, rects):
    from walkthrough import camera
    spec = {"beats": [{"id": b, **({"camera": c} if c else {})} for b, _, _, c in PROOF_BEATS]}
    bounds = [(s, e) for _, s, e, _ in PROOF_BEATS]
    win = rects["window"]
    beats = camera.beats_for(spec, bounds, PROOF_EVENTS, rects, segments)
    return camera.plan(beats, float(win["width"]), float(win["height"]), end_t=PROOF_END_T)


def proof_compose(spec, price, out_root=None, mask_path=None, cards_on=True, photo=None):
    """Composite build/walkthrough/proof/record -> proof.mp4, calibrating mask.json from the
    capture's first frame. Re-runnable on its own (G1 notes change pinned constants only)."""
    from walkthrough import compose
    root = pathlib.Path(out_root or BUILD) / "proof"
    rec = root / "record"
    rects = json.loads((rec / "rects.json").read_text(encoding="utf-8"))
    compose.check_rects(rects, rec / "capture.mov")
    photo = compose.PHOTO if photo is None else photo
    if photo and not os.path.exists(photo):
        print(f"WARNING: {photo} missing - the proof renders without the photo bubble",
              file=sys.stderr)
    mask = compose.calibrate_mask(_first_frame(rec / "capture.mov"),
                                  float(rects["window"].get("scale") or 2.0))
    mask_path = pathlib.Path(mask_path or MASK_PATH)
    mask_path.parent.mkdir(parents=True, exist_ok=True)
    mask_path.write_text(json.dumps(mask, indent=2) + "\n", encoding="utf-8")
    segs = _segments(rec)
    keys = proof_keys(segs, rects)
    caps = _caption_pngs([PROOF_CAPTION], root / "cards", cards_on)
    title, end = _card_pngs(spec, price, root / "cards", cards_on)
    return compose.render(str(rec / "capture.mov"), segs, keys, caps, spec, root / "proof.mp4",
                          mask=mask, photo=photo,
                          title_png=title, end_png=end, duration=PROOF_END_T)


def proof_record(spec, out_root=None):
    """Drive Excel (live): open a temp copy, pin, run PROOF_EVENTS under kdrec capture."""
    from walkthrough import kdrec, recorder
    root = pathlib.Path(out_root or BUILD) / "proof"
    root.mkdir(parents=True, exist_ok=True)
    kdrec.build()
    from walkthrough import excel
    with caffeinated():
        try:
            _open_and_pin(spec)
            res = recorder.run(PROOF_EVENTS, excel=excel, kdrec=kdrec, out_dir=str(root / "record"),
                               kill_file=str(BUILD / "STOP"), refs=[PROOF_FOCUS],
                               end_t=PROOF_END_T)
        except BaseException:
            _close_quietly(excel)          # never let a failed close replace the abort
            raise
        excel.close_no_save()
    if res["missing_rects"]:
        raise recorder.RunAborted(f"no rect measured for {res['missing_rects']}")
    return res


def proof_stage(spec_path=None, price=None, compose_only=False, out_root=None,
                fetch_price=None, record=None):
    from walkthrough import recorder
    spec = _proof_spec(spec_path)
    if not price:
        try:
            price = (fetch_price or live_price)(spec["end_card"]["price_from_gumroad"])
        except PriceError as e:
            print(f"refusing: no live price for the end card ({e}); pass --price to "
                  "override for the proof only", file=sys.stderr)
            return 2
    if not compose_only:
        try:
            (record or proof_record)(spec, out_root)
        except recorder.RunAborted as e:
            print(f"ABORTED: {e.reason}", file=sys.stderr)
            return 4
    res = proof_compose(spec, price, out_root)
    print(f"proof: {res['out']} ({res['frames']} frames, {res['fps']:.1f} fps)")
    return 0


def verify_stage(spec_path, out_root=None, mask_path=None):
    """Verify build/walkthrough/<slug>/<slug>.mp4 (exit 1 on any failure)."""
    from walkthrough import camera, compose, spec as spec_mod, verify
    spec = spec_mod.load(spec_path)
    root = pathlib.Path(out_root or BUILD) / spec["slug"]
    rec, audio = root / "record", root / "audio"
    mask_path = pathlib.Path(mask_path or MASK_PATH)
    out = root / f"{spec['slug']}.mp4"
    for need in (out, mask_path, rec / "events.jsonl", rec / "rects.json"):
        if not need.exists():
            print(f"refusing: {need} missing - run `compose` first", file=sys.stderr)
            return 2
    off_path = compose.offset_path(out)
    if not off_path.exists():
        print(f"refusing: {off_path} missing - re-run `compose` (it records the title-card "
              "offset)", file=sys.stderr)
        return 2
    segs = _segments(rec)
    rects = json.loads((rec / "rects.json").read_text(encoding="utf-8"))
    keys = camera.keyframes(spec, str(audio), rects, segments=segs)
    fz = root / "frozen.json"
    res = verify.run(str(out), _read_events(rec / "events.jsonl"), segs, spec,
                     json.loads(mask_path.read_text(encoding="utf-8")), keys=keys,
                     offset=json.loads(off_path.read_text(encoding="utf-8"))["offset"],
                     frozen=(spec_mod.frozen_values(json.loads(fz.read_text(encoding="utf-8")))
                             if fz.exists() else {}),
                     contact_png=str(root / "contact-sheet.png"))
    for f in res["failures"]:
        print(f"FAIL {f}", file=sys.stderr)
    print(f"verify: {'OK' if res['ok'] else 'FAILED'}; contact sheet {res['contact_sheet']}")
    return 0 if res["ok"] else 1


def main(argv=None, record=None, rehearse=None, proof=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    n = sub.add_parser("narrate")
    n.add_argument("--spec", required=True)
    sub.add_parser("say-test")
    for name in ("rehearse", "record"):
        p = sub.add_parser(name)
        p.add_argument("--spec", required=True)
        p.add_argument("--mac-free", action="store_true",
                       help="Stephen confirmed in chat that the Mac is free")
    c = sub.add_parser("compose")
    c.add_argument("--spec", required=True)
    sub.add_parser("verify").add_argument("--spec", required=True)
    rd = sub.add_parser("review-doc", help="Stephen's G2 script: actions inline, frozen values")
    rd.add_argument("--spec", required=True)
    rd.add_argument("--out", help="default: build/walkthrough/<slug>/review.md")
    p = sub.add_parser("proof")
    p.add_argument("--spec", help="take source/product/end card from this walkthrough.yaml")
    p.add_argument("--price", help="end-card price for the proof only (default: live Gumroad)")
    p.add_argument("--compose-only", action="store_true",
                   help="re-composite the existing proof capture; Excel is not touched")
    p.add_argument("--mac-free", action="store_true",
                   help="Stephen confirmed in chat that the Mac is free")
    a = ap.parse_args(argv)
    if a.cmd == "compose":
        return compose_stage(a.spec)
    if a.cmd == "verify":
        return verify_stage(a.spec)
    if a.cmd == "review-doc":
        from walkthrough import review_doc
        print(f"review doc -> {review_doc.write(a.spec, BUILD, out=a.out)}")
        return 0
    if a.cmd == "proof":
        if not (a.mac_free or a.compose_only):
            print(MAC_FREE_MSG, file=sys.stderr)
            return 2
        return (proof or proof_stage)(a.spec, price=a.price, compose_only=a.compose_only)
    if a.cmd in ("rehearse", "record"):
        if not a.mac_free:
            print(MAC_FREE_MSG, file=sys.stderr)
            return 2
        stage = (rehearse or rehearse_stage) if a.cmd == "rehearse" else (record or record_stage)
        return stage(a.spec)
    return narrate_stage(a.spec) if a.cmd == "narrate" else say_test()


if __name__ == "__main__":
    sys.exit(main())
