"""``python -m federal_ja.promises.cli``: writes findings.json and findings.md; sends and publishes nothing."""

from __future__ import annotations

import argparse
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ..analysis import llm
from . import judge, load
from .match import boilerplate, find_pairs


def run(new, earlier, *, max_usd: float, call_fn=None, estimate_only: bool = False, workers: int = 6,
        only: set[str] | None = None) -> dict:
    call_fn = call_fn or llm.call
    pairs, counts = find_pairs(new, earlier)
    if only is not None:
        pairs = {k: v for k, v in pairs.items() if k in only}
    form = boilerplate(earlier)
    counts["boilerplate_sentences"] = len(form)
    by_id = {i.notice_id: i for i in new}
    prompts = {k: judge.prompt_for(by_id[k], v) for k, v in pairs.items()}
    est = judge.estimate_usd(list(prompts.values())) * judge.FIRST_VOTES
    rep = {"version": judge.VERSION, "counts": counts, "estimate_usd": round(est, 3), "kept": [], "dropped": [], "failed": []}
    print(json.dumps({"counts": counts, "notices": len(prompts), "first_calls": len(prompts) * judge.FIRST_VOTES, "estimate_usd": rep["estimate_usd"]}), file=sys.stderr)
    if estimate_only:
        rep["pairs"] = [{"new": by_id[k].title, "new_id": k, "earlier": p.earlier.title, "earlier_id": p.earlier.notice_id,
                         "how": p.how, "shared": p.shared, "score": round(p.score, 3)} for k, v in pairs.items() for p in v]
        return rep
    if est > max_usd:
        raise SystemExit(f"estimate ${est:.2f} is over --max-usd {max_usd}; nothing was sent to the model")

    spent = [0.0]
    checked: dict[str, list] = {k: [] for k in prompts}
    failed: dict[str, dict] = {}

    def one(k):
        if spent[0] >= max_usd:   # the estimate can be low; calls already running still finish
            return k, None, {"error": "capped: --max-usd reached, not sent"}
        try:
            ans, usage = call_fn(prompts[k], schema=judge.SCHEMA, tool_name="record_comparison", model=judge.MODEL,
                               max_tokens=judge.MAX_TOKENS, effort=judge.EFFORT)
            spent[0] += usage.get("cost_usd") or 0
            return k, ans, usage
        except llm.ModelError as exc:
            return k, None, {"error": str(exc)}

    def ask(ids, times):
        with ThreadPoolExecutor(workers) as pool:
            for k, ans, usage in pool.map(one, [k for k in ids for _ in range(times)]):
                if ans is None:
                    failed[k] = usage
                else:
                    checked[k].append(judge.check(by_id[k], pairs[k], ans, form))
    ask(prompts, judge.FIRST_VOTES)
    again = [k for k, v in checked.items() if k not in failed and any(kept for kept, _ in v)]
    ask(again, judge.VOTES - judge.FIRST_VOTES)
    counts["asked_again"] = len(again)
    for k, v in checked.items():
        if k in failed:   # a notice short of its votes is not decided either way
            rep["failed"].append({"notice_id": k, "answers": len(v), **failed[k]})
            continue
        kept, dropped = judge.tally(v)
        rep["kept"] += kept
        rep["dropped"] += dropped
    rep["cost_usd"] = round(spent[0], 4)
    items = {i.notice_id: i for i in (*earlier, *new)}
    for r in rep["kept"] + rep["dropped"]:
        for side, i in (("new", items[r["notice_id"]]), ("earlier", items[r["earlier_id"]])):
            r[f"{side}_title"], r[f"{side}_posted"] = i.title, i.posted
            r[f"{side}_link"] = i.meta.get("sam_link") or f"https://sam.gov/opp/{i.notice_id}/view"
            r[f"{side}_agency"] = i.meta.get("sub_tier") or i.agency
    rep["findings"] = judge.group(rep["kept"])
    return rep


def markdown(rep: dict) -> str:
    out = []
    for kind, head in (("reversal", "Reversals: the new notice mentions no competition"), ("slipped", "Slipped: the new notice says one is still coming")):
        rows = [r for r in rep.get("findings", []) if r["kind"] == kind]
        out.append(f"## {head} ({len(rows)})\n")
        for r in rows:
            out.append(f"### {r['what_work']} · {r['vendor'] or 'vendor not named'}\n{r['new_agency']}\n\n"
                       f"- **{r['earlier_posted']}:** \"{r['earlier_quote']}\" ([{r['earlier_title'][:70]}]({r['earlier_link']}), p. {r['earlier_page']})\n"
                       f"- **{r['new_posted']}:** \"{r['new_quote']}\" ([{r['new_title'][:70]}]({r['new_link']}), p. {r['new_page']})\n"
                       + (f"- Also said in {len(r['also_earlier'])} other earlier document(s)\n" if r["also_earlier"] else ""))
    return "\n".join(out)


def read_seen(path: Path | None) -> dict[str, str]:
    return json.loads(path.read_text()) if path and path.exists() else {}


def write_seen(path: Path, seen: dict[str, str]) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(dict(sorted(seen.items())), indent=0))
    os.replace(tmp, path)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--since", required=True, help="new notices posted on or after YYYY-MM-DD")
    p.add_argument("--until", required=True, help="new notices posted on or before YYYY-MM-DD")
    p.add_argument("--base", default=load.HF + "main/", help="dataset root: a URL or a local folder, ending in /")
    p.add_argument("--presol-base", default=load.PRESOL)
    p.add_argument("--extra-earlier", type=Path, help="JSON list of earlier documents the dataset does not have")
    p.add_argument("--max-usd", type=float, default=0.5)
    p.add_argument("--only", type=Path, help="JSON list of new notice ids: judge only these")
    p.add_argument("--seen", type=Path, help="JSON file of notice ids already checked: they are skipped, and this run's are added")
    p.add_argument("--mark-seen", action="store_true", help="with --seen: record the window's notices as checked, without checking them")
    p.add_argument("--estimate", action="store_true", help="pairs and the cost estimate only; no model call")
    p.add_argument("--out", type=Path, default=Path("work/promises"))
    a = p.parse_args(argv)
    new, earlier, counts = load.load(a.base, a.since, a.until, presol_base=a.presol_base, extra_earlier=a.extra_earlier)
    seen = read_seen(a.seen)
    if a.mark_seen:
        write_seen(a.seen, seen | {i.notice_id: i.posted for i in new})
        print(json.dumps({"loaded": counts, "marked": len({i.notice_id for i in new} - seen.keys())}))
        return 0
    new = [i for i in new if i.notice_id not in seen]
    counts["not_checked_before"] = len(new)
    rep = {"window": [a.since, a.until], "loaded": counts,
           **run(new, earlier, max_usd=a.max_usd, estimate_only=a.estimate,
                 only=set(json.loads(a.only.read_text())) if a.only else None)}
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "findings.json").write_text(json.dumps(rep, indent=1, ensure_ascii=False, default=str))
    (a.out / "findings.md").write_text(markdown(rep))
    if a.seen and not a.estimate and not a.only:   # a notice whose calls failed is tried again next time
        failed = {f["notice_id"] for f in rep["failed"]}
        write_seen(a.seen, seen | {i.notice_id: i.posted for i in new if i.notice_id not in failed})
    print(json.dumps({"loaded": counts, "kept": len(rep["kept"]), "dropped": len(rep["dropped"]),
                      "failed": len(rep["failed"]), "cost_usd": rep.get("cost_usd")}))
    return 1 if rep["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
