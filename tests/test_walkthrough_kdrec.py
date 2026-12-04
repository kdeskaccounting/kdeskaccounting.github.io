"""kdrec: argument building is pure; everything that touches the screen is live-only.

Live tests need Screen Recording + Accessibility for the terminal app and run only with
KDESK_LIVE_MAC=1.
"""
import json
import os
import shutil
import subprocess
import sys
import time

import pytest

from walkthrough import kdrec

live = pytest.mark.skipif(os.environ.get("KDESK_LIVE_MAC") != "1",
                          reason="live Mac test: set KDESK_LIVE_MAC=1")


# ---- pure ---------------------------------------------------------------------------------

def test_args_for_move():
    assert kdrec.args_for_move(100, 200.5, 350) == [
        "move", "--x", "100", "--y", "200.5", "--ms", "350"]


def test_args_for_move_rejects_negative_duration():
    with pytest.raises(ValueError):
        kdrec.args_for_move(1, 2, -1)


def test_args_for_type_defaults_to_9_cps():
    assert kdrec.args_for_type("5.25") == ["type", "--text", "5.25", "--cps", "9"]


def test_args_for_type_passes_seed():
    assert kdrec.args_for_type("ab", cps=12, seed=7) == [
        "type", "--text", "ab", "--cps", "12", "--seed", "7"]


@pytest.mark.parametrize("seed", [-1, 2 ** 63, 1.5, "7", True])
def test_args_for_type_rejects_bad_seed(seed):
    with pytest.raises(ValueError):
        kdrec.args_for_type("ab", seed=seed)


def test_args_for_type_rejects_empty_text():
    with pytest.raises(ValueError):
        kdrec.args_for_type("")


def test_args_for_key_normalises_combo():
    assert kdrec.args_for_key("Cmd+Opt+R") == ["key", "--combo", "cmd+opt+r"]


@pytest.mark.parametrize("combo", ["", "cmd+", "hyper+r", "cmd+opt"])
def test_args_for_key_rejects_bad_combo(combo):
    with pytest.raises(ValueError):
        kdrec.args_for_key(combo)


def test_args_for_record():
    assert kdrec.args_for_record("Book1", 60, "/tmp/x.mov") == [
        "record", "--title-contains", "Book1", "--fps", "60", "--out", "/tmp/x.mov"]


def test_args_for_record_with_bundle():
    assert kdrec.args_for_record("Book1", 60, "/tmp/x.mov", bundle="com.microsoft.Excel") == [
        "record", "--title-contains", "Book1", "--bundle", "com.microsoft.Excel",
        "--fps", "60", "--out", "/tmp/x.mov"]
    with pytest.raises(ValueError):
        kdrec.args_for_record("Book1", 60, "/tmp/x.mov", bundle="")


def test_recording_passes_bundle():
    rec = kdrec.Recording("Book1", 60, "/tmp/x.mov", binary="/bin/kdrec", bundle="com.apple.TextEdit")
    assert rec.cmd[rec.cmd.index("--bundle") + 1] == "com.apple.TextEdit"


def test_args_for_click():
    assert kdrec.args_for_click() == ["click"]


def test_run_parses_json_and_raises_on_error(tmp_path):
    fake = tmp_path / "fake"
    fake.write_text("#!/bin/sh\n"
                    "if [ \"$1\" = ok ]; then echo '{\"a\": 1}'; exit 0; fi\n"
                    "echo '{\"error\": \"nope\"}'; exit 2\n")
    fake.chmod(0o755)
    assert kdrec.run("ok", binary=str(fake)) == {"a": 1}
    with pytest.raises(kdrec.KdrecError, match="nope"):
        kdrec.run("bad", binary=str(fake))


def test_frame_for_host_time_uses_first_pts_on_host_clock():
    # frame n shows host time first_pts + n/fps; arrival (started_host_time) trails by ~1 frame
    start = {"started_host_time": 1000.017, "first_pts": 1000.0}
    assert kdrec.frame_for_host_time(1000.5, start, fps=60) == 30
    assert kdrec.frame_for_host_time(999.0, start, fps=60) == -60


def test_frame_for_host_time_falls_back_when_pts_not_host_clock():
    start = {"started_host_time": 1000.0, "first_pts": 55.5}
    assert kdrec.frame_for_host_time(1000.5, start, fps=60) == 30


def test_build_command_uses_required_frameworks():
    cmd = kdrec.build_command("/src/kdrec.swift", "/out/kdrec")
    assert cmd[0] == "swiftc" and "-O" in cmd
    for fw in ("ScreenCaptureKit", "AVFoundation", "AppKit"):
        i = cmd.index(fw)
        assert cmd[i - 1] == "-framework"
    assert cmd[-2:] == ["-o", "/out/kdrec"] or cmd[cmd.index("-o") + 1] == "/out/kdrec"


def test_bin_path_is_under_gitignored_build():
    assert kdrec.BIN.parts[-4:] == ("build", "walkthrough", "bin", "kdrec")
    assert kdrec.BIN.parent.parent.parent.parent.name == "video"


needs_swiftc = pytest.mark.skipif(sys.platform != "darwin" or not shutil.which("swiftc"),
                                  reason="needs macOS + swiftc")


