"""review_doc: the Markdown script Stephen approves at G2 (actions inline, frozen values)."""
import pathlib

import pytest

from walkthrough import review_doc as R

REPO = pathlib.Path(__file__).resolve().parents[1]

SPEC = {
    "slug": "demo",
    "product": "Demo Workbook",
    "source": "/tmp/demo.xlsx",
    "source_md5": "0" * 32,
    "beats": [
        {
            "id": "setup-rate",
            "narration": "Everything starts on Setup. Every lease reads this one rate, so I type a new one.",
            "caption": {"text": "One rate drives every lease", "on": {"word": "rate"}},
            "camera": {"focus": "Setup!C11", "zoom": 1.6},
            "actions": [
                {"on": {"word": "Setup"}, "do": "tab", "sheet": "Setup"},
                {"on": {"word": "rate"}, "do": "select", "cell": "Setup!C11"},
                {"on": {"word": "rate"}, "do": "type", "text": "5.25"},
            ],
            "expect": {"Setup!C11": 0.0525},
        },
        {"id": "wrap", "narration": "Then the schedule ties to zero. Zero, again.",
         "actions": [{"on": {"word": "zero", "nth": 2}, "do": "move", "cell": "Recon!E6"},
                     {"on": {"word": "schedule"}, "do": "type", "text": "300", "enter": True}]},
    ],
}


def test_review_doc_marks_actions_inline():
    out = R.render(SPEC, {"setup-rate": {"Setup!C11": 0.0525}})
    assert '[on "rate": select Setup!C11, type 5.25]' in out
    # the marker sits right after its trigger word, before the rest of the sentence
    assert 'this one rate [on "rate": select Setup!C11, type 5.25], so I type' in out
    assert 'starts on Setup [on "Setup": tab Setup].' in out
    assert "- Setup!C11 = 0.0525 (frozen by rehearsal)" in out


def test_review_doc_nth_and_enter():
    out = R.render(SPEC, None)
    # nth: 2 lands on the second "zero", not the first
    assert 'ties to zero. Zero [on "zero" #2: point at Recon!E6], again.' in out
    assert '[on "schedule": type 300 + Enter]' in out


def test_review_doc_without_rehearsal_says_to_be_read_back():
    out = R.render(SPEC, None)
    assert "- Setup!C11: expect 0.0525 (to be read back by rehearsal)" in out
    assert "frozen by rehearsal" not in out


def test_review_doc_flags_a_differing_or_missing_frozen_value():
    out = R.render(SPEC, {"setup-rate": {"Setup!C11": 0.0526}})
    assert "DIFFERS" in out and "0.0526" in out
    out = R.render(SPEC, {})
    assert "- Setup!C11: expect 0.0525 (NOT read back by rehearsal)" in out


def test_review_doc_shows_caption_camera_and_runtime():
    out = R.render(SPEC, None)
    assert 'Caption: "One rate drives every lease" (on "rate")' in out
    assert "Camera: Setup!C11 at 1.6x" in out
    assert "Camera: wide" in out
    assert "Estimated narration" in out


def test_review_doc_cli_writes_review_md(tmp_path):
    pytest.importorskip("yaml")
    import build_walkthrough as bw
    spec = REPO / "marketing" / "video" / "asc842" / "walkthrough.yaml"
    rc = bw.main(["review-doc", "--spec", str(spec), "--out", str(tmp_path / "review.md")])
    assert rc == 0
    text = (tmp_path / "review.md").read_text(encoding="utf-8")
    assert "ASC 842 Lease Accounting Workbook" in text
    assert '[on "change": type 5.25 + Enter]' in text


def test_review_doc_reads_format_2_frozen():
    from walkthrough import spec as spec_mod
    doc = spec_mod.frozen_doc(SPEC, {"setup-rate": {"Setup!C11": 0.0526}}, {"Setup!C11": 0.0526})
    out = R.render(SPEC, doc)
    assert "DIFFERS" in out and "0.0526" in out
    assert "1 values frozen" in out or "1 value" in out
