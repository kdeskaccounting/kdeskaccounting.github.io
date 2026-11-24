"""Global timeline: absolute action and caption times from narrate.py's output.

Reads `durations.json` ({"0": seconds, "1": ...} in beat order) and `scene_NN.words.json`
([{text,start,end}] seconds within that scene's WAV, lead-in included) from `audio_dir`.
Scene i is beat i. Standard library only.
"""
import json
import os
import re

_PUNCT = re.compile(r"[^\w]+$")


class TimelineError(ValueError):
    pass


def _norm(text):
    """Case-insensitive, trailing punctuation stripped (same rule as illustrate.resolve_times)."""
    return _PUNCT.sub("", str(text).strip().lower())


def _durations(audio_dir):
    path = os.path.join(audio_dir, "durations.json")
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError) as exc:
        raise TimelineError(f"cannot read {path}: {exc}") from exc
    if isinstance(raw, dict):
        try:
            return [float(raw[k]) for k in sorted(raw, key=int)]
        except (ValueError, TypeError) as exc:
            raise TimelineError(f"{path}: expected scene index -> seconds") from exc
    return [float(x) for x in raw]


def beat_bounds(audio_dir):
    """[(start, end)] absolute seconds per beat."""
    out, t = [], 0.0
    for d in _durations(audio_dir):
        out.append((t, t + d))
        t += d
    return out


def _words(audio_dir, i, beat_id):
    path = os.path.join(audio_dir, f"scene_{i:02d}.words.json")
    try:
        with open(path, encoding="utf-8") as f:
            words = json.load(f)
    except (OSError, ValueError) as exc:
        raise TimelineError(f"beat {beat_id!r}: cannot read word timings {path}: {exc}") from exc
    if not words:
        raise TimelineError(f"beat {beat_id!r}: {path} holds no word timings "
                            "(the narration provider returned none)")
    return words


def _resolve(on, words, scene_start, beat_id):
    word = on["word"]
    hits = [w for w in words if _norm(w["text"]) == _norm(word)]
    avail = ", ".join(str(w["text"]) for w in words)
    if not hits:
        raise TimelineError(f"beat {beat_id!r}: trigger word {word!r} is not in the narration; "
                            f"words available: {avail}")
    if "nth" not in on and len(hits) > 1:
        raise TimelineError(f"beat {beat_id!r}: trigger word {word!r} appears {len(hits)} times; "
                            f"add nth: 1..{len(hits)}; words available: {avail}")
    nth = on.get("nth", 1)
    if nth > len(hits):
        raise TimelineError(f"beat {beat_id!r}: trigger word {word!r} has nth={nth} but appears "
                            f"only {len(hits)} time(s); words available: {avail}")
    edge = on.get("edge", "start")
    return scene_start + float(hits[nth - 1][edge]) + float(on.get("offset", 0.0))


def build(spec, audio_dir):
    """Events sorted by absolute `t` (stable): {t, beat, index, do, ...action fields}."""
    bounds = beat_bounds(audio_dir)
    beats = spec["beats"]
    if len(bounds) != len(beats):
        raise TimelineError(f"durations.json has {len(bounds)} scenes but the spec has "
                            f"{len(beats)} beats")
    events = []
    for i, beat in enumerate(beats):
        acts = beat.get("actions") or []
        if not acts:
            continue
        words = _words(audio_dir, i, beat["id"])
        for k, act in enumerate(acts):
            t = _resolve(act["on"], words, bounds[i][0], beat["id"])
            ev = {key: v for key, v in act.items() if key != "on"}
            ev.update(t=t, beat=beat["id"], index=k)
            events.append(ev)
    events.sort(key=lambda e: e["t"])  # sort is stable: ties keep spec order
    return events


def caption_spans(spec, audio_dir):
    """[(start, end, text)]: from the caption's word to the end of its beat."""
    bounds = beat_bounds(audio_dir)
    if len(bounds) != len(spec["beats"]):
        raise TimelineError(f"durations.json has {len(bounds)} scenes but the spec has "
                            f"{len(spec['beats'])} beats")
    spans = []
    for i, beat in enumerate(spec["beats"]):
        cap = beat.get("caption")
        if not cap:
            continue
        start, end = bounds[i]
        if cap.get("on"):
            start = _resolve(cap["on"], _words(audio_dir, i, beat["id"]), bounds[i][0], beat["id"])
        spans.append((start, end, cap["text"]))
    return spans