@needs_swiftc
def test_built_binary_now_and_argument_errors():
    # Harmless: `now` and argument validation touch no screen, input or permission.
    kdrec.build()
    assert kdrec.now() > 0
    with pytest.raises(kdrec.KdrecError, match="unknown modifier"):
        kdrec.run("key", "--combo", "hyper+r")
    with pytest.raises(kdrec.KdrecError, match="missing --y"):
        kdrec.run("move", "--x", "1")
    with pytest.raises(kdrec.KdrecError, match="unknown subcommand"):
        kdrec.run("bogus")
    # Bad numbers must come back as JSON errors, never a Swift trap.
    for seed in ("-1", "1e400", "99999999999999999999"):
        with pytest.raises(kdrec.KdrecError, match="--seed"):
            kdrec.run("type", "--text", "x", "--seed", seed)
    with pytest.raises(kdrec.KdrecError, match="--count"):
        kdrec.run("click", "--count", "1e300")


@needs_swiftc
def test_record_slot_arithmetic_selftest():
    # The frame-slot plan record uses (bounded repeat bursts, late samples shifted not
    # dropped, timer never takes a slot a real sample may still claim) is pure Swift.
    kdrec.build()
    r = kdrec.run("selftest")
    assert r["ok"] is True and r["checks"] >= 23


def test_recording_stop_kills_on_timeout(tmp_path):
    fake = tmp_path / "fake"
    fake.write_text("#!/bin/sh\ntrap '' INT\necho '{\"started_host_time\": 1, \"first_pts\": 1}'\n"
                    "exec sleep 30\n")
    fake.chmod(0o755)
    rec = kdrec.Recording("x", 60, str(tmp_path / "o.mov"), binary=str(fake))
    assert rec.start(timeout=5)["first_pts"] == 1
    with pytest.raises(kdrec.KdrecError, match="did not finish"):
        rec.stop(timeout=0.5)
    assert rec.proc.poll() is not None


# ---- live ---------------------------------------------------------------------------------

@live
def test_now_monotonic():
    kdrec.build()
    a = kdrec.now()
    b = kdrec.now()
    assert b > a > 0


@live
def test_front_reports_finder_when_frontmost():
    kdrec.build()
    subprocess.run(["osascript", "-e", 'tell application "Finder" to activate'], check=True)
    time.sleep(1.0)
    f = kdrec.run("front")
    assert f["app"] == "com.apple.finder"
    assert isinstance(f["windows"], list)
    for w in f["windows"]:
        assert set(w) == {"title", "layer", "bounds"}
        assert isinstance(w["layer"], int)


@live
def test_record_two_seconds_of_textedit_window(tmp_path):
    kdrec.build()
    marker = f"kdrec-test-{os.getpid()}"
    doc = tmp_path / f"{marker}.txt"
    doc.write_text("kdrec live test\n")
    subprocess.run(["open", "-a", "TextEdit", str(doc)], check=True)
    time.sleep(2.0)
    out = tmp_path / "t.mov"
    try:
        rec = kdrec.Recording(marker, 60, str(out))
        start = rec.start()
        assert start["started_host_time"] > 0 and "first_pts" in start
        time.sleep(2.0)
        stop = rec.stop()
        print("\nkdrec start:", json.dumps(start), "\nkdrec stop:", json.dumps(stop))
        assert stop["frames"] > 0
        assert stop["dropped"] == 0, stop
        assert stop["max_shift_slots"] <= 1, stop   # frame<->time mapping holds to 1 slot
    finally:
        subprocess.run(["osascript", "-e",
                        f'tell application "TextEdit" to close (every document whose name '
                        f'contains "{marker}") saving no'], check=False)
    assert out.exists()
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=r_frame_rate,avg_frame_rate:format=duration", "-of", "json", str(out)],
        capture_output=True, text=True, check=True)
    info = json.loads(probe.stdout)
    assert abs(float(info["format"]["duration"]) - 2.0) <= 0.2
    num, den = info["streams"][0]["r_frame_rate"].split("/")
    assert abs(int(num) / int(den) - 60) < 0.5


# ---- final review, Important 3: the frontmost guard on every posted input -----------------

def test_input_args_carry_bundle_guard():
    b = "com.microsoft.Excel"
    assert kdrec.args_for_click(bundle=b) == ["click", "--bundle", b]
    assert kdrec.args_for_type("ab", bundle=b)[-2:] == ["--bundle", b]
    assert kdrec.args_for_key("return", bundle=b) == ["key", "--combo", "return", "--bundle", b]
    for fn in (lambda: kdrec.args_for_click(bundle=""),
               lambda: kdrec.args_for_type("a", bundle=""),
               lambda: kdrec.args_for_key("a", bundle="")):
        with pytest.raises(ValueError, match="bundle"):
            fn()


def _swift_func(name):
    src = kdrec.SRC.read_text(encoding="utf-8")
    start = src.index(f"func {name}(")
    end = src.find("\nfunc ", start + 1)
    return src[start:end]


def test_swift_checks_front_app_inside_every_click_and_key_post():
    # The guard lives in the posting primitives, so it runs immediately before EVERY posted
    # mouse-down/up and key-down/up (each character of `type`, the Return after it).
    mouse = _swift_func("postMouse")
    assert "requireFrontBundle()" in mouse and ".mouseMoved" in mouse
    assert "requireFrontBundle()" in _swift_func("postKey")
    guard = _swift_func("requireFrontBundle")
    assert "frontmostBundle()" in guard and "frontWindowBundle()" in guard
    assert "code: 5" in guard and "releaseHeld()" in guard
    assert "frontmostApplication" in _swift_func("frontmostBundle")
    assert "CGWindowListCopyWindowInfo" in _swift_func("frontWindowBundle")
    for cmd in ("cmdClick", "cmdKey", "cmdType"):
        assert 'values["bundle"]' in _swift_func(cmd) or "setFrontGuard(a)" in _swift_func(cmd)
