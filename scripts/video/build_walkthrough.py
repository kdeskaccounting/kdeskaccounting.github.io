#!/usr/bin/env python3
"""Walkthrough pipeline CLI. Subcommands so far: narrate, say-test."""
import argparse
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


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    n = sub.add_parser("narrate")
    n.add_argument("--spec", required=True)
    sub.add_parser("say-test")
    a = ap.parse_args(argv)
    return narrate_stage(a.spec) if a.cmd == "narrate" else say_test()


if __name__ == "__main__":
    sys.exit(main())
