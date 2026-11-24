"""Camera: eased keyframes, continuous motion, wide at every beat start."""
import json
import statistics

import pytest

from walkthrough import camera as C
from walkthrough import retime

WIN = (2880.0, 1800.0)
RECT = (1800.0, 900.0, 240.0, 60.0)


def two_beats():
    return [
        {"start": 0.0, "end": 6.0, "first_action": 2.0, "rect": RECT, "zoom": 1.6},
        {"start": 6.0, "end": 12.0, "first_action": 7.5, "rect": (300.0, 400.0, 200.0, 50.0),
         "zoom": 1.8},
    ]


def test_camera_continuous_no_steps():
    keys = C.plan(two_beats(), *WIN, end_t=12.0)
    # the first move in: from its start key to its arrival key
    t0, t1 = 2.0 - C.IN_LEAD_S, 2.0 + C.FOCUS_BY_S
    n = int(round((t1 - t0) * 30))
    samples = [C.at(keys, t0 + k / 30.0) for k in range(n + 1)]
    for axis in range(3):
        vals = [s[axis] for s in samples]
        steps = [abs(b - a) for a, b in zip(vals, vals[1:])]
        med = statistics.median(steps)
        assert med > 0, f"axis {axis} does not move"
        run = 0
        for k, st in enumerate(steps):
            if st == 0:
                run += 1
                continue
            assert not (run >= 1 and st > 2 * med), (
                f"axis {axis}: {run + 1} identical values then a jump of {st} at sample {k}")
            run = 0
        assert all(isinstance(v, float) for v in vals)


def test_camera_eases_smoothly_both_ends():
    assert C.smootherstep(0.0) == 0.0 and C.smootherstep(1.0) == 1.0
    assert C.smootherstep(0.5) == pytest.approx(0.5)
    # zero velocity at the ends: the first step is far smaller than the middle one
    keys = [(0.0, 1.0, 0.0, 0.0), (1.0, 1.0, 100.0, 0.0)]
    first = C.at(keys, 1 / 30)[1] - C.at(keys, 0)[1]
    mid = C.at(keys, 0.5 + 1 / 60)[1] - C.at(keys, 0.5 - 1 / 60)[1]
    assert first < mid / 20


def test_camera_wide_at_beat_start():
    beats = two_beats()
    keys = C.plan(beats, *WIN, end_t=12.0)
    wide = C.wide(*WIN)
    for b in beats:
        assert C.at(keys, b["start"]) == pytest.approx(wide)
    # and it reaches the focus within FOCUS_BY_S of the first action
    b = beats[0]
    s, cx, cy = C.at(keys, b["first_action"] + C.FOCUS_BY_S)
    assert s == pytest.approx(1.6)
    assert (cx, cy) == pytest.approx(C.clamp_centre(1.6, 1920.0, 930.0, *WIN)[1:])
    # not moving before the lead-in
    assert C.at(keys, b["first_action"] - C.IN_LEAD_S - 0.05) == pytest.approx(wide)
    assert C.at(keys, 12.0) == pytest.approx(wide)


def test_focus_near_edge_keeps_window_covering_frame():
    s, cx, cy = C.clamp_centre(1.6, 5.0, 5.0, *WIN)
    x0, y0, x1, y1 = C.window_box((s, cx, cy), *WIN)
    assert x0 <= 1e-6 and y0 <= 1e-6 and x1 >= C.FRAME_W - 1e-6 and y1 >= C.FRAME_H - 1e-6


def test_late_action_never_reorders_keys():
    beats = [{"start": 0.0, "end": 2.0, "first_action": 1.9, "rect": RECT, "zoom": 1.6},
             {"start": 2.0, "end": 4.0, "first_action": None, "rect": None, "zoom": 1.6}]
    keys = C.plan(beats, *WIN, end_t=4.0)
    ts = [k[0] for k in keys]
    assert ts == sorted(ts)


def test_rect_at_picks_entry_in_force():
    entries = [{"from_t": 0.0, "rect": [1, 1, 1, 1]}, {"from_t": 5.0, "rect": [2, 2, 2, 2]}]
    assert C.rect_at(entries, 4.99) == (1, 1, 1, 1)
    assert C.rect_at(entries, 5.0) == (2, 2, 2, 2)
    assert C.rect_at([9, 9, 9, 9], 0) == (9, 9, 9, 9)


