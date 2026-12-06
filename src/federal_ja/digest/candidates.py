"""Which notices a digest looks at, and what it knows about each one.

Everything is read from the published Hugging Face dataset at ONE dataset
commit (recorded in picks.json), with DuckDB over HTTPS and only the columns
and rows needed, so nothing large is downloaded:

* ``data/notices.parquet``: every notice's metadata, including
  ``first_seen_at`` (when the collector first saw it: the digest's clock;
  ``posted_date`` is SAM's posting date and can be days earlier);
* ``data/attachments.parquet`` / ``data/pages.parquet``: the document text of
  the candidates only, assembled with the analysis package's
  ``build_documents`` (attachment order, then page order);
* ``analysis/extractions.parquet``: the AI-extracted fields, when the notice
  has a row (any prompt version). The digest never depends on them.

Candidate rules (``select_candidates``, a pure function, tested):

1. ``first_seen_at`` inside the window (after the last sent digest's
   watermark, see state.py);
2. a Justification notice, or a Special Notice whose title says it is a
   sole-source intent or justification (``SPECIAL_NOTICE_INTENT``). Special
   Notices collected only because the title says "fair opportunity" (in
   practice, competition-schedule bulletins) are left out;
3. posted within ``max_age_days`` of the digest date. When the collector
   picks up a yearly archive or adds a new collection path, thousands of OLD
   notices get a new first_seen_at on one day; they are not news. Every
   left-out notice is counted by reason in picks.json.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from importlib.resources import files
from urllib.parse import quote

import yaml

from ..analysis.data import HF_DATASET, _clean, build_documents
from ..analysis.text import Document, Page
from .money import money
from .text import T

HF_BASE = f"https://huggingface.co/datasets/{HF_DATASET}/resolve/"

# Matches 323 of the 341 Special Notices in the dataset on 2026-10-21; the 18
# misses were all "Fair Opportunity" schedule bulletins ("ACC-APG Division D
# Competitive/Fair Opportunity ...", "Fair Opportunity to Quote ...").
SPECIAL_NOTICE_INTENT = re.compile(
    r"sole.?source|single.?source|limited.?source|justification|j\s*&\s*a\b|intent|6\.302|"
    r"only one responsible source|urgen(t|cy)|brand.?name|other than full|\bjofoc\b|exception", re.I)

NOTICE_COLS = ("notice_id", "sam_link", "title", "agency", "sub_tier", "office", "posted_date", "type",
               "collection_reason", "award_number", "solicitation_number", "description", "first_seen_at",
               "response_deadline", "sam_justification_authority")
# Extraction fields shown to the model (when present). Every factual one
# passed the extraction's own quote checks; the summary is model-written.
EXTRACTION_FIELDS = ("is_ja", "vendor", "vendor_quote", "additional_vendors", "estimated_value_usd", "value_basis",
                     "value_redacted", "value_quote", "garbled_text_layer", "redaction_evidence",
                     "authority_cited", "prior_extension_count",
                     "is_letter_contract", "funding_sources", "summary_model_written", "extract_version")
# Not shown (2026-11-12): urgency_trigger and bridge_or_extension failed their sample checks
# (docs/checks/main_fields), so the ranking model no longer sees them, not even as hints.
# prior_extension_count is published only when the document states the number.
# The second call's published columns (2026-11-11): only fields that held up when
# 30 random notices each were read against the document (docs/extras.md).
CHECKED_FIELDS = ("contractor_named", "gao_protest_numbers", "ceiling_prior_usd", "ceiling_increase_usd",
                  "ceiling_new_usd", "ceiling_increase_quote", "dla_approved_sources", "new_source_approval_quote")


# SAM.gov's own description of each justification-authority code (prompts.yaml sam_authority, from GSA's API page).
SAM_AUTHORITY = {str(k).casefold(): v for k, v in yaml.safe_load(
    files(__package__).joinpath("prompts.yaml").read_text(encoding="utf-8"))["sam_authority"].items()}


def sam_authority_label(meta: dict) -> str | None:
    """The authority the agency selected on SAM.gov's notice form, as SAM describes it
    ("far1" -> "FAR 6.302-1 - Only one responsible source (except brand name)"), the bare code when SAM's table
    has no such code, or None when the notice has none. 2026-11-30: the screen model, which did not see this field,
    wrote "with no competition reason stated in the notice" for W912CH-27-D-A002, whose form says far1."""
    code = str(_clean(meta.get("sam_justification_authority")) or "").strip()
    if not code:
        return None
    return SAM_AUTHORITY.get(code.casefold(), code)


def _money(v: float) -> str:
    return f"${v:,.0f}" if v == int(v) else f"${v:,.2f}"


def checked_facts(r: dict) -> dict:
    """The "Checked facts" the ranking model sees, from the published columns.
    Labels match the ranking prompt's CHECKED FACTS section."""
    f = {}
    if _clean(r.get("gao_protest_numbers")):
        f["GAO protests"] = r["gao_protest_numbers"]
    if all(isinstance(_clean(r.get(k)), (int, float)) for k in ("ceiling_prior_usd", "ceiling_increase_usd", "ceiling_new_usd")):
        f["ceiling change"] = (f"{_money(r['ceiling_prior_usd'])} -> {_money(r['ceiling_new_usd'])} "
                               f"(+{_money(r['ceiling_increase_usd'])}); document: \"{_clean(r.get('ceiling_increase_quote')) or ''}\"")
    if _clean(r.get("contractor_named")):
        f["current or previous contractor named"] = r["contractor_named"]
    if _clean(r.get("dla_approved_sources")):
        f["approved sources (DLA form)"] = r["dla_approved_sources"]
    if _clean(r.get("new_source_approval_quote")):
        f["how a new source can be approved"] = r["new_source_approval_quote"]
    return f

