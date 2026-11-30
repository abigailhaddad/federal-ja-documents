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
# Subjects averaged ~100 characters (max 142) through Nov 28, 2026; most inboxes show 60-70 on a phone.
SUBJECT_MAX_CHARS = 70


def day_label(d: datetime) -> str:
    d = d.astimezone(ET)
    return f"{d:%b} {d.day}"


# Words a shortened subject should not end on ("... under unusual and…" reads as broken).
_DANGLING = frozenset({"a", "an", "and", "or", "of", "the", "for", "on", "in", "to", "at", "by", "with", "under",
                       "after", "from", "as", "its", "their", "while", "amid", "up"})


def _shorten(s: str, n: int) -> str:
    """s cut at a word boundary to at most n characters, ending in an ellipsis, without a dangling small word or
    punctuation at the cut."""
    s = " ".join(s.split())
    if len(s) <= n:
        return s
    words = s[:n].rsplit(" ", 1)[0].split()
    while words and (words[-1].lower().strip(",;:") in _DANGLING or words[-1] in {"—", "-", "–"}):
        words.pop()
    return " ".join(words).rstrip(",;:—–-") + "\u2026"


def subject_room() -> int:
    """Characters left for the model-written part once the brand prefix is in place."""
    return SUBJECT_MAX_CHARS - len(T["subject"].format(prefix=PREFIX, day="", top=""))


def subject_prefix() -> str:
    """The subject up to the model-written part ('WOAH! J&As: ')."""
    return T["subject"].format(prefix=PREFIX, day="", top="")


def subject(picks: list[dict], when: datetime, written: str | None = None) -> str:
    """'WOAH! J&As: <short subject>' (2026-11-29 draft: no date, since the email's own date shows it). ``written``
    is the model's short subject for the top pick, already checked (verify.choose_subject); without one, the top
    pick's headline shortened at a word so the subject stays under SUBJECT_MAX_CHARS."""
    top = picks[0]["headline"].rstrip(".") if picks else T["subject_nothing"]
    if picks and written and len(written) <= subject_room():
        top = written
    full = T["subject"].format(prefix=PREFIX, day=day_label(when), top=top)
    return _shorten(full, SUBJECT_MAX_CHARS)


def _md_escape_line(s: str) -> str:
    # Keep a stray "#" / ">" / "-" at a line start from turning into markup.
    return s.replace("\n", " ").strip()


def _fmt_et(iso: str | None) -> str:
    if not iso:
        return "?"
    d = datetime.fromisoformat(iso).astimezone(ET)
    return f"{d:%b} {d.day}, {d:%H:%M} ET"


def lead(n_reviewed: int) -> str:
    """The email's opening line: plain, one number (house rule, 2026-11-28). The window it covers, with its
    dates, is the as-of line above the list (collected_line)."""
    return T["lead"].format(n=n_reviewed, notices=notices(n_reviewed))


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


# The product/service code SAM.gov puts in front of many titles ("6515--", "Q201--", "J--", "AN41-- "): a
# classification code, not part of the name, so it is not shown (2026-11-30). A single hyphen ("F-15 ...") is kept.
_PSC_PREFIX = re.compile(r"^\s*[A-Z0-9]{1,4}\s?--\s*")


def clean_title(s: str | None) -> str:
    """The title as shown: Windows-1252 dashes and quotes mapped, and a leading product/service code dropped
    ("6515--GE AIRSTRIP CERNER EHRM UPGRADE" -> "GE AIRSTRIP CERNER EHRM UPGRADE")."""
    t = (s or "").translate(_C1)
    return _PSC_PREFIX.sub("", t, count=1) or t


def posted_label(v) -> str:
    """A posted date ('2026-11-28' or '2026-11-28 10:00:00') as 'Nov 28' (2026-11-30; it was shown as ISO). Text that
    does not parse is shown as it is."""
    v = str(v or "").strip()
    try:
        d = datetime.fromisoformat(v[:10])
    except ValueError:
        return v
    return f"{d:%b} {d.day}"


def _sam_link(c: Candidate) -> str:
    return c.meta.get("sam_link") or f"https://sam.gov/opp/{c.notice_id}/view"


def short_id(m: dict) -> str | None:
    """The notice's short ID for link text (house rule: a short ID, never a whole title): the solicitation
    number, which SAM.gov's page shows as the "Notice ID", else the award number. Some offices type it in
    parentheses ("(36C244-27-AP-0361)"); those are dropped."""
    for k in ("solicitation_number", "award_number"):
        v = (m.get(k) or "").strip().strip("()").strip()
        if v:
            return v
    return None


def due_date(v) -> str | None:
    """SAM's ResponseDeadLine ('2026-12-02T12:00:00-05:00') as 'Dec 2, 2026': the date as the office wrote it,
    in its own time zone. None when there is none or it does not parse."""
    v = str(v or "").strip()
    try:
        d = datetime.fromisoformat(v[:10])
    except ValueError:
        return None
    return f"{d:%b} {d.day}, {d.year}"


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
                    "sam_link": _sam_link(c), "short_id": short_id(c.meta),
                    "response_deadline": c.meta.get("response_deadline") or None,
                    "gist": ((gists or {}).get(c.notice_id) or "").strip() or None})
    return out


