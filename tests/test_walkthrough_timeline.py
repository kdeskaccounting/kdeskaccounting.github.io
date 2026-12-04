"""Global timeline: durations.json + scene_NN.words.json -> absolute action times."""
import json

import pytest

from walkthrough import timeline as T


def W(text, start, end):
    return {"text": text, "start": start, "end": end}


def make_dir(tmp_path, durations=(2.0, 3.0), scenes=None):
    # narrate.py: durations.json is {"0": s, "1": s, ...}; words are scene_00.words.json ...
    (tmp_path / "durations.json").write_text(
        json.dumps({str(i): d for i, d in enumerate(durations)}))
    scenes = scenes if scenes is not None else [
        [W("Open", 0.2, 0.5), W("Setup.", 0.6, 1.0)],
        [W("The", 0.1, 0.3), W("Rate", 0.8, 1.2), W("drives", 1.3, 1.7), W("it.", 1.8, 2.0)],
    ]
    for i, words in enumerate(scenes):
        (tmp_path / f"scene_{i:02d}.words.json").write_text(json.dumps(words))
    return str(tmp_path)


def spec_with(actions, caption=None, beat2_id="b2"):
    b2 = {"id": beat2_id, "narration": "The rate drives it.", "actions": actions}
    if caption:
        b2["caption"] = caption
    return {"beats": [{"id": "b1", "narration": "Open Setup.", "actions": []}, b2]}


def test_offsets_accumulate(tmp_path):
    d = make_dir(tmp_path)
    ev = T.build(spec_with([{"on": {"word": "rate"}, "do": "select", "cell": "Setup!C11"}]), d)
    assert len(ev) == 1
    assert ev[0]["t"] == pytest.approx(2.8)
    assert ev[0]["beat"] == "b2" and ev[0]["index"] == 0 and ev[0]["do"] == "select"
    assert ev[0]["cell"] == "Setup!C11"


def test_edge_end_and_offset(tmp_path):
    d = make_dir(tmp_path)
    ev = T.build(spec_with([
        {"on": {"word": "rate", "edge": "end"}, "do": "key", "combo": "a"},
        {"on": {"word": "rate", "offset": 0.25}, "do": "key", "combo": "b"},
        {"on": {"word": "rate", "edge": "end", "offset": -0.1}, "do": "key", "combo": "c"},
    ]), d)
    by = {e["combo"]: e["t"] for e in ev}
    assert by["a"] == pytest.approx(3.2)
    assert by["b"] == pytest.approx(3.05)
    assert by["c"] == pytest.approx(3.1)


def test_unknown_trigger_word_refused(tmp_path):
    d = make_dir(tmp_path)
    with pytest.raises(T.TimelineError) as e:
        T.build(spec_with([{"on": {"word": "banana"}, "do": "move", "cell": "A1"}]), d)
    msg = str(e.value)
    assert "b2" in msg and "banana" in msg
    for w in ("The", "Rate", "drives", "it."):
        assert w in msg


def test_ambiguous_word_requires_nth(tmp_path):
    scenes = [[W("a", 0, 0.1)], [W("rate", 0.5, 0.9), W("and", 1.0, 1.2), W("rate", 1.5, 1.9)]]
    d = make_dir(tmp_path, scenes=scenes)
    with pytest.raises(T.TimelineError) as e:
        T.build(spec_with([{"on": {"word": "rate"}, "do": "move", "cell": "A1"}]), d)
    assert "nth" in str(e.value) and "b2" in str(e.value)
    ev = T.build(spec_with([{"on": {"word": "rate", "nth": 2}, "do": "move", "cell": "A1"}]), d)
    assert ev[0]["t"] == pytest.approx(3.5)
    with pytest.raises(T.TimelineError):
        T.build(spec_with([{"on": {"word": "rate", "nth": 3}, "do": "move", "cell": "A1"}]), d)


def test_punctuation_insensitive(tmp_path):
    d = make_dir(tmp_path)
    ev = T.build(spec_with([{"on": {"word": "rate."}, "do": "move", "cell": "A1"},
                            {"on": {"word": "IT"}, "do": "move", "cell": "A2"}]), d)
    assert [e["t"] for e in ev] == [pytest.approx(2.8), pytest.approx(3.8)]


def test_events_sorted_and_stable(tmp_path):
    d = make_dir(tmp_path)
    ev = T.build(spec_with([
        {"on": {"word": "drives"}, "do": "key", "combo": "late"},
        {"on": {"word": "rate"}, "do": "key", "combo": "first"},
        {"on": {"word": "rate"}, "do": "key", "combo": "second"},
    ]), d)
    assert [e["combo"] for e in ev] == ["first", "second", "late"]
    assert [e["index"] for e in ev] == [1, 2, 0]
    assert [e["t"] for e in ev] == sorted(e["t"] for e in ev)


def test_missing_words_refused(tmp_path):
    d = make_dir(tmp_path)
    (tmp_path / "scene_01.words.json").write_text("null")
    with pytest.raises(T.TimelineError) as e:
        T.build(spec_with([{"on": {"word": "rate"}, "do": "move", "cell": "A1"}]), d)
    assert "b2" in str(e.value)


def test_beat_bounds_and_caption_spans(tmp_path):
    d = make_dir(tmp_path)
    assert T.beat_bounds(d) == [(0.0, 2.0), (2.0, 5.0)]
    spans = T.caption_spans(spec_with([], caption={"text": "One rate", "on": {"word": "rate"}}), d)
    assert spans == [(pytest.approx(2.8), pytest.approx(5.0), "One rate")]
