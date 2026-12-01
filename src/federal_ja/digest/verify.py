"""Checks on the model's picks. The code, not the model, decides what is sent.

* QUOTES: every quote must be found in the notice's own text (its document
  pages, or its SAM.gov description) by the analysis package's
  ``locate_quote``: exact, or after ``normalize`` (curly quotes and dashes
  straightened, ligature glyphs expanded, whitespace runs collapsed, line-wrap
  hyphens joined), or differing only in case; failing that, against the text
  with words split across a line break rejoined ("reduc-/tion" ->
  "reduction"), which normalize() leaves as "reduc-tion". At least ``MIN_QUOTE_WORDS``
  (5) words and no ellipsis. A failed quote is dropped; a pick with no quote
  left is dropped. The page shown is where the CODE found the quote, not
  what the model said.
* DOLLAR FIGURES in the headline and the "why" must match an amount in one
  of the pick's verified quotes, or the extraction's quote-checked
  ``estimated_value_usd``: the same amount, or that amount rounded or
  truncated at the precision written (for $1,229,179,038.02, "$1.2B",
  "$1.23 billion" and "$1,229,179,038" pass; "$1.3B" and "$1.5B" do not).
  Sums, conversions and other arithmetic never pass. For an amount of $1
  million or more the figure must also be written the way the email writes
  amounts (money.py: "$316 million" for $315,700,000, not "$315.7 million";
  figure_problem); round_figures first rewrites a figure that matches but is
  written at another precision, so nothing is dropped for precision alone
  (2026-12-01). When the model wrote a
  figure but did not quote its source, the code looks for a sentence of the
  document containing a matching amount (not approval-threshold language)
  and adds it as a quote, so the figure is shown with its source.
* OTHER NUMBERS in the headline and "why" must appear in the notice's text
  or metadata as a whole number ("89" is not found inside "1989"). Number
  words and ordinals count as numbers: "one".."twenty", "first".."twentieth",
  the tens ("thirty", "fortieth"), "dozen", and hyphenated ones such as
  "Eighty-nine" or "twenty-first" are turned into digits first, in the
  model's text and in the notice's (2026-11-28).
* A "why" sentence that fails a check is removed; a headline that fails, or a
  "why" with no sentence left, drops the pick.
* GISTS (the one-line summary under each notice in the list, written by the
  screen model; 2026-11-28, the same kind of check as federal-register's
  "what it does" sentence, fr_ai/classify.py check_pick): at most
  ``GIST_MAX_WORDS`` (25) words; dollar figures and other numbers checked as
  above, against every amount in the notice's text; every capitalized word or
  acronym after the first word (the names it asserts) must appear in the
  notice's text, metadata or attachment file names (or be one of the
  ``ABBREV`` acronyms whose long form appears); none of the ``GIST_BANNED`` phrases. A gist that
  fails is left out; the notice's line stays.
* SUBJECT (2026-11-29): the model's short subject for the top kept pick must
  fit the room left after the brand prefix and pass the headline's number
  checks plus the gist's names check and banned phrases (``check_subject``);
  ``choose_subject`` takes the first option that does, else the email falls
  back to the headline shortened at a word.
* Vendor, value and authority for the summary line: the extraction's
  quote-checked fields first; the model's own only if found in the text (the
  value only if it is an amount in a verified quote).
"""

from __future__ import annotations

import re
from functools import lru_cache

from ..analysis.extract import amounts_in, looks_like_tier, name_in, value_in_quote
from ..analysis.text import MIN_QUOTE_WORDS, Document, Page, clean_quote, display_quote, locate_quote, normalize
from . import money
from .candidates import (DESCRIPTION_PAGE, Candidate, sam_authority_label, text_unreadable, value_label,
                         vendor_label)
from .text import T

MAX_PICKS = 5
MAX_QUOTES = 2

_MULT = {"thousand": 1e3, "k": 1e3, "million": 1e6, "m": 1e6, "mm": 1e6, "mil": 1e6,
         "billion": 1e9, "b": 1e9, "bn": 1e9, "trillion": 1e12, "t": 1e12}
# "$28.95 billion", "$29B", "$1,234,567", "20 billion", "$750M"
_PROSE_AMOUNT = re.compile(
    r"\$\s?(?P<n1>\d[\d,]*(?:\.\d+)?)(?:\s*(?P<m1>thousand|million|billion|trillion|mil|bn|mm|k|m|b|t)\b)?"
    r"|\b(?P<n2>\d[\d,]*(?:\.\d+)?)\s*(?P<m2>thousand|million|billion|trillion)\b", re.I)
