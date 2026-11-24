import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts", "video"))
from walkthrough import retime  # noqa: E402


def ev(i, target, a0, a1):
    return {"event_index": i, "target_t": target, "actual_start": a0, "actual_end": a1}


def dst_of(segs, src_t):
    for s in segs:
        if s["src_start"] <= src_t <= s["src_end"]:
            span = s["src_end"] - s["src_start"]
            f = 0 if span == 0 else (src_t - s["src_start"]) / span
            return s["dst_start"] + f * (s["dst_end"] - s["dst_start"])


def test_identity_when_on_time():
    segs = retime.plan([ev(0, 1.0, 1.0, 1.5), ev(1, 3.0, 3.0, 3.4)], duration=5.0)
    for s in segs:
        assert s["src_start"] == pytest.approx(s["dst_start"])
        assert s["src_end"] == pytest.approx(s["dst_end"])


def test_late_action_pulled_onto_word():
    segs = retime.plan([ev(0, 1.0, 1.0, 1.5), ev(1, 3.0, 3.4, 3.8)], duration=5.0)
    assert dst_of(segs, 3.4) == pytest.approx(3.0)


def test_action_span_not_stretched():
    segs = retime.plan([ev(0, 1.0, 1.4, 2.0), ev(1, 4.0, 4.5, 5.2)], duration=6.0)
    for a0, a1 in [(1.4, 2.0), (4.5, 5.2)]:
        assert dst_of(segs, a1) - dst_of(segs, a0) == pytest.approx(a1 - a0)


def test_retime_overrun_fails():
    with pytest.raises(retime.RetimeError) as e:
        retime.plan([ev(0, 1.0, 1.0, 3.5), ev(1, 2.0, 3.6, 4.0)])
    assert "event 0" in str(e.value) and "event 1" in str(e.value)


def test_overrunning_action_sped_up_to_end_on_next_target():
    # a 0.9 s typing action with 0.64 s until the next cue plays ~1.4x and ends on it
    segs = retime.plan([ev(0, 10.0, 10.1, 11.0), ev(1, 10.64, 12.0, 12.4)], duration=13.0)
    assert dst_of(segs, 10.1) == pytest.approx(10.0)
    assert dst_of(segs, 11.0) == pytest.approx(10.64)
    assert dst_of(segs, 12.0) == pytest.approx(10.64)


def test_speedup_capped_at_max():
    with pytest.raises(retime.RetimeError):
        retime.plan([ev(0, 1.0, 1.0, 2.0), ev(1, 1.3, 2.1, 2.4)])  # needs 3.3x


def test_overrun_within_tolerance_ok():
    segs = retime.plan([ev(0, 1.0, 1.0, 2.05), ev(1, 2.0, 2.1, 2.5)])
    assert segs[-1]["dst_start"] >= segs[-2]["dst_end"] - 1e-9


def test_segments_contiguous_monotonic():
    segs = retime.plan([ev(0, 0.5, 0.9, 1.3), ev(1, 2.0, 2.6, 3.0), ev(2, 4.0, 3.9, 4.2)],
                       duration=6.0)
    assert segs[0]["src_start"] == 0 and segs[0]["dst_start"] == 0
    assert segs[-1]["src_end"] == 6.0
    for a, b in zip(segs, segs[1:]):
        assert b["src_start"] == pytest.approx(a["src_end"])
        assert b["dst_start"] == pytest.approx(a["dst_end"])
    for s in segs:
        assert s["src_end"] >= s["src_start"] and s["dst_end"] >= s["dst_start"]


def test_first_target_before_actual_start_shrinks_lead_in():
    segs = retime.plan([ev(0, 0.5, 1.0, 1.4)])
    assert dst_of(segs, 1.0) == pytest.approx(0.5)
    assert segs[0]["dst_start"] == 0


def test_out_of_order_targets_refused():
    with pytest.raises(retime.RetimeError):
        retime.plan([ev(0, 3.0, 1.0, 1.2), ev(1, 2.0, 2.0, 2.2)])


def test_cut_segment_src_time_defined_and_monotonic():
    segs = retime.plan([ev(0, 1.0, 1.0, 2.05), ev(1, 2.0, 3.0, 3.4)])
    assert any(s["dst_end"] - s["dst_start"] == 0 and s["src_end"] > s["src_start"] for s in segs)
    ts = [i * 0.01 for i in range(0, 250)]
    vals = [retime.src_time(segs, t) for t in ts]
    assert all(b >= a - 1e-9 for a, b in zip(vals, vals[1:]))
    assert retime.src_time(segs, 2.06) == pytest.approx(3.01)


def test_exactly_tolerance_late_ok():
    retime.plan([ev(0, 1.0, 1.0, 2.1), ev(1, 2.0, 2.2, 2.5)])


def test_chain_of_within_tolerance_overruns():
    segs = retime.plan([ev(0, 1.0, 1.0, 2.05), ev(1, 2.0, 2.1, 3.1),
                        ev(2, 3.0, 3.2, 3.6)])
    assert segs[-1]["dst_end"] == pytest.approx(3.45)
    for a, b in zip(segs, segs[1:]):
        assert b["dst_start"] == pytest.approx(a["dst_end"])
