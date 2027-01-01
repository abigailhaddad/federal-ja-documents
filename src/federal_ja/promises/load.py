"""Reads the published tables into match.Item lists, with DuckDB, from a URL base or a local folder.

New notices: this dataset's notices (justifications, notices of intent) plus sole-source notices of intent posted as
Presolicitations, which this dataset does not collect, from abigailhaddad/presolicitations.
"""

from __future__ import annotations

import json
from pathlib import Path

from ..analysis.data import HF_DATASET, _clean
from .find import plain, sole_source_intent
from .match import Item

PRESOL = "https://huggingface.co/datasets/abigailhaddad/presolicitations/resolve/main/data/notices"
HF = f"https://huggingface.co/datasets/{HF_DATASET}/resolve/"


def _items(con, base: str, where: str) -> list[Item]:
    df = con.sql(f"""
      with t as (select notice_id, string_agg(text, chr(10) || chr(10) order by attachment_order, resource_id) as doc,
                        list(filename order by attachment_order, resource_id) as files
                 from '{base}data/attachments.parquet'
                 where download_status = 'ok' and coalesce(file_kind, '') <> 'xlsx' and length(coalesce(text, '')) > 0
                 group by 1),
           x as (select notice_id, any_value(vendor) as vendor, any_value(covered_piids) as covered,
                        any_value(incumbent_piid) as incumbent
                 from '{base}analysis/extractions.parquet' where status = 'extracted' group by 1)
      select n.notice_id, left(n.posted_date, 10) as posted, n.agency, n.sub_tier, n.office, n.title, n.type, n.sam_link,
             n.solicitation_number, n.award_number, n.sam_award_number, n.usaspending_piid, n.description,
             n.first_seen_at, n.response_deadline,
             coalesce(x.vendor, n.sam_awardee_name, n.usaspending_recipient_name) as vendor, x.covered, x.incumbent, t.doc
      from '{base}data/notices.parquet' n left join t using (notice_id) left join x using (notice_id)
      where {where}""").df()
    out = []
    for r in df.to_dict("records"):
        r = {k: _clean(v) for k, v in r.items()}
        desc = plain(r.pop("description"))
        doc = r.pop("doc") or ""
        nums = " ".join(str(r.get(k) or "") for k in ("solicitation_number", "award_number", "sam_award_number",
                                                      "usaspending_piid", "covered", "incumbent"))
        out.append(Item(r["notice_id"], r["posted"], r["agency"] or "", plain(r["title"]),
                        (doc + "\n\n" + desc).strip(), r.get("vendor"), nums, r))
    return out


def presolicitations(con, since: str, until: str, base: str = PRESOL) -> tuple[list[Item], dict]:
    import duckdb
    years = range(int(since[:4]), int(until[:4]) + 1)
    out, n = [], {"presolicitations": 0, "presolicitations_with_intent": 0}
    for y in years:
        try:
            rows = con.sql(f"""select notice_id, left(cast(posted_date as varchar), 10) as posted, department as agency,
                  sub_tier, office, title, 'Presolicitation' as type, sam_url as sam_link, sol_number as solicitation_number,
                  description, cast(first_seen as varchar) as first_seen_at, response_deadline
                  from '{base}/notices-{y}.parquet'
                  where left(cast(posted_date as varchar), 10) between '{since}' and '{until}'""").df().to_dict("records")
        except duckdb.HTTPException as e:
            # That dataset writes a year's file with the year's first notice, so in January the new year's can
            # be missing. Any other missing year, or any other error, fails the run.
            if not (e.status_code == 404 and y == int(until[:4]) and until[5:7] == "01"):
                raise
            n["presolicitations_year_without_file"] = y
            continue
        for r in rows:
            r = {k: _clean(v) for k, v in r.items()}
            n["presolicitations"] += 1
            desc = plain(r.pop("description"))
            title = plain(r["title"])
            if sole_source_intent(title + " . " + desc):
                n["presolicitations_with_intent"] += 1
                out.append(Item(r["notice_id"], r["posted"], r["agency"] or "", title, desc, None,
                                r.get("solicitation_number") or "", r))
    return out, n


def load(base: str, since: str, until: str, *, presol_base: str = PRESOL,
         extra_earlier: Path | None = None) -> tuple[list[Item], list[Item], dict]:
    """(new, earlier, counts). New: posted from ``since`` to ``until``. Earlier: anything posted before ``until``;
    match.py applies the gap between the two."""
    import duckdb
    con = duckdb.connect()
    rows = _items(con, base, f"left(n.posted_date, 10) <= '{until}'")
    new = [i for i in rows if i.posted >= since and (
        str(i.meta.get("type") or "").startswith("Justification") or sole_source_intent(i.title + " . " + i.text))]
    counts = {"notices_read": len(rows), "new_from_this_dataset": len(new)}
    ps, pc = presolicitations(con, since, until, presol_base)
    have = {i.notice_id for i in rows}
    new += [p for p in ps if p.notice_id not in have]
    if extra_earlier:
        extra = [Item(**x) for x in json.loads(Path(extra_earlier).read_text())]
        rows += [x for x in extra if x.notice_id not in have]
        counts["extra_earlier"] = len(extra)
    return new, rows, {**counts, **pc}