_NUMBER = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?(?![\w])")
# any run of digits in the notice's text, so "FY2026" holds 2026 and "6.302-2" holds 6.302 and 2
_ANY_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
_ONES = ["one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
         "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"]
_ONES_TH = ["first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth",
            "eleventh", "twelfth", "thirteenth", "fourteenth", "fifteenth", "sixteenth", "seventeenth",
            "eighteenth", "nineteenth"]
_TENS = ["twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
_TENS_TH = ["twentieth", "thirtieth", "fortieth", "fiftieth", "sixtieth", "seventieth", "eightieth", "ninetieth"]
_WORD_VALUE = {**{w: i + 1 for i, w in enumerate(_ONES)}, **{w: i + 1 for i, w in enumerate(_ONES_TH)},
               **{w: 20 + 10 * i for i, w in enumerate(_TENS)}, **{w: 20 + 10 * i for i, w in enumerate(_TENS_TH)},
               "dozen": 12}
_UNITS = "|".join(sorted(_ONES[:9] + _ONES_TH[:9], key=len, reverse=True))
_NUMBER_WORD = re.compile(rf"\b(?:(?P<tens>{'|'.join(_TENS)})-(?P<unit>{_UNITS})|"
                          rf"(?P<word>{'|'.join(sorted(_WORD_VALUE, key=len, reverse=True))}))\b", re.I)
_TRAILING_ENUM = re.compile(r"(?<=[.;:])\s+\(?(?:\d{1,2}|[a-zA-Z]|[ivxIVX]{1,4})[.)]$")
_SOURCE_SPLIT = re.compile(r"(?<=[.;])\s+(?=[A-Z(])")
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z\"'(\[])")


def prose_amounts(text: str) -> list[tuple[float, float, tuple[int, int]]]:
    """(value, unit of the last digit written, span) for each dollar figure in
    prose: "$28.95 billion" -> (28.95e9, 0.01e9), "$1,234,567" -> (1234567, 1)."""
    out = []
    for m in _PROSE_AMOUNT.finditer(text or ""):
        num = m.group("n1") or m.group("n2")
        mult_s = (m.group("m1") or m.group("m2") or "").lower()
        if m.group("n2") and not mult_s:
            continue
        try:
            v = float(num.replace(",", ""))
        except ValueError:
            continue
        decimals = len(num.split(".")[1]) if "." in num else 0
        mult = _MULT.get(mult_s, 1.0)
        unit = 10 ** (-decimals) * mult if mult_s else max(10 ** (-decimals), 1.0)
        out.append((v * mult, unit, m.span()))
    return out


def amount_supported(value: float, unit: float, sources: list[float]) -> bool:
    """A written figure matches a source amount when it is that amount
    rounded OR truncated at the precision written ("$1.2B" and "$1.23B" for
    $1,229,179,038; "$170M" and "$171M" for $170,829,743), or equal within
    the extraction checks' tolerance. Never a sum or a conversion."""
    return any(value - unit / 2 - 1e-6 <= s < value + unit or value_in_quote(value, f"${s:,.2f}")
               for s in sources)


def find_amount_passage(doc: Document, targets: list[tuple[float, float]]) -> str | None:
    """A sentence of the notice's own text containing an amount that EVERY
    written figure in ``targets`` ((value, unit) pairs) matches, skipping
    approval-threshold language, cut to at most 30 words starting just before the
    first matching amount when it is longer than 40. Used when the model wrote a figure without quoting where
    it comes from: the code then quotes the document itself, so the figure is
    shown with its source."""
    for p in doc.pages:
        for sent in _SOURCE_SPLIT.split(" ".join(p.text.split())):
            amts = amounts_in(sent)
            if not all(any(amount_supported(v, u, [a]) for a in amts) for v, u in targets):
                continue
            if any(looks_like_tier(a, sent) for a in amts if any(amount_supported(v, u, [a]) for v, u in targets)):
                continue
            words = sent.split()
            if len(words) > 40:
                v0, u0 = targets[0]
                hit = lambda ws: any(amount_supported(v0, u0, [a]) for a in amounts_in(" ".join(ws)))  # noqa: E731
                at = next((i for i in range(len(words)) if hit(words[i:i + 1])),
                          next((i for i in range(len(words)) if hit(words[i:i + 2])), 0))
                # a long "sentence" is usually a table: start just before the figure
                lo = max(0, at - 4)
                words = words[lo:lo + 30]
                while words and set(words[0]) <= set("|"):
                    words = words[1:]
            # the next paragraph's number or letter, which the sentence split leaves on the end ("... adequate
            # competition. 3.", Nov 30 dry run)
            q = _TRAILING_ENUM.sub("", " ".join(words))
            if len(q.split()) >= MIN_QUOTE_WORDS:
                return q
    return None


