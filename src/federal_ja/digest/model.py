"""The model calls: an optional cheap screen, then one ranking call.

Both go through ``federal_ja.analysis.llm.call`` (strict tool schema, the
instructions sent as a cached first block, usage priced per call), so the
model, pricing and retry rules are the analysis package's.

Size and cost. Each candidate is sent as a compact card: SAM.gov metadata,
the extraction's fields when it has a row, and an excerpt of its text with
page markers. The excerpt takes the attachment whose filename looks like the
justification first, then the others, page by page, up to a per-candidate
character cap; the SAM.gov description is added at the end (truncated).

* At most ``shortlist`` (default 20) candidates go to the ranking model at up
  to ``RANK_CHARS`` characters each. With more candidates than that, the
  screen (Haiku) scores every one from a short excerpt in batches and the
  top-scored ``shortlist`` go on (ties: newer posting first).
* Before each call the worst case (input estimate + max_tokens of output) is
  checked against what is left of ``--max-usd``. If any call would not fit, the
  run stops (CapError) and sends nothing (2026-12-01, Abigail's rule: hitting
  the spend cap fails the run loudly; nothing is cut to make it fit, and no
  email goes out with less in it).
"""

from __future__ import annotations

import re
from importlib.resources import files

import yaml

from ..analysis import llm
from .candidates import DESCRIPTION_PAGE, Candidate, sam_authority_label

CONFIG: dict = yaml.safe_load(files(__package__).joinpath("prompts.yaml").read_text(encoding="utf-8"))
VERSION = CONFIG["version"]

SCREEN_CHARS = 1_800
RANK_CHARS = 7_000
DESCRIPTION_CHARS = 800
SCREEN_BATCH = 40
CHARS_PER_TOKEN = 3.2      # conservative (fewer chars per token = higher estimate)

_JA_NAME = re.compile(r"justif|j\s*&\s*a|\bja\b|_ja\b|\bja_|sole.?source|single.?source|\blsj\b|jofoc|"
                      r"exception|limited.?source|brand.?name|\bnoi\b|intent|other.than.full|jotfoc|\bjefo\b|\bssj\b|\bloj\b|\bbnj\b", re.I)

SCREEN_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["scores"],
    "properties": {"scores": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["notice_id", "score", "reason", "gist"],
        "properties": {"notice_id": {"type": "string"}, "score": {"type": "integer"},
                       "reason": {"type": "string"}, "gist": {"type": "string"}}}}}}

RANK_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["picks"],
    "properties": {"picks": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["notice_id", "headline", "why", "quotes", "vendor", "value", "authority"],
        "properties": {
            "notice_id": {"type": "string"},
            "headline": {"type": "string"},
            "why": {"type": "string"},
            "quotes": {"type": "array", "items": {
                "type": "object", "additionalProperties": False, "required": ["text", "page"],
                "properties": {"text": {"type": "string"}, "page": {"type": "string"}}}},
            "vendor": {"type": "string"},
            "value": {"type": "string"},
            "authority": {"type": "string"}}}}}}


SUBJECT_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["options"],
    "properties": {"options": {"type": "array", "items": {"type": "string"}}}}


SHORTEN_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["shortened"],
    "properties": {"shortened": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["notice_id", "gist"],
        "properties": {"notice_id": {"type": "string"}, "gist": {"type": "string"}}}}}}


class CapError(RuntimeError):
    """The next call could exceed the spend cap. Never caught on the way to a send: the run fails and sends
    nothing."""


