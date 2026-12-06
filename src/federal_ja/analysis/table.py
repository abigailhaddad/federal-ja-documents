"""The published extraction table, ``analysis/extractions.parquet``. EXPERIMENTAL.

Used by the daily incremental run (``.github/workflows/extract-daily.yml``):

1. ``seed_from_hf`` writes the published table's stored records back into a
   work directory as ``extractions.jsonl`` and ``skipped.jsonl`` (each row's
   ``record_json`` is the full record), so ``extract`` skips every notice
   that already has a current-version row.
2. ``extract`` runs on the rest, under its ``--max-usd`` cap.
3. ``build_table`` turns the work directory back into the table: one row per
   notice, the latest record whatever its extraction version (each row says
   its ``extract_version`` and ``dataset_revision``), plus the skipped
   notices.
4. ``upload_table`` commits that one file to the dataset, and refuses to
   publish a table with fewer rows than the published one (a failed seed
   must never replace the table with a near-empty one). Rows left out on
   purpose go to ``analysis/extractions_excluded.parquet`` (EXCLUDED_PATH)
   in the same commit, and the guard counts the two files together.
   ``analysis/extraction_failures.json`` (FAILURES_PATH, 2026-12-06) goes in
   the same commit: the notices whose extraction or second call failed in
   this run and still have no record, so the digest can hold a send that
   would include one of them (digest/run.py). Nothing else in the dataset is
   touched.
"""

from __future__ import annotations

import json
from pathlib import Path

from . import extract, extras
from .data import HF_DATASET

TABLE_PATH = "analysis/extractions.parquet"
# Rows left out of the table on purpose (2026-10-26): Special Notices that
# don't look like a J&A (ja_check.py) and notices whose document the model
# says is not a J&A. Kept here, with the reason and the full record, so the
# next run's seed counts them as done instead of paying to extract them again.
EXCLUDED_PATH = "analysis/extractions_excluded.parquet"
# Notices whose model call failed in the run that built the table and that still have no record from that
# call (2026-12-06). Replaced by every publish, so it lists the current run's failures only. The digest reads it
# at the same dataset commit as the table and holds a send when a notice it covers is listed (the owner's rule:
# an extraction failure inside the email's window holds the send).
FAILURES_PATH = "analysis/extraction_failures.json"
REASON_SPECIAL_NOTICE = "special_notice_not_ja"
REASON_MODEL_NO = "model_says_not_ja"
_META = ("sam_link", "title", "agency", "sub_tier", "posted_date")


class ShrinkError(RuntimeError):
    """The new table has fewer rows than the published one."""


def _jsonl(p: Path) -> list[dict]:
    return [json.loads(ln) for ln in p.read_text().splitlines() if ln.strip()] if p.exists() else []


def seed_rows(table) -> tuple[list[dict], list[dict]]:
    """(extraction records, skipped records) from a published table (a
    DataFrame with ``status`` and ``record_json``)."""
    recs, skipped = [], []
    for r in table.to_dict("records"):
        rec = json.loads(r["record_json"])
        (recs if r["status"] == "extracted" else skipped).append(rec)
    return recs, skipped


def _download_published(revision: str | None = None, path: str = TABLE_PATH):
    """The published table at ``path``; an empty DataFrame if there is none
    yet (the excluded table before its first publish)."""
    import pandas as pd
    from huggingface_hub import hf_hub_download
    from huggingface_hub.utils import EntryNotFoundError

    try:
        return pd.read_parquet(hf_hub_download(HF_DATASET, path, repo_type="dataset", revision=revision))
    except EntryNotFoundError:
        if path == TABLE_PATH:
            raise
        return pd.DataFrame(columns=["notice_id", "status", "record_json"])