def number_word_value(m: re.Match) -> int:
    if m.group("word"):
        return _WORD_VALUE[m.group("word").lower()]
    return _WORD_VALUE[m.group("tens").lower()] + _WORD_VALUE[m.group("unit").lower()]


def _canon(tok: str) -> str:
    """'1,000' -> '1000', '05' -> '5', '2026.' -> '2026'."""
    tok = tok.rstrip(".,").replace(",", "")
    whole, dot, frac = tok.partition(".")
    return (whole.lstrip("0") or "0") + (dot + frac if frac else "")


@lru_cache(maxsize=8)
def haystack_numbers(haystack: str) -> frozenset[str]:
    """Every number in the notice's text, digits and number words alike."""
    nums = {_canon(n) for n in _ANY_NUMBER.findall(haystack)}
    nums |= {str(number_word_value(m)) for m in _NUMBER_WORD.finditer(haystack)}
    return frozenset(nums)


def _numbers_ok(text: str, spans: list[tuple[int, int]], haystack: str) -> list[str]:
    """Numbers (digits, number words, ordinals) outside dollar figures that are NOT in the notice's text."""
    have = haystack_numbers(haystack)
    bad = []
    for m in _NUMBER.finditer(text):
        if any(a <= m.start() < b for a, b in spans):
            continue
        tok = m.group().rstrip(".,")
        if tok and _canon(tok) not in have:
            bad.append(tok)
    for m in _NUMBER_WORD.finditer(text):
        if str(number_word_value(m)) not in have:
            bad.append(m.group())
    return bad


# How a figure is written: "million"/"billion" in words, or "M"/"B" letters (money.money's styles)
_WORD_UNITS = {"million": "M", "billion": "B"}
_LETTER_UNITS = {"m": "M", "mm": "M", "mil": "M", "b": "B", "bn": "B"}


def _in_quotation(text: str, pos: int) -> bool:
    """True when ``pos`` is inside quotation marks in the model's text (a figure quoted from the document)."""
    before = text[:pos]
    return before.count('"') % 2 == 1 or before.rfind("\u201c") > before.rfind("\u201d")


def figure_problem(text: str, value: float, unit: float, span: tuple[int, int], sources: list[float]) -> str | None:
    """None when the dollar figure at ``span`` is fine, else the problem (2026-12-01, money.py):

    * it must match a source amount (amount_supported: that amount rounded or truncated at the precision written);
    * for a source amount of $1 million or more it must also be written as money.money writes that amount
      ("$136 million" or "$136M" for $135,600,000; "$29 billion" for $28,950,000,000), or, under $10 million,
      in full ("$4,723,000"). "$135.6 million", "$135,600,000", "$140 million" and "$28.95 billion" (for
      $28,950,000,000) fail. A figure inside quotation marks, or matching an amount under $1 million, needs only
      the first check."""
    written = text[span[0]:span[1]]
    cands = [s for s in sources if amount_supported(value, unit, [s])]
    if not cands:
        return f"unsupported dollar figure {written!r}"
    if any(abs(s) < money.MILLION for s in cands) or _in_quotation(text, span[0]):
        return None
    m = _PROSE_AMOUNT.match(text, span[0])
    num = (m.group("n1") or m.group("n2")).replace(",", "")
    mult = (m.group("m1") or m.group("m2") or "").lower()
    wrote = _WORD_UNITS.get(mult) or _LETTER_UNITS.get(mult)
    for s in cands:
        _, n, u = money.round_money_parts(s)
        if wrote == u and num == n:
            return None
        if not mult and u == "M" and float(n) < 10:
            return None   # under $10 million, written in full
    return (f"dollar figure {written!r} is not rounded the way the email writes amounts "
            f"(write {money.money(_closest(value, cands), _style(mult))!r})")


def _closest(value: float, cands: list[float]) -> float:
    return min(cands, key=lambda s: (abs(s - value), s))


def _style(mult: str) -> str:
    return "letters" if mult in _LETTER_UNITS else "words"


