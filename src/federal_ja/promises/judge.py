"""Several Haiku calls per new notice, then checks in code and a vote.

One call is not enough: asked ten times (2026-12-22), the model called two wrong pairs a broken promise 3 and 1
times, and missed two real ones 2 and 1 times. So every notice gets FIRST_VOTES calls; if none of them finds
anything it is done, otherwise it gets VOTES in all, and a finding needs NEEDED votes for the same kind.

Each answer is checked on its own before it counts as a vote.

Kept only when the model says the work is the same and the earlier commitment is firm, AND both quotes are found
word for word in their own documents (analysis.text.locate_quote), AND the earlier quote is about competing and is not
boilerplate (match.find_pairs counts how many documents carry a sentence). kind: "reversal" when the new notice mentions no coming competition, "slipped" when it says
one is still coming, in a sentence that is also found word for word in it.
"""

from __future__ import annotations

import re
from collections import Counter
from importlib.resources import files

from ..analysis import llm
from ..analysis.text import Document, Page, clean_quote, locate_quote
from .find import PAGE_MARK, promise_sentences, sentence_key
from .match import Item, Pair

MODEL = "claude-haiku-5-5"
EFFORT = "medium"
MAX_TOKENS = 6000
NEW_CHARS = 14_000
EARLIER_CHARS = 9_000
PROMPT = files(__package__).joinpath("prompt.md").read_text(encoding="utf-8")
VERSION = "2026-12-22.promises8"
FIRST_VOTES = 3
VOTES = 9
NEEDED = 6
MIN_NEW_CHARS = 800      # a "reversal" says the new notice mentions no competition: it must have text to read
_COMPETE_CUE = re.compile(r"compet|solicit|sole[\s-]?source dep|request for information|industry day", re.I)

# Two checks added after reading every reversal of the Nov 22 - Dec 21, 2026 run against both documents: 2 of 3 were
# wrong, with 7 and 8 of 9 votes. One earlier document went on "There is no guarantee this requirement will be
# competed"; one new notice said another company's order was paused by a protest, so the competition had been held.
_HEDGE = re.compile(r"no guarantee|not (?:be )?guaranteed|cannot guarantee|will strive|does not (?:commit|obligate)", re.I)
_HEDGE_CHARS = 400       # looked at on each side of the earlier quote
_HELD = re.compile(r"\bprotest(?:s|ed)?\b|source selection|\bre-?compet|unsuccessful offeror", re.I)

# Added after reading the 12 "slipped" findings of the same run: 2 were wrong, both an amendment raising the ceiling of
# the bridge the earlier document justified, with the same dates. Nothing had slipped.
_MONTHS = "January February March April May June July August September October November December".split()
_DAY = rf"(?:\d{{1,2}} (?:{'|'.join(_MONTHS)}),? 20\d\d|(?:{'|'.join(_MONTHS)}) \d{{1,2}},? 20\d\d|\d{{1,2}}/\d{{1,2}}/20\d\d)"
_PERIOD = re.compile(rf"({_DAY})\s*(?:-|–|—|to|through|until)\s*({_DAY})", re.I)

_S = {"type": "string"}
_ONE = {"earlier_id": _S, "same_work": {"type": "string", "enum": ["yes", "no", "unclear", "repost"]},
        "commitment": {"type": "string", "enum": ["firm", "conditional", "none"]},
        "now": {"type": "string", "enum": ["no_competition_coming", "competition_still_coming", "competing", "unclear"]},
        "earlier_quote": _S, "new_quote": _S, "later_quote": _S, "what_work": _S, "vendor": _S}
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["results"], "properties": {"results": {
    "type": "array", "items": {"type": "object", "additionalProperties": False, "required": list(_ONE),
                               "properties": _ONE}}}}
_LATER = re.compile(r"compet|solicitation|bridge|extension|extend|follow-on|sole|only one|period of performance", re.I)


def document(it: Item) -> Document:
    """The item's text as pages, so a quote's page number can be given."""
    parts = PAGE_MARK.split(it.text)
    d = Document(it.notice_id, {}, [])
    if parts[0].strip():
        d.pages.append(Page("0", "", None, "native", parts[0]))
    part = 0
    for n, t in zip(parts[1::2], parts[2::2]):
        part += int(n) == 1
        d.pages.append(Page(str(part), "", int(n), "native", t))
    return d