def test_keyframes_use_rect_at_source_time(tmp_path):
    (tmp_path / "durations.json").write_text(json.dumps({"0": 6.0}))
    (tmp_path / "scene_00.words.json").write_text(json.dumps(
        [{"text": "The", "start": 0.2, "end": 0.4}, {"text": "rate", "start": 1.0, "end": 1.4}]))
    spec = {"beats": [{"id": "b", "narration": "The rate",
                       "camera": {"focus": "Setup!C11", "zoom": 1.5},
                       "actions": [{"on": {"word": "rate"}, "do": "select",
                                    "cell": "Setup!C11"}]}]}
    rects = {"window": {"width": 2880, "height": 1800},
             "refs": {"Setup!C11": [{"from_t": 0.0, "rect": [100, 100, 100, 50]},
                                    {"from_t": 3.0, "rect": [2000, 1200, 100, 50]}]}}
    # the recording ran 2 s late: dst 1.6 (focus arrival) shows src 3.6 -> second rect
    segs = retime.plan([{"event_index": 0, "target_t": 1.0, "actual_start": 3.0,
                         "actual_end": 3.2}], duration=8.0)
    keys = C.keyframes(spec, str(tmp_path), rects, segments=segs)
    s, cx, cy = C.at(keys, 1.0 + C.FOCUS_BY_S)
    assert s == pytest.approx(1.5)
    assert (cx, cy) == pytest.approx(C.clamp_centre(1.5, 2050, 1225, 2880, 1800)[1:])
    # without segments the capture clock equals the target clock: first rect
    keys = C.keyframes(spec, str(tmp_path), rects)
    assert C.at(keys, 1.6)[1:] == pytest.approx(C.clamp_centre(1.5, 150, 125, 2880, 1800)[1:])


def test_keyframes_missing_rect_names_ref(tmp_path):
    (tmp_path / "durations.json").write_text(json.dumps({"0": 3.0}))
    (tmp_path / "scene_00.words.json").write_text(json.dumps(
        [{"text": "rate", "start": 1.0, "end": 1.4}]))
    spec = {"beats": [{"id": "b", "narration": "rate", "camera": {"focus": "Setup!C11"}}]}
    with pytest.raises(C.CameraError, match="Setup!C11"):
        C.keyframes(spec, str(tmp_path), {"window": {"width": 10, "height": 10}, "refs": {}})


def test_affine_maps_focus_to_anchor():
    cam = (1.6, 1000.25, 700.5)
    a, b, c, d, e, f = C.affine(cam, *WIN)
    ax, ay = C.anchor()
    assert a * ax + c == pytest.approx(1000.25)
    assert e * ay + f == pytest.approx(700.5)


def test_src_time_skips_leading_cut():
    segs = [{"src_start": 0.0, "src_end": 2.0, "dst_start": 0.0, "dst_end": 0.0},
            {"src_start": 2.0, "src_end": 5.0, "dst_start": 0.0, "dst_end": 3.0}]
    assert retime.src_time(segs, 0.0) == pytest.approx(2.0)
    assert retime.src_time(segs, 1.0) == pytest.approx(3.0)


def _max_steps(keys, t0, t1):
    vals = [C.at(keys, t0 + k / 30.0) for k in range(int((t1 - t0) * 30) + 1)]
    return [max(abs(b[i] - a[i]) for a, b in zip(vals, vals[1:])) for i in range(3)], vals


def test_action_near_beat_end_never_snaps():
    # review repro: beat 0-3 s, first action at 2.7 -> zoom arrives at 3.3, after the beat
    beats = [{"start": 0.0, "end": 3.0, "first_action": 2.7, "rect": RECT, "zoom": 1.6},
             {"start": 3.0, "end": 8.0, "first_action": None, "rect": None, "zoom": 1.6}]
    keys = C.plan(beats, *WIN, end_t=8.0)
    (ds, dx, dy), vals = _max_steps(keys, 0.0, 8.0)
    # smootherstep's peak slope is 1.875; the shortest transition is MIN_IN_S
    span = 1.875 / (min(C.MIN_IN_S, C.OUT_S) * 30)
    assert ds <= 0.6 * span + 1e-9
    assert dx <= WIN[0] * span and dy <= WIN[1] * span
    assert C.at(keys, 3.3) == pytest.approx(C.at(keys, 3.31), abs=0.05)
    assert C.at(keys, 8.0) == pytest.approx(C.wide(*WIN))
    # no run of identical values followed by a big jump
    scales = [v[0] for v in vals]
    steps = [abs(b - a) for a, b in zip(scales, scales[1:])]
    for k in range(1, len(steps)):
        if steps[k - 1] == 0:
            assert steps[k] < 0.05