def round_figures(text: str, sources: list[float]) -> tuple[str, list[dict]]:
    """``text`` with each dollar figure that matches a source amount but is not written the way the email writes
    amounts (figure_problem) rewritten as money.money writes the closest matching amount, in the same style
    (2026-12-01): "$28.95 billion" -> "$29 billion" for $28,950,000,000, "$99,971,714" -> "$100 million",
    "$489.86M" -> "$490M". So a model that writes the old precision loses no pick, sentence or gist; a figure that
    matches no source amount is left alone and fails the check as before. Returns (text, [{from, to}])."""
    changes = []
    for v, unit, span in reversed(prose_amounts(text)):
        p = figure_problem(text, v, unit, span, sources)
        if not p or p.startswith("unsupported"):
            continue
        m = _PROSE_AMOUNT.match(text, span[0])
        mult = (m.group("m1") or m.group("m2") or "").lower()
        cands = [s for s in sources if amount_supported(v, unit, [s]) and abs(s) >= money.MILLION]
        new = money.money(_closest(v, cands), _style(mult))
        end = span[1]
        while text[end - 1] == ",":   # "to $948,000,000, for": the pattern takes the comma after the figure
            end -= 1
        old = text[span[0]:end]
        if not old.startswith("$"):
            new = new.replace("$", "", 1)
        text = text[:span[0]] + new + text[end:]
        changes.append({"from": old, "to": new})
    return text, changes[::-1]


def check_text(text: str, amount_sources: list[float], haystack: str) -> list[str]:
    """Problems with one piece of model-written text (empty list = fine)."""
    problems = []
    found = prose_amounts(text)
    for v, tol, span in found:
        p = figure_problem(text, v, tol, span, amount_sources)
        if p:
            problems.append(p)
    for tok in _numbers_ok(text, [s for *_, s in found], haystack):
        problems.append(f"number {tok!r} not in the notice")
    return problems


_LINE_WRAP_HYPHEN = re.compile(r"(?<=[a-z])-[ \t]*\r?\n\s*(?=[a-z])")


def _dehyphenated(doc: Document) -> Document:
    """The document with words split across a line break rejoined
    ("reduc-\ntion" -> "reduction"), for a second quote check: normalize()
    keeps such a hyphen ("reduc-tion"), so a model that copies the word whole
    would otherwise fail. Only lowercase-hyphen-newline-lowercase is joined, so
    real compounds at a line end ("cost-\nplus") can be lost; the first, strict
    check runs before this one."""
    return Document(doc.notice_id, doc.meta, [Page(p.resource_id, p.filename, p.page_number, p.text_source,
                                                   _LINE_WRAP_HYPHEN.sub("", p.text)) for p in doc.pages])


# A quote that stops mid-sentence (2026-11-30): on Nov 28 one ended "...reviews of competitive proposals," and
# on Nov 30 one ended "...a procurement action lead time of 381 days" before "plus the time to accomplish
# repairs." Such a quote is run on to the end of its sentence in the document, if that is at most
# QUOTE_RUN_ON_WORDS more words on the same page(s) with no redaction; otherwise its trailing comma, semicolon
# or colon is dropped and it ends in an ellipsis, so it does not read as a whole sentence.
QUOTE_RUN_ON_WORDS = 25
_QUOTE_DONE = re.compile(r"[.!?][\"'\u201d\u2019)\]]*$")
_RUN_ON = re.compile(r"[^.!?]*?[.!?](?:[\"'\u201d\u2019)\]]*)(?=\s|$)")


def finish_quote(text: str, pages_text: str) -> str:
    """``text`` (a verified quote) ending at the end of its sentence (see QUOTE_RUN_ON_WORDS). ``pages_text`` is the
    text of the page(s) the quote was found on. The added words are the document's own, after normalize()."""
    q = normalize(text)
    if not q or _QUOTE_DONE.search(q):
        return text
    hay = normalize(pages_text)
    at = hay.find(q)
    if at < 0:
        at = hay.casefold().find(q.casefold())
    if at >= 0:
        m = _RUN_ON.match(hay, at + len(q))
        more = m.group(0) if m else ""
        if m and len(more.split()) <= QUOTE_RUN_ON_WORDS and "REDACTED" not in more.upper():
            return clean_quote(text) + more
    return clean_quote(text).rstrip(",;:\u2014\u2013- ") + "\u2026"


