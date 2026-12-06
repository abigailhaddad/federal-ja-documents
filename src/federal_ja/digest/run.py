"""``python -m federal_ja.analysis digest``: build (and optionally send) one digest.

Steps: read the state (state.py) -> choose the window -> read the candidates
at one dataset commit (candidates.py) -> screen if there are many, then rank
(model.py) -> check every quote and figure (verify.py) -> render (render.py)
-> write ``digest.md``, ``picks.json`` and ``archive_entry.json`` under --out
-> with --send, send through Buttondown and only then save the new state and
the public archive entry (archive.py; the web archive + RSS feed are built
from those entries).

A --send run with no new notices over a working day (not a weekend or a
holidays.yaml day) sends nothing, keeps the state and returns 2.

Held sends (rule revised 2026-12-05, for every Federal Data Stories newsletter: hold when our side is broken or a
whole source is unreadable; don't block the email for one item that broke on the government side). A --send run
never sends when
- ANTHROPIC_API_KEY is missing, or any model call (screen batch, ranking, gist shortening, subject) failed after its
  retries with an API error (llm.failed);
- a spend cap left notices unread: an upstream extraction the cap left unsent (analysis/extraction_failures.json,
  error "capped...") or scanned pages the transcription cap left without text (llm.capped);
- a source can't be read: analysis/extraction_failures.json fails with anything but a 404 (llm.source_down);
- more than half of the notices in the digest's window failed one by one (llm.items(len(candidates)) is the
  denominator; a notice counts once).
It does send, and logs under model_calls.notes in picks.json, when one notice's upstream extraction or second call
failed, one notice's scanned attachment failed transcription (permanent declines, refusal or content filtering, were
never counted), or the model refused (llm.refused: the call worked and declined, so it is an item failure, per
notice for a screen batch). One topic_mail.LLMCheck records all of these. A missing key or an upstream hold is known
before any model call, so the run stops there (no spend, nothing drafted); a hold found mid-run leaves a Buttondown
draft of what was built, never sent. A repeated held run updates that one draft (metadata edition = the Eastern
date) rather than adding another. Either way the state is unchanged, nothing is archived, and the run returns
HELD_EXIT (3), which fails the workflow; picks.json's held_key names the failures, and the workflow's notify job
comments on the open issue only when that set changes. These come before the quiet-day branches, so a day that
looks quiet because calls failed is held, not skipped. A sentence the checks in verify.py turn down is not a failure.

--dry-run never sends, never writes the state or the archive and never calls
Buttondown.
"""

from __future__ import annotations

import argparse
import json
import sys
import traceback
from datetime import date, datetime, timedelta, timezone
from importlib.resources import files
from pathlib import Path

import yaml
from topic_mail import HELD_EXIT, HeldSend, LLMCheck, retry_waited

from ..analysis import llm
from . import archive as ar, buttondown, model, render, state as st, verify
from .candidates import DatasetReader, build_candidates, select_candidates


