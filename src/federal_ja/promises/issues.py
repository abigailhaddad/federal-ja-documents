"""``python -m federal_ja.promises.issues findings.json --repo OWNER/NAME``: one GitHub issue per finding, marked
experimental. Prints them; ``--post`` opens them. A notice that already has an issue, open or closed, is skipped."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path

LABELS = {"experimental": ("Found by AI, not checked by a person", "fbca04"),
          "sole-source-check": ("From the promises check (docs/promises.md)", "5319e7")}
SAID = {"reversal": ("Said it would be competed, now sole source",
                     "An earlier document said this work was expected to be competed. The new notice is sole source, and the check "
                     "found no mention of a coming competition in it."),
        "slipped": ("Competition still to come",
                    "An earlier document said this work was expected to be competed. The new notice is another award without "
                    "competition, and says a competition is still coming.")}
WARNING = ("> [!WARNING]\n> **Experimental.** An AI model found this and nobody has checked it. It is sometimes wrong about what a "
           "document means, or about whether two documents cover the same work. Read both documents before relying on it. "
           "[How it works and how often it has been right](https://github.com/{repo}/blob/main/docs/promises.md).")


def marker(notice_id: str) -> str:
    return f"<!-- promises-check:{notice_id} -->"


def safe(s) -> str:
    """Document text for an issue: on one line, no markup, and no @name or #123 that would notify or link someone."""
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    s = re.sub(r"([\\`*_\[\]<>|~])", r"\\\1", s)
    return re.sub(r"([@#])", "\\1\u200b", s)


def issue(r: dict, repo: str) -> tuple[str, str]:
    """(title, body)."""
    head, said = SAID[r["kind"]]
    work = r["what_work"][:1].upper() + r["what_work"][1:]
    page = lambda p: f", page {p}" if p else ""  # noqa: E731
    bits = [WARNING.format(repo=repo), said, f"**Agency:** {safe(r['new_agency'])}"
            + (f"\n**Vendor, as the model read it:** {safe(r['vendor'])}" if r["vendor"] else ""),
            f"**Earlier document**, posted {r['earlier_posted']}: [{safe(r['earlier_title'])}]({r['earlier_link']}){page(r['earlier_page'])}\n"
            f"> {safe(r['earlier_quote'])}",
            f"**New notice**, posted {r['new_posted']}: [{safe(r['new_title'])}]({r['new_link']}){page(r['new_page'])}\n> {safe(r['new_quote'])}"]
    if r["kind"] == "slipped" and r.get("new_statement") and r["new_statement"] != r["new_quote"]:
        bits.append(f"**On the coming competition, the new notice says:**\n> {safe(r['new_statement'])}")
    bits.append(f"{r['votes'][r['kind']]} of {r['votes']['calls']} model calls agreed. If this is wrong, a comment saying why helps.")
    title = f"[Experimental] {head}: {re.sub(r'[@#]', '', work)}"
    return title[:200], "\n\n".join(bits) + "\n\n" + marker(r["notice_id"])


def gh(*args: str, stdin: str | None = None) -> str:
    return subprocess.run(["gh", *args], input=stdin, text=True, check=True, capture_output=True).stdout


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("findings", type=Path)
    p.add_argument("--repo", required=True)
    p.add_argument("--post", action="store_true")
    a = p.parse_args(argv)
    rows = json.loads(a.findings.read_text())["findings"]
    if not a.post:
        print("\n\n----\n\n".join(f"{t}\n\n{b}" for t, b in (issue(r, a.repo) for r in rows)) or "no findings")
        return 0
    if not rows:
        return 0
    for name, (text, color) in LABELS.items():
        gh("label", "create", name, "-R", a.repo, "--description", text, "--color", color, "--force")
    have = gh("issue", "list", "-R", a.repo, "--state", "all", "--label", "sole-source-check", "--limit", "5000", "--json", "body")
    for r in rows:
        if marker(r["notice_id"]) in have:
            print(f"{r['notice_id']}: already has an issue")
            continue
        title, body = issue(r, a.repo)
        print(gh("issue", "create", "-R", a.repo, "--title", title, "--body-file", "-", "--label", ",".join(LABELS), stdin=body).strip())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