def _page_label(cand: Candidate, pages: list[dict]) -> str:
    if not pages:
        return ""
    names = {}
    for p in cand.doc.pages:
        names.setdefault(p.resource_id, p.filename)
    first, last = pages[0], pages[-1]
    fn = names.get(first["resource_id"], T["document"])
    if fn == DESCRIPTION_PAGE:
        return DESCRIPTION_PAGE
    if first.get("page_number") is None:
        label = fn
    elif first is last or first["page_number"] == last.get("page_number"):
        label = T["page_one"].format(file=fn, page=first['page_number'])
    else:
        label = T["page_range"].format(file=fn, first=first['page_number'], last=last['page_number'])
    if any(p.get("text_source") == "transcription" for p in pages):
        label += T["machine_transcribed"]
    return label


def _amount_sources(quotes: list[dict], ext: dict) -> list[float]:
    src = [a for q in quotes for a in amounts_in(q["text"])]
    v = ext.get("estimated_value_usd")
    if isinstance(v, (int, float)) and v == v:
        src.append(float(v))
    return src



def _meta_text(c: Candidate) -> str:
    """The notice's SAM.gov metadata as text, with the form's justification authority as SAM describes it
    (candidates.sam_authority_label), so a gist may say "only one responsible source" from it."""
    return " ".join(str(c.meta.get(k) or "") for k in ("title", "award_number", "solicitation_number",
                                                       "posted_date", "agency", "sub_tier", "office")) + \
        " " + (sam_authority_label(c.meta) or "")


# A gist saying the notice gives no reason for not competing (2026-11-30). Rejected when the authority is known:
# SAM.gov's form field (sam_justification_authority) or the extraction's quote-checked authority_cited. The
# W912CH-27-D-A002 gist "Firm-fixed-price award for an M240 chute assembly to SAI Industries, with no competition
# reason stated in the notice." went out for a notice whose form says far1 (FAR 6.302-1, only one responsible source).
_REASON = r"(?:reason|rationale|justification|basis|authority|explanation)"
_STATED = r"(?:stated|given|cited|provided|specified|offered|identified|listed|explained)"
NO_REASON = re.compile(
    rf"\b(?:no|without(?: a| any)?)\s+(?:[\w-]+\s+){{0,2}}{_REASON}(?:\s+for\s+[\w-]+(?:\s+[\w-]+)?)?\s+"
    rf"(?:text\s+)?(?:is\s+|was\s+|being\s+)?{_STATED}\b"
    rf"|\b(?:gives|offers|states|provides|cites|lists|has)\s+no\s+(?:[\w-]+\s+){{0,2}}{_REASON}"
    rf"|\bno\s+{_STATED}\s+(?:[\w-]+\s+)?{_REASON}"
    rf"|\bwithout\s+(?:stating|giving|citing|providing|specifying|explaining)\s+(?:a\s+|any\s+|the\s+|why)"
    rf"|\b{_REASON}(?:\s+for\s+[\w-]+(?:\s+[\w-]+)?)?\s+(?:is\s+|was\s+)?(?:not|never)\s+{_STATED}"
    rf"|\b(?:does|did)\s+not\s+(?:state|say|explain|give)\s+why", re.I)


def authority_known(c: Candidate) -> bool:
    return bool(sam_authority_label(c.meta) or (c.extraction or {}).get("authority_cited"))


GIST_MAX_WORDS = 25
GIST_SHORTEN_TO = 16   # what a too-long gist's one retry is asked for (run.py): well under the limit
# Copied from federal-register's fr_ai/llm.py BANNED (2026-11-28): phrases about the model's own input, advice
# to the reader, and hype. Left out: "provided" ("services provided by" is a normal gist) and the pronouns.
# Added: the screen prompt's own "no adjectives like 'remarkable'" and the rank prompt's "shocking"/"scandalous".
GIST_BANNED = re.compile(
    r"\b(?:excerpt|candidate's text|the text (?:says|does)|the document (?:does not|doesn't)|not specified|"
    r"unclear|you should|readers should|worth (?:watching|reading)|keep an eye|stakeholders should|"
    r"groundbreaking|landmark|sweeping|game[- ]chang|crucial|pivotal|significant(?:ly)? (?:step|move)|"
    r"remarkable|whoa|woah|shocking|scandalous)\b", re.I)
# Names a gist may use without the notice spelling them out, and contracting acronyms that pass when the
# notice spells out what they stand for (federal-register's ABBREV, with this digest's own; 2026-11-28, from the
# acronyms the screen model used in the gists of the 34 sent digests).
ALLOWED_NAMES = {"U.S", "US", "United", "States"}   # names_in strips the last "." of "U.S." and splits words
ABBREV = {"IDIQ": "indefinite delivery", "OEM": "original equipment manufacturer", "J&A": "justification",
          "R&D": "research and development", "AFB": "air force base", "ICE": "immigration and customs enforcement"}