def scheduled_publish_date(now: datetime, send_at: str) -> str | None:
    """ISO UTC time for a Buttondown scheduled send at ``send_at`` (HH:MM US
    Eastern) on ``now``'s Eastern date, or None to send at once ('now', or
    that time has already passed)."""
    if not send_at or send_at == "now":
        return None
    from zoneinfo import ZoneInfo
    et = ZoneInfo("America/New_York")
    h, m = (int(x) for x in send_at.split(":"))
    local = now.astimezone(et)
    target = local.replace(hour=h, minute=m, second=0, microsecond=0)
    if local >= target - timedelta(minutes=2):
        return None
    return target.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def add_arguments(p: argparse.ArgumentParser) -> None:
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="write digest.md + picks.json; no send, no state update")
    mode.add_argument("--send", action="store_true", help="send through Buttondown, then save the state")
    p.add_argument("--out", type=Path, default=Path("work/digest"), help="output directory (default work/digest)")
    # 2026-12-01: was 0.35. Largest real spend Oct 25-Dec 1 2026 (122 runs' logs): $0.1717 (run 42176856721,
    # Nov 6, 30 candidates); the largest worst-case tally before the ranking call was about $0.19 (run 44253811791,
    # Nov 18: screen $0.0078 + rank worst case $0.1817). $1.00 is over 5x the real spend and the worst case, and
    # leaves room for a long screen after a collection outage (about $0.0075 per 40 candidates). Hitting it fails
    # the run and sends nothing (model.CapError).
    p.add_argument("--max-usd", type=float, default=1.0,
                   help="spend cap for this run's model calls (default 1.00); hitting it fails the run, nothing sent")
    p.add_argument("--revision", default=None, help="dataset commit to read (default: the latest)")
    p.add_argument("--shortlist", type=int, default=20,
                   help="candidates sent to the ranking call; more than this are screened first (default 20)")
    p.add_argument("--max-age-days", type=int, default=14,
                   help="leave out notices posted more than N days before the digest date (default 14)")
    p.add_argument("--initial-lookback-hours", type=float, default=36,
                   help="with no saved state, cover notices first seen in the last N hours (default 36)")
    p.add_argument("--held-cap", type=int, default=None, metavar="N",
                   help="with --send: after N held runs for the same edition (Eastern date), stop before any model "
                        "call or Buttondown write until the next day (0 = count holds, never stop; the workflow sets 2 for scheduled "
                        "and workflow_run runs and 0 for a manual dispatch; unset = no lookup)")
    p.add_argument("--zero-picks", choices=["send", "skip"], default="send",
                   help="when nothing is picked: send the one-line 'nothing WOAH-worthy' email (default) or skip")
    p.add_argument("--hold-under", type=int, default=5,
                   help="with nothing picked and fewer than N notices, send nothing and leave the state, so those "
                        "notices go in the next digest (default 5; 0 turns holding off)")
    p.add_argument("--max-gap-days", type=int, default=3,
                   help="never hold when the last digest went out N or more Eastern days ago (default 3)")
    p.add_argument("--send-at", default="07:00",
                   help="deliver at this US Eastern time (HH:MM) via a Buttondown scheduled send when the run "
                        "finishes earlier that day; later runs send at once. 'now' always sends at once (default 07:00)")
    p.add_argument("--buttondown-status", choices=["about_to_send", "draft"], default="about_to_send",
                   help="about_to_send sends now (default); draft only saves a Buttondown draft (state unchanged)")
    p.add_argument("--state-file", type=Path, default=None,
                   help="keep the state in this local JSON file instead of the dataset's analysis/digest_state.json")
    p.add_argument("--archive-dir", type=Path, default=None,
                   help="keep the sent-digest archive in this local directory instead of the dataset's "
                        f"{ar.ARCHIVE_DIR}/ (default with --state-file: digest_archive/ next to it)")
    g = p.add_argument_group("backtests (replace the state window; not allowed with --send)")
    g.add_argument("--first-seen-from", default=None, help="first_seen_at after this ISO time")
    g.add_argument("--first-seen-to", default=None, help="first_seen_at at or before this ISO time")
    g.add_argument("--posted-from", default=None, help="posted on or after YYYY-MM-DD")
    g.add_argument("--posted-to", default=None, help="posted on or before YYYY-MM-DD")
    g.add_argument("--as-of", default=None, help="the digest's date/time (ISO; default now): subject date and age cutoff")
    x = p.add_argument_group("experiments (only with --dry-run; for comparing variations, never sent)")
    x.add_argument("--facts-file", type=Path, default=None,
                   help="JSON {notice_id: {label: value}} of checked facts added to each candidate's card")
    x.add_argument("--rank-addendum", type=Path, default=None,
                   help="text file appended to the ranking instructions")


def _iso(s: str | None) -> datetime | None:
    if not s:
        return None
    d = datetime.fromisoformat(s)
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _label(d: datetime | None) -> str:
    if d is None:
        return "?"
    e = d.astimezone(render.ET)
    return f"{e:%b} {e.day} {e:%H:%M} ET"


