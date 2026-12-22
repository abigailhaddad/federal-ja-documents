"""Pairs each new sole-source notice with earlier documents about possibly the same work.

Two ways to pair, both within one department:
* a contract, order or solicitation number in both ("number");
* the earlier document's vendor is named in the new notice, and the two share enough uncommon words ("vendor").
  A vendor name alone pairs every Boeing notice with every other one.
At most MAX_EARLIER earlier documents go to the model per new notice: number pairs first, then by shared words.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from .find import contract_numbers, promise_sentences, sentence_key, vendor_key, words

MAX_EARLIER = 3
MIN_VENDOR_SCORE = 0.12
# A number that is in this many earlier documents (a big IDIQ, a schedule contract) says little about the work.
MAX_NUMBER_DOCS = 25
# A sentence in documents of this many different vendors is a form letter, not a statement about this work.
BOILERPLATE_VENDORS = 4
MIN_DAYS_APART = 14   # closer together is usually the same action posted twice

_STOP = frozenset("""the and for with this that from will are was were has have been not any all may shall which their its other than
such only one source sole contract contractor government services service agency award federal acquisition regulation far justification
approval notice intent department office page requirement requirements support order task period performance competition full open under
into per can these those there also would new use used using required provide provided based section part must being more each number
description action supplies authority market research current responsible fair reasonable price cost""".split())


@dataclass
class Item:
    notice_id: str
    posted: str                 # YYYY-MM-DD
    agency: str
    title: str
    text: str                   # documents, then the SAM.gov description
    vendor: str | None = None
    numbers: str = ""           # number fields from the metadata and the extraction
    meta: dict = field(default_factory=dict)
    promises: list[str] = field(default_factory=list)
    bag: frozenset = frozenset()


@dataclass
class Pair:
    earlier: Item
    how: str                    # "number" | "vendor"
    shared: list[str]
    score: float


def topic_words(it: Item) -> frozenset:
    ws = re.findall(r"[a-z][a-z0-9]{3,}", (it.title + " " + it.title + " " + it.text[:6000]).lower())
    return frozenset(w for w in ws if w not in _STOP)


def days_between(a: str, b: str) -> int:
    from datetime import date
    return (date.fromisoformat(b) - date.fromisoformat(a)).days


def boilerplate(earlier: list[Item]) -> frozenset:
    seen: dict[str, set] = defaultdict(set)
    for e in earlier:
        for s in e.promises:
            seen[sentence_key(s)].add(vendor_key(e.vendor) or e.notice_id)
    return frozenset(k for k, v in seen.items() if len(v) >= BOILERPLATE_VENDORS)


def find_pairs(new: list[Item], earlier: list[Item]) -> tuple[dict[str, list[Pair]], dict]:
    """{new notice_id: pairs, best first} and the counts of what was left out at each step."""
    n = Counter(new=len(new), earlier=len(earlier))
    kept = []
    for e in earlier:
        e.promises = e.promises or promise_sentences(e.text)
        if e.promises:
            kept.append(e)
    n["earlier_with_statement"] = len(kept)
    by_number: dict[str, list[Item]] = defaultdict(list)
    by_vendor: dict[str, list[Item]] = defaultdict(list)
    for e in kept:
        for x in contract_numbers(e.numbers, e.text):
            by_number[x].append(e)
        k = vendor_key(e.vendor)
        if k:
            by_vendor[k].append(e)
    common = {x for x, v in by_number.items() if len(v) > MAX_NUMBER_DOCS}
    n["numbers_too_common"] = len(common)
    for it in (*kept, *new):
        it.bag = topic_words(it)
    df = Counter(w for it in (*kept, *new) for w in it.bag)
    total = len(kept) + len(new)
    idf = {w: math.log(total / c) for w, c in df.items()}

    def score(a: Item, b: Item) -> float:
        both = sum(idf[w] for w in a.bag & b.bag)
        size = min(sum(idf[w] for w in a.bag), sum(idf[w] for w in b.bag))
        return both / size if size else 0.0

    out: dict[str, list[Pair]] = {}
    for it in new:
        found: dict[str, Pair] = {}

        def ok(e: Item) -> bool:
            return (e.notice_id != it.notice_id and e.agency == it.agency
                    and days_between(e.posted, it.posted) >= MIN_DAYS_APART)
        for x in contract_numbers(it.numbers, it.text) - common:
            for e in by_number.get(x, ()):
                if ok(e):
                    p = found.setdefault(e.notice_id, Pair(e, "number", [], score(it, e)))
                    p.shared.append(x)
        hay = words(it.title + " " + it.text)
        for k, es in by_vendor.items():
            if f" {k} " in hay:
                for e in es:
                    if ok(e) and e.notice_id not in found:
                        s = score(it, e)
                        if s >= MIN_VENDOR_SCORE:
                            found[e.notice_id] = Pair(e, "vendor", [k], s)
                        else:
                            n["vendor_pairs_below_score"] += 1
        if found:
            ps = sorted(found.values(), key=lambda p: (p.how != "number", -p.score, p.earlier.posted))
            n["pairs_over_limit"] += max(0, len(ps) - MAX_EARLIER)
            out[it.notice_id] = ps[:MAX_EARLIER]
    n["new_with_pair"] = len(out)
    n["pairs"] = sum(len(v) for v in out.values())
    return out, dict(n)