MONTH_NAMES = {"January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
               "November", "December"}


def names_in(sentence: str) -> list[str]:
    """Capitalized words and acronyms after the first word: the names a sentence asserts (federal-register's
    classify.names_in)."""
    words = re.findall(r"[A-Za-z][\w.&'-]*", sentence)
    out = []
    for w in words[1:]:
        w = w.rstrip(".'")
        if (w[:1].isupper() or any(ch.isdigit() for ch in w)) and w not in MONTH_NAMES and len(w) > 1:
            out.append(w.removesuffix("'s"))
    return out


def name_in_source(name: str, source: str) -> bool:
    """``source`` already casefolded. 'H200-class' passes when 'H200' is in the source."""
    if name in ALLOWED_NAMES or name.casefold() in source:
        return True
    if "-" in name:
        parts = [x for x in name.split("-") if x[:1].isupper() or any(ch.isdigit() for ch in x)]
        if parts and all(x.casefold() in source for x in parts):
            return True
    return name in ABBREV and ABBREV[name] in source


def gist_sources(c: Candidate) -> list[float]:
    """The amounts a gist's dollar figure may come from: every amount in the notice's text, and the extraction's."""
    return _amount_sources([{"text": c.doc.verification_text()}], c.extraction or {})


def round_gist(gist: str, c: Candidate) -> str:
    """The gist with its dollar figures written the way the email writes amounts (round_figures)."""
    return round_figures(gist, gist_sources(c))[0] if gist and prose_amounts(gist) else gist


def check_gist(gist: str, c: Candidate) -> list[str]:
    """Problems with one screen-model gist (empty list = fine)."""
    vt = c.doc.verification_text()
    # the attachments' file names count as the notice's own words here ("GSK Sole Source Justification.pdf")
    files = " ".join(sorted({p.filename for p in c.doc.pages if p.filename}))
    # and the text again with words split across a line break rejoined ("Resig-/nation"), as for quotes
    haystack = normalize(vt + " " + _meta_text(c) + " " + files + " " + _LINE_WRAP_HYPHEN.sub("", vt))
    sources = gist_sources(c) if prose_amounts(gist) else []
    problems = check_text(gist, sources, haystack)
    n = len(gist.split())
    if n > GIST_MAX_WORDS:
        problems.append(f"longer than {GIST_MAX_WORDS} words ({n})")
    nr = NO_REASON.search(gist)
    if nr and authority_known(c):
        problems.append(f"says no reason is stated, but the authority is known: {nr.group(0)!r}")
    return problems + _names_and_phrasing(gist, haystack)


def _names_and_phrasing(text: str, haystack: str) -> list[str]:
    """The gist check's names rule (every capitalized word after the first is in the notice) and banned phrases."""
    problems = []
    low = haystack.casefold()
    missing = [w for w in names_in(normalize(text)) if not name_in_source(w, low)]
    if missing:
        problems.append(f"names not in the notice: {missing}")
    b = GIST_BANNED.search(text)
    if b:
        problems.append(f"banned phrasing: {b.group(0)!r}")
    return problems


def check_subject(text: str, pick: dict, c: Candidate) -> list[str]:
    """Problems with a model-written subject for a kept pick (empty list = fine), 2026-11-29: the headline's checks
    (dollar figures against the pick's verified quotes and the extraction's checked value; other numbers, number
    words included, in the notice's text or metadata) plus the gist check's names rule and banned phrases."""
    vt = c.doc.verification_text()
    files = " ".join(sorted({p.filename for p in c.doc.pages if p.filename}))
    problems = check_text(text, _amount_sources(pick.get("quotes") or [], c.extraction or {}),
                          normalize(vt + " " + _meta_text(c)))
    name_hay = normalize(vt + " " + _meta_text(c) + " " + files + " " + _LINE_WRAP_HYPHEN.sub("", vt))
    return problems + _names_and_phrasing(text, name_hay)


def choose_subject(options: list, pick: dict, c: Candidate, max_chars: int) -> tuple[str | None, list[dict]]:
    """(the first option that is at most max_chars long and passes check_subject, or None; the options turned down
    with reasons). The model is asked for its options longest first."""
    turned_down = []
    for o in options or []:
        o = " ".join(str(o or "").split()).rstrip(".")
        if not o:
            continue
        o, _ = round_figures(o, _amount_sources(pick.get("quotes") or [], c.extraction or {}))
        problems = check_subject(o, pick, c)
        if len(o) > max_chars:
            problems.insert(0, f"longer than {max_chars} characters ({len(o)})")
        if not problems:
            return o, turned_down
        turned_down.append({"value": o, "reason": "; ".join(problems)})
    return None, turned_down


