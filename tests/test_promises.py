"""Rules of federal_ja.promises that decide what can be called a broken promise. No network, no model."""
import json
import re
from pathlib import Path

import pytest

from federal_ja.promises import cli, issues, judge, load
from federal_ja.promises.cli import run
from federal_ja.promises.find import contract_numbers, promise_sentences, sole_source_intent, vendor_key
from federal_ja.promises.match import Item, find_pairs

HHS = "OF HEALTH"
SAID = "Post-pilot, HHS anticipates pursuing a full and open competition informed by the data and benchmarks collected during this engagement."
NOW = "This is a notice of intent to sole source to Anata, Inc. for continuation of work related to the redaction pipeline."
FILL = " The redaction software reviews FOIA records and applies exemptions for litigation and oversight productions." * 12


def old(i="old1", posted="2025-09-23", text=SAID + FILL, vendor="Anata", **k):
    return Item(i, posted, HHS, "FOIA Redaction Tool Pilot", text, vendor, k.pop("numbers", ""), {"type": "Special Notice"}, **k)


def new(text=NOW + FILL, i="new1", posted="2026-12-17"):
    return Item(i, posted, HHS, "FOIA redaction pipeline", text, None, "", {"type": "Presolicitation"})


def others():
    """Unrelated documents, so that shared words count as uncommon (match.py weighs words by how rare they are)."""
    return [Item(f"x{k}", "2026-01-01", "OTHER", f"part{k}", f"We will compete the follow-on contract for item{k} valves{k}.", f"Vendor{k} Works")
            for k in range(12)]


def answer(**k):
    return {"results": [{"earlier_id": "old1", "same_work": "yes", "commitment": "firm", "now": "no_competition_coming",
                         "earlier_quote": SAID, "new_quote": NOW, "later_quote": "", "what_work": "AI redaction", "vendor": "Anata, Inc.", **k}]}


def judged(n, o, ans, form=frozenset()):
    pairs, _ = find_pairs([n], [o, *others()])
    return judge.check(n, pairs[n.notice_id], ans, form)


def test_statements_found_and_boilerplate_left_out():
    assert promise_sentences(SAID)
    assert promise_sentences("The agency has no intent to establish an ongoing sole source dependency.")
    for s in ("This action is awarded under other than full and open competition and will be posted.",
              "A determination by the Government not to compete this proposed contract is within its discretion.",
              "There are no plans to increase competition for future procurements.",
              "Information will be used to determine whether to conduct a competitive procurement."):
        assert promise_sentences(s) == [], s


def test_text_helpers():
    assert vendor_key("Anata, Inc.") == "anata"
    assert "75P00125C00030" in contract_numbers("under award 75P00125C00030.")
    assert contract_numbers("INFORMATION 1234567890 REQUIREMENTS") == set()
    assert sole_source_intent(NOW) and not sole_source_intent("Request for quotes for office chairs")


def test_hhs_case_is_a_reversal():
    kept, dropped = judged(new(), old(), answer())
    assert [k["kind"] for k in kept] == ["reversal"] and not dropped


def test_new_notice_that_mentions_a_competition_is_slipped_whatever_the_model_says():
    n = new(NOW + FILL + " The agency will issue a competitive solicitation in the spring.")
    assert judged(n, old(), answer())[0][0]["kind"] == "slipped"


def test_dropped_when_a_check_fails():
    for ans, n, form in (
            (answer(earlier_quote="HHS promises to hold a competition next year for this."), new(), frozenset()),
            (answer(new_quote="HHS will give this to Anata without asking anyone else."), new(), frozenset()),
            (answer(same_work="unclear"), new(), frozenset()), (answer(commitment="conditional"), new(), frozenset()),
            (answer(), new(NOW), frozenset()),                                       # too little text to say "none mentioned"
            (answer(), new(), frozenset({judge.sentence_key(SAID)}))):               # form-letter sentence
        kept, dropped = judged(n, old(), ans, form)
        assert not kept and dropped[0]["why"]


def test_same_week_and_other_department_are_not_paired():
    assert find_pairs([new(posted="2025-09-30")], [old(), *others()])[0] == {}
    o = old()
    o.agency = "OTHER"
    assert find_pairs([new()], [o, *others()])[0] == {}


