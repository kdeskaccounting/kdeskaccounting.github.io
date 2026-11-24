import subprocess
import sys

import pytest

from walkthrough import voice

NAME = "Stephen – Park Detective"


def _fetch(voices):
    return lambda url, key: {"voices": voices}


@pytest.fixture(autouse=True)
def key(monkeypatch):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "k")


def test_exact_name_match():
    vs = [{"name": "Stephen - Park Detective", "voice_id": "no"},
          {"name": NAME, "voice_id": "yes"}]
    assert voice.voice_id(NAME, fetch=_fetch(vs)) == "yes"


def test_no_match_raises():
    with pytest.raises(LookupError):
        voice.voice_id(NAME, fetch=_fetch([{"name": "Other", "voice_id": "x"}]))


def test_two_matches_raise():
    with pytest.raises(LookupError):
        voice.voice_id(NAME, fetch=_fetch([{"name": NAME, "voice_id": "a"},
                                           {"name": NAME, "voice_id": "b"}]))


def _spec(tmp_path):
    yaml = pytest.importorskip("yaml")
    p = tmp_path / "w.yaml"
    p.write_text(yaml.safe_dump({
        "slug": "t", "product": "P", "source": "x.xlsx", "source_md5": "0" * 32,
        "window": {"width": 1440, "height": 900, "zoom": 125}, "voice_name": NAME,
        "tts": {"provider": "elevenlabs", "model": "eleven_multilingual_v2"},
        "end_card": {"price_from_gumroad": "abc", "url": "u"},
        "beats": [{"id": "a", "narration": "Hello there.",
                   "caption": {"text": "Hi", "on": {"word": "Hello"}}, "camera": {"focus": "window"},
                   "actions": [{"on": {"word": "Hello"}, "do": "tab", "sheet": "Setup"}]},
                  {"id": "b", "narration": "Second scene text.",
                   "caption": {"text": "Two", "on": {"word": "Second"}}, "camera": {"focus": "window"},
                   "actions": [{"on": {"word": "Second"}, "do": "tab", "sheet": "Setup"}]}]}),
        encoding="utf-8")
    return p


def test_quota_stop_exits_3(tmp_path, capsys):
    import build_walkthrough as bw
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        if "--dry-run" in cmd:
            return subprocess.CompletedProcess(cmd, 0, "scene 00:    12 characters\n"
                                               "scene 01:    18 characters\n"
                                               "total: 30 characters across 2 scenes\n", "")
        return subprocess.CompletedProcess(cmd, 2, "", "ElevenLabs: 401 quota_exceeded")

    rc = bw.narrate_stage(str(_spec(tmp_path)), run=run, resolve=lambda n: "VID",
                          out_root=tmp_path / "out")
    assert rc == 3
    assert "QUOTA: 30 characters still to narrate" in capsys.readouterr().out
    assert "--require-provider" in calls[-1] and "elevenlabs" in calls[-1]


def test_other_failure_passes_rc(tmp_path):
    import build_walkthrough as bw

    def run(cmd, **kw):
        if "--dry-run" in cmd:
            return subprocess.CompletedProcess(cmd, 0, "total: 5 characters across 1 scenes\n", "")
        return subprocess.CompletedProcess(cmd, 2, "", "boom")

    assert bw.narrate_stage(str(_spec(tmp_path)), run=run, resolve=lambda n: "VID",
                            out_root=tmp_path / "out") == 2


def test_narrate_stage_never_prints_voice_id(tmp_path, capsys):
    import build_walkthrough as bw

    def run(cmd, **kw):
        if "--dry-run" in cmd:
            return subprocess.CompletedProcess(cmd, 0, "total: 5 characters\nprovider elevenlabs · voice VID · m\n", "e VID")
        return subprocess.CompletedProcess(cmd, 2, "ok voice VID\n", "bad VID")

    bw.narrate_stage(str(_spec(tmp_path)), run=run, resolve=lambda n: "VID", out_root=tmp_path / "o")
    cap = capsys.readouterr()
    assert "VID" not in cap.out and "VID" not in cap.err


def test_say_test_never_prints_voice_id(tmp_path, capsys):
    pytest.importorskip("yaml")
    import build_walkthrough as bw

    def run(cmd, **kw):
        return subprocess.CompletedProcess(cmd, 2, "voice VID\n", "bad VID")

    bw.say_test(run=run, resolve=lambda n: "VID", out_root=tmp_path, play=False)
    cap = capsys.readouterr()
    assert "VID" not in cap.out and "VID" not in cap.err
