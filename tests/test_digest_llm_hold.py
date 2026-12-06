"""Held sends (rule revised 2026-12-05): a failed model API call, a missing ANTHROPIC_API_KEY, a spend cap that
left notices unread, or an unreadable source holds a --send run (topic_mail.LLMCheck, HELD_EXIT). One notice whose
upstream extraction or transcription failed, or one refusal, does not; more than half of the notices doing so
does. No network, no paid calls."""
import json
from datetime import timedelta

import pytest
from topic_mail import HELD_EXIT

from federal_ja.analysis import llm, table
from federal_ja.digest import candidates as cand_mod, model, run as digest_run, verify
from tests.test_digest import NOW, T, FakeReader, _seed, args, notice, pick


def model_failing(tool_to_fail, picks=None, calls=None):
    """A fake model call that raises ModelError (as llm.call does after its retries) for one tool name."""
    picks = [pick()] if picks is None else picks

    def call(prompt, *, schema, tool_name, model, max_tokens, effort, timeout):
        if calls is not None:
            calls.append(tool_name)
        if tool_name == tool_to_fail:
            raise llm.ModelError("Anthropic call failed after 4 attempts: overloaded")
        return {"picks": picks}, {"cost_usd": 0.01, "input_tokens": 100, "output_tokens": 50}
    return call


class Recorder:
    def __init__(self):
        self.calls = []

    def __call__(self, subject, body, *, metadata, status, **kw):
        self.calls.append({"subject": subject, "status": status, "metadata": metadata})
        return {"id": f"em_{len(self.calls)}", "status": status, "absolute_url": "https://example.invalid/x"}


def go(tmp_path, *extra, call_fn, reader=FakeReader, now=NOW):
    send = Recorder()
    rc = digest_run.run(args(tmp_path, *extra), reader_factory=reader, revision_fn=lambda: "rev1",
                        call_fn=call_fn, send_fn=send, recent_fn=lambda: [], now=now)
    rep = json.loads((tmp_path / "out" / "picks.json").read_text())
    return rc, send.calls, rep


@pytest.mark.parametrize("tool", ["record_picks", "record_subject", "record_scores"])
def test_a_failed_model_call_holds_the_send_and_saves_a_draft(tmp_path, tool):
    rc, sent, rep = go(tmp_path, "--send", call_fn=model_failing(tool))
    assert rc == HELD_EXIT
    assert [s["status"] for s in sent] == ["draft"]          # a draft for a look; never about_to_send
    assert not (tmp_path / "state.json").exists()            # the window stays open for the next run
    assert not rep.get("sent") and "archive_file" not in rep
    assert rep["held"] and "model call(s) failed" in rep["held"][0]
    assert rep["held_draft"]["action"] == "draft saved, not sent" and rep["held_draft"]["id"] == "em_1"
    assert rep["model_calls"]["failed"] == 1


def test_a_failed_gist_shortening_call_holds_the_send(tmp_path, monkeypatch):
    # a gist dropped only for length gets one shortening call; that call failing holds the send
    monkeypatch.setattr(verify, "verify_gists",
                        lambda gists, cands: ({}, [{"notice_id": "n1", "what": "gist", "value": "x " * 60,
                                                    "reason": "longer than 30 words"}]))
    rc, sent, rep = go(tmp_path, "--send", call_fn=model_failing("record_shortened"))
    assert rc == HELD_EXIT and [s["status"] for s in sent] == ["draft"]
    assert any("gist shorten" in f for f in rep["model_calls"]["failures"])


def test_all_calls_working_still_sends(tmp_path):
    rc, sent, rep = go(tmp_path, "--send", call_fn=model_failing(None))
    assert rc == 0 and [s["status"] for s in sent] == ["about_to_send"] and rep["sent"] is True
    assert rep["model_calls"]["failed"] == 0 and rep["model_calls"]["problems"] == []


def test_quiet_day_built_on_a_failed_ranking_call_is_held_not_skipped(tmp_path):
    # 1 notice and no picks would be a "quiet day" (sends nothing, exits 0); with the ranking call failed it is
    # held instead, and the state is left alone
    before = _seed(tmp_path, "2026-10-26")
    rc, sent, rep = go(tmp_path, "--send", call_fn=model_failing("record_picks"), now=T("2026-10-27T13:00:00"))
    assert rc == HELD_EXIT and "skipped" not in rep and rep["held"]
    assert json.loads((tmp_path / "state.json").read_text()) == before
    assert [s["status"] for s in sent] == ["draft"]


