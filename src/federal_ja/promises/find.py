"""Text rules, no model: statements about future competition, contract numbers, vendor names, sole-source wording."""

from __future__ import annotations

import re

from .intent import plain, sole_source_intent  # noqa: F401  (used by load.py and the tests)

_WS = re.compile(r"\s+")
PAGE_MARK = re.compile(r"-{3} page (\d+) -{3}")


# ---------------------------------------------------------------- statements about competing the work later

_CUE = re.compile(r"compet|sole[\s-]?source dep|one[\s-]time|time[\s-]limited|request for information|industry day", re.I)
_LATER = (r"(?:will|shall|intends?|plans?|planned|planning|anticipates?|anticipated|expects?|expected|committed|"
          r"underway|in process|in progress|currently|pending|upcoming|future|follow[\s-]?on|subsequent|next)")
_COMPETE = (r"(?:full and open competition|full & open competition|competitive(?:ly)?\s+(?:\w+\s+){0,3}?"
            r"(?:procure\w*|solicit\w*|acqui\w*|award\w*|follow|contract\w*|basis|re-?compet\w*|process)|"
            r"re-?compet(?:e|ed|ing|ition)\b|(?:be|been|being) competed|compete (?:the|this|these|future|any|all|it|its|for)|"
            r"competition for)")
_PROMISE = re.compile(rf"\b{_LATER}\b.{{0,220}}{_COMPETE}|{_COMPETE}.{{0,160}}\b{_LATER}\b"
                      r"|no intent(?:ion)? (?:to|of) (?:establish|continu|rely)\w*.{0,80}sole"
                      r"|\b(?:one[\s-]time|time[\s-]limited) (?:requirement|purchase|need|procurement|exception|action)", re.I)
# Not a commitment: the statutory phrase, notice-of-intent boilerplate about how responses are used, and statements
# that competition is NOT planned.
_NOT = re.compile(r"determin\w+ (?:by the government )?(?:not to|whether to) (?:compete|conduct)|not to compete|"
                  r"no (?:immediate |current |known |further )?plans? (?:to|for)|not (?:anticipated|expected|planned|feasible|practicable)|"
                  r"whether (?:or not )?to (?:conduct|compete)|include a statement of|describe (?:the|what|any) (?:actions|efforts)|"
                  r"not a request for competitive", re.I)
_OTFOC = re.compile(r"other than (?:through )?full (?:and|&) open competition|without (?:providing for )?full (?:and|&) open competition", re.I)
_SENT = re.compile(r"(?<=[.;?!])\s+(?=[A-Z(\"“•*-])")
MAX_SENTENCE = 900


def promise_sentences(text: str | None) -> list[str]:
    """Sentences that may say the work will be competed later. A wide net: the model decides whether it is a real
    commitment about this work."""
    if not text or not _CUE.search(text):
        return []
    out, seen = [], set()
    for s in _SENT.split(_WS.sub(" ", PAGE_MARK.sub(" ", text))):
        if len(s) > MAX_SENTENCE or not _CUE.search(s) or _NOT.search(s):
            continue
        if _PROMISE.search(_OTFOC.sub(" ", s)) and s not in seen:
            seen.add(s)
            out.append(s.strip())
    return out


def sentence_key(s: str) -> str:
    """The sentence without case, punctuation or numbers, for counting how many documents carry it."""
    return re.sub(r"[^a-z]+", " ", (s or "").lower()).strip()


# ---------------------------------------------------------------- contract numbers

_TOKEN = re.compile(r"\b[A-Z0-9][A-Z0-9-]{8,24}[A-Z0-9]\b")


def contract_numbers(*texts: str | None) -> set[str]:
    """Contract, order and solicitation numbers written in the text, without hyphens: 10-20 letters and digits, at
    least one letter and four digits, starting like a PIID (an agency code: two or more digits in the first six)."""
    out = set()
    for t in texts:
        for m in _TOKEN.findall((t or "").upper()):
            x = m.replace("-", "")
            if (10 <= len(x) <= 20 and re.search("[A-Z]", x) and len(re.findall(r"\d", x)) >= 4
                    and len(re.findall(r"\d", x[:6])) >= 2):
                out.add(x)
    return out


# ---------------------------------------------------------------- vendor names

_SUFFIX = re.compile(r"\b(?:incorporated|inc|llc|l l c|corporation|corp|company|co|ltd|limited|lp|llp|plc|gmbh|usa|the|dba)\b")


def vendor_key(name: str | None) -> str:
    """'Anata, Inc.' -> 'anata'; '' when what is left is too short to search for."""
    s = re.sub(r"[^a-z0-9]+", " ", (name or "").lower())
    s = " ".join(_SUFFIX.sub(" ", s).split())
    return s if len(s) >= 4 else ""


def words(text: str | None) -> str:
    """Lower-case words joined by single spaces, with a space at each end, for whole-word vendor lookups."""
    return " " + re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip() + " "
