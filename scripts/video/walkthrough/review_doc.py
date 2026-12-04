"""The script Stephen approves at G2: one Markdown document per walkthrough.

Each beat shows its narration with the actions marked inline right after their trigger
words, e.g. `this one rate [on "rate": select Setup!C11, type 5.25], so ...`, plus its
caption, its camera and the numbers it expects. With a frozen.json from `rehearse`
({beat_id: {ref: value}}, R14) every expected value is shown as read back from Excel; before
rehearsal (frozen=None) each one says "(to be read back by rehearsal)".

Stdlib only.
"""
import json
import os
import re

WPM = 150            # estimate only; the real durations come from the narration audio
LEAD_IN_S = 0.3      # narrate.py's default per-scene lead-in

_WORD = re.compile(r"\S+")
_TRAIL = re.compile(r"[^\w]+$")


def _norm(text):
    """Same rule as timeline._norm: case-insensitive, trailing punctuation stripped."""
    return _TRAIL.sub("", str(text).strip().lower())


def fmt_value(v):
    if v is None:
        return "(empty)"
    if isinstance(v, bool):
        return str(v).lower()
    if isinstance(v, (int, float)):
        return format(v, ".15g")
    return json.dumps(str(v), ensure_ascii=False)


def _same(want, got):
    if isinstance(want, (int, float)) and isinstance(got, (int, float)) \
            and not isinstance(want, bool) and not isinstance(got, bool):
        return abs(float(want) - float(got)) <= 1e-9 * max(1.0, abs(float(want)))
    return want == got or str(want) == str(got)


def action_text(act):
    do = act["do"]
    if do == "tab":
        return f"tab {act['sheet']}"
    if do == "select":
        return f"select {act.get('cell') or act.get('range')}"
    if do == "type":
        return f"type {act['text']}" + (" + Enter" if act.get("enter") else "")
    if do == "scroll":
        return f"scroll to {act['to']}"
    if do == "move":
        return f"point at {act['cell']}"
    if do == "key":
        return f"key {act['combo']}"
    return do


def _trigger_label(on):
    word = on["word"]
    label = f'on end of "{word}"' if on.get("edge") == "end" else f'on "{word}"'
    if on.get("nth", 1) != 1:
        label += f" #{on['nth']}"
    if on.get("offset"):
        label += f" {float(on['offset']):+g}s"
    return label


def mark_narration(narration, actions):
    """The narration with `[on "word": action, action]` inserted after each trigger word
    (before its trailing punctuation). Actions sharing a trigger are grouped in spec order.
    A trigger that cannot be found is listed at the end as NOT FOUND."""
    groups = {}
    for act in actions or []:
        on = act["on"]
        key = (_norm(on["word"]), int(on.get("nth", 1)), on.get("edge", "start"),
               float(on.get("offset", 0.0)))
        groups.setdefault(key, {"label": _trigger_label(on), "acts": []})["acts"].append(act)

    words = list(_WORD.finditer(narration))
    seen = {}
    at = {}                       # word index -> [group keys]
    for i, m in enumerate(words):
        n = _norm(m.group())
        seen[n] = seen.get(n, 0) + 1
        for key in groups:
            if key[0] == n and key[1] == seen[n]:
                at.setdefault(i, []).append(key)

    placed = {k for ks in at.values() for k in ks}
    out, pos = [], 0
    for i, m in enumerate(words):
        if i not in at:
            continue
        token = m.group()
        core = token[:len(token) - len(_TRAIL.search(token).group())] \
            if _TRAIL.search(token) else token
        cut = m.start() + len(core)
        out.append(narration[pos:cut])
        for key in at[i]:
            g = groups[key]
            out.append(f" [{g['label']}: {', '.join(action_text(a) for a in g['acts'])}]")
        pos = cut
    out.append(narration[pos:])
    text = "".join(out)
    for key, g in groups.items():
        if key not in placed:
            text += (f" [NOT FOUND {g['label']}: "
                     f"{', '.join(action_text(a) for a in g['acts'])}]")
    return text


def beat_seconds(beat):
    return len(_WORD.findall(beat["narration"])) * 60.0 / WPM + LEAD_IN_S


def _mmss(s):
    s = int(round(s))
    return f"{s // 60}:{s % 60:02d}"


