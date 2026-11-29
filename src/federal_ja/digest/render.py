"""The email: a subject line and a Markdown body (Buttondown renders Markdown)."""

from __future__ import annotations

import re
from datetime import datetime
from zoneinfo import ZoneInfo

from ..collect import config
from .candidates import Candidate, text_unreadable, value_label, vendor_label
from .text import T, notices

ET = ZoneInfo("America/New_York")
PREFIX = T["subject_prefix"]
# Owner-specific links come from collect/config.py.
DATASET_URL = config.DATASET_URL
PROJECT_URL = config.PROJECT_URL
# The public web archive + RSS feed of sent digests (site.py, Cloudflare Pages;
# 2026-10-21).
SITE_URL = config.SITE_URL
SUBSCRIBE_URL = config.SUBSCRIBE_URL
MAX_DOC_LINKS = 3


def day_label(d: datetime) -> str:
    d = d.astimezone(ET)
    return f"{d:%b} {d.day}"


def subject(picks: list[dict], when: datetime) -> str:
    top = picks[0]["headline"].rstrip(".") if picks else T["subject_nothing"]
    return T["subject"].format(prefix=PREFIX, day=day_label(when), top=top)


def _md_escape_line(s: str) -> str:
    # Keep a stray "#" / ">" / "-" at a line start from turning into markup.
    return s.replace("\n", " ").strip()


def _fmt_et(iso: str | None) -> str:
    if not iso:
        return "?"
    d = datetime.fromisoformat(iso).astimezone(ET)
    return f"{d:%b} {d.day}, {d:%H:%M} ET"


def reviewed_line(n_reviewed: int, window: dict) -> str:
    """How many notices this email reviewed and from when (the as-of statement), after the picks. It used to be
    in the footer (moved 2026-11-28)."""
    old = window.get("left_out_old")
    return T["reviewed_today"].format(n=n_reviewed, notices=notices(n_reviewed), from_label=window.get('from_label', '?'),
                                      to_label=window.get('to_label', '?'),
                                      skipped=T["skipped"].format(n=old, notices=notices(old)) if old else "")


def collected_line(window: dict) -> str:
    """The as-of statement for an email with no picks: "First collected X to Y (N older notices skipped)." """
    old = window.get("left_out_old")
    return T["collected"].format(from_label=window.get('from_label', '?'), to_label=window.get('to_label', '?'),
                                 skipped=T["skipped"].format(n=old, notices=notices(old)) if old else "")


def footer(n_reviewed: int = 0, window: dict | None = None) -> str:
    """ONE line (2026-11-28, the rule for every Federal Data Stories topic). What the digest is, how quotes are
    checked and the caveats are on the about page; the archive and sign-up are linked from there."""
    return T["footer"].format(site_url=SITE_URL, project_url=PROJECT_URL)


_SMALL = frozenset({"and", "of", "the", "for", "on", "in", "to", "at"})
# short all-caps words that are acronyms even though they have a vowel
_ACRONYMS = frozenset({"US", "USA", "ICE", "VA", "AID", "USAID", "IRS", "EPA", "FAA", "TSA", "SEC", "NASA", "NOAA",
                       "HUD", "HHS", "DOE", "DOJ", "DOT", "DEA", "ATF", "FBI", "USDA", "GSA", "OPM", "SBA"})
_DROP = re.compile(r",\s*DEPARTMENT OF( THE)?$|^DEPT\.? OF( THE)?\s+|^DEPARTMENT OF( THE)?\s+", re.I)
TITLE_CHARS = 90


def short_org(m: dict) -> str:
    """'DEPT OF THE ARMY' -> 'Army', 'VETERANS AFFAIRS, DEPARTMENT OF' ->
    'Veterans Affairs'; short all-caps words (VA, U.S., ICE) stay as they are."""
    name = (m.get("sub_tier") or m.get("agency") or "").strip()
    name = _DROP.sub("", name).strip() or name
    words = []
    for i, w in enumerate(name.split()):
        lw = w.lower()
        if i and lw in _SMALL:
            words.append(lw)
        elif ("." in w or w.startswith("(") or not w.isupper() or w in _ACRONYMS
              or (len(w) <= 4 and not set(w) & set("AEIOU"))):
            words.append(w)
        else:
            words.append(w.capitalize())
    return " ".join(words)


def _trim(s: str, n: int) -> str:
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[:n].rsplit(" ", 1)[0] + "\u2026"


# Windows-1252 dashes and quotes that SAM titles carry as C1 control characters.
_C1 = str.maketrans({"\x96": "\u2013", "\x97": "\u2014", "\x91": "\u2018", "\x92": "\u2019",
                     "\x93": "\u201c", "\x94": "\u201d", "\x85": "\u2026"})


def clean_title(s: str | None) -> str:
    return (s or "").translate(_C1)


def _sam_link(c: Candidate) -> str:
    return c.meta.get("sam_link") or f"https://sam.gov/opp/{c.notice_id}/view"