# What a dollar figure is, shown beside it. A figure with basis "other" (the
# document gives something that is none of these: a unit price, one of two
# line items, a spend estimate) has no label that would be true, so it is not
# shown in the summary line at all.
VALUE_BASIS_LABEL = T["value_basis"]   # prompts.yaml, text:


def text_unreadable(e: dict) -> bool:
    """The extraction flagged the document's text layer as garbled (a PDF
    whose embedded text is shifted or scrambled). Nothing extracted from such
    text is shown: on 2026-11-06 six VA notices read "value redacted" though
    each document states its value, and two gave the vendor as
    "$*)$ +HDOWKFDUH &RUSRUDWLRQ" (AGFA Healthcare Corporation, every
    character shifted by 29)."""
    return _clean(e.get("garbled_text_layer")) is True


def value_label(e: dict) -> str | None:
    """What the email and the web archive show in the value slot: the figure
    with what it is ("$5,000,000 (modification/increase)"), "value redacted",
    "value blank or redacted", or None. One function for the notice list and the picks; until 2026-11-10
    the list showed a bare figure, so a ceiling increase, a per-year rent and
    a contract total looked alike."""
    if text_unreadable(e):
        return None
    v = _clean(e.get("estimated_value_usd"))
    if isinstance(v, (int, float)) and v == v:
        basis = VALUE_BASIS_LABEL.get(_clean(e.get("value_basis")) or "")
        # rounded the way the email writes amounts (money.py, 2026-12-01): "$29 billion", "$136 million",
        # "$4.7 million"; under $1 million in full ("$782,651"). The document's own figure is in its quote.
        return f"{money(v)} ({basis})" if basis else None
    if _clean(e.get("value_redacted")) is not True:
        return None
    # "Redacted" only where something says so: the transcription's [REDACTED]
    # marker or a file named "..._Redacted.pdf". Otherwise all the text shows
    # is a blank where the figure belongs ("The total estimated value of the
    # proposed action is $"), and a black box and an empty field look the same
    # in a PDF's text. 223 of the 6,958 such notices on 2026-11-10; of two
    # looked at as page images, one had a black box and one an empty line.
    ev = str(_clean(e.get("redaction_evidence")) or "")
    if "[REDACTED] marker" in ev or "filename says redacted" in ev:
        return T["value_redacted"]
    return T["value_blank_or_redacted"]