def test_no_coincident_keys_random_layouts():
    import random
    rng = random.Random(842)
    for _ in range(300):
        t, beats = 0.0, []
        for _ in range(rng.randint(1, 6)):
            d = rng.uniform(0.3, 6.0)
            ta = rng.choice([None, t + rng.uniform(-0.5, d + 1.0)])
            rect = rng.choice([None, (rng.uniform(0, 2800), rng.uniform(0, 1700), 80, 40)])
            beats.append({"start": t, "end": t + d, "first_action": ta, "rect": rect,
                          "zoom": rng.uniform(1.2, 2.0)})
            t += d
        keys = C.plan(beats, *WIN, end_t=t, warn=lambda m: None)
        assert C.at(keys, t) == C.wide(*WIN), "not wide at the end of the body"
        assert keys[-1][0] <= t + 1e-9
        for a, b in zip(keys, keys[1:]):
            assert b[0] > a[0], f"keys share or reverse a time: {a} {b}"
            if b[1:] != a[1:]:
                assert b[0] - a[0] >= min(C.MIN_IN_S, C.OUT_S) - 1e-9, (a, b)


def test_last_beat_zoom_is_wide_by_end():
    # review repro: beat 0-3 s, action 2.7, end_t 3.0, no padding beat after it
    beats = [{"start": 0.0, "end": 3.0, "first_action": 2.7, "rect": RECT, "zoom": 1.6}]
    keys = C.plan(beats, *WIN, end_t=3.0, warn=lambda m: None)
    assert C.at(keys, 3.0) == C.wide(*WIN)
    assert keys[-1][0] == 3.0
    # compressed, not dropped: there is room for MIN_IN_S + OUT_S
    assert max(k[1] for k in keys) == pytest.approx(1.6)
    for a, b in zip(keys, keys[1:]):
        if b[1:] != a[1:]:
            assert b[0] - a[0] >= C.MIN_IN_S - 1e-9


def test_zoom_without_room_is_dropped_with_warning():
    msgs = []
    beats = [{"start": 0.0, "end": 1.0, "first_action": 0.9, "rect": RECT, "zoom": 1.6}]
    keys = C.plan(beats, *WIN, end_t=1.0, warn=msgs.append)
    assert all(k[1:] == C.wide(*WIN) for k in keys)
    assert msgs and "dropped" in msgs[0]


def test_held_zoom_samples_rect_at_actual_arrival(tmp_path):
    # beat 1's zoom is held into beat 2, so beat 2's zoom lands later than ta + FOCUS_BY_S
    (tmp_path / "durations.json").write_text(json.dumps({"0": 3.0, "1": 6.0}))
    (tmp_path / "scene_00.words.json").write_text(json.dumps(
        [{"text": "late", "start": 2.7, "end": 2.9}]))
    (tmp_path / "scene_01.words.json").write_text(json.dumps(
        [{"text": "now", "start": 0.0, "end": 0.2}]))
    spec = {"beats": [
        {"id": "a", "narration": "late", "camera": {"focus": "A1", "zoom": 1.5},
         "actions": [{"on": {"word": "late"}, "do": "select", "cell": "A1"}]},
        {"id": "b", "narration": "now", "camera": {"focus": "B2", "zoom": 1.5},
         "actions": [{"on": {"word": "now"}, "do": "select", "cell": "B2"}]}]}
    # beat b: ta = 3.0, nominal arrival 3.6; actual: a's out ends at 3.3 + 0.8 = 4.1,
    # so b moves at 4.1 and lands at 4.6. The rect changes at 4.0.
    rects = {"window": {"width": 2880, "height": 1800},
             "refs": {"A1": [{"from_t": 0.0, "rect": [100, 100, 100, 50]}],
                      "B2": [{"from_t": 0.0, "rect": [200, 200, 100, 50]},
                             {"from_t": 4.0, "rect": [2000, 1200, 100, 50]}]}}
    keys = C.keyframes(spec, str(tmp_path), rects)
    arrive = 4.1 + C.MIN_IN_S
    s, cx, cy = C.at(keys, arrive)
    assert s == pytest.approx(1.5)
    assert (cx, cy) == pytest.approx(C.clamp_centre(1.5, 2050, 1225, 2880, 1800)[1:])
