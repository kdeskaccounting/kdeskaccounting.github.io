"""Map recorded event times onto the target (narration) timeline.

plan(events_log, tolerance_s=0.1, duration=None) -> segments
{src_start, src_end, dst_start, dst_end}, contiguous and monotonic in both src and dst,
covering src 0..duration (or ..last action end when duration is None). Time maps
linearly inside a segment. Each action's actual_start lands on its target_t; the action
span itself plays at 1x; holds (lead-in, between actions, tail) stretch or shrink.

Rules:
- Lead-in: src [0, first actual_start] maps to dst [0, first target_t], so a first
  target earlier than its actual start compresses the lead-in hold (never negative).
- Tail: src [last actual_end, duration] plays at 1x.
- Overrun: if the previous action, played at 1x, would end after the next target by more
  than tolerance_s, RetimeError names both event indices. Within tolerance the next
  action starts at the previous action's dst end (late by <= tolerance_s, no hold).
- Events never reorder: targets and actual times must be non-decreasing.
- A zero-length src hold with a positive dst hold is a freeze frame (src_start == src_end).
"""


class RetimeError(ValueError):
    pass


def _seg(s0, s1, d0, d1, out):
    if s1 - s0 <= 1e-9 and d1 - d0 <= 1e-9:
        return
    out.append({"src_start": s0, "src_end": s1, "dst_start": d0, "dst_end": d1})


def plan(events_log, tolerance_s=0.1, duration=None):
    evs = sorted(events_log, key=lambda e: e["event_index"])
    segs = []
    src = 0.0
    dst = 0.0
    prev = None
    for ev in evs:
        a0, a1, t = float(ev["actual_start"]), float(ev["actual_end"]), float(ev["target_t"])
        i = ev["event_index"]
        if a1 < a0 or a0 < src - 1e-9:
            raise RetimeError(f"event {i}: actual times out of order (start {a0}, end {a1})")
        if prev is not None:
            if t < prev["t"] - 1e-9:
                raise RetimeError(f"event {i}: target {t} is before event {prev['i']} target {prev['t']}")
            if dst - t > tolerance_s:
                raise RetimeError(
                    f"retime overrun: event {prev['i']} ends at {dst:.3f}s on the target timeline, "
                    f"{dst - t:.3f}s after event {i} starts ({t:.3f}s), tolerance {tolerance_s}s")
        hold_dst_end = max(t, dst)  # within tolerance: start late, no negative hold
        _seg(src, a0, dst, hold_dst_end, segs)
        _seg(a0, a1, hold_dst_end, hold_dst_end + (a1 - a0), segs)
        dst = hold_dst_end + (a1 - a0)
        src = a1
        prev = {"i": i, "t": t}
    if duration is not None:
        if duration < src - 1e-9:
            raise RetimeError(f"duration {duration} is before the last action end {src}")
        _seg(src, duration, dst, dst + (duration - src), segs)
    return segs