# How many firm names the vendor slot spells out before "and N more".
MAX_VENDOR_NAMES = 3
# A row of a CAGE | COMPANY NAME table inside a vendor quote ("95270 | SKURKA AEROSPACE INC").
_CAGE = r"\b(?=[0-9A-Z]*[0-9])[0-9A-Z]{5} ?\|"
_CAGE_ROW = re.compile(_CAGE + r" ?(.+?)(?= " + _CAGE + r"|$)")


def _squash(s: str) -> str:
    return re.sub(r"[^0-9a-z]+", "", s.casefold())


def vendor_label(e: dict) -> str | None:
    """What the email and the web archive show in the vendor slot.

    The extraction puts the first firm a justification names in ``vendor``
    and the rest in ``additional_vendors`` (prompts.yaml). Showing ``vendor``
    alone made a document that lists several approved sources read as a sole
    source to the first one: the 2026-11-10 email gave "SKURKA AEROSPACE INC"
    for SPE4A726R0767, whose DLA form lists Skurka, Hydro-Aire and New
    Phoenix. So every named firm is shown, with the count.

    If ``additional_vendors`` is empty but the vendor quote is a CAGE table
    with a row for a different firm, the others weren't captured; the label
    says the firm is one of several rather than presenting it alone."""
    first = _clean(e.get("vendor"))
    if not first or text_unreadable(e):
        return None
    extra = _clean(e.get("additional_vendors"))
    if isinstance(extra, str):
        extra = [x.strip() for x in extra.split(";")]
    names = [first] + [x for x in (extra or []) if isinstance(x, str) and x and x != first]
    if len(names) > 1:
        shown = "; ".join(names[:MAX_VENDOR_NAMES])
        more = len(names) - MAX_VENDOR_NAMES
        return shown + (T["vendors_more"].format(n=more) if more > 0 else "") + T["vendors_named"].format(n=len(names))
    # other rows of the table naming a different firm (one firm can hold several CAGE codes)
    # Only a table with two or more CAGE rows counts, and a row counts as another
    # firm only if the vendor's name is not in it: a single row is followed by
    # other text (a part number, the next sentence), and in other table layouts
    # a 5-character part or line number can look like a CAGE code.
    rows = [_squash(n) for n in _CAGE_ROW.findall(" ".join(str(_clean(e.get("vendor_quote")) or "").split()))]
    if len(rows) > 1 and any(r and _squash(first) not in r for r in rows):
        return T["vendor_one_of_several"].format(vendor=first)
    return first

DESCRIPTION_PAGE = T["description_page"]


def parse_ts(v) -> datetime | None:
    """first_seen_at ('2026-10-21T11:42:27+00:00') or posted_date
    ('2026-10-20 15:37:01', SAM's local time, treated as UTC) -> aware UTC."""
    v = _clean(v)
    if not v:
        return None
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


@dataclass
class Candidate:
    notice_id: str
    meta: dict
    doc: Document
    extraction: dict = field(default_factory=dict)
    links: list[dict] = field(default_factory=list)   # [{filename, url}] in reading order

    @property
    def first_seen_at(self) -> str | None:
        return self.meta.get("first_seen_at")


def wanted_reason(n: dict) -> str | None:
    """None if the notice is a digest candidate by type, else why not."""
    reason = _clean(n.get("collection_reason"))
    if reason == "justification_type" or str(_clean(n.get("type")) or "").startswith("Justification"):
        return None
    if reason == "special_notice_title_match":
        return None if SPECIAL_NOTICE_INTENT.search(_clean(n.get("title")) or "") else "special_notice_not_intent"
    return "other_type"