def is_quiet_holiday(d: date) -> bool:
    """Thanksgiving (the 4th Thursday of November) or the day after it, any year.

    On these two days a zero-picks run sends nothing at all, not even the
    usual 'nothing WOAH-worthy' email (2026-11-24: a reader asked not to be
    emailed "nothing" on a day nobody expects J&A news anyway). A day with
    real picks still sends as normal."""
    if d.month != 11:
        return False
    thursdays = [day for day in range(1, 31) if date(d.year, 11, day).weekday() == 3]
    thanksgiving = thursdays[3]
    return d.day in (thanksgiving, thanksgiving + 1)


FEDERAL_HOLIDAYS = set(yaml.safe_load(files(__package__).joinpath("holidays.yaml").read_text())["holidays"])


def working_days(after: datetime, today_et: str) -> list[date]:
    """Weekdays that are not federal holidays (holidays.yaml) among the Eastern dates from the window's start up
    to, not including, today. A notice posted on one of these days is first seen by the next morning's
    collection, so it falls inside the window."""
    d, end, out = after.astimezone(render.ET).date(), date.fromisoformat(today_et), []
    while d < end:
        if d.weekday() < 5 and d not in FEDERAL_HOLIDAYS:
            out.append(d)
        d += timedelta(days=1)
    return out


def recover_from_buttondown(state: dict, store, recent_fn) -> dict:
    """If Buttondown has a digest whose watermark is newer than the saved
    state (the email went out but saving the state failed), adopt it."""
    wm = st.watermark(state)
    best = None
    for e in recent_fn():
        to = e.get("metadata", {}).get("to_watermark")
        if to and (wm is None or datetime.fromisoformat(to) > wm):
            if best is None or datetime.fromisoformat(to) > datetime.fromisoformat(best["metadata"]["to_watermark"]):
                best = e
    if best is None:
        return state
    to = datetime.fromisoformat(best["metadata"]["to_watermark"])
    sent = _iso((best.get("creation_date") or "").replace("Z", "+00:00")) or datetime.now(timezone.utc)
    print(f"RECOVERY: Buttondown has digest {best['id']} ({best.get('subject')!r}) up to {to.isoformat()}, newer "
          f"than the saved state; adopting it so it is not sent again", file=sys.stderr)
    new = st.after_send(state, new_watermark=to, sent_at=sent,
                        date_et=sent.astimezone(render.ET).date().isoformat(),
                        run={"recovered_from_buttondown": best["id"], "subject": best.get("subject"),
                             "at": datetime.now(timezone.utc).isoformat()})
    store.save(new, f"digest state: recovered watermark {to.isoformat()} from Buttondown")
    return new


