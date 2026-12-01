"""The model-written subject (2026-11-29): "WOAH! J&As: " + a short "who did what + the striking fact" subject for
the top kept pick, from one Haiku call (prompts.yaml subject:). The code takes the first option that fits
render.SUBJECT_MAX_CHARS and passes verify.check_subject (the headline's number checks plus the gist's names
check and banned phrases); otherwise it falls back to the headline shortened at a word."""
import inspect
import json
from datetime import datetime, timezone

import pytest

from federal_ja.analysis import llm
from federal_ja.digest import model, render, run as digest_run, verify
from federal_ja.digest.text import T as TEXT

from .test_digest import FakeReader, NOW, args, candidate, pick

WHEN = datetime(2026, 11, 28, 12, tzinfo=timezone.utc)
HEADLINE = "VA loses all its contracting staff to deferred resignation"


def _kept():
    c = candidate()
    picks, _ = verify.verify_picks({"picks": [pick()]}, {"n1": c})
    assert picks
    return picks, c


def test_room_is_the_limit_minus_the_prefix():
    assert render.subject_prefix() == TEXT["subject_prefix"] + ": "
    assert render.subject_room() == render.SUBJECT_MAX_CHARS - len(render.subject_prefix())


def test_a_written_subject_that_fits_is_used_with_the_prefix():
    picks, _ = _kept()
    s = render.subject(picks, WHEN, "VA lost all its contracting staff, $29 billion")
    assert s == f"{TEXT['subject_prefix']}: VA lost all its contracting staff, $29 billion"
    assert len(s) <= render.SUBJECT_MAX_CHARS


def test_an_overlong_written_subject_falls_back_to_the_shortened_headline():
    picks, _ = _kept()
    long = "x" * (render.subject_room() + 1)
    s = render.subject(picks, WHEN, long)
    assert "x" * 10 not in s and s.startswith(f"{TEXT['subject_prefix']}: VA loses")
    assert len(s) <= render.SUBJECT_MAX_CHARS
    exact = "y" * render.subject_room()
    assert len(render.subject(picks, WHEN, exact)) == render.SUBJECT_MAX_CHARS


def test_no_picks_ignores_any_written_subject():
    assert render.subject([], WHEN, "anything") == f"{TEXT['subject_prefix']}: {TEXT['subject_nothing']}"


def test_choose_takes_the_first_option_that_fits_and_passes():
    picks, c = _kept()
    room = render.subject_room()
    opts = ["VA lost all its contracting staff to deferred resignation, worth $29 billion",   # too long
            "VA lost all contracting staff, $28.95 billion",
            "VA lost its staff"]
    chosen, turned = verify.choose_subject(opts, picks[0], c, room)
    assert chosen == "VA lost all contracting staff, $29 billion"   # rewritten the way the email writes amounts
    assert len(turned) == 1 and turned[0]["reason"].startswith(f"longer than {room} characters")


def test_choose_turns_down_options_that_fail_the_headline_and_name_checks():
    picks, c = _kept()
    opts = ["VA lost all contracting staff, adding $31 billion",     # dollar figure not in a quote
            "VA lost all contracting staff in 13 months",            # number not in the notice
            "VA lost all contracting staff to Accenture",            # name not in the notice
            "VA lost all contracting staff, a shocking move"]        # banned phrasing
    chosen, turned = verify.choose_subject(opts, picks[0], c, render.subject_room())
    assert chosen is None
    reasons = [t["reason"] for t in turned]
    assert "unsupported dollar figure '$31 billion'" in reasons[0]
    assert "number '13' not in the notice" in reasons[1]
    assert "names not in the notice: ['Accenture']" in reasons[2]
    assert "banned phrasing" in reasons[3]
    # number words count as numbers, as for headlines: "four" (times extended) is in the notice, "nine" is not
    assert verify.check_subject("VA extended it four times since 2024", picks[0], c) == []
    assert verify.check_subject("VA extended it nine times", picks[0], c) == ["number 'nine' not in the notice"]