def test_run_groups_by_notice_and_stops_at_the_cap():
    usage = {"cost_usd": 0.02}
    rep = run([new()], [old(), old("old2", "2026-01-05"), *others()], max_usd=1,
              call_fn=lambda *a, **k: ({"results": answer()["results"] + [{**answer()["results"][0], "earlier_id": "old2"}]}, usage))
    assert len(rep["findings"]) == 1 and rep["findings"][0]["earlier_posted"] == "2025-09-23"
    assert len(rep["findings"][0]["also_earlier"]) == 1
    news = [new(i=f"n{k}") for k in range(5)]
    rep = run(news, [old(), *others()], max_usd=0.25, workers=1, call_fn=lambda *a, **k: (answer(), usage))
    assert not rep["kept"] and all("capped" in f["error"] for f in rep["failed"]) and len(rep["failed"]) == 5


def votes_run(answers):
    """run() with the model giving ``answers`` in order; (report, calls made)."""
    it, n = iter(answers), []

    def call(*a, **k):
        n.append(1)
        return next(it), {"cost_usd": 0.001}
    return run([new()], [old(), *others()], max_usd=1, workers=1, call_fn=call), len(n)


def test_three_calls_when_none_finds_anything():
    rep, n = votes_run([answer(same_work="no")] * 9)
    assert n == judge.FIRST_VOTES and not rep["kept"] and rep["dropped"][0]["why"] == "same_work: no"


def test_a_finding_needs_six_of_nine_votes():
    yes, no = answer(), answer(same_work="unclear")
    rep, n = votes_run([yes, no, yes, yes, no, yes, yes, yes, no])
    assert n == judge.VOTES and rep["findings"][0]["votes"] == {"reversal": 6, "no": 3, "calls": 9}
    rep, n = votes_run([no, yes, no, yes, yes, no, yes, yes, no])
    assert n == judge.VOTES and not rep["findings"] and "5 of 9" in rep["dropped"][0]["why"]


def test_votes_split_between_kinds_are_not_added_up():
    yes, slipped = answer(), answer(now="competition_still_coming")
    rep, _ = votes_run([yes, slipped] * 4 + [yes])
    assert not rep["findings"] and "5 of 9 for reversal" in rep["dropped"][0]["why"]


def test_a_hedged_commitment_is_dropped():
    o = old(text=SAID + " There is no guarantee this requirement will be competed." + FILL)
    kept, dropped = judged(new(), o, answer())
    assert not kept and "hedges" in dropped[0]["why"]


def test_an_amendment_to_the_same_bridge_is_not_a_finding():
    """DISA, December 2026: a higher ceiling for the September bridge, same end date, read as a slipped competition."""
    still = " The follow-on contract will be competed."
    o = old(text=SAID + FILL + " Support for 1 September 2026 – 21 February 2027.")
    same = new(NOW + FILL + still + " This raises the ceiling. Support for September 1, 2026 to February 21, 2027.")
    later = new(NOW + FILL + still + " The bridge ran 1 September 2026 – 21 February 2027; this one runs 2/22/2027 through 8/21/2027.")
    kept, dropped = judged(same, o, answer())
    assert not kept and dropped[0]["why"].startswith("same period")
    assert [k["kind"] for k in judged(later, o, answer())[0]] == ["slipped"]
    assert not judge.same_period("no dates here", o.text) and not judge.same_period(o.text, "no dates here")


def test_a_new_notice_with_a_protest_is_not_a_reversal():
    n = new(NOW + FILL + " The current task order with DEFTEC Corporation has been paused due to a protest.")
    kept, dropped = judged(n, old(), answer())
    assert not kept and "protest" in dropped[0]["why"]


# ---------------------------------------------------------------- the digest's use of it


def test_still_coming_needs_its_own_sentence():
    """A Defense contract agency's AI license, October 2026: the model said a competition was still coming; the notice only said the
    agency would watch the market."""
    watch = " The agency will continually monitor market conditions."
    n = new(NOW + FILL + watch)
    for q in ("", watch.strip(), "A competitive award is planned for spring."):
        kept, dropped = judged(n, old(), answer(now="competition_still_coming", later_quote=q))
        assert not kept and dropped[0]["why"].startswith("no sentence"), q
    said = "The recompete is under development."
    kept, _ = judged(new(NOW + FILL + " " + said), old(), answer(now="competition_still_coming", later_quote=said))
    assert kept[0]["kind"] == "slipped" and kept[0]["new_statement"] == said