def excerpt(c: Candidate, max_chars: int) -> tuple[str, int, int]:
    """(text with page markers, chars of document text included, chars total).

    Attachments whose filename looks like a justification come first. When
    there are several (often an original and an updated version), each gets
    an equal share of a budget 1.5 times the usual, so the model sees the opening pages
    (where the value and the reason usually are) of every version; what is
    left then goes to the rest, in attachment order."""
    atts = [(fn, pages) for fn, pages in c.doc.attachments() if fn != DESCRIPTION_PAGE]
    ja = [i for i in range(len(atts)) if _JA_NAME.search(atts[i][0] or "")]
    rest = [i for i in range(len(atts)) if i not in ja]
    if len(ja) > 1:
        max_chars = int(max_chars * 1.5)   # several versions: a bit more room, shared between them
    total = sum(len(p.text) for _, pages in atts for p in pages)
    taken = {i: 0 for i in range(len(atts))}           # pages of attachment i already included
    chunks: dict[int, list[str]] = {i: [] for i in range(len(atts))}
    used = 0

    def take(i: int, budget: int) -> int:
        fn, pages = atts[i]
        spent = 0
        while taken[i] < len(pages):
            p = pages[taken[i]]
            t = p.text.strip()
            room = min(budget - spent, max_chars - used - spent)
            if t and room <= 200:
                break
            taken[i] += 1
            if not t:
                continue
            marker = f"[{fn}, page {p.page_number}]" if p.page_number is not None else f"[{fn}]"
            if p.text_source == "transcription":
                marker = marker[:-1] + ", machine-transcribed]"
            chunks[i].append(marker + "\n" + (t if len(t) <= room else t[:room].rsplit(" ", 1)[0] + " [...cut]"))
            spent += min(len(t), room)
            if len(t) > room:
                break
        return spent

    if len(ja) > 1:
        for i in ja:
            used += take(i, max_chars // len(ja))
    for i in ja + rest:
        if max_chars - used <= 200:
            break
        used += take(i, max_chars - used)
    parts = [x for i in ja + rest for x in chunks[i]]
    if total > used:
        parts.append(f"[document text cut: {used:,} of {total:,} characters shown]")
    return "\n\n".join(parts), used, total


def _ext_line(e: dict) -> str:
    if not e:
        return ""
    bits = []
    for k, label in (("is_ja", "is a J&A"), ("vendor", "vendor"), ("additional_vendors", "other firms the document names as sources"),
                     ("authority_cited", "authority"),
                     ("prior_extension_count", "prior extensions (stated in the document)"), ("is_letter_contract", "letter contract"),
                     ("funding_sources", "funding")):
        v = e.get(k)
        if v not in (None, "", []):
            bits.append(f"{label}: {v}")
    v = e.get("estimated_value_usd")
    if isinstance(v, (int, float)) and v == v:
        bits.append(f"value: ${v:,.0f} ({e.get('value_basis') or 'basis not stated'})")
    elif e.get("value_redacted") is True:
        bits.append("value: redacted")
    facts_only = set(e) == {"checked_facts"}   # --facts-file on a notice with no extraction row
    out = "" if facts_only else "AI-extracted fields (hints; check against the text): " + "; ".join(bits)
    if e.get("summary_model_written"):
        out += f"\nAI summary: {e['summary_model_written']}"
    facts = e.get("checked_facts")
    if facts:
        out += (("\n" if out else "") + "Checked facts (each read from this document and checked against it): "
                + "; ".join(f"{k}: {v}" for k, v in facts.items()))
    return out


def card(c: Candidate, max_chars: int) -> str:
    m = c.meta
    org = " / ".join(x for x in (m.get("agency"), m.get("sub_tier"), m.get("office")) if x)
    lines = [f"### CANDIDATE notice_id={c.notice_id}",
             f"Title: {m.get('title')}", f"Agency: {org}",
             f"Notice type: {m.get('type')}; posted {m.get('posted_date')}"]
    if m.get("award_number"):
        lines.append(f"Award number: {m['award_number']}")
    auth = sam_authority_label(m)
    if auth:
        lines.append(f"SAM.gov justification authority (the agency's selection on the notice form): {auth}")
    e = _ext_line(c.extraction)
    if e:
        lines.append(e)
    text, used, _ = excerpt(c, max_chars)
    desc = next((p.text for p in c.doc.pages if p.filename == DESCRIPTION_PAGE), "")
    desc = " ".join(desc.split())
    # the description gets the whole budget when there is no document text
    # (many Special Notices), else a short slice
    cap = DESCRIPTION_CHARS if used else max_chars
    if desc:
        d = desc if len(desc) <= cap else desc[:cap].rsplit(" ", 1)[0] + " [...cut]"
        lines.append(f"[{DESCRIPTION_PAGE}]\n{d}")
    lines.append(text if text else "(no document text)")
    return "\n".join(lines)


def est_cost(model: str, prompt_chars: int, max_tokens: int) -> float:
    inp = int(prompt_chars / CHARS_PER_TOKEN)
    return llm.cost_usd(model, inp, max_tokens) or 0.0


def _call(stage: str, cards: list[str], schema: dict, tool: str, budget: dict, call_fn,
          prompt: str | None = None) -> tuple[dict, dict]:
    cfg = CONFIG[stage]
    instructions = (prompt or cfg["prompt"]) + "\n\n"
    rest = "\n\n".join(cards)
    worst = est_cost(cfg["model"], len(instructions) + len(rest), cfg["max_tokens"])
    if budget["spent"] + worst > budget["max_usd"]:
        raise CapError(f"{stage}: worst case ${worst:.3f} would pass the cap "
                       f"(${budget['spent']:.3f} of ${budget['max_usd']:.2f} spent)")
    raw, usage = call_fn((instructions, rest), schema=schema, tool_name=tool, model=cfg["model"],
                         max_tokens=cfg["max_tokens"], effort=cfg.get("effort"), timeout=600)
    budget["spent"] += float(usage.get("cost_usd") or 0)
    budget["calls"].append({"stage": stage, **usage, "worst_case_usd": round(worst, 4)})
    return raw, usage


def record_error(check, what: str, exc: BaseException, n_items: int = 1, whole_email: bool = False) -> None:
    """Record a failed digest model call on the run's LLMCheck (2026-12-05 rule). A refusal (llm.REFUSED: the model
    answered and declined) is n_items item failures (check.refused), which hold only past half the notices; any
    other ModelError is an API failure (check.failed) and holds. whole_email: the call covers the whole email (the
    rank call), so a refusal there holds too (check.failed): an email with no picks must not go out."""
    if str(exc) == llm.REFUSED and not whole_email:
        for k in range(n_items):
            check.refused(what if n_items == 1 else f"{what} #{k + 1}")
    else:
        check.failed(what, exc)


def screen(cands: list[Candidate], budget: dict, call_fn=None, batch: int = SCREEN_BATCH,
           check=None) -> dict[str, dict]:
    """{notice_id: {score, reason, gist}} for every candidate (score -1 if
    the model left one out). The gist is the one-line summary shown in the
    email's "All new notices" list (2026-10-21), so this runs every day, not
    only when there are more candidates than the shortlist.

    check: the run's topic_mail.LLMCheck (2026-12-06). With it, a batch whose call fails after its retries is
    recorded there (an API failure holds a send; a refusal counts as one item failure per notice in the batch) and its candidates are left unscored, so a draft can still be built;
    without it the ModelError is raised. The spend cap (CapError) is always raised."""
    call_fn = call_fn or llm.call
    out: dict[str, dict] = {}
    for i in range(0, len(cands), batch):
        chunk = cands[i:i + batch]
        try:
            raw, _ = _call("screen", [card(c, SCREEN_CHARS) for c in chunk], SCREEN_SCHEMA, "record_scores",
                           budget, call_fn)
        except llm.ModelError as exc:
            if check is None:
                raise
            record_error(check, f"screen batch {i // batch + 1} ({len(chunk)} notices)", exc, len(chunk))
            raw = {}
        else:
            if check is not None:
                check.ok()
        ids = {c.notice_id for c in chunk}
        for s in (raw or {}).get("scores") or []:
            if s.get("notice_id") in ids:
                out[s["notice_id"]] = {"score": int(s.get("score") or 0), "reason": s.get("reason") or "",
                                       "gist": (s.get("gist") or "").strip()}
        for c in chunk:
            out.setdefault(c.notice_id, {"score": -1, "reason": "not scored by the model", "gist": ""})
    return out


def shortlist(cands: list[Candidate], scores: dict[str, dict], n: int) -> list[Candidate]:
    """Top n by score; candidates arrive newest posting first, and the sort
    is stable, so ties keep that order. A candidate the screen did not score
    (-1) sorts last but is not dropped before the cut."""
    return sorted(cands, key=lambda c: -scores.get(c.notice_id, {"score": -1})["score"])[:n]


def rank(cands: list[Candidate], budget: dict, call_fn=None) -> tuple[dict, list[Candidate]]:
    """One ranking call over every candidate given (the shortlist). Returns (raw answer, the candidates sent).
    If its worst case would pass the spend cap, CapError: the shortlist is never cut to fit."""
    call_fn = call_fn or llm.call
    sent = list(cands)
    raw, _ = _call("rank", [card(c, RANK_CHARS) for c in sent], RANK_SCHEMA, "record_picks", budget, call_fn)
    return raw, sent


def subject_card(pick: dict, c: Candidate) -> str:
    """What the subject model sees: the kept pick's checked text only (headline, why, verified quotes) and the
    summary-line fields, so a subject can say nothing the pick does not."""
    m = c.meta
    org = " / ".join(x for x in (m.get("agency"), m.get("sub_tier"), m.get("office")) if x)
    lines = [f"Headline: {pick.get('headline') or ''}", f"Why: {pick.get('why') or ''}", f"Agency: {org}",
             f"Title on SAM.gov: {m.get('title') or ''}", f"Vendor: {pick.get('vendor') or ''}",
             f"Value: {pick.get('value') or ''}", f"Authority: {pick.get('authority') or ''}"]
    lines += [f"Quote {i}: {q['text']}" for i, q in enumerate(pick.get("quotes") or [], 1)]
    return "\n".join(lines)


def subject_options(pick: dict, c: Candidate, budget: dict, call_fn=None, *, max_chars: int,
                    prefix: str) -> list[str]:
    """One cheap call (the subject: stage, Haiku) for the top kept pick: up to three subjects, longest first,
    without the prefix. verify.choose_subject decides which, if any, is used."""
    call_fn = call_fn or llm.call
    prompt = CONFIG["subject"]["prompt"].replace("<<MAX>>", str(max_chars)).replace("<<PREFIX>>", prefix)
    raw, _ = _call("subject", [subject_card(pick, c)], SUBJECT_SCHEMA, "record_subject", budget, call_fn,
                   prompt=prompt)
    out = []
    for o in (raw or {}).get("options") or []:
        o = " ".join(str(o or "").split())
        out.append(o[len(prefix):].strip() if o.startswith(prefix) else o)
    return out


def shorten_gists(too_long: dict[str, str], budget: dict, call_fn=None, *, max_words: int) -> dict[str, str]:
    """One cheap call (the gist_shorten: stage) for the gists that failed only the length check: {notice_id: shorter
    gist}. The caller checks each again (verify.check_gist); nothing here is trusted."""
    if not too_long:
        return {}
    call_fn = call_fn or llm.call
    prompt = CONFIG["gist_shorten"]["prompt"].replace("<<MAX>>", str(max_words))
    cards = [f"notice_id: {nid}\nSentence: {g}" for nid, g in too_long.items()]
    raw, _ = _call("gist_shorten", cards, SHORTEN_SCHEMA, "record_shortened", budget, call_fn, prompt=prompt)
    return {s["notice_id"]: " ".join(str(s.get("gist") or "").split())
            for s in (raw or {}).get("shortened") or [] if s.get("notice_id") in too_long}