def test_the_prompt_lives_in_the_yaml_and_keeps_plans_to():
    p = model.CONFIG["subject"]["prompt"]
    assert "Do not make a proposal sound done" in p
    assert all(w in p for w in ('"plans to"', '"proposes"', '"to"', "not \"NNSA extends Sandia contract\""))
    assert "<<MAX>>" in p and "<<PREFIX>>" in p
    assert model.CONFIG["subject"]["model"] == "claude-haiku-5-5"
    # the prompt is not typed into the code
    for mod in (model, render, verify, digest_run):
        assert "Do not make a proposal sound done" not in inspect.getsource(mod)


def test_subject_options_fills_the_prompt_and_strips_a_repeated_prefix():
    picks, c = _kept()
    seen = {}

    def call(prompt, *, schema, tool_name, model, max_tokens, effort, timeout):
        seen.update(prompt=prompt, tool=tool_name, model=model)
        return {"options": [f"{render.subject_prefix()}VA lost all contracting staff", "VA lost its staff"]}, \
            {"cost_usd": 0.0003}
    budget = {"max_usd": 1.0, "spent": 0.0, "calls": []}
    opts = model.subject_options(picks[0], c, budget, call, max_chars=render.subject_room(),
                                 prefix=render.subject_prefix())
    assert opts == ["VA lost all contracting staff", "VA lost its staff"]
    instructions, card = seen["prompt"]
    assert "<<" not in instructions and f"At most {render.subject_room()} characters" in instructions
    assert f'"{render.subject_prefix()}"' in instructions
    assert card.startswith(f"Headline: {HEADLINE}") and "Quote 1: The Government lost" in card
    assert seen["tool"] == "record_subject" and seen["model"] == "claude-haiku-5-5"
    assert budget["calls"][-1]["stage"] == "subject" and budget["spent"] == 0.0003


def _run(tmp_path, subject_answer):
    def call(prompt, *, schema, tool_name, model, max_tokens, effort, timeout):
        if tool_name == "record_subject":
            if isinstance(subject_answer, Exception):
                raise subject_answer
            return {"options": subject_answer}, {"cost_usd": 0.0003}
        if tool_name == "record_scores":
            return {"scores": []}, {"cost_usd": 0.0}
        return {"picks": [pick()]}, {"cost_usd": 0.01}
    assert digest_run.run(args(tmp_path, "--dry-run"), reader_factory=FakeReader, revision_fn=lambda: "rev1",
                          call_fn=call, send_fn=None, recent_fn=lambda: [], now=NOW) == 0
    out = tmp_path / "out"
    return (out / "digest.md").read_text().split("\n", 1)[0], json.loads((out / "picks.json").read_text())


def test_run_uses_a_passing_written_subject(tmp_path):
    first, rep = _run(tmp_path, ["VA lost all contracting staff, $28.95 billion"])
    assert first == f"# {TEXT['subject_prefix']}: VA lost all contracting staff, $29 billion"
    assert rep["subject_model"]["chosen"] == "VA lost all contracting staff, $29 billion"
    assert any(c["stage"] == "subject" for c in rep["budget"]["calls"])


def test_run_falls_back_when_every_option_fails(tmp_path):
    first, rep = _run(tmp_path, ["VA lost all contracting staff, adding $31 billion", "z" * 80])
    assert first == f"# {TEXT['subject_prefix']}: {HEADLINE}"
    assert rep["subject_model"]["chosen"] is None and len(rep["subject_model"]["turned_down"]) == 2


def test_run_falls_back_when_the_subject_call_fails(tmp_path):
    first, rep = _run(tmp_path, llm.ModelError("no record_subject tool call"))
    assert first == f"# {TEXT['subject_prefix']}: {HEADLINE}"
    assert rep["subject_model"]["error"].startswith("ModelError")


def test_the_spend_cap_stopping_the_subject_call_fails_the_run(tmp_path):
    # 2026-12-01 (was: fall back to the headline): hitting the spend cap is never worked around; the run fails
    with pytest.raises(model.CapError):
        _run(tmp_path, model.CapError("subject: worst case would pass the cap"))
    rep = json.loads((tmp_path / "out" / "picks.json").read_text())
    assert rep["error"].startswith("CapError") and "subject_model" not in rep