def select_candidates(notices: list[dict], *, after: datetime | None, until: datetime | None = None,
                      as_of: datetime, max_age_days: int = 14,
                      posted_from: str | None = None, posted_to: str | None = None) -> tuple[list[dict], dict]:
    """(candidate notice rows, {"excluded": counts by reason, "in_window": n,
    "max_first_seen_at": latest first_seen_at in the window}).

    ``after``: first_seen_at must be strictly later (the watermark); None
    means no lower bound. ``until``: first_seen_at at or before it.
    ``posted_from`` / ``posted_to`` (YYYY-MM-DD, inclusive) are only for
    backtests of days the collector loaded in bulk."""
    keep, excluded = [], {}
    in_window = []
    for n in notices:
        fs = parse_ts(n.get("first_seen_at"))
        if fs is None:
            excluded["no_first_seen_at"] = excluded.get("no_first_seen_at", 0) + 1
            continue
        if (after is not None and fs <= after) or (until is not None and fs > until):
            continue
        in_window.append((n, fs))
    cutoff = as_of - timedelta(days=max_age_days)
    for n, fs in in_window:
        why = wanted_reason(n)
        posted = parse_ts(n.get("posted_date"))
        pday = (str(_clean(n.get("posted_date")) or ""))[:10]
        if why is None and (posted_from and pday < posted_from or posted_to and pday > posted_to):
            why = "outside_posted_window"
        if why is None and (posted is None or posted < cutoff):
            why = f"posted_more_than_{max_age_days}_days_before"
        if why:
            excluded[why] = excluded.get(why, 0) + 1
            continue
        keep.append(n)
    keep.sort(key=lambda n: (str(n.get("posted_date") or ""), n["notice_id"]), reverse=True)
    window = {"in_window": len(in_window),
              "max_first_seen_at": max((fs for _, fs in in_window), default=None)}
    return keep, {"excluded": excluded, **window}


# --------------------------------------------------------------------------- loading

def _sql_list(ids) -> str:
    return ",".join("'" + i.replace("'", "''") + "'" for i in ids)


