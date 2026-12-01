"""walkthrough.yaml loader: validation and the narrate-compatible spec. yaml is imported lazily."""
import copy
import pathlib

import pytest

from walkthrough import spec as S

BASE = {
    "slug": "demo",
    "product": "Demo Workbook",
    "source": "~/somewhere/demo.xlsx",
    "window": {"width": 1440, "height": 900, "zoom": 125},
    "tts": {"provider": "elevenlabs", "model": "eleven_multilingual_v2"},
    "beats": [
        {
            "id": "setup-rate",
            "narration": "Everything starts on Setup. Every lease reads this one rate.",
            "caption": {"text": "One rate", "on": {"word": "rate"}},
            "camera": {"focus": "Setup!C11", "zoom": 1.6},
            "actions": [
                {"on": {"word": "Setup"}, "do": "tab", "sheet": "Setup"},
                {"on": {"word": "rate", "edge": "end"}, "do": "type", "text": "5.25", "enter": True},
            ],
        },
        {"id": "second", "narration": "Then the schedule ties to zero."},
    ],
}


def write(tmp_path, data):
    yaml = pytest.importorskip("yaml")
    p = tmp_path / "walkthrough.yaml"
    p.write_text(yaml.safe_dump(data, allow_unicode=True))
    return str(p)


def variant(**beat0):
    d = copy.deepcopy(BASE)
    d["beats"][0].update(beat0)
    return d


def test_valid_minimal_spec_loads(tmp_path):
    out = S.load(write(tmp_path, BASE))
    assert out["slug"] == "demo"
    assert len(out["beats"]) == 2
    assert out["source"] == str(pathlib.Path("~/somewhere/demo.xlsx").expanduser())
    assert "~" not in out["source"]


def test_unknown_action_refused(tmp_path):
    d = variant(actions=[{"on": {"word": "Setup"}, "do": "drag"}])
    with pytest.raises(S.SpecError, match="drag"):
        S.load(write(tmp_path, d))


def test_dropdown_combo_refused(tmp_path):
    d = variant(actions=[{"on": {"word": "Setup"}, "do": "key", "combo": "Alt+Down"}])
    with pytest.raises(S.SpecError, match="(?i)alt\\+down"):
        S.load(write(tmp_path, d))


@pytest.mark.parametrize("text", ["It costs $249 today.", "Just 249 dollars.", "Only $ 49.",
                                  "It is $67.", "Just 67 dollars.",
                                  "A fair price.", "It is priced low."])
def test_price_in_narration_refused(tmp_path, text):
    d = variant(narration=text)
    with pytest.raises(S.SpecError, match="setup-rate"):
        S.load(write(tmp_path, d))


def test_other_dollar_amounts_allowed(tmp_path):
    d = variant(narration="The lease liability starts at $1,200 and the rent is $5 a day.")
    S.load(write(tmp_path, d))


@pytest.mark.parametrize("text", ["Built by a CPA.", "Your audit-ready file.", "audit ready!"])
def test_cpa_and_audit_ready_refused(tmp_path, text):
    with pytest.raises(S.SpecError, match="setup-rate"):
        S.load(write(tmp_path, variant(narration=text)))


@pytest.mark.parametrize("key", ["voice", "voice_id"])
def test_voice_id_key_refused(tmp_path, key):
    d = copy.deepcopy(BASE)
    d["tts"][key] = "abc123"
    with pytest.raises(S.SpecError, match=key):
        S.load(write(tmp_path, d))


def test_narrate_spec_has_no_voice(tmp_path):
    yaml = pytest.importorskip("yaml")
    sp = S.load(write(tmp_path, BASE))
    out = S.narrate_spec(sp, str(tmp_path / "narrate.yaml"))
    data = yaml.safe_load(pathlib.Path(out).read_text())
    assert [s["narration"] for s in data["scenes"]] == [b["narration"] for b in BASE["beats"]]
    assert data["tts"]["provider"] == "elevenlabs"
    assert "voice" not in data["tts"] and "voice_id" not in data["tts"]
    assert "voice" not in data


def test_say_passed_to_tts(tmp_path):
    yaml = pytest.importorskip("yaml")
    d = copy.deepcopy(BASE)
    d["say"] = {"ASC": "A S C"}
    sp = S.load(write(tmp_path, d))
    out = S.narrate_spec(sp, str(tmp_path / "n.yaml"))
    assert yaml.safe_load(pathlib.Path(out).read_text())["tts"]["say"] == {"ASC": "A S C"}


def test_workbook_name_accepted(tmp_path):
    d = copy.deepcopy(BASE)
    d["workbook_name"] = "ASC 842 Lease Accounting Workbook.xlsx"
    assert S.load(write(tmp_path, d))["workbook_name"] == "ASC 842 Lease Accounting Workbook.xlsx"


@pytest.mark.parametrize("bad", ["", "dir/Book.xlsx", ".hidden.xlsx", 42])
def test_workbook_name_must_be_plain_file_name(tmp_path, bad):
    d = copy.deepcopy(BASE)
    d["workbook_name"] = bad
    with pytest.raises(S.SpecError, match="workbook_name"):
        S.load(write(tmp_path, d))