def run(a, *, store=None, archive=None, reader_factory=DatasetReader, revision_fn=None, call_fn=None,
        send_fn=buttondown.send_email, recent_fn=buttondown.recent_digests, drafts_fn=buttondown.drafts_for_edition,
        now: datetime | None = None,
        llm_check: LLMCheck | None = None) -> int:
    now = now or datetime.now(timezone.utc)
    llm_check = llm_check if llm_check is not None else LLMCheck()   # notes a missing ANTHROPIC_API_KEY
    manual = any([a.first_seen_from, a.first_seen_to, a.posted_from, a.posted_to])
    if a.send and (manual or a.as_of):
        raise SystemExit("--send cannot be combined with the backtest window options")
    if not a.dry_run and (getattr(a, "facts_file", None) or getattr(a, "rank_addendum", None)):
        raise SystemExit("--facts-file and --rank-addendum are for --dry-run experiments only")
    as_of = _iso(a.as_of) or now
    today_et = as_of.astimezone(render.ET).date().isoformat()
    store = store or (st.LocalState(a.state_file) if a.state_file else st.HFState())
    if archive is None:
        adir = a.archive_dir or (a.state_file.parent / "digest_archive" if a.state_file else None)
        archive = ar.LocalArchive(adir) if adir else ar.HFArchive()
    a.out.mkdir(parents=True, exist_ok=True)
    report: dict = {"experimental": True, "digest_version": model.VERSION, "mode": "send" if a.send else "dry_run",
                    "run_at": now.isoformat(), "as_of": as_of.isoformat()}
    try:
        return _run(a, report, store, archive, reader_factory, revision_fn, call_fn, send_fn, recent_fn, now,
                    as_of, today_et, manual, llm_check, drafts_fn)
    except HeldSend as held:
        report["held"] = held.problems
        report["held_draft"] = held.result
        print("HELD, nothing sent: " + " | ".join(held.problems), file=sys.stderr)
        return HELD_EXIT
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
        report["traceback"] = traceback.format_exc()[-3000:]
        raise
    finally:
        report["model_calls"] = {**llm_check.summary(), "problems": llm_check.problems, "notes": llm_check.notes,
                                "retry_waited_s": round(retry_waited(), 1)}
        report["held_key"] = held_key(llm_check)
        (a.out / "picks.json").write_text(json.dumps(report, indent=1, default=str, ensure_ascii=False))


def held_key(check) -> list[str]:
    """A stable name for why a run holds, for the notify job: one entry per failure, the part before the first
    ': ' (what failed, with no error text, which can change between runs). Empty when nothing holds."""
    if not check.problems:
        return []
    out = ["no key"] if check.missing_key else []
    for kind, items in (("failed", check.failures), ("capped", check.capped_items),
                        ("source_down", check.sources_down)):
        out += [f"{kind}: {x.split(': ', 1)[0]}" for x in items]
    if check.items_over_share:
        out += [f"item_failed: {x.split(': ', 1)[0]}" for x in check.item_failures]
    return sorted(set(out))