def seed_from_hf(out: Path, *, revision: str | None = None, table=None) -> dict:
    """Write the published table's records into out/ unless out/ already has
    extractions. Returns counts. ``table`` (a DataFrame) skips the download
    (tests)."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    ext_p, skip_p = out / "extractions.jsonl", out / "skipped.jsonl"
    if ext_p.exists():
        return {"seeded": False, "reason": f"{ext_p} exists"}
    if table is None:
        import pandas as pd
        table = pd.concat([_download_published(revision), _download_published(revision, EXCLUDED_PATH)],
                          ignore_index=True)
    recs, skipped = seed_rows(table)
    ext_p.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in recs))
    skip_p.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in skipped))
    # the second call's records (extras.py), stored with each row since
    # 2026-11-11 so the daily run sends only notices that have none
    sec = seed_extras_rows(table)
    (out / "extras.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in sec))
    return {"seeded": True, "extracted_rows": len(recs), "skipped_rows": len(skipped), "second_call_rows": len(sec)}


def seed_extras_rows(table) -> list[dict]:
    """The second-call records stored in a published table's
    ``extras_record_json`` column (none before 2026-11-11)."""
    if "extras_record_json" not in getattr(table, "columns", []):
        return []
    return [json.loads(x) for x in table["extras_record_json"].tolist() if isinstance(x, str) and x]


def latest_extras(out: Path) -> dict[str, dict]:
    """The latest second-call record per notice in out/extras.jsonl."""
    latest: dict[str, dict] = {}
    for r in _jsonl(Path(out) / "extras.jsonl"):
        latest[r["notice_id"]] = r
    return latest


def notice_ids(out: Path) -> set[str]:
    """Every notice with a record (extracted or skipped) in out/."""
    out = Path(out)
    return {r["notice_id"] for r in _jsonl(out / "extractions.jsonl") + _jsonl(out / "skipped.jsonl")}


def current_failures(out: Path) -> list[dict]:
    """Failures recorded in out/failures.jsonl (first call) and out/extras_failures.jsonl (second call) for notices
    that still have no record from that call: [{notice_id, stage, model, error, at}], latest failure per notice and
    stage. A notice the model refused is not listed: the refusal is stored as a skip record (cli._record_refusal),
    is never retried, and so would hold every send that covers it (the same call as for transcription declines;
    see digest/candidates.py)."""
    out = Path(out)
    extracted = notice_ids(out)   # extracted or skipped (refused included)
    second = set(latest_extras(out))
    found: dict[tuple[str, str], dict] = {}
    for stage, name, done in (("extract", "failures.jsonl", extracted), ("second_call", "extras_failures.jsonl", second)):
        for r in _jsonl(out / name):
            nid = r.get("notice_id")
            if nid and nid not in done:
                found[(nid, stage)] = {"notice_id": nid, "stage": stage, "model": r.get("model"),
                                       "error": r.get("error"), "at": r.get("at")}
    return sorted(found.values(), key=lambda f: (f["notice_id"], f["stage"]))


def write_failures(out: Path, path: Path, dataset_revision: str | None) -> int:
    """Write current_failures(out) as the JSON published at FAILURES_PATH. Returns the count."""
    fails = current_failures(out)
    Path(path).write_text(json.dumps({"dataset_revision": dataset_revision, "failures": fails}, indent=1,
                                     ensure_ascii=False))
    return len(fails)


def model_says_not_ja(out: Path) -> set[str]:
    """Notices whose latest extraction record has is_ja "no". Read by hand on
    2026-10-26: of the 117 Justification-type notices the model called "no",
    116 had no J&A document (a SAM form, an award, a notice of intent, ...)
    and the other was a blank J&A template. ("unclear" is not used: 65 of 77
    were real J&As, mostly unreadable PDFs.)"""
    latest: dict[str, dict] = {}
    for r in _jsonl(Path(out) / "extractions.jsonl"):
        latest[r["notice_id"]] = r
    return {nid for nid, r in latest.items() if (r.get("fields") or {}).get("is_ja") == "no"}


def build_excluded(out: Path, docs_meta: dict[str, dict], reasons: dict[str, str]):
    """The left-out rows: notice_id, exclude_reason, status (extracted or
    skipped), title/agency/... and the full record_json, the latest record
    per notice as build_table would have used it."""
    import pandas as pd

    out = Path(out)
    latest: dict[str, tuple[str, dict]] = {}
    for s in _jsonl(out / "skipped.jsonl"):
        if s["notice_id"] in reasons:
            latest.setdefault(s["notice_id"], ("skipped", s))
    for r in _jsonl(out / "extractions.jsonl"):
        if r["notice_id"] in reasons:
            latest[r["notice_id"]] = ("extracted", r)
    second = latest_extras(out)
    rows = []
    for nid, (status, rec) in latest.items():
        meta = docs_meta.get(nid) or {}
        x = second.get(nid)
        rows.append({"notice_id": nid, "exclude_reason": reasons[nid], "status": status,
                     "extras_record_json": json.dumps(extras.public_record(x), ensure_ascii=False) if x else None,
                     **{k: meta.get(k) for k in _META},
                     "sam_link": meta.get("sam_link") or f"https://sam.gov/opp/{nid}/view",
                     "is_ja": (rec.get("fields") or {}).get("is_ja"), "experimental": True,
                     "record_json": json.dumps(rec, ensure_ascii=False)})
    df = pd.DataFrame(rows, columns=["notice_id", "exclude_reason", "status", *_META, "is_ja", "experimental",
                                     "record_json", "extras_record_json"])
    return df.sort_values("notice_id").reset_index(drop=True)


def build_table(out: Path, docs_meta: dict[str, dict], *, exclude: set[str] = frozenset()):
    """One row per notice: the latest extraction record (any version), or
    the skip record for a notice with no extraction. A notice that is skipped
    and also has an extraction keeps the extraction. Notices in ``exclude``
    (Special Notices that don't look like a J&A, ja_check.py) get no row."""
    import pandas as pd

    out = Path(out)
    latest: dict[str, dict] = {}
    for r in _jsonl(out / "extractions.jsonl"):
        if r["notice_id"] not in exclude:
            latest[r["notice_id"]] = r
    second = latest_extras(out)
    rows = []
    for nid, r in latest.items():
        x = second.get(nid)
        flat = extract.flat_row(r, docs_meta.get(nid) or {})
        rows.append({"notice_id": nid, "status": "extracted", "skip_reason": None,
                     **flat, "effort": r.get("effort"),
                     "run_at": r.get("run_at"), "experimental": True,
                     "record_json": json.dumps(r, ensure_ascii=False),
                     **(pub := extras.published_columns(x)),
                     # entries of the interested list that are this J&A's own proposed contractor(s)
                     "interested_firms_contractor_entry": extras.interested_contractor_entries(
                         pub["interested_firms_named"],
                         [flat.get("vendor") or ""] + (flat.get("additional_vendors") or "").split("; ")),
                     "extras_record_json": json.dumps(extras.public_record(x), ensure_ascii=False) if x else None})
    seen = set(latest) | set(exclude)
    for s in _jsonl(out / "skipped.jsonl"):
        nid = s["notice_id"]
        if nid in seen:
            continue
        seen.add(nid)
        meta = docs_meta.get(nid) or {}
        rows.append({"notice_id": nid, "status": "skipped", "skip_reason": s.get("reason"),
                     **{k: meta.get(k) for k in _META},
                     "sam_link": meta.get("sam_link") or f"https://sam.gov/opp/{nid}/view",
                     "dataset_revision": s.get("dataset_revision"), "experimental": True,
                     "record_json": json.dumps(s, ensure_ascii=False),
                     "extras_record_json": json.dumps(extras.public_record(second[nid]), ensure_ascii=False) if nid in second else None})
    df = pd.DataFrame(rows)
    if not df.empty:
        df = df.sort_values(["posted_date", "notice_id"], ascending=[False, True], na_position="last")
    return df.reset_index(drop=True)


def check_not_shrinking(new_rows: int, published_rows: int) -> None:
    """Rows counted across the table and the excluded table together: a row
    may move from one to the other, but none may disappear."""
    if new_rows < published_rows:
        raise ShrinkError(f"new tables have {new_rows} rows, the published ones {published_rows}; not publishing")


def upload_table(path: Path, message: str, *, new_rows: int, excluded_path: Path | None = None,
                 excluded_rows: int = 0, failures_path: Path | None = None) -> str:
    """Commit the table, and the excluded table and the failures file if given, to the dataset in
    one commit (needs HF_TOKEN). Returns the commit URL."""
    from huggingface_hub import CommitOperationAdd, HfApi

    published = len(_download_published()) + len(_download_published(path=EXCLUDED_PATH))
    check_not_shrinking(new_rows + excluded_rows, published)
    ops = [CommitOperationAdd(path_in_repo=TABLE_PATH, path_or_fileobj=str(path))]
    if excluded_path is not None:
        ops.append(CommitOperationAdd(path_in_repo=EXCLUDED_PATH, path_or_fileobj=str(excluded_path)))
    if failures_path is not None:
        ops.append(CommitOperationAdd(path_in_repo=FAILURES_PATH, path_or_fileobj=str(failures_path)))
    from ..hf_retry import with_retry
    info = with_retry(HfApi().create_commit, repo_id=HF_DATASET, repo_type="dataset", operations=ops,
                      commit_message=message)
    return str(getattr(info, "commit_url", info))