def excerpt(text: str, cap: int, must: list[str] = ()) -> str:
    """The opening, then the sentences in ``must`` and others about competition with their neighbours, in order."""
    t = re.sub(r"\s+", " ", PAGE_MARK.sub(" ", text)).strip()
    if len(t) <= cap:
        return t
    head = t[: cap // 2].rsplit(" ", 1)[0]
    sents = re.split(r"(?<=[.;?!])\s+", t[len(head):])
    want: dict[int, None] = {}
    marked = [i for i, s in enumerate(sents) if any(m in s or s in m for m in must)]
    for i in marked + [i for i, s in enumerate(sents) if _LATER.search(s)]:
        for j in (i - 1, i, i + 1):
            if 0 <= j < len(sents):
                want[j] = None
    used, keep = len(head), set()
    for j in want:
        if used + len(sents[j]) > cap:
            continue
        keep.add(j)
        used += len(sents[j]) + 1
    out, prev = [head], -1
    for j in sorted(keep):
        if j != prev + 1:
            out.append("[...]")
        out.append(sents[j])
        prev = j
    return " ".join(out)


def prompt_for(new: Item, pairs: list[Pair]) -> tuple[str, str]:
    lines = [f"## NEW notice\nPosted {new.posted} · {new.agency} · {new.meta.get('type')}\nTitle: {new.title}\n"
             f"{excerpt(new.text, NEW_CHARS)}"]
    for p in pairs:
        e = p.earlier
        said = "\n".join(f"- {s}" for s in e.promises[:8])
        lines.append(f"## EARLIER document, earlier_id={e.notice_id}\nPosted {e.posted} · {e.agency} · "
                     f"{e.meta.get('type')} · vendor: {e.vendor or 'not known'}\nTitle: {e.title}\n"
                     f"Sentences that may be the commitment:\n{said}\n\nText:\n{excerpt(e.text, EARLIER_CHARS, e.promises)}")
    return PROMPT + "\n\n", "\n\n".join(lines)


def estimate_usd(prompts: list[tuple[str, str]], out_tokens: int = 2600) -> float:
    return sum(llm.cost_usd(MODEL, int(len(a + b) / 3.2), out_tokens) or 0 for a, b in prompts)


def hedged(quote: str, text: str) -> bool:
    """Whether the text around the quoted commitment takes it back."""
    t, q = (re.sub(r"\s+", " ", PAGE_MARK.sub(" ", x)).strip() for x in (text, quote))
    i = t.find(q)
    around = t[max(0, i - _HEDGE_CHARS): i + len(q) + _HEDGE_CHARS] if i >= 0 else q
    return bool(_HEDGE.search(around))


def _date(s: str) -> str:
    """A date as YYYY-MM-DD, from "1 September 2026", "September 1, 2026" or "9/1/2026"."""
    if "/" in s:
        m, d, y = s.split("/")
        return f"{y}-{int(m):02d}-{int(d):02d}"
    a, b, y = re.sub(r",", " ", s).split()
    d, name = (a, b) if a.isdigit() else (b, a)
    return f"{y}-{_MONTHS.index(name.capitalize()) + 1:02d}-{int(d):02d}"


def same_period(new: str, earlier: str) -> bool:
    """Whether the new notice covers a period the earlier document already covered, and none that ends later.
    False when either gives no period: the model's reading then stands."""
    n, e = ({(_date(a), _date(b)) for a, b in _PERIOD.findall(re.sub(r"\s+", " ", PAGE_MARK.sub(" ", t)))} for t in (new, earlier))
    return bool(n & e) and max(b for _, b in n) <= max(b for _, b in e)


_JA_NUMBER = re.compile(r"J&A\s*(?:No|Number)\.?\s*:?\s*([A-Z0-9][\w-]*\d[\w-]*)", re.I)


def same_ja_number(new: str, earlier: str) -> bool:
    """Whether both documents carry the same J&A number: one justification, posted twice."""
    n, e = ({m.upper() for m in _JA_NUMBER.findall(t)} for t in (new, earlier))
    return bool(n & e)


def check(new: Item, pairs: list[Pair], answer: dict, boilerplate: frozenset = frozenset()) -> tuple[list[dict], list[dict]]:
    """(kept findings, everything else with the reason it was left out)."""
    by_id = {p.earlier.notice_id: p for p in pairs}
    kept, dropped, seen = [], [], set()
    nd = document(new)
    for r in answer.get("results") or []:
        p = by_id.get(r.get("earlier_id"))
        if p is None or p.earlier.notice_id in seen:
            continue
        seen.add(p.earlier.notice_id)
        why = None
        ed = document(p.earlier)
        eq, nq = locate_quote(r["earlier_quote"], ed), locate_quote(r["new_quote"], nd)
        if r["same_work"] != "yes":
            why = f"same_work: {r['same_work']}"
        elif same_period(new.text, p.earlier.text):
            why = "same period as the earlier document: an amendment or a repost"
        elif same_ja_number(new.text, p.earlier.text):
            why = "same J&A number as the earlier document: a repost"
        elif r["commitment"] != "firm":
            why = f"commitment: {r['commitment']}"
        elif r["now"] not in ("no_competition_coming", "competition_still_coming"):
            why = f"now: {r['now']}"
        elif not eq.verified:
            why = "earlier quote not in its document"
        elif not nq.verified:
            why = "new quote not in the notice"
        elif r["now"] == "competition_still_coming" and not (
                _COMPETE_CUE.search(r["later_quote"]) and locate_quote(r["later_quote"], nd).verified):
            why = "no sentence in the new notice says a competition is still coming"
        elif not _COMPETE_CUE.search(r["earlier_quote"]):
            why = "earlier quote is not about competing"
        elif hedged(r["earlier_quote"], p.earlier.text):
            why = "the earlier document hedges the commitment"
        elif r["now"] == "no_competition_coming" and _HELD.search(new.text):
            why = "new notice mentions a protest, source selection or recompete: read it"
        elif sentence_key(r["earlier_quote"]) in boilerplate:
            why = "boilerplate: the same sentence is in many documents"
        elif r["now"] == "no_competition_coming" and len(new.text) < MIN_NEW_CHARS:
            why = "new notice has too little text to say no competition is mentioned"
        row = {"notice_id": new.notice_id, "earlier_id": p.earlier.notice_id, "how": p.how, "shared": p.shared,
               "score": round(p.score, 3), **{k: clean_quote(r[k]) if "quote" in k else r[k] for k in _ONE if k != "earlier_id"},
               "earlier_page": (eq.pages or [{}])[0].get("page_number"), "new_page": (nq.pages or [{}])[0].get("page_number")}
        if why:
            dropped.append({**row, "why": why})
        else:
            # the model can miss a sentence: any statement about future competition in the new notice makes it "slipped"
            still = [s for s in promise_sentences(new.text) if sentence_key(s) not in boilerplate]
            kept.append({**row, "kind": "slipped" if still or r["now"] != "no_competition_coming" else "reversal",
                         "new_statement": clean_quote(r["later_quote"]) if r["now"] != "no_competition_coming" else still[0] if still else ""})
    for i in by_id.keys() - seen:
        dropped.append({"notice_id": new.notice_id, "earlier_id": i, "why": "no answer from the model"})
    return kept, dropped


def tally(checked: list[tuple[list[dict], list[dict]]]) -> tuple[list[dict], list[dict]]:
    """(kept, dropped) for one new notice from the ``check`` result of each call. A pair is kept when NEEDED calls
    gave the same kind; the quotes shown are the ones most of those calls gave. Everything else is dropped with its
    votes, so a near miss can be read."""
    votes: dict[str, list[dict]] = {}
    against: dict[str, list[dict]] = {}
    for kept, dropped in checked:
        for r in kept:
            votes.setdefault(r["earlier_id"], []).append(r)
        for r in dropped:
            against.setdefault(r["earlier_id"], []).append(r)
    out_kept, out_dropped = [], []
    for eid in dict.fromkeys([*votes, *against]):
        yes, no = votes.get(eid, []), against.get(eid, [])
        kinds = Counter(r["kind"] for r in yes)
        count = {**kinds, "no": len(no), "calls": len(checked)}
        kind, n = kinds.most_common(1)[0] if kinds else (None, 0)
        if n >= NEEDED:
            rows = [r for r in yes if r["kind"] == kind]
            quotes = Counter((r["earlier_quote"], r["new_quote"]) for r in rows).most_common(1)[0][0]
            out_kept.append({**next(r for r in rows if (r["earlier_quote"], r["new_quote"]) == quotes), "votes": count})
        elif yes:
            out_dropped.append({**yes[0], "votes": count, "why": f"votes: {n} of {len(checked)} for {kind}, {NEEDED} needed"})
        else:
            why = Counter(r["why"] for r in no).most_common(1)[0][0]
            out_dropped.append({**next(r for r in no if r["why"] == why), "votes": count})
    return out_kept, out_dropped


def group(kept: list[dict]) -> list[dict]:
    """One finding per new notice: the oldest statement is quoted and the other earlier documents are listed."""
    by: dict[str, list[dict]] = {}
    for r in kept:
        by.setdefault(r["notice_id"], []).append(r)
    out = []
    for rows in by.values():
        rows.sort(key=lambda r: r["earlier_posted"])
        kind = "reversal" if all(r["kind"] == "reversal" for r in rows) else "slipped"
        out.append({**rows[0], "kind": kind, "also_earlier": [
            {"notice_id": r["earlier_id"], "posted": r["earlier_posted"], "link": r["earlier_link"]} for r in rows[1:]]})
    return sorted(out, key=lambda r: (r["kind"] != "reversal", r["earlier_posted"]))
