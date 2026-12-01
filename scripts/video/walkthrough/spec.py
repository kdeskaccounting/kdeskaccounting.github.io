"""Load and validate walkthrough.yaml, and write the narrate.py-compatible spec.

Only the standard library at module top; yaml is imported inside the functions that need it.
"""
import os
import re

ACTIONS = {"tab", "select", "type", "scroll", "move", "key"}
EDGES = {"start", "end"}
# Product price figures (R1, plus $67 for SaaS Metrics) and the words "price"/"priced". Other
# dollar amounts are allowed.
_PRICES = r"(?:49|67|79|97|149|249|599|1,?997)"
PRICE_RE = re.compile(
    rf"\$\s?{_PRICES}(?:\.00)?\b|\b{_PRICES}(?:\.00)?\s+dollars\b|\bpriced?\b", re.I)
CPA_RE = re.compile(r"\bCPA\b|audit[- ]ready", re.I)
VOICE_KEYS = {"voice", "voice_id"}


class SpecError(ValueError):
    pass


def _forbid_voice(node, path="spec"):
    if isinstance(node, dict):
        for k, v in node.items():
            if str(k) in VOICE_KEYS:
                raise SpecError(f"{path}: key {k!r} is forbidden (the voice id is resolved at "
                                "runtime and never written to a spec)")
            _forbid_voice(v, f"{path}.{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            _forbid_voice(v, f"{path}[{i}]")


def _check_copy(text, where):
    if PRICE_RE.search(text):
        raise SpecError(f"{where}: prices are never spoken or captioned: {text!r}")
    if CPA_RE.search(text):
        raise SpecError(f"{where}: never say 'CPA' or 'audit-ready': {text!r}")


def _check_on(on, where):
    if not isinstance(on, dict) or not isinstance(on.get("word"), str) or not on["word"]:
        raise SpecError(f"{where}: `on` needs a `word`")
    if "edge" in on and on["edge"] not in EDGES:
        raise SpecError(f"{where}: edge must be start or end, got {on['edge']!r}")
    if "nth" in on and (not isinstance(on["nth"], int) or on["nth"] < 1):
        raise SpecError(f"{where}: nth must be an integer >= 1")


def _check_action(act, where):
    if not isinstance(act, dict):
        raise SpecError(f"{where}: action must be a mapping")
    do = act.get("do")
    if do not in ACTIONS:
        raise SpecError(f"{where}: unknown action {do!r}; allowed: {sorted(ACTIONS)}")
    _check_on(act.get("on"), where)
    need = {"tab": ("sheet",), "type": ("text",), "scroll": ("to",), "move": ("cell",),
            "key": ("combo",)}.get(do, ())
    for f in need:
        if f not in act:
            raise SpecError(f"{where}: `{do}` needs `{f}`")
    if do == "select" and "cell" not in act and "range" not in act:
        raise SpecError(f"{where}: `select` needs `cell` or `range`")
    if do == "key":
        combo = re.sub(r"\s+", "", str(act["combo"])).lower()
        if combo == "alt+down":
            raise SpecError(f"{where}: key combo alt+down opens a dropdown; dropdowns are forbidden")


def _validate(spec):
    if not isinstance(spec, dict):
        raise SpecError("spec must be a mapping")
    _forbid_voice(spec)
    for k in ("slug", "product", "beats"):
        if not spec.get(k):
            raise SpecError(f"missing required key {k!r}")
    beats = spec["beats"]
    if not isinstance(beats, list):
        raise SpecError("beats must be a list")
    seen = set()
    for i, beat in enumerate(beats):
        if not isinstance(beat, dict) or not beat.get("id"):
            raise SpecError(f"beat #{i + 1}: missing `id`")
        bid = beat["id"]
        if bid in seen:
            raise SpecError(f"beat {bid}: duplicate id")
        seen.add(bid)
        where = f"beat {bid}"
        if not isinstance(beat.get("narration"), str) or not beat["narration"].strip():
            raise SpecError(f"{where}: missing narration")
        _check_copy(beat["narration"], where)
        cap = beat.get("caption")
        if cap is not None:
            if not isinstance(cap, dict) or not isinstance(cap.get("text"), str):
                raise SpecError(f"{where}: caption needs `text`")
            _check_copy(cap["text"], f"{where} caption")
            _check_on(cap.get("on"), f"{where} caption")
        for j, act in enumerate(beat.get("actions") or []):
            _check_action(act, f"{where} action #{j + 1}")
    wn = spec.get("workbook_name")
    if wn is not None and not (isinstance(wn, str) and wn.strip() and "/" not in wn
                               and not wn.startswith(".")):
        raise SpecError("workbook_name must be a plain file name, e.g. 'ASC 842 Lease "
                        "Accounting Workbook.xlsx'")
    say = spec.get("say")
    if say is not None and not (isinstance(say, dict) and
                                all(isinstance(k, str) and isinstance(v, str) for k, v in say.items())):
        raise SpecError("say must be a mapping of word to respelling")


def load(path):
    import yaml
    with open(os.path.expanduser(path), encoding="utf-8") as f:
        spec = yaml.safe_load(f)
    _validate(spec)
    if isinstance(spec.get("source"), str):
        spec["source"] = os.path.expanduser(spec["source"])
    return spec


def narrate_spec(spec, out_path):
    """Write a narrate.py spec: one scene per beat, tts without a voice. Returns out_path."""
    import yaml
    tts = {k: v for k, v in (spec.get("tts") or {}).items() if k not in VOICE_KEYS}
    if spec.get("say"):
        tts["say"] = dict(spec["say"])
    data = {"scenes": [{"narration": b["narration"]} for b in spec["beats"]], "tts": tts}
    with open(out_path, "w", encoding="utf-8") as f:
        yaml.safe_dump(data, f, allow_unicode=True, sort_keys=False)
    return out_path


def actions_in_order(spec):
    """Rehearsal events (R2): every action in spec order, {beat, index, do, ...} - no `t`,
    so no narration audio is needed."""
    out = []
    for beat in spec["beats"]:
        for k, act in enumerate(beat.get("actions") or []):
            ev = {key: v for key, v in act.items() if key != "on"}
            ev.update(beat=beat["id"], index=k)
            out.append(ev)
    return out


def refs_in(spec):
    """Every cell/range ref the spec uses (camera focus, then action targets), unique, in
    order of first use. `focus: window` is not a ref."""
    refs = []
    for beat in spec["beats"]:
        focus = (beat.get("camera") or {}).get("focus")
        if focus and focus != "window":
            refs.append(focus)
        for act in beat.get("actions") or []:
            for key in ("cell", "range", "to"):
                if act.get(key):
                    refs.append(act[key])
    return list(dict.fromkeys(refs))


def expects(spec):
    """{beat_id: {ref: expected}} for the beats that carry `expect:`, in spec order."""
    return {b["id"]: dict(b["expect"]) for b in spec["beats"] if b.get("expect")}


# ---- frozen.json (final review, Important 2) -----------------------------------------------
# rehearse writes {"format": 2, "source_md5", "beats_sha256", "beats": {beat: {ref: value}},
# "final": {ref: value}}. The md5 and hash tie the frozen numbers to the workbook and the
# script they were read from, so `record` refuses a freeze made before either changed.
# "final" is every expect ref read once more after the last action: `record` reads the same
# refs back before closing and aborts the take on any difference.

FROZEN_FORMAT = 2


def beats_hash(spec):
    """sha256 over each beat's id, narration, actions and expect (camera and captions are
    presentation only and do not invalidate a freeze)."""
    import hashlib
    import json
    beats = [{"id": b.get("id"), "narration": b.get("narration"),
              "actions": b.get("actions") or [], "expect": b.get("expect") or {}}
             for b in spec.get("beats") or []]
    blob = json.dumps(beats, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def final_refs(spec):
    """Every `expect:` ref, unique, in spec order."""
    refs = []
    for b in spec.get("beats") or []:
        refs += list((b.get("expect") or {}).keys())
    return list(dict.fromkeys(refs))


def frozen_doc(spec, values, final):
    return {"format": FROZEN_FORMAT, "source_md5": spec.get("source_md5"),
            "beats_sha256": beats_hash(spec), "beats": values, "final": final}


def is_current_frozen(data):
    return isinstance(data, dict) and data.get("format") == FROZEN_FORMAT


def frozen_values(data):
    """{beat_id: {ref: value}} from a frozen.json of either format (the pre-format-2 file
    was that mapping itself). Readers that only display or cross-check numbers use this;
    `record` refuses anything but the current format."""
    if is_current_frozen(data):
        return data.get("beats") or {}
    return data or {}