def notice_line(r: dict) -> str:
    """One list entry (house rule, 2026-11-28): the linked short ID, then agency, title, vendor, value and
    authority as plain text, the response deadline where SAM gives one (notices of intent), and the checked
    one-line summary under it."""
    ref = _md_escape_line(r.get("short_id") or T["sam_short"])
    due = due_date(r.get("response_deadline"))
    bits = [r["org"], _trim(r["title"] or T["no_title"], TITLE_CHARS), r["vendor"], r["value"], r["authority"],
            T["responses_due"].format(date=due) if due else None]
    gist = _md_escape_line(r.get("gist") or "")
    return (f"- [{ref}]({r['sam_link']}) " + " \u00b7 ".join(_md_escape_line(str(b)) for b in bits if b)
            + (f"  \n  {gist}" if gist else ""))


def notice_list(rows: list[dict], *, after_picks: bool) -> str:
    """The list in the email: every notice not written up above, once each (a pick is not repeated; house
    rule). The heading has no count. The web archive shows every row, picks starred (site.py)."""
    shown = [r for r in rows if not r.get("pick_rank")]
    if not shown:
        return ""
    lines = ["## " + (T["email_rest_heading"] if after_picks else T["email_all_heading"]) + "\n"]
    lines += [notice_line(r) for r in shown]
    lines += ["", NOTICES_NOTE]
    return "\n".join(lines) + "\n"


def all_notices(cands: list[Candidate], picks: list[dict], gists: dict | None = None) -> str:
    """The email's list for these candidates (``notice_rows`` then ``notice_list``)."""
    return notice_list(notice_rows(cands, picks, gists), after_picks=bool(picks))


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
            "short_id": short_id(m), "response_deadline": m.get("response_deadline") or None,
            "title": clean_title(m.get("title")), "sam_link": _sam_link(c),
            "quotes": [{"text": q["text"], "where": q["where"], "added_by_code": bool(q.get("added_by_code"))}
                       for q in p["quotes"]],
            "documents": [{"filename": d["filename"], "url": d["url"]} for d in docs[:MAX_DOC_LINKS]],
            "more_documents": max(0, len(docs) - MAX_DOC_LINKS)}


FIGURE_SOURCE_NOTE = T["figure_source"]


def issue_url(date_et: str) -> str:
    """The web archive's page for the email sent on that Eastern-time date (archive.choose_name, site.issue_slug)."""
    return f"{SITE_URL}/issues/{date_et}"


def pick_block(v: dict) -> list[str]:
    """One pick in the email: headline, the facts line, posted/award/title, the why, the links. The quotes are on
    the web archive only (house rule: no quotes in the email)."""
    line = " · ".join(x for x in (v["org"], v["vendor"], v["value"], v["authority"]) if x)
    bits = [T["posted"].format(date=posted_label(v['posted_date']))]
    if v["award_number"]:
        bits.append(T["award"].format(number=v['award_number']))
    due = due_date(v.get("response_deadline"))
    if due:
        bits.append(T["responses_due"].format(date=due))
    bits.append(_md_escape_line(v['title']))
    docs = v["documents"]
    links = [f"[{T['sam_notice']}]({v['sam_link']})"]
    links += [f"[{T['document'] if len(docs) == 1 else T['document_n'].format(n=i)}]({d['url']})"
              for i, d in enumerate(docs, 1)]
    if v["more_documents"]:
        links.append(T["more_documents"].format(n=v['more_documents']))
    return [f"### {_md_escape_line(v['headline'])}\n", f"**{_md_escape_line(line)}**  ",
            "*" + ", ".join(bits) + "*\n", v["why"] + "\n", " · ".join(links) + "\n"]


def body_from_views(views: list[dict], rows: list[dict] | None, n_reviewed: int, window: dict,
                    url: str | None = None) -> str:
    """The email from display data: pick views (pick_view) and notice rows (notice_rows), as the archive stores
    them, so a sent day can be re-rendered without the model."""
    rows = rows or []
    if not views:
        listing = notice_list(rows, after_picks=False)
        return (T["nothing_today"].format(n=n_reviewed, notices=notices(n_reviewed)).strip() + "\n\n"
                + collected_line(window) + "\n\n" + listing + ("\n" if listing else "") + footer() + "\n")
    out = [lead(n_reviewed) + "\n", f"## {T['top_heading']}\n"]
    for i, v in enumerate(views):
        if i == 1:
            out.append(f"## {T['also_heading']}\n")
        out += pick_block(v)
    if url:
        out.append(T["quotes_on_web"].format(url=url) + "\n")
    out.append(collected_line(window) + "\n")
    listing = notice_list(rows, after_picks=True)
    return "\n".join(out) + ("\n" + listing if listing else "") + "\n" + footer() + "\n"


def body(picks: list[dict], cands: dict[str, Candidate], n_reviewed: int, window: dict,
         all_cands: list[Candidate] | None = None, gists: dict | None = None, date_et: str | None = None) -> str:
    views = [pick_view(p, cands[p["notice_id"]]) for p in picks]
    rows = notice_rows(all_cands, picks, gists) if all_cands else []
    return body_from_views(views, rows, n_reviewed, window, issue_url(date_et) if date_et else None)