def _number_lines(beat, frozen):
    exp = beat.get("expect") or {}
    lines = []
    for ref, want in exp.items():
        if frozen is None:
            lines.append(f"- {ref}: expect {fmt_value(want)} (to be read back by rehearsal)")
            continue
        got_beat = frozen.get(beat["id"]) or {}
        if ref not in got_beat:
            lines.append(f"- {ref}: expect {fmt_value(want)} (NOT read back by rehearsal)")
        elif _same(want, got_beat[ref]):
            lines.append(f"- {ref} = {fmt_value(got_beat[ref])} (frozen by rehearsal)")
        else:
            lines.append(f"- {ref} = {fmt_value(got_beat[ref])} (frozen by rehearsal) - "
                         f"DIFFERS from the spec's expect {fmt_value(want)}")
    return lines


def render(spec, frozen):
    """Markdown for Stephen. `frozen` is frozen.json's {beat_id: {ref: value}}, or None
    before rehearsal. A format-2 frozen.json (with source_md5/beats_sha256) is accepted too."""
    from . import spec as spec_mod
    if frozen is not None:
        frozen = spec_mod.frozen_values(frozen)
    beats = spec["beats"]
    words = sum(len(_WORD.findall(b["narration"])) for b in beats)
    total = sum(beat_seconds(b) for b in beats)
    L = [f"# {spec['product']}: walkthrough script for review", ""]
    L.append(f"- Spec: `{spec['slug']}` - {len(beats)} beats, {words} words")
    L.append(f"- Estimated narration: about {_mmss(total)} at {WPM} words a minute "
             "(plus the title and end cards)")
    if spec.get("source"):
        L.append(f"- Workbook: `{os.path.basename(spec['source'])}`"
                 + (f" (md5 `{spec['source_md5']}`)" if spec.get("source_md5") else "")
                 + (f", shown on screen as \"{spec['workbook_name']}\""
                    if spec.get("workbook_name") else ""))
    if frozen is None:
        L.append("- Numbers: rehearsal has not run yet. Each expected value below is a "
                 "prediction; rehearsal reads the real value back from Excel.")
    else:
        n = sum(len(v) for v in frozen.values())
        L.append(f"- Numbers: {n} values frozen by rehearsal (frozen.json).")
    L += ["", "How to read it: each `[on \"word\": ...]` marks what happens on screen when "
          "that word is spoken. \"point at\" moves the pointer without clicking; \"select\" "
          "clicks the cell; \"type ... + Enter\" types the text and presses Enter.", ""]

    typed, sel = [], None          # (beat, text, the cell last selected before it)
    for b in beats:
        for a in b.get("actions") or []:
            if a["do"] == "select":
                sel = a.get("cell") or a.get("range")
            elif a["do"] == "tab":
                sel = None
            elif a["do"] == "type":
                typed.append((b["id"], a["text"], sel))
    if typed:
        L += ["## What gets typed", ""]
        L += [f"- {bid}: `{text}`" + (f" into {cell}" if cell else "")
              for bid, text, cell in typed]
        L.append("")

    for i, b in enumerate(beats, 1):
        L.append(f"## {i}. {b['id']} (about {beat_seconds(b):.0f} s)")
        L.append("")
        cap = b.get("caption")
        if cap:
            L.append(f"Caption: \"{cap['text']}\" ({_trigger_label(cap['on'])})  ")
        cam = b.get("camera") or {}
        focus = cam.get("focus")
        if focus and focus != "window":
            L.append(f"Camera: {focus} at {cam.get('zoom', 1.6)}x")
        else:
            L.append("Camera: wide")
        L += ["", "> " + mark_narration(b["narration"].strip(), b.get("actions")), ""]
        nums = _number_lines(b, frozen)
        if nums:
            L += ["Numbers:", ""] + nums + [""]
    return "\n".join(L).rstrip() + "\n"


def write(spec_path, build_root, out=None):
    """The `review-doc` subcommand: render <build_root>/<slug>/review.md (or `out`), using
    <build_root>/<slug>/frozen.json when rehearsal has written it. Returns the path."""
    import pathlib
    from walkthrough import spec as spec_mod
    spec = spec_mod.load(spec_path)
    root = pathlib.Path(build_root) / spec["slug"]
    fz = root / "frozen.json"
    frozen = json.loads(fz.read_text(encoding="utf-8")) if fz.exists() else None
    path = pathlib.Path(out) if out else root / "review.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render(spec, frozen), encoding="utf-8")
    return path
