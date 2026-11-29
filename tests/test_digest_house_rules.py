"""The Federal Data Stories house rules (2026-11-28), applied to the J&A email: one test per rule.

Plain lead with at most one number; a "Top item" heading over the first pick; a pick is not repeated in the list;
no counts in the subject or headings; each list entry is a linked short ID, not a linked title; no quotes in the
email; a one-line footer; a short subject that keeps the WOAH brand; every notice appears (emails stand alone);
notices of intent show their response deadline when SAM gives one."""
import re
from datetime import datetime, timezone

import pandas as pd

from federal_ja.digest import render, verify
from federal_ja.digest.candidates import DatasetReader
from federal_ja.digest.text import T as TEXT

from .test_digest import candidate, pick

WINDOW = {"from_label": "Nov 26 01:16 ET", "to_label": "Nov 28 01:16 ET", "left_out_old": 2, "max_age_days": 14}
WHEN = datetime(2026, 11, 28, 12, tzinfo=timezone.utc)


def _email():
    a, b, c, d = candidate("n1"), candidate("n2"), candidate("n3"), candidate("n4")
    b.meta.update(solicitation_number="(36C244-27-AP-0361)", award_number=None, type="Special Notice",
                  title="Notice of Intent to Sole Source - Proprietary ImmuLink Software Support",
                  response_deadline="2026-12-02T12:00:00-05:00")
    c.meta.update(solicitation_number=None, award_number=None, title="x" * 120)
    d.meta.update(solicitation_number="SPE5B127XMRO2")
    raw = {"picks": [pick(notice_id="n1", why="The agency lost all of its contracting staff."),
                     pick(notice_id="n4", headline="A second pick about contracting staff",
                          why="The agency lost all of its contracting staff.")]}
    picks, _ = verify.verify_picks(raw, {"n1": a, "n4": d})
    assert len(picks) == 2
    cands = [a, b, c, d]
    body = render.body(picks, {"n1": a, "n4": d}, len(cands), WINDOW, all_cands=cands,
                       gists={"n2": "Software support for a proprietary blood bank system."}, date_et="2026-11-28")
    return picks, cands, body


def test_lead_is_plain_with_at_most_one_number_and_top_item_follows():
    _, _, body = _email()
    lead, rest = body.split("\n\n", 1)
    assert len(re.findall(r"\d+", lead)) <= 1, lead
    assert rest.startswith(f"## {TEXT['top_heading']}\n\n### ")


def test_a_pick_is_not_repeated_and_every_notice_appears_once():
    _, cands, body = _email()
    for c in cands:
        assert body.count(f"(https://sam.gov/opp/{c.notice_id}/view)") == 1, c.notice_id
    assert "★" not in body


def test_no_counts_in_subject_or_headings():
    picks, _, body = _email()
    assert not re.search(r"\(\d+\)", render.subject(picks, WHEN))
    for ln in body.splitlines():
        if ln.startswith("#"):
            assert not re.search(r"\(\d+\)", ln), ln
        if ln.startswith("## "):
            assert not re.search(r"\d", ln), ln


def test_list_entries_link_a_short_id_not_the_title():
    _, cands, body = _email()
    titles = {c.meta["title"] for c in cands}
    entries = [ln for ln in body.splitlines() if ln.startswith("- ")]
    assert entries
    for ln in entries:
        m = re.match(r"- \[([^\]]+)\]\(https://sam\.gov/opp/\w+/view\) ", ln)
        assert m, ln
        assert len(m.group(1)) <= 25 and m.group(1) not in titles, ln
    assert "- [36C244-27-AP-0361](" in body                      # parentheses typed by the office are dropped
    assert f"- [{TEXT['sam_short']}](https://sam.gov/opp/n3/view) " in body   # no ID at all


def test_no_quotes_or_blockquotes_in_the_email():
    _, _, body = _email()
    assert not any(ln.startswith(">") for ln in body.splitlines())
    assert "“" not in body and "”" not in body
    assert TEXT["quotes_on_web"].format(url=render.issue_url("2026-11-28")) in body


def test_footer_is_one_line_and_last():
    _, _, body = _email()
    assert "\n" not in render.footer().strip("\n").split("---", 1)[-1].strip()
    assert body.rstrip("\n").endswith(render.footer())


def test_notice_of_intent_shows_its_response_deadline():
    _, _, body = _email()
    line = next(ln for ln in body.splitlines() if "ImmuLink" in ln)
    assert line.rstrip().endswith(TEXT["responses_due"].format(date="Dec 2, 2026"))
    other = next(ln for ln in body.splitlines() if ln.startswith("- [SAM.gov]"))
    assert "responses due" not in other
    assert render.due_date("") is None and render.due_date("not a date") is None


def test_subject_is_short_and_keeps_the_brand():
    long = {"headline": "Navy cites unusual and compelling urgency: USNS Guadalupe engines at risk of catastrophic "
                        "failure"}
    s = render.subject([long], WHEN)
    assert s.startswith(TEXT["subject_prefix"] + ": ") and len(s) <= render.SUBJECT_MAX_CHARS
    assert s.endswith("…") and not s[:-1].split()[-1].lower() in {"of", "at", "and", "to"}
    short = {"headline": "VA loses all its contracting staff"}
    assert render.subject([short], WHEN) == f"{TEXT['subject_prefix']}: VA loses all its contracting staff"


def test_reader_works_on_a_dataset_commit_without_response_deadline(tmp_path):
    (tmp_path / "data").mkdir()
    pd.DataFrame([{"notice_id": "a", "sam_link": "l", "title": "t", "agency": "x", "sub_tier": "y", "office": "o",
                   "posted_date": "2026-11-27", "type": "Justification", "collection_reason": "justification_type",
                   "award_number": "", "solicitation_number": "S1", "description": "", "first_seen_at": "z"}]
                 ).to_parquet(tmp_path / "data" / "notices.parquet", index=False)
    r = DatasetReader("rev")
    r.base = str(tmp_path) + "/"
    rows = r.notices(None)
    assert rows[0]["notice_id"] == "a" and rows[0]["response_deadline"] is None
