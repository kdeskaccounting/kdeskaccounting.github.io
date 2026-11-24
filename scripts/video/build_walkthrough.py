#!/usr/bin/env python3
"""Walkthrough pipeline CLI. Subcommands so far: narrate, say-test, rehearse, record."""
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
SAY_TEXT = ("This is the ASC 842 lease workbook. The ASC 340-40 kit. Your IBR. "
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
                                          "model": "eleven_multilingual_v2"}},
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


def record_preflight(spec, root):
    """Refuse a record unless frozen.json holds every expect: value and narration audio
    (durations.json + each scene's wav and words.json) exists. Returns the audio dir."""
    from walkthrough import recorder
    root = pathlib.Path(root)
    frozen_path = root / "frozen.json"
    if not frozen_path.exists():
        raise RecordRefused(f"{frozen_path} missing: run `rehearse` first (G2 freezes the numbers)")
    frozen = json.loads(frozen_path.read_text(encoding="utf-8"))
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
    excel.open_copy(spec["source"], spec["source_md5"])
    w = spec.get("window") or {}
    excel.pin(w.get("width", 1440), w.get("height", 900), w.get("zoom", 125))
    return excel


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
    except recorder.RunAborted as e:
        print(f"ABORTED: {e.reason}", file=sys.stderr)
        return 4
    finally:
        excel.close_no_save()
    (root / "frozen.json").write_text(json.dumps(values, indent=2, sort_keys=True) + "\n",
                                      encoding="utf-8")
    diffs = [f"beat {b}: {ref} spec {want!r} vs read {values.get(b, {}).get(ref)!r}"
             for b, exp in expects.items() for ref, want in exp.items()
             if not recorder.values_match(want, values.get(b, {}).get(ref))]
    n = sum(len(v) for v in values.values())
    print(f"frozen.json: {n} values in {len(values)} beats -> {root / 'frozen.json'}")
    for d in diffs:
        print(f"DIFFERS {d}")
    return 1 if diffs else 0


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
    kdrec.build()
    from walkthrough import excel
    with caffeinated():
        try:
            _open_and_pin(spec)
            res = recorder.run(events, excel=excel, kdrec=kdrec, out_dir=str(root / "record"),
                               kill_file=str(BUILD / "STOP"), refs=spec_mod.refs_in(spec),
                               end_t=end_t)
        except recorder.RunAborted as e:
            print(f"ABORTED: {e.reason}", file=sys.stderr)
            return 4
        finally:
            excel.close_no_save()
    print(f"recorded {res['events']} events -> {root / 'record'}; stop: {res['stop']}")
    if res["missing_rects"]:
        print(f"WARNING: no rect measured for {res['missing_rects']}")
    return 0


def main(argv=None, record=None, rehearse=None):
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
    a = ap.parse_args(argv)
    if a.cmd in ("rehearse", "record"):
        if not a.mac_free:
            print(MAC_FREE_MSG, file=sys.stderr)
            return 2
        stage = (rehearse or rehearse_stage) if a.cmd == "rehearse" else (record or record_stage)
        return stage(a.spec)
    return narrate_stage(a.spec) if a.cmd == "narrate" else say_test()


if __name__ == "__main__":
    sys.exit(main())