def verify_gists(gists: dict, cands: dict[str, Candidate]) -> tuple[dict, list[dict]]:
    """({notice_id: gist} for the gists that pass check_gist, dropped items with reasons)."""
    kept, dropped = {}, []
    for nid, g in gists.items():
        g = " ".join((g or "").split())
        if not g or nid not in cands:
            continue
        g = round_gist(g, cands[nid])
        problems = check_gist(g, cands[nid])
        if problems:
            dropped.append({"notice_id": nid, "what": "gist", "value": g, "reason": "; ".join(problems)})
        else:
            kept[nid] = g
    return kept, dropped


def only_too_long(problems: list[str]) -> bool:
    """True when a gist's only problem is its length: the one failure worth a second try (run.py)."""
    return bool(problems) and all(p.startswith("longer than ") for p in problems)


def retry_too_long(kept: dict, dropped: list[dict], cands: dict[str, Candidate], shorten) -> tuple[dict, list[dict]]:
    """Give gists dropped only for length one shorter try (shorten: {notice_id: gist} -> {notice_id: shorter}).
    A shorter gist that passes every check is kept; otherwise the item stays dropped, with the second try and its
    problems recorded."""
    long = {d["notice_id"]: d["value"] for d in dropped
            if d.get("what") == "gist" and only_too_long(d["reason"].split("; "))}
    if not long:
        return kept, dropped
    try:
        shorter = shorten(long)
    except Exception as exc:   # the retry is a nicety: a failed call leaves the line without a summary, as before
        from .model import CapError
        if isinstance(exc, CapError):   # ...but not the spend cap (2026-12-01): that fails the run, nothing sent
            raise
        return kept, [{**d, "retry": f"not tried: {type(exc).__name__}"} if d["notice_id"] in long else d
                      for d in dropped]
    kept, still = dict(kept), []
    for d in dropped:
        nid = d["notice_id"]
        if nid not in long:
            still.append(d)
            continue
        g = round_gist(shorter.get(nid) or "", cands[nid])
        problems = check_gist(g, cands[nid]) if g else ["no shorter version returned"]
        if problems:
            still.append({**d, "retry": g, "retry_reason": "; ".join(problems)})
        else:
            kept[nid] = g
    return kept, still


