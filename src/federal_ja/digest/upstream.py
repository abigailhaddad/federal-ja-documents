"""Before a real send: did the latest collection or extraction run fail? (2026-12-01)

Abigail's rule: a run that hits its spend cap fails loudly and no email goes out built on it. The collection
(daily.yml, job ``collect``) and the extraction (extract-daily.yml, job ``extract``) exit nonzero when they hit
their caps, before publishing. The digest is started by the extraction run whether it succeeded or failed, and also
by an hourly schedule, so either would otherwise build and send an email from a day whose collection or extraction
stopped part way. ``digest.yml`` runs this before a ``--send``: if the newest completed run of either job (runs
where that job was skipped do not count) failed, was cancelled or timed out, it exits 1, so the digest step never
starts, nothing is sent, and the notify job opens the usual issue. A failure for any other reason blocks the send
the same way. The next successful collection and extraction clear it.

    python -m federal_ja.digest.upstream          # needs GITHUB_REPOSITORY; GITHUB_TOKEN if set
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request

UPSTREAM = (("daily.yml", "collect"), ("extract-daily.yml", "extract"))
BAD = {"failure", "cancelled", "timed_out", "startup_failure"}
RUNS_TO_SCAN = 20


def latest_job(get, repo: str, workflow: str, job: str) -> dict | None:
    """The newest completed run of ``workflow`` in which ``job`` ran (not skipped): {run_id, url, conclusion,
    created_at}, or None. ``get(path)`` returns the parsed JSON of a GitHub REST API path."""
    runs = get(f"/repos/{repo}/actions/workflows/{workflow}/runs?status=completed&per_page={RUNS_TO_SCAN}")
    for r in runs.get("workflow_runs") or []:
        if r.get("conclusion") == "skipped":
            continue
        jobs = get(f"/repos/{repo}/actions/runs/{r['id']}/jobs?per_page=100").get("jobs") or []
        for j in jobs:
            if j.get("name") == job and j.get("conclusion") not in (None, "skipped"):
                return {"run_id": r["id"], "url": r.get("html_url"), "conclusion": j["conclusion"],
                        "created_at": r.get("created_at")}
    return None


def problems(get, repo: str) -> list[str]:
    out = []
    for workflow, job in UPSTREAM:
        j = latest_job(get, repo, workflow, job)
        if j and j["conclusion"] in BAD:
            out.append(f"{workflow} job '{job}' {j['conclusion']} in its latest run ({j['created_at']}, {j['url']})")
    return out


def github_get(token: str | None):
    def get(path: str) -> dict:
        req = urllib.request.Request("https://api.github.com" + path, headers={
            "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
            **({"Authorization": f"Bearer {token}"} if token else {})})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    return get


def main() -> int:
    repo = os.environ["GITHUB_REPOSITORY"]
    found = problems(github_get(os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")), repo)
    for p in found:
        print(f"NOT SENDING: {p}", file=sys.stderr)
    if found:
        print("A spend cap hit (exit 3) or another failure upstream: fix it and rerun that workflow; the digest "
              "sends once its latest run succeeds.", file=sys.stderr)
        return 1
    print("upstream: latest collection and extraction runs succeeded", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