def _run(a, report, store, archive, reader_factory, revision_fn, call_fn, send_fn, recent_fn, now, as_of,
         today_et, manual, llm_check, drafts_fn=None) -> int:
    if manual:
        state = st.empty_state()
        after, until = _iso(a.first_seen_from), _iso(a.first_seen_to)
        report["window"] = {"kind": "manual"}
    else:
        state = store.load()
        if a.send:
            state = recover_from_buttondown(state, store, recent_fn)
        wm = st.watermark(state)
        after = wm or (as_of - timedelta(hours=a.initial_lookback_hours))
        until = None
        report["window"] = {"kind": "state" if wm else "initial_lookback"}
    report["window"].update({"after": after.isoformat() if after else None,
                             "until": until.isoformat() if until else None})
    if revision_fn is None:
        from ..analysis.data import dataset_revision
        revision_fn = lambda: dataset_revision()["sha"]  # noqa: E731
    rev = a.revision or revision_fn()
    report["dataset_revision"] = rev
    reader = reader_factory(rev)
    notices = reader.notices(after)
    rows, info = select_candidates(notices, after=after, until=until, as_of=as_of, max_age_days=a.max_age_days,
                                   posted_from=a.posted_from, posted_to=a.posted_to)
    new_wm = info["max_first_seen_at"]
    report["window"].update({"notices_first_seen_in_window": info["in_window"],
                             "max_first_seen_at": new_wm.isoformat() if new_wm else None})
    report["candidates"] = len(rows)
    report["excluded"] = info["excluded"]
    print(json.dumps({"dataset_revision": rev, "window": report["window"], "candidates": len(rows),
                      "excluded": info["excluded"]}, default=str), file=sys.stderr)

    # One email a day, at most (2026-10-22): a later run the same Eastern day
    # (GitHub's late cron, the 22:30 UTC fallback, a rerun) sends nothing, even
    # with new notices. The state is not touched, so those notices stay after
    # the watermark and go in the next day's digest.
    if a.send and state.get("last_sent_date_et") == today_et:
        report["skipped"] = ("a digest was already sent today; "
                             + (f"{len(rows)} new notice(s) wait for tomorrow's" if rows else "no new notices"))
        (a.out / "digest.md").write_text(f"(skipped: {report['skipped']})\n")
        print(report["skipped"], file=sys.stderr)
        return 0

    # Try twice, then stop (2026-12-05): each held run costs up to about $0.20 in model calls, and the hourly schedule
    # repeats it. A held run leaves one Buttondown draft per edition whose metadata.held_attempts counts the holds;
    # at --held-cap the later automatic runs that day exit here, before any model call or Buttondown write. The
    # next Eastern date is a new edition (count 0), and a manual dispatch passes --held-cap 0 (counts, never stops). A failed lookup carries on
    # (the send path protects against a double send).
    held_before = 0
    if a.send and a.held_cap is not None and drafts_fn is not None:
        try:
            drafts = drafts_fn(today_et)
            held_before = max([int((d.get("metadata") or {}).get("held_attempts") or 0) for d in drafts] or [0])
        except Exception as exc:   # fail open
            print(f"held-attempt lookup failed ({type(exc).__name__}: {str(exc)[:150]}); carrying on", file=sys.stderr)
        if a.held_cap and held_before >= a.held_cap:
            report["skipped"] = (f"held {held_before} time(s) for {today_et}; not retrying until tomorrow or a "
                                 "manual run")
            report["held_attempts"] = held_before
            (a.out / "digest.md").write_text(f"(skipped: {report['skipped']})\n")
            print(f"held {'twice' if held_before == 2 else f'{held_before} times'} for {today_et}; "
                  "not retrying until tomorrow or a manual run", file=sys.stderr)
            return 0

    # Empty weekday (2026-11-28): no new notices in a window that covers a working day means collection did not
    # run or found nothing, not that agencies posted nothing (the Nov 24 email said "Nothing WOAH-worthy today
    # (0 new notices reviewed)" for Nov 21-24; the next day had 64). Send nothing, leave the state, so the next
    # run covers the same window, and fail (exit 2) so the workflow's notify job opens an issue.
    if a.send and not rows:
        days = working_days(after, today_et)
        if days:
            report["not_sent"] = (f"no new notices since {after.isoformat()}, though the window covers "
                                  f"{len(days)} working day(s) ({', '.join(d.isoformat() for d in days)}); "
                                  + (f"{info['in_window']} notice(s) first seen in the window were all excluded "
                                     f"({info['excluded']}); " if info["in_window"] else "")
                                  + "check the collection. Nothing sent, state unchanged.")
            (a.out / "digest.md").write_text(f"(not sent: {report['not_sent']})\n")
            print(f"NOT SENT: {report['not_sent']}", file=sys.stderr)
            return 2

    docs, links = reader.documents(rows)
    ext = reader.extractions([r["notice_id"] for r in rows])
    if getattr(a, "facts_file", None):
        facts = json.loads(a.facts_file.read_text())
        for r in rows:
            f = facts.get(r["notice_id"])
            if f:
                ext[r["notice_id"]] = {**(ext.get(r["notice_id"]) or {}), "checked_facts": f}
        report["facts_file"] = str(a.facts_file)
        report["with_checked_facts"] = sum(1 for r in rows if facts.get(r["notice_id"]))
    if getattr(a, "rank_addendum", None):
        add = a.rank_addendum.read_text().strip()
        model.CONFIG["rank"] = {**model.CONFIG["rank"], "prompt": model.CONFIG["rank"]["prompt"] + "\n\n" + add}
        report["rank_addendum"] = add
    cands = build_candidates(rows, docs, links, ext)
    # The run's items: the notices in this digest's window (after the age and type exclusions). Item failures are
    # counted against this, and hold only past half of it (2026-12-05 rule, topic_mail.ITEM_FAILURE_SHARE).
    llm_check.items(len(cands))
    # Upstream extraction failures: a notice in the window whose extraction or second call failed goes out as a
    # plain line without its fields. One of them is an item failure (logged, not held); a spend cap upstream
    # (error starts "capped") left it unread, so it holds. A failures file that can't be read for any reason but a
    # 404 means a source is down: it holds (reader.extraction_failures raises, caught here).
    broken: set[str] = set()   # notices already recorded as an item failure
    try:
        fails = reader.extraction_failures()
    except Exception as exc:
        fails = None
        llm_check.source_down("analysis/extraction_failures.json", exc)
        report["extraction_failures"] = f"unreadable: {type(exc).__name__}: {str(exc)[:200]}"
    if fails is None:
        report.setdefault("extraction_failures", "no analysis/extraction_failures.json at this dataset commit")
        print(f"note: {report['extraction_failures']}", file=sys.stderr)
    else:
        ids = {c.notice_id for c in cands}
        here = [f for f in fails if f.get("notice_id") in ids]
        report["extraction_failures"] = {"listed": len(fails), "in_this_email": here}
        for f in here:
            what = f"upstream {f.get('stage') or 'extract'} {f['notice_id']}"
            if str(f.get("error") or "").startswith("capped"):   # left unsent by a spend cap upstream
                llm_check.capped(what, "spend cap")
            elif f["notice_id"] not in broken:   # a notice counts once, whatever failed for it
                broken.add(f["notice_id"])
                llm_check.item_failed(what, f.get("error") or "failed")
    # ...and the collection's machine transcription of scanned pages: a failed one leaves those pages without
    # text (permanent declines, refusal or content filtering, are never retried and stay out of this list;
    # candidates.DatasetReader.transcription_errors). One failed attachment is an item failure; pages left
    # untranscribed by the transcription cap are llm.capped and hold.
    tx = reader.transcription_errors([c.notice_id for c in cands])
    report["transcription_errors"] = tx
    for t in tx:
        what = f"upstream transcription {t['notice_id']} {t['resource_id']}"
        if t["error"] == "untranscribed":   # pages left without text and no error: the cap, or transcription not run
            llm_check.capped(what, "spend cap (or transcription not run)")
        elif t["notice_id"] not in broken:
            broken.add(t["notice_id"])
            llm_check.item_failed(what, t["error"])
    # Known before any model call: hold now, with no spend and nothing drafted.
    if a.send and llm_check.problems:
        (a.out / "digest.md").write_text("(held, nothing sent: " + " | ".join(llm_check.problems) + ")\n")
        raise HeldSend(llm_check.problems, {"action": "held before any model call; nothing drafted"})
    report["with_extraction_row"] = sum(1 for c in cands if c.extraction)
    report["with_document_text"] = sum(1 for c in cands if any(p.text.strip() and p.resource_id != "sam_description"
                                                               for p in c.doc.pages))
    budget = {"max_usd": a.max_usd, "spent": 0.0, "calls": []}
    report["budget"] = budget
    short = cands
    calls = llm_check.available    # no key: no calls (a send was already held above); a preview still builds
    if calls and cands:
        scores = model.screen(cands, budget, call_fn, check=llm_check)
    else:
        scores = {c.notice_id: {"score": -1, "reason": "not scored (no model call)", "gist": ""} for c in cands}
    if len(cands) > a.shortlist:
        short = model.shortlist(cands, scores, a.shortlist)
    report["screen"] = [{"notice_id": c.notice_id, "title": c.meta.get("title"), **scores[c.notice_id]}
                        for c in sorted(cands, key=lambda c: -scores[c.notice_id]["score"])]
    raw, sent = {"picks": []}, []
    if short and calls:
        try:
            raw, sent = model.rank(short, budget, call_fn)
            llm_check.ok()
        except llm.ModelError as exc:   # recorded: holds the send; the draft says nothing was picked
            model.record_error(llm_check, "rank", exc, whole_email=True)   # a refusal holds too: no picks
    report["ranked"] = [c.notice_id for c in sent]
    report["model_answer"] = raw
    by_id = {c.notice_id: c for c in sent}
    picks, dropped = verify.verify_picks(raw, by_id)
    report["picks"] = picks
    report["dropped_by_checks"] = dropped
    window = {"from_label": _label(after) if after else "the start", "to_label": _label(new_wm or until or as_of),
              "left_out_old": sum(v for k, v in info["excluded"].items() if k.startswith("posted_more_than")),
              "max_age_days": a.max_age_days}
    # the screen model's one-line gists, checked like the picks' text (verify.check_gist; 2026-11-28): one that
    # fails is left out, its notice's line stays
    gists, gists_dropped = verify.verify_gists({k: v.get("gist") for k, v in scores.items()},
                                               {c.notice_id: c for c in cands})
    # one shorter try for a gist that failed only the length check (2026-11-30), checked again like any gist
    def shorten(long):
        if not calls:
            raise llm.ModelError("no ANTHROPIC_API_KEY")
        try:
            out = model.shorten_gists(long, budget, call_fn, max_words=verify.GIST_SHORTEN_TO)
        except model.CapError:
            raise
        except Exception as exc:   # retry_too_long keeps the line without a summary; the failure holds a send
            model.record_error(llm_check, "gist shorten", exc)
            raise
        llm_check.ok()
        return out
    gists, gists_dropped = verify.retry_too_long(gists, gists_dropped, {c.notice_id: c for c in cands}, shorten)
    report["gists_dropped"] = gists_dropped
    # the subject (2026-11-29): one Haiku call for the top kept pick, checked like a headline; a model error or
    # every option too long or failing a check falls back to the headline shortened at a word. The spend cap is
    # not caught (2026-12-01): model.CapError fails the run and nothing is sent. A model error is recorded
    # (2026-12-06): the fallback subject is for the draft only, the send is held. Options the checks turn down are
    # not a failure.
    written = None
    if picks and calls:
        top = picks[0]
        try:
            options = model.subject_options(top, by_id[top["notice_id"]], budget, call_fn,
                                            max_chars=render.subject_room(), prefix=render.subject_prefix())
            written, turned_down = verify.choose_subject(options, top, by_id[top["notice_id"]],
                                                         render.subject_room())
            report["subject_model"] = {"options": options, "chosen": written, "turned_down": turned_down}
        except llm.ModelError as exc:
            model.record_error(llm_check, "subject", exc)
            report["subject_model"] = {"error": f"{type(exc).__name__}: {str(exc)[:200]}"}
        else:
            llm_check.ok()
    subject = render.subject(picks, as_of, written)
    body = render.body(picks, by_id, len(cands), window, all_cands=cands, gists=gists, date_et=today_et)
    report["subject"], report["body"] = subject, body
    report["spent_usd"] = round(budget["spent"], 4)
    (a.out / "digest.md").write_text(f"# {subject}\n\n{body}")
    entry = ar.make_entry(subject=subject, body=body, date_et=today_et, sent_at=None, email_id=None, email_url=None,
                          dataset_revision=rev, digest_version=model.VERSION, notices_reviewed=len(cands),
                          window=window, picks=[render.pick_view(p, by_id[p["notice_id"]]) for p in picks],
                          notices=render.notice_rows(cands, picks, gists))
    # written on every run for previews; it reaches the public archive only
    # after a successful send (below)
    (a.out / "archive_entry.json").write_text(json.dumps(entry, indent=1, ensure_ascii=False))
    print(json.dumps({"subject": subject, "picks": len(picks), "dropped": len(dropped),
                      "gists_dropped": len(gists_dropped),
                      "spent_usd": report["spent_usd"]}), file=sys.stderr)

    if not a.send:
        if llm_check.problems:
            print("a --send run would be held: " + " | ".join(llm_check.problems), file=sys.stderr)
        return 0
    meta = {"from_watermark": st.watermark(state).isoformat() if st.watermark(state) else None,
            "to_watermark": new_wm.isoformat() if new_wm else None, "dataset_revision": rev,
            "notices_reviewed": len(cands), "picks": [p["notice_id"] for p in picks],
            "digest_version": model.VERSION, "edition": today_et}
    report["held_attempts"] = held_before
    # A model call failed (2026-12-06): save what was built as a Buttondown draft, never sent, and hold. This
    # comes before the quiet-day branches below: a day that looks quiet because a call failed is not quiet.
    if llm_check.problems:
        report["held_attempts"] = held_before + 1
        draft = send_fn(subject, body, metadata={**meta, "held_attempts": held_before + 1}, status="draft")
        raise HeldSend(llm_check.problems, {"action": "draft saved, not sent", **(draft or {})})
    quiet_holiday = is_quiet_holiday(date.fromisoformat(today_et))
    if not picks and (a.zero_picks == "skip" or quiet_holiday):
        report["skipped"] = ("no picks and --zero-picks skip" if a.zero_picks == "skip" else
                             f"no picks on {today_et} (Thanksgiving/Black Friday): sending nothing, not even "
                             "the usual 'nothing WOAH-worthy' email")
        return 0
    # Quiet days (2026-11-01): nothing picked and fewer than --hold-under
    # notices (most weekends and holidays) sends nothing. The state is not
    # touched, so those notices stay after the watermark and go in the next
    # digest, which sends once they reach --hold-under or one is picked. Never
    # held when the last digest is --max-gap-days or more old (or there is
    # none), so a stalled collection still produces an email and held notices
    # never get near the --max-age-days cutoff.
    last = state.get("last_sent_date_et")
    gap = (date.fromisoformat(today_et) - date.fromisoformat(last)).days if last else None
    if not picks and len(cands) < a.hold_under and gap is not None and gap < a.max_gap_days:
        report["skipped"] = (f"quiet day: no picks and {len(cands)} notice(s), under {a.hold_under}; "
                             f"held for the next digest (last sent {last})")
        print(report["skipped"], file=sys.stderr)
        return 0
    sched = scheduled_publish_date(now, a.send_at)
    kw = {"publish_date": sched} if sched else {}
    if sched:
        print(json.dumps({"scheduled_for": sched}), file=sys.stderr)
    result = send_fn(subject, body, metadata=meta, status=a.buttondown_status, **kw)
    report["buttondown"] = result
    print(json.dumps({"buttondown": result}), file=sys.stderr)
    if a.buttondown_status != "about_to_send":
        return 0
    new_state = st.after_send(state, new_watermark=new_wm, sent_at=now, date_et=today_et,
                              run={"at": now.isoformat(), "dataset_revision": rev, "subject": subject,
                                   "email_id": result.get("id"), "notices_reviewed": len(cands),
                                   "picks": [p["notice_id"] for p in picks],
                                   "to_watermark": meta["to_watermark"], "spent_usd": report["spent_usd"]})
    report["state_commit"] = store.save(new_state, f"digest state: sent {subject[:80]}")
    # The public archive entry, after the state (2026-10-21): if this write
    # fails, the state is already saved, so a rerun does not send again; the
    # run fails loudly and archive_entry.json (in the workflow's artifact) can
    # be uploaded with `digest-archive-add`.
    entry.update(sent_at=now.astimezone(timezone.utc).isoformat(), buttondown_email_id=result.get("id"),
                 buttondown_url=result.get("absolute_url"))
    (a.out / "archive_entry.json").write_text(json.dumps(entry, indent=1, ensure_ascii=False))
    try:
        report["archive_file"] = archive.save(entry) or "already archived"
    except Exception as exc:
        report["archive_error"] = f"{type(exc).__name__}: {exc}"
        raise
    print(json.dumps({"archive": report["archive_file"]}), file=sys.stderr)
    report["sent"] = True     # email, state and archive all saved: the workflow deploys the site only then
    return 0