class DatasetReader:
    """Reads the published tables at one commit with DuckDB."""

    def __init__(self, revision: str):
        import duckdb
        self.revision = revision
        self.base = HF_BASE + revision + "/"
        self.con = duckdb.connect()

    def notices(self, since_first_seen: datetime | None) -> list[dict]:
        where = f"where first_seen_at > '{since_first_seen.isoformat()}'" if since_first_seen else ""
        # first_seen_at strings are ISO UTC ('...+00:00'), so a string
        # comparison prefilters; select_candidates applies the exact rule.
        # response_deadline (SAM's ResponseDeadLine) was added to the collection on 2026-11-29; a dataset commit
        # from before has no such column, and its notices read as having no deadline.
        src = f"'{self.base}data/notices.parquet'"
        have = {r[0] for r in self.con.sql(f"describe select * from {src}").fetchall()}
        cols = ", ".join(c if c in have else f"null as {c}" for c in NOTICE_COLS)
        return self.con.sql(f"select {cols} from {src} {where}").df().to_dict("records")

    def documents(self, notices: list[dict]):
        import pandas as pd
        ids = [n["notice_id"] for n in notices]
        if not ids:
            return {}, {}
        lst = _sql_list(ids)
        att = self.con.sql(
            f"""select notice_id, resource_id, attachment_order, download_status, file_kind, filename, file_path,
                       case when page_count is null then text end as text
                from '{self.base}data/attachments.parquet' where notice_id in ({lst})""").df()
        pages = self.con.sql(
            f"""select notice_id, resource_id, page_number, text_source, text
                from '{self.base}data/pages.parquet' where notice_id in ({lst})""").df()
        docs = build_documents(pd.DataFrame(notices), att, pages, ids)
        links: dict[str, list[dict]] = {}
        att = att.assign(_o=att.attachment_order.fillna(10**6)).sort_values(["notice_id", "_o", "resource_id"])
        for r in att.to_dict("records"):
            if _clean(r.get("download_status")) == "ok" and _clean(r.get("file_path")):
                links.setdefault(r["notice_id"], []).append(
                    {"filename": _clean(r.get("filename")) or "document", "resource_id": r["resource_id"],
                     "url": self.base + quote(r["file_path"], safe="/")})
        return docs, links

    def extractions(self, ids: list[str]) -> dict[str, dict]:
        if not ids:
            return {}
        try:
            df = self.con.sql(f"select * from '{self.base}analysis/extractions.parquet' "
                              f"where notice_id in ({_sql_list(ids)}) and status = 'extracted'").df()
        except Exception as exc:
            # no table at this commit: the digest works without it. Any other read error (2026-12-06) fails the
            # run instead of building an email with every notice's extraction fields missing.
            if "404" not in str(exc):
                raise
            print(f"no extraction table read ({type(exc).__name__}: {str(exc)[:120]})")
            return {}
        out = {}
        for r in df.to_dict("records"):
            e = {k: _clean(r.get(k)) for k in EXTRACTION_FIELDS if k in r}
            facts = checked_facts(r)
            if facts:
                e["checked_facts"] = facts
            out[r["notice_id"]] = e
        return out

    def transcription_errors(self, ids: list[str]) -> list[dict]:
        """Attachments of these notices whose scanned pages are still without text (2026-12-06):
        [{notice_id, resource_id, error, untranscribed_pages}]. Either the last machine transcription failed
        (data/attachments.parquet transcription_error; the collection retries it the next day) or pages that need a
        transcription have none and there is no error: left untranscribed, e.g. by the transcription spend cap or a
        collection run with --max-usd 0 (error reads "untranscribed"). A decline (refusal, content filtering:
        collect/pipeline.PERMANENT_TX_ERRORS) is left out: it is never retried, so it would hold every send that
        covers the notice; whether it should is the owner's call. On 2026-12-06 the published data had 24
        attachments with untranscribed pages, all declines."""
        from ..collect.pipeline import PERMANENT_TX_ERRORS
        if not ids:
            return []
        lst = _sql_list(ids)
        rows = self.con.sql(
            f"""with p as (select notice_id, resource_id, count(*) as n from '{self.base}data/pages.parquet'
                           where notice_id in ({lst}) and needs_transcription
                             and coalesce(text_source, '') <> 'transcription' group by 1, 2)
                select a.notice_id, a.resource_id, coalesce(a.transcription_error, '') as err, coalesce(p.n, 0)
                from '{self.base}data/attachments.parquet' a left join p using (notice_id, resource_id)
                where a.notice_id in ({lst}) and a.download_status = 'ok'
                  and (coalesce(a.transcription_error, '') <> '' or p.n > 0)
                order by 1, 2""").fetchall()
        return [{"notice_id": n, "resource_id": r, "error": e or "untranscribed", "untranscribed_pages": k}
                for n, r, e, k in rows if not any(m in e for m in PERMANENT_TX_ERRORS)]

    def extraction_failures(self) -> list[dict] | None:
        """analysis/extraction_failures.json at this commit (analysis/table.py FAILURES_PATH, 2026-12-06): the
        notices whose extraction or second call failed in the run that published the table, [{notice_id, stage,
        error, ...}]. None if the commit has no such file (published before 2026-12-06). Any other read error
        raises: the run fails and nothing is sent, rather than sending without knowing."""
        import requests
        r = requests.get(self.base + "analysis/extraction_failures.json", timeout=60)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return list(r.json().get("failures") or [])


def build_candidates(rows: list[dict], docs: dict, links: dict, extractions: dict) -> list[Candidate]:
    """Attach documents, links and extraction rows. The SAM.gov description
    is added to the document as one extra page (``DESCRIPTION_PAGE``): it is
    the notice's own text on SAM.gov, and for many Special Notices the only
    text there is, so a quote from it verifies like any other."""
    out = []
    for n in rows:
        nid = n["notice_id"]
        meta = {k: _clean(n.get(k)) for k in NOTICE_COLS}
        doc = docs.get(nid) or Document(nid, meta)
        doc.meta.update({k: meta.get(k) for k in ("first_seen_at", "type", "description")})
        desc = _strip_html(meta.get("description") or "")
        if desc.strip():
            doc.pages.append(Page("sam_description", DESCRIPTION_PAGE, None, "native", desc))
        out.append(Candidate(nid, meta, doc, extractions.get(nid) or {}, links.get(nid) or []))
    return out


_TAG = re.compile(r"<[^>]+>")


def _strip_html(s: str) -> str:
    import html
    return html.unescape(_TAG.sub(" ", s))