def verify_picks(raw: dict, cands: dict[str, Candidate]) -> tuple[list[dict], list[dict]]:
    """(kept picks, dropped items with reasons)."""
    kept, dropped = [], []
    seen = set()
    for i, p in enumerate((raw or {}).get("picks") or []):
        nid = (p.get("notice_id") or "").strip()
        if len(kept) >= MAX_PICKS:
            dropped.append({"notice_id": nid, "what": "pick", "reason": f"more than {MAX_PICKS} picks"})
            continue
        if nid not in cands or nid in seen:
            dropped.append({"notice_id": nid, "what": "pick", "reason": "unknown or repeated notice_id"})
            continue
        c = cands[nid]
        nd = c.doc.normalized()
        dehyph = _dehyphenated(c.doc)
        quotes = []
        for q in (p.get("quotes") or [])[:MAX_QUOTES]:
            m = locate_quote(q.get("text"), c.doc, nd, min_words=MIN_QUOTE_WORDS, ignore_case=True)
            if not m.verified:
                m = locate_quote(q.get("text"), dehyph, dehyph.normalized(), min_words=MIN_QUOTE_WORDS,
                                 ignore_case=True)
                if m.verified:
                    m.match = "dehyphenated"
            if not m.verified:
                dropped.append({"notice_id": nid, "what": "quote", "value": q.get("text"),
                                "reason": "not found in the notice text"})
                continue
            src = dehyph if m.match == "dehyphenated" else c.doc
            on = {(pg["resource_id"], pg.get("page_number")) for pg in m.pages}
            ptext = "\n\n".join(pg.text for pg in src.pages if (pg.resource_id, pg.page_number) in on)
            quotes.append({"text": display_quote(finish_quote(q["text"], ptext)), "match": m.match,
                           "pages": m.pages, "where": _page_label(c, m.pages),
                           "model_page": q.get("page") or ""})
        for q in (p.get("quotes") or [])[MAX_QUOTES:]:
            dropped.append({"notice_id": nid, "what": "quote", "value": q.get("text"),
                            "reason": f"more than {MAX_QUOTES} quotes"})
        if not quotes:
            dropped.append({"notice_id": nid, "what": "pick", "reason": "no quote verified"})
            continue
        ext = c.extraction or {}
        sources = _amount_sources(quotes, ext)
        # A figure the model wrote (headline, why, value) that no quote or
        # extraction value backs: quote the document sentence it comes from,
        # if there is one (all such figures from one sentence if possible,
        # else one sentence per figure; two added quotes at most).
        written = " ".join([p.get("headline") or "", p.get("why") or "", p.get("value") or ""])
        missing = [(v, u) for v, u, _ in prose_amounts(written) if not amount_supported(v, u, sources)]
        if missing:
            groups = [missing] if len(missing) > 1 else []
            groups += [[t] for t in missing]
            added = 0
            for g in groups:
                if added >= 2 or all(amount_supported(v, u, sources) for v, u in g):
                    continue
                passage = find_amount_passage(c.doc, g)
                m = locate_quote(passage, c.doc, nd, min_words=MIN_QUOTE_WORDS, ignore_case=True) if passage else None
                if m and m.verified:
                    quotes.append({"text": display_quote(clean_quote(passage)), "match": m.match, "pages": m.pages,
                                   "where": _page_label(c, m.pages), "model_page": "", "added_by_code": True})
                    sources = _amount_sources(quotes, ext)
                    added += 1
        haystack = normalize(c.doc.verification_text() + " " + _meta_text(c))
        # dollar figures written at another precision are rewritten the way the email writes amounts (round_figures)
        headline, rounded = round_figures(" ".join((p.get("headline") or "").split()), sources)
        hp = check_text(headline, sources, haystack)
        if not headline or hp:
            dropped.append({"notice_id": nid, "what": "pick", "value": headline,
                            "reason": "headline: " + ("; ".join(hp) or "empty")})
            continue
        why_kept = []
        for s in _SENTENCE.split(" ".join((p.get("why") or "").split())):
            s, r = round_figures(s, sources)
            rounded += r
            sp = check_text(s, sources, haystack)
            if sp:
                dropped.append({"notice_id": nid, "what": "why_sentence", "value": s, "reason": "; ".join(sp)})
            elif s:
                why_kept.append(s)
        if not why_kept:
            dropped.append({"notice_id": nid, "what": "pick", "reason": "no 'why' sentence passed the checks"})
            continue
        vt = c.doc.verification_text()
        # every firm the extraction names, not only the first (candidates.vendor_label)
        vendor = vendor_label(ext) or ((p.get("vendor") or "").strip() or None)
        vendor_src = "extraction" if ext.get("vendor") else "model"
        if vendor and vendor_src == "model" and not name_in(vendor, vt):
            dropped.append({"notice_id": nid, "what": "vendor", "value": vendor, "reason": "not in the text"})
            vendor = None
        # The value slot is candidates.value_label, the same text the notice
        # list shows. When the extraction has a figure it won't label (basis
        # "other") or the text layer is unreadable, the slot stays empty: the
        # model's own figure is not put there instead.
        value = value_label(ext)
        ev = ext.get("estimated_value_usd")
        if value or text_unreadable(ext) or (isinstance(ev, (int, float)) and ev == ev):
            pass
        elif (p.get("value") or "").strip():
            mv = p["value"].strip()
            qa = [a for q in quotes for a in amounts_in(q["text"])]
            if any(amount_supported(v, tol, qa) for v, tol, _ in prose_amounts(mv)):
                value, r = round_figures(mv, qa)
                rounded += r
            else:
                dropped.append({"notice_id": nid, "what": "value", "value": mv,
                                "reason": "not an amount in a verified quote"})
        if text_unreadable(ext):   # nothing read from a garbled text layer is shown
            vendor = None
        authority = None if text_unreadable(ext) else (
            ext.get("authority_cited") or ((p.get("authority") or "").strip() or None))
        if authority and not ext.get("authority_cited"):
            if normalize(authority).casefold() not in normalize(vt).casefold():
                dropped.append({"notice_id": nid, "what": "authority", "value": authority,
                                "reason": "not in the text"})
                authority = None
        seen.add(nid)
        kept.append({"notice_id": nid, "rank": len(kept) + 1, "headline": headline, "why": " ".join(why_kept),
                     "quotes": quotes, "vendor": vendor, "value": value, "authority": authority,
                     "model_rank": i + 1, **({"rounded": rounded} if rounded else {})})
    return kept, dropped