def test_zero_picks_skip_with_a_failed_call_is_held(tmp_path):
    rc, sent, rep = go(tmp_path, "--send", "--zero-picks", "skip", call_fn=model_failing("record_picks"))
    assert rc == HELD_EXIT and "skipped" not in rep


def test_missing_key_holds_before_any_model_call(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    calls = []
    rc, sent, rep = go(tmp_path, "--send", call_fn=model_failing(None, calls=calls))
    assert rc == HELD_EXIT and calls == [] and sent == []
    assert rep["held"] == ["no ANTHROPIC_API_KEY"]
    assert not (tmp_path / "state.json").exists()
    assert (tmp_path / "out" / "digest.md").read_text().startswith("(held, nothing sent: no ANTHROPIC_API_KEY")


def test_missing_key_dry_run_still_builds_a_preview(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    calls = []
    rc, sent, rep = go(tmp_path, "--dry-run", call_fn=model_failing(None, calls=calls))
    assert rc == 0 and calls == [] and sent == []
    assert rep["model_calls"]["problems"] == ["no ANTHROPIC_API_KEY"]


class FourNotices(FakeReader):
    """Four notices in the window (n1 has a document; the others are plain lines), nothing failed upstream."""
    NOTICES = [notice(f"n{i}", f"2026-10-21T1{i}:00:00+00:00", "2026-10-20 10:00:00") for i in range(1, 5)]


class ReaderWithFailures(FourNotices):
    FAILS = [{"notice_id": "n1", "stage": "extract", "error": "ModelError: overloaded"}]

    def extraction_failures(self):
        return list(self.FAILS)


def test_one_upstream_extraction_failure_does_not_hold_and_is_logged(tmp_path):
    rc, sent, rep = go(tmp_path, "--send", call_fn=model_failing(None), reader=ReaderWithFailures)
    assert rc == 0 and [s["status"] for s in sent] == ["about_to_send"]
    assert rep["extraction_failures"]["in_this_email"][0]["notice_id"] == "n1"
    mc = rep["model_calls"]
    assert mc["items"] == 4 and mc["problems"] == [] and mc["notes"] == ["upstream extract n1: ModelError: overloaded"]


def test_more_than_half_of_the_notices_failing_upstream_holds(tmp_path, monkeypatch):
    monkeypatch.setattr(ReaderWithFailures, "FAILS", [{"notice_id": f"n{i}", "stage": "extract", "error": "x"}
                                                      for i in (1, 2, 3)])
    calls = []
    rc, sent, rep = go(tmp_path, "--send", call_fn=model_failing(None, calls=calls), reader=ReaderWithFailures)
    assert rc == HELD_EXIT and calls == [] and sent == []          # known before any model call
    assert "3 of 4 items failed, more than 50%" in rep["held"][0]
    assert rep["held_key"] == ["item_failed: upstream extract n1", "item_failed: upstream extract n2",
                               "item_failed: upstream extract n3"]
    assert not (tmp_path / "state.json").exists()


def test_exactly_half_failing_upstream_does_not_hold(tmp_path, monkeypatch):
    monkeypatch.setattr(ReaderWithFailures, "FAILS", [{"notice_id": f"n{i}", "stage": "extract", "error": "x"}
                                                      for i in (1, 2)])
    rc, sent, rep = go(tmp_path, "--send", call_fn=model_failing(None), reader=ReaderWithFailures)
    assert rc == 0 and rep["model_calls"]["problems"] == [] and len(rep["model_calls"]["notes"]) == 2


def test_a_notice_failing_in_two_stages_counts_once(tmp_path, monkeypatch):
    monkeypatch.setattr(ReaderWithFailures, "FAILS", [{"notice_id": "n1", "stage": "extract", "error": "x"},
                                                      {"notice_id": "n1", "stage": "second_call", "error": "y"}])
    rc, sent, rep = go(tmp_path, "--send", call_fn=model_failing(None), reader=ReaderWithFailures)
    assert rc == 0 and rep["model_calls"]["item_failures"] == ["upstream extract n1: x"]


def test_upstream_capped_notice_is_recorded_as_capped_and_holds(tmp_path, monkeypatch):
    monkeypatch.setattr(ReaderWithFailures, "FAILS", [{"notice_id": "n1", "stage": "extract",
                                                       "error": "capped: not sent under --max-usd 0.0"}])
    rc, sent, rep = go(tmp_path, "--send", call_fn=model_failing(None), reader=ReaderWithFailures)
    assert rc == HELD_EXIT and sent == []
    assert "upstream extract n1: spend cap" in rep["held"][0] and "spend cap" in rep["held"][0]


def test_upstream_failure_outside_the_email_does_not_hold(tmp_path, monkeypatch):
    monkeypatch.setattr(ReaderWithFailures, "FAILS", [{"notice_id": "someone_else", "stage": "extract",
                                                       "error": "x"}])
    rc, sent, rep = go(tmp_path, "--send", call_fn=model_failing(None), reader=ReaderWithFailures)
    assert rc == 0 and [s["status"] for s in sent] == ["about_to_send"]
    assert rep["extraction_failures"] == {"listed": 1, "in_this_email": []}
    assert rep["model_calls"]["notes"] == []


def test_an_unreadable_failures_file_holds_as_a_source_down(tmp_path, monkeypatch):
    def boom(self):
        raise RuntimeError("500 Server Error")
    monkeypatch.setattr(ReaderWithFailures, "extraction_failures", boom)
    calls = []
    rc, sent, rep = go(tmp_path, "--send", call_fn=model_failing(None, calls=calls), reader=ReaderWithFailures)
    assert rc == HELD_EXIT and calls == [] and sent == []
    assert "source(s) couldn't be read" in rep["held"][0] and "extraction_failures.json" in rep["held"][0]
    assert rep["held_key"] == ["source_down: analysis/extraction_failures.json"]


class ReaderWithTranscriptionError(ReaderWithFailures):
    FAILS = []

    def transcription_errors(self, ids):
        return [{"notice_id": "n1", "resource_id": "r1", "error": "APIConnectionError: timed out"}]


def test_one_upstream_transcription_failure_does_not_hold(tmp_path):
    rc, sent, rep = go(tmp_path, "--send", call_fn=model_failing(None), reader=ReaderWithTranscriptionError)
    assert rc == 0 and [s["status"] for s in sent] == ["about_to_send"]
    assert rep["model_calls"]["notes"] == ["upstream transcription n1 r1: APIConnectionError: timed out"]


def test_pages_left_untranscribed_hold_as_capped(tmp_path, monkeypatch):
    monkeypatch.setattr(ReaderWithTranscriptionError, "transcription_errors", lambda self, ids: [
        {"notice_id": "n1", "resource_id": "r1", "error": "untranscribed", "untranscribed_pages": 3}])
    rc, sent, rep = go(tmp_path, "--send", call_fn=model_failing(None), reader=ReaderWithTranscriptionError)
    assert rc == HELD_EXIT and sent == [] and "upstream transcription n1 r1: spend cap" in rep["held"][0]


def refusing(tool_to_refuse):
    def call(prompt, *, schema, tool_name, model, max_tokens, effort, timeout):
        if tool_name == tool_to_refuse:
            raise llm.ModelError(llm.REFUSED)
        return {"picks": [pick()]}, {"cost_usd": 0.01, "input_tokens": 100, "output_tokens": 50}
    return call


def test_a_refused_subject_is_an_item_failure_and_does_not_hold(tmp_path):
    rc, sent, rep = go(tmp_path, "--send", call_fn=refusing("record_subject"), reader=FourNotices)
    assert rc == 0 and [s["status"] for s in sent] == ["about_to_send"]
    assert rep["model_calls"]["failed"] == 0 and rep["model_calls"]["notes"] == ["subject: the model declined"]


def test_a_refused_rank_call_holds_the_send(tmp_path):
    # the rank call covers the whole email: a refusal leaves no picks, so it is llm.failed, not one item refusal
    rc, sent, rep = go(tmp_path, "--send", call_fn=refusing("record_picks"), reader=FourNotices)
    assert rc == HELD_EXIT
    assert [s["status"] for s in sent] == ["draft"] and not (tmp_path / "state.json").exists()
    assert rep["model_calls"]["failed"] == 1 and rep["held_key"] == ["failed: rank"]
    assert "retry_waited_s" in rep["model_calls"]


def test_a_refused_screen_batch_counts_each_notice_and_holds_past_half(tmp_path):
    rc, sent, rep = go(tmp_path, "--send", call_fn=refusing("record_scores"), reader=FourNotices)
    assert rc == HELD_EXIT                                         # 4 of 4 notices unscored by refusal
    assert rep["model_calls"]["failed"] == 0 and len(rep["model_calls"]["item_failures"]) == 4
    assert "4 of 4 items failed" in rep["held"][0]


def test_an_api_failure_still_holds_with_item_denominators_set(tmp_path):
    rc, sent, rep = go(tmp_path, "--send", call_fn=model_failing("record_subject"), reader=FourNotices)
    assert rc == HELD_EXIT and rep["held_key"] == ["failed: subject"]


def test_reader_transcription_errors_leave_out_declines(tmp_path):
    import duckdb
    import pandas as pd
    (tmp_path / "data").mkdir()
    att = [("a", "r1", "refusal"), ("a", "r2", "APIStatusError: Output blocked by content filtering policy"),
           ("a", "r3", "RateLimitError: 429"), ("a", "r4", None), ("a", "r6", None), ("b", "r5", "RateLimitError")]
    pd.DataFrame([{"notice_id": n, "resource_id": r, "transcription_error": e, "download_status": "ok"}
                  for n, r, e in att]).to_parquet(tmp_path / "data" / "attachments.parquet")
    pages = [("a", "r1", True, "native"), ("a", "r3", True, "native"),
             ("a", "r4", True, "native"), ("a", "r4", True, "native"),      # left untranscribed (cap), no error
             ("a", "r6", True, "transcription"), ("a", "r6", False, "native")]   # done
    pd.DataFrame([{"notice_id": n, "resource_id": r, "needs_transcription": nt, "text_source": ts}
                  for n, r, nt, ts in pages]).to_parquet(tmp_path / "data" / "pages.parquet")
    r = cand_mod.DatasetReader.__new__(cand_mod.DatasetReader)
    r.base, r.con = str(tmp_path) + "/", duckdb.connect()
    assert r.transcription_errors(["a"]) == [
        {"notice_id": "a", "resource_id": "r3", "error": "RateLimitError: 429", "untranscribed_pages": 1},
        {"notice_id": "a", "resource_id": "r4", "error": "untranscribed", "untranscribed_pages": 2}]
    assert r.transcription_errors([]) == []


def test_dry_run_with_a_failure_reports_it_and_sends_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(ReaderWithFailures, "FAILS", [{"notice_id": f"n{i}", "stage": "extract", "error": "x"}
                                                      for i in (1, 2, 3)])
    rc, sent, rep = go(tmp_path, "--dry-run", call_fn=model_failing(None), reader=ReaderWithFailures)
    assert rc == 0 and sent == [] and rep["model_calls"]["problems"]


def test_spend_cap_still_fails_the_run_rather_than_being_recorded(tmp_path):
    with pytest.raises(model.CapError):
        go(tmp_path, "--send", "--max-usd", "0.0001", call_fn=model_failing(None))


# ── the published failures file ─────────────────────────────────────────────

def _jl(p, rows):
    p.write_text("".join(json.dumps(r) + "\n" for r in rows))


def test_current_failures_lists_only_notices_still_without_a_record(tmp_path):
    _jl(tmp_path / "extractions.jsonl", [{"notice_id": "done"}])
    _jl(tmp_path / "skipped.jsonl", [{"notice_id": "refused", "reason": "model_refused"}])
    _jl(tmp_path / "extras.jsonl", [{"notice_id": "done"}])
    _jl(tmp_path / "failures.jsonl", [
        {"notice_id": "done", "model": "m", "error": "old failure, later extracted", "at": "t0"},
        {"notice_id": "failed", "model": "m", "error": "first", "at": "t1"},
        {"notice_id": "failed", "model": "m", "error": "second", "at": "t2"},
        {"notice_id": "refused", "model": "m", "error": "ModelError: refused", "at": "t1"}])
    _jl(tmp_path / "extras_failures.jsonl", [{"notice_id": "x2", "model": "m", "error": "e", "at": "t1"},
                                             {"notice_id": "done", "model": "m", "error": "e", "at": "t1"}])
    got = table.current_failures(tmp_path)
    # a refused notice has a skip record and is never retried: not listed (an open question for the owner)
    assert [(f["notice_id"], f["stage"]) for f in got] == [("failed", "extract"), ("x2", "second_call")]
    assert got[0]["error"] == "second"
    n = table.write_failures(tmp_path, tmp_path / "f.json", "sha1")
    doc = json.loads((tmp_path / "f.json").read_text())
    assert n == 2 and doc["dataset_revision"] == "sha1" and len(doc["failures"]) == 2


def test_current_failures_empty_with_no_failure_files(tmp_path):
    assert table.current_failures(tmp_path) == []


class _Resp:
    def __init__(self, code, body=None):
        self.status_code, self._body = code, body

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


def _reader():
    r = cand_mod.DatasetReader.__new__(cand_mod.DatasetReader)
    r.base = "https://example.invalid/rev/"
    return r


def test_reader_failures_file(monkeypatch):
    import requests
    monkeypatch.setattr(requests, "get", lambda url, timeout: _Resp(404))
    assert _reader().extraction_failures() is None             # no file at this commit
    monkeypatch.setattr(requests, "get", lambda url, timeout: _Resp(200, {"failures": [{"notice_id": "a"}]}))
    assert _reader().extraction_failures() == [{"notice_id": "a"}]
    monkeypatch.setattr(requests, "get", lambda url, timeout: _Resp(503))
    with pytest.raises(RuntimeError):                          # can't tell: fail the run, send nothing
        _reader().extraction_failures()


def test_a_retry_run_hours_after_a_sent_edition_makes_no_model_call_and_sends_nothing(tmp_path):
    # the same edition (Eastern date) 2.5 hours later: returns before any model call (an automatic retry dispatch is safe)
    from datetime import timedelta
    rc, sent, rep = go(tmp_path, "--send", call_fn=model_failing(None))
    assert rc == 0 and [s["status"] for s in sent] == ["about_to_send"]
    calls = []
    rc, sent2, rep2 = go(tmp_path, "--send", call_fn=model_failing(None, calls=calls), now=NOW + timedelta(hours=2.5))
    assert rc == 0 and sent2 == [] and calls == []
    assert rep2["skipped"].startswith("a digest was already sent today")


class DraftStore:
    """A fake Buttondown: send_fn keeps one draft per edition; drafts_fn reads its metadata back."""
    def __init__(self):
        self.drafts = {}

    def send(self, subject, body, *, metadata, status, **kw):
        if status == "draft":
            self.drafts[metadata["edition"]] = {"id": "d1", "metadata": metadata}
        return {"id": "d1", "status": status, "absolute_url": "https://example.invalid/x"}

    def lookup(self, edition):
        return [self.drafts[edition]] if edition in self.drafts else []


def tick(tmp_path, store, *extra, calls, now=NOW, drafts_fn=None):
    rc = digest_run.run(args(tmp_path, "--send", *extra), reader_factory=FakeReader, revision_fn=lambda: "rev1",
                        call_fn=model_failing("record_picks", calls=calls), send_fn=store.send,
                        recent_fn=lambda: [], drafts_fn=drafts_fn or store.lookup, now=now)
    return rc, json.loads((tmp_path / "out" / "picks.json").read_text())


def test_try_twice_then_stop(tmp_path):
    store, calls = DraftStore(), []
    rc, rep = tick(tmp_path, store, "--held-cap", "2", calls=calls)
    assert rc == HELD_EXIT and store.drafts["2026-10-21"]["metadata"]["held_attempts"] == 1   # first hold proceeds
    rc, rep = tick(tmp_path, store, "--held-cap", "2", calls=calls)
    assert rc == HELD_EXIT and store.drafts["2026-10-21"]["metadata"]["held_attempts"] == 2   # second proceeds
    n = len(calls)
    rc, rep = tick(tmp_path, store, "--held-cap", "2", calls=calls)                           # third: no work
    assert rc == 0 and len(calls) == n and rep["skipped"].startswith("held 2 time(s) for 2026-10-21")
    assert store.drafts["2026-10-21"]["metadata"]["held_attempts"] == 2
    # a manual run (no cap) after two holds proceeds, and counts on
    rc, rep = tick(tmp_path, store, "--held-cap", "0", calls=calls)
    assert rc == HELD_EXIT and len(calls) > n and store.drafts["2026-10-21"]["metadata"]["held_attempts"] == 3
    # a new Eastern day is a new edition: starts again
    rc, rep = tick(tmp_path, store, "--held-cap", "2", calls=calls, now=NOW + timedelta(days=1))
    assert rc == HELD_EXIT and "skipped" not in rep and store.drafts["2026-10-22"]["metadata"]["held_attempts"] == 1


def test_a_failed_draft_lookup_carries_on(tmp_path):
    def boom(edition):
        raise RuntimeError("buttondown down")
    calls = []
    rc, rep = tick(tmp_path, DraftStore(), "--held-cap", "2", calls=calls, drafts_fn=boom)
    assert rc == HELD_EXIT and calls