def notice_rows(cands: list[Candidate], picks: list[dict], gists: dict | None = None) -> list[dict]:
    """The 'All new notices' list as data, in display order: every
    candidate. Vendor, value and authority only from the extraction's
    quote-checked fields (None when the notice has no extraction row or the
    field is empty); picks first (in pick order), then by value (largest
    first, unknown last), then agency and title.

    One function for the email (``all_notices``) and the web archive
    (archive.py stores these rows; site.py renders them), so the two can't
    drift apart (2026-10-21)."""
    rank = {p["notice_id"]: p["rank"] for p in picks}

    def key(c):
        v = c.extraction.get("estimated_value_usd")
        v = v if isinstance(v, (int, float)) and v == v else None
        return (rank.get(c.notice_id, 99), v is None, -(v or 0), short_org(c.meta).lower(),
                (c.meta.get("title") or "").lower())
    out = []
    for c in sorted(cands, key=key):
        e = c.extraction or {}
        out.append({"notice_id": c.notice_id, "pick_rank": rank.get(c.notice_id),
                    "org": short_org(c.meta), "title": clean_title(c.meta.get("title")),
                    "vendor": vendor_label(e), "value": value_label(e),
                    "authority": None if text_unreadable(e) else (e.get("authority_cited") or None),
                    "sam_link": _sam_link(c),
                    "gist": ((gists or {}).get(c.notice_id) or "").strip() or None})
    return out


def all_notices(cands: list[Candidate], picks: list[dict], gists: dict | None = None) -> str:
    """'All new notices (N)': every candidate, one line each (``notice_rows``),
    picks marked with a star."""
    lines = ["## " + T["all_notices_heading"].format(n=len(cands)) + "\n"]
    for r in notice_rows(cands, picks, gists):
        bits = [r["org"], _trim(r["title"] or T["no_title"], TITLE_CHARS), r["vendor"], r["value"], r["authority"]]
        star = "\u2605 " if r["pick_rank"] else ""
        gist = _md_escape_line(r["gist"] or "")
        lines.append(f"- {star}" + " \u00b7 ".join(_md_escape_line(str(b)) for b in bits if b)
                     + f" \u00b7 [{T['sam_short']}]({r['sam_link']})" + (f"  \n  {gist}" if gist else ""))
    lines.append("")
    lines.append(NOTICES_NOTE)
    return "\n".join(lines) + "\n"


FIELDS_NOTE = T["fields_note"]
# The web archive only (site.py), which also shows gists from before they were checked. The email dropped this
# note on 2026-11-28, when every gist it prints started going through verify.check_gist.
GISTS_NOTE = T["gists_note"]
NOTICES_NOTE = f"*{FIELDS_NOTE}*"


def pick_view(p: dict, c: Candidate) -> dict:
    """One verified pick (verify.verify_picks) as display data: what the
    email shows for it and what the web archive stores (same reason as
    notice_rows)."""
    m = c.meta
    org = m.get("sub_tier") or m.get("agency") or ""
    if m.get("sub_tier") and m.get("agency") and m["agency"] != m["sub_tier"]:
        org = f"{m['sub_tier']} ({m['agency']})"
    # the documents the quotes came from first, then the rest in order
    qrids = [pg["resource_id"] for q in p["quotes"] for pg in q.get("pages") or []]
    docs = sorted(c.links, key=lambda d: (0 if d["resource_id"] in qrids else 1))
    return {"rank": p["rank"], "notice_id": c.notice_id, "headline": p["headline"], "why": p["why"],
            "org": org, "vendor": p.get("vendor"), "value": p.get("value"), "authority": p.get("authority"),
            "posted_date": str(m.get("posted_date") or "")[:10], "award_number": m.get("award_number"),
            "title": clean_title(m.get("title")), "sam_link": _sam_link(c),
            "quotes": [{"text": q["text"], "where": q["where"], "added_by_code": bool(q.get("added_by_code"))}
                       for q in p["quotes"]],
            "documents": [{"filename": d["filename"], "url": d["url"]} for d in docs[:MAX_DOC_LINKS]],
            "more_documents": max(0, len(docs) - MAX_DOC_LINKS)}


FIGURE_SOURCE_NOTE = T["figure_source"]


def body(picks: list[dict], cands: dict[str, Candidate], n_reviewed: int, window: dict,
         all_cands: list[Candidate] | None = None, gists: dict | None = None) -> str:
    listing = ("\n" + all_notices(all_cands, picks, gists)) if all_cands else ""
    if not picks:
        return (T["nothing_today"].format(n=n_reviewed, notices=notices(n_reviewed))
                + f"{collected_line(window)}\n" + listing + "\n" + footer() + "\n")
    out = []
    for p in picks:
        v = pick_view(p, cands[p["notice_id"]])
        line = " · ".join(x for x in (v["org"], v["vendor"], v["value"], v["authority"]) if x)
        out.append(f"## {v['rank']}. {_md_escape_line(v['headline'])}\n")
        out.append(f"**{_md_escape_line(line)}**  ")
        bits = [T["posted"].format(date=v['posted_date'])]
        if v["award_number"]:
            bits.append(T["award"].format(number=v['award_number']))
        bits.append(f"“{_md_escape_line(v['title'])}”")
        out.append("*" + ", ".join(bits) + "*\n")
        out.append(v["why"] + "\n")
        for q in v["quotes"]:
            src = FIGURE_SOURCE_NOTE if q["added_by_code"] else ""
            out.append(f"> “{_md_escape_line(q['text'])}”  \n> — {q['where']}{src}\n")
        links = [f"[{T['sam_notice']}]({v['sam_link']})"]
        for d in v["documents"]:
            links.append(f"[{_md_escape_line(d['filename'])}]({d['url']})")
        if v["more_documents"]:
            links.append(T["more_documents"].format(n=v['more_documents']))
        out.append(" · ".join(links) + "\n")
    return "\n".join(out) + "\n" + reviewed_line(n_reviewed, window) + "\n" + listing + "\n" + footer() + "\n"