def test_seen_file(tmp_path, monkeypatch):
    f, asked = tmp_path / "seen.json", []
    monkeypatch.setattr(cli.load, "load", lambda *a, **k: ([new(), new(i="new2")], [old(), *others()], {}))
    monkeypatch.setattr(cli.llm, "call", lambda *a, **k: (asked.append(1), (answer(same_work="no"), {"cost_usd": 0}))[1])
    args = ["--since", "2026-12-10", "--until", "2026-12-20", "--out", str(tmp_path), "--seen", str(f)]
    cli.write_seen(f, {"new1": "2026-12-17"})
    assert cli.main(args) == 0 and len(asked) == judge.FIRST_VOTES       # only new2
    assert set(cli.read_seen(f)) == {"new1", "new2"}
    assert cli.main(args) == 0 and len(asked) == judge.FIRST_VOTES       # nothing left
    f.unlink()
    assert cli.main([*args, "--mark-seen"]) == 0 and len(asked) == judge.FIRST_VOTES and len(cli.read_seen(f)) == 2


def test_the_newsletter_does_not_use_this():
    """Its findings are not checked by a person and are sometimes wrong, so nothing that sends or publishes may read them."""
    root = Path(judge.__file__).resolve().parents[1]
    used = [p.name for d in ("digest", "analysis", "collect") for p in (root / d).rglob("*.py")
            if re.search(r"^\s*(?:from|import)\b.*\bpromises\b", p.read_text(), re.M)]
    assert used == []


def finding(**k):
    return {"kind": "slipped", "notice_id": "n1", "what_work": "guard services", "vendor": "A*B", "new_agency": "ARMY", "votes": {"slipped": 7, "calls": 9},
            "earlier_posted": "2026-01-02", "earlier_title": "Old", "earlier_link": "https://sam.gov/opp/o/view", "earlier_page": 3,
            "earlier_quote": "Will be competed; ask @jsmith about #12 <b>", "new_posted": "2026-02-02", "new_title": "New",
            "new_link": "https://sam.gov/opp/n1/view", "new_page": None, "new_quote": "A bridge.", "new_statement": "Still coming.", **k}


def test_issue_says_it_is_experimental_and_notifies_nobody():
    title, body = issues.issue(finding(), "o/r")
    assert title.startswith("[Experimental]") and "nobody has checked it" in body and body.endswith(issues.marker("n1"))
    assert "@jsmith" not in body and "#12" not in body and "<b>" not in body
    assert "Still coming." in body and "Still coming." not in issues.issue(finding(kind="reversal", votes={"reversal": 6, "calls": 9}), "o/r")[1]


def test_one_issue_per_notice(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(issues, "gh", lambda *a, stdin=None: (calls.append((a, stdin)), json.dumps([{"body": "x " + issues.marker("n1")}]))[1])
    f = tmp_path / "f.json"
    f.write_text(json.dumps({"findings": [finding(), finding(notice_id="n2")]}))
    assert issues.main([str(f), "--repo", "o/r"]) == 0 and not calls          # prints only
    assert issues.main([str(f), "--repo", "o/r", "--post"]) == 0
    made = [s for a, s in calls if a[:2] == ("issue", "create")]
    assert len(made) == 1 and issues.marker("n2") in made[0]


def test_same_ja_number():
    assert judge.same_ja_number("page 5 J&A No: 23-0001-01 [REDACTED]", "J&A No. 23-0001-01")
    assert not judge.same_ja_number("J&A No. 26-70 12 JUSTIFICATION", "J&A No. 25-27 12 JUSTIFICATION")
    assert not judge.same_ja_number("J&A Number | Date Approved", "J&A Number | Date Approved")


class _NoFile:
    """A DuckDB connection whose presolicitations file for ``missing`` answers with ``status``."""

    def __init__(self, missing, status=404):
        import duckdb
        self.real, self.missing, self.status = duckdb.connect(), missing, status

    def sql(self, query):
        import duckdb
        if f"notices-{self.missing}.parquet" in query:
            error = duckdb.HTTPException("HTTP GET error")
            error.status_code = self.status
            raise error
        return self.real.sql("select 1 where false")


def test_new_years_missing_presolicitations_file_is_not_an_error_in_january():
    out, counts = load.presolicitations(_NoFile(2027), "2026-12-18", "2027-01-01")
    assert out == [] and counts["presolicitations_year_without_file"] == 2027


@pytest.mark.parametrize("missing,status,until", [(2027, 404, "2027-02-01"), (2026, 404, "2027-01-01"),
                                                 (2027, 500, "2027-01-01")])
def test_any_other_missing_presolicitations_file_fails(missing, status, until):
    import duckdb
    with pytest.raises(duckdb.HTTPException):
        load.presolicitations(_NoFile(missing, status), "2026-12-18", until)
