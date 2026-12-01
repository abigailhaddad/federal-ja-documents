"""Abigail's rule (2026-12-01): hitting a spend cap fails the run loudly and nothing is sent or published from it.
No shortlist cut to fit, no fallback, no partial email. One test per cap: digest (ranking, subject, gist retry),
collection (transcription), extraction and second call (exit 3; tests/test_batch_extraction.py and
tests/test_extras.py), and the digest's check of the upstream runs before a real send."""
import argparse
import json
from pathlib import Path

import pytest
import yaml

from federal_ja.analysis import cli as analysis_cli
from federal_ja.collect import cli as collect_cli
from federal_ja.digest import model, run as digest_run, upstream, verify

from .test_digest import FakeReader, NOW, args, candidate, pick

ROOT = Path(__file__).resolve().parent.parent


def _never_send(*a, **k):
    raise AssertionError("an email was sent after the spend cap was hit")


# ── digest ──────────────────────────────────────────────────────────────────

def _call_with_rank_cost(rank_cost):
    def call(prompt, *, schema, tool_name, model, max_tokens, effort, timeout):
        if tool_name == "record_scores":
            return {"scores": []}, {"cost_usd": 0.0}
        return {"picks": [pick()]}, {"cost_usd": rank_cost}
    return call


def test_digest_send_run_that_hits_the_cap_fails_and_sends_nothing(tmp_path):
    a = args(tmp_path, "--send", "--max-usd", "0.0001")   # the ranking call's worst case does not fit
    with pytest.raises(model.CapError):
        digest_run.run(a, reader_factory=FakeReader, revision_fn=lambda: "rev1", call_fn=_call_with_rank_cost(0.01),
                       send_fn=_never_send, recent_fn=lambda: [], now=NOW)
    assert not (tmp_path / "state.json").exists()                     # watermark not moved
    rep = json.loads((tmp_path / "out" / "picks.json").read_text())
    assert rep["error"].startswith("CapError") and not rep.get("sent") and "buttondown" not in rep


def test_rank_never_cuts_the_shortlist_to_fit_the_cap():
    # was: drop candidates from the end until the worst case fit (down to five), and send the email with fewer read
    cands = [candidate(f"n{i}") for i in range(8)]
    cfg = model.CONFIG["rank"]

    def worst(n):
        return model.est_cost(cfg["model"], len(cfg["prompt"]) + 2 + n * (len(model.card(cands[0], model.RANK_CHARS)) + 2),
                              cfg["max_tokens"])
    budget = {"max_usd": (worst(5) + worst(8)) / 2, "spent": 0.0, "calls": []}   # five would fit, eight do not
    with pytest.raises(model.CapError):
        model.rank(cands, budget, lambda *a, **k: pytest.fail("called"))
    assert budget["calls"] == []


def test_the_cap_stopping_the_gist_retry_is_not_swallowed():
    def shorten(long):
        raise model.CapError("gist_shorten: worst case would pass the cap")
    dropped = [{"notice_id": "n1", "what": "gist", "value": "x " * 40, "reason": "longer than 25 words"}]
    with pytest.raises(model.CapError):
        verify.retry_too_long({}, dropped, {"n1": candidate()}, shorten)


def test_digest_default_cap_matches_the_workflow():
    wf = yaml.safe_load((ROOT / ".github/workflows/digest.yml").read_text())
    default = wf[True]["workflow_dispatch"]["inputs"]["max_usd"]["default"]
    p =argparse.ArgumentParser()
    digest_run.add_arguments(p)
    assert p.parse_args(["--dry-run"]).max_usd == float(default) == 1.0
    step = next(s for s in wf["jobs"]["digest"]["steps"] if s.get("id") == "digest")["run"]
    assert f"--max-usd \"${{{{ inputs.max_usd || '{default}' }}}}\"" in step


# ── the digest checks the collection and extraction runs before a real send ─────────────────────────────────

def _api(runs: dict[str, list[tuple[int, str, str]]]):
    """runs: {workflow file: [(run id, run conclusion, job conclusion), ...] newest first}."""
    names = {"daily.yml": "collect", "extract-daily.yml": "extract"}
    by_id = {}
    for wf, rs in runs.items():
        for rid, rc, jc in rs:
            by_id[rid] = (names[wf], jc)

    def get(path):
        if "/actions/workflows/" in path:
            wf = path.split("/actions/workflows/")[1].split("/")[0]
            return {"workflow_runs": [{"id": rid, "conclusion": rc, "html_url": f"u/{rid}", "created_at": "t"}
                                      for rid, rc, _ in runs.get(wf, [])]}
        rid = int(path.split("/actions/runs/")[1].split("/")[0])
        name, jc = by_id[rid]
        return {"jobs": [{"name": name, "conclusion": jc}, {"name": "keepalive", "conclusion": "success"}]}
    return get


def test_upstream_ok_when_the_latest_runs_succeeded():
    get = _api({"daily.yml": [(2, "success", "success"), (1, "failure", "failure")],
                "extract-daily.yml": [(4, "success", "success")]})
    assert upstream.problems(get, "o/r") == []


def test_upstream_blocks_the_send_after_a_capped_extraction():
    get = _api({"daily.yml": [(2, "success", "success")],
                "extract-daily.yml": [(4, "failure", "failure"), (3, "success", "success")]})
    out = upstream.problems(get, "o/r")
    assert len(out) == 1 and "extract-daily.yml job 'extract' failure" in out[0] and "u/4" in out[0]


def test_upstream_blocks_the_send_after_a_capped_collection_and_skips_runs_where_the_job_did_not_run():
    get = _api({"daily.yml": [(6, "success", "skipped"), (5, "failure", "failure")],
                "extract-daily.yml": [(8, "skipped", "skipped"), (7, "success", "success")]})
    out = upstream.problems(get, "o/r")
    assert len(out) == 1 and "daily.yml job 'collect' failure" in out[0]


def test_upstream_main_exits_1_so_the_workflow_never_reaches_the_send(monkeypatch):
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setattr(upstream, "github_get", lambda token: _api(
        {"daily.yml": [(1, "failure", "failure")], "extract-daily.yml": [(2, "success", "success")]}))
    assert upstream.main() == 1


def test_digest_workflow_checks_upstream_before_the_digest_command_on_a_send():
    wf = yaml.safe_load((ROOT / ".github/workflows/digest.yml").read_text())
    job = wf["jobs"]["digest"]
    run = next(s for s in job["steps"] if s.get("id") == "digest")["run"]
    check = run.index("python -m federal_ja.digest.upstream")
    assert run.index('if [ "$MODE" = "--send" ]') < check < run.index("python -m federal_ja.analysis digest")
    assert job["env"]["GITHUB_TOKEN"] == "${{ github.token }}" and job["permissions"]["actions"] == "read"
    # bash -e: the check's exit 1 ends the step before the digest runs
    s = next(s for s in job["steps"] if s.get("id") == "digest")
    assert s["shell"].startswith("bash")


# ── collection: transcription ───────────────────────────────────────────────

def _transcribe_args(tmp_path, max_usd=8.0):
    return argparse.Namespace(workdir=str(tmp_path), redo_chunked=False, ids=None, limit=None, max_usd=max_usd,
                              project_after=10 ** 9, workers=1)


class _Store:
    def __init__(self):
        self.state, self.saved = {}, 0

    def save(self):
        self.saved += 1


def test_transcription_cap_hit_exits_3(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(collect_cli.pipeline, "transcription_candidates", lambda s: [{"resource_id": "r"}] * 3)
    monkeypatch.setattr(collect_cli.pipeline, "pages_to_transcribe", lambda s, a: [1])
    monkeypatch.setattr(collect_cli.pipeline, "transcribe_pending",
                        lambda *a, **k: {"done": 1, "errors": 0, "pages": 1, "cost_usd": 8.0,
                                         "stopped_on_budget": True})
    st = _Store()
    with pytest.raises(SystemExit) as e:
        collect_cli.cmd_transcribe(_transcribe_args(tmp_path), st)
    assert e.value.code == collect_cli.SPEND_CAP_EXIT == 3
    assert st.saved and st.state["runs"][-1]["stopped_on_budget"]        # the work done is kept in the workdir
    assert "SPEND CAP" in capsys.readouterr().err


def test_transcription_under_the_cap_returns_normally(tmp_path, monkeypatch):
    monkeypatch.setattr(collect_cli.pipeline, "transcription_candidates", lambda s: [])
    monkeypatch.setattr(collect_cli.pipeline, "transcribe_pending",
                        lambda *a, **k: {"done": 0, "errors": 0, "pages": 0, "cost_usd": 0.0,
                                         "stopped_on_budget": False})
    out = collect_cli.cmd_transcribe(_transcribe_args(tmp_path), _Store())
    assert out["stopped_on_budget"] is False and not out["projection_stop"]


def test_daily_never_publishes_after_a_transcription_cap_hit(tmp_path, monkeypatch):
    from federal_ja.collect import hf_sync
    monkeypatch.setattr(hf_sync, "pull_tables", lambda workdir: True)
    monkeypatch.setattr(collect_cli, "Store", lambda workdir: type("S", (), {"load": lambda self: _Store()})())
    for step in ("cmd_scan", "cmd_resources", "cmd_sam_awards", "cmd_download", "cmd_links", "cmd_xfa_forms"):
        monkeypatch.setattr(collect_cli, step, lambda *a, **k: {})

    def capped(args, store):
        raise SystemExit(collect_cli.SPEND_CAP_EXIT)
    monkeypatch.setattr(collect_cli, "cmd_transcribe", capped)
    monkeypatch.setattr(collect_cli, "cmd_publish", lambda *a, **k: pytest.fail("published after a cap hit"))
    a = argparse.Namespace(workdir=str(tmp_path), allow_empty=False, rps=1, workers=1, links=True, max_usd=8.0,
                           publish=True)
    with pytest.raises(SystemExit) as e:
        collect_cli.cmd_daily(a, _Store())
    assert e.value.code == 3


def test_transcription_cap_is_the_same_in_the_workflow_and_the_worker():
    wf = yaml.safe_load((ROOT / ".github/workflows/daily.yml").read_text())
    default = wf[True]["workflow_dispatch"]["inputs"]["max_usd"]["default"]
    assert default == "8"
    assert f"--max-usd \"${{{{ inputs.max_usd || '{default}' }}}}\"" in \
        next(s for s in wf["jobs"]["collect"]["steps"] if s.get("name") == "Collect")["run"]
    assert f'max_usd: "{default}"' in (ROOT / "cron-trigger/worker.js").read_text()


# ── extraction, second call, tagging ────────────────────────────────────────

def test_exit_code_rule():
    assert analysis_cli._exit_code(0, False, 0.1, 5) == 0
    assert analysis_cli._exit_code(2, False, 0.1, 5) == 1                        # failed calls: retried next run
    assert analysis_cli._exit_code(0, True, 5.01, 5) == analysis_cli.SPEND_CAP_EXIT == 3
    assert analysis_cli._exit_code(2, True, 5.01, 5) == 3                        # the cap wins


def test_extraction_workflow_stops_before_publishing_on_a_cap_hit():
    wf = yaml.safe_load((ROOT / ".github/workflows/extract-daily.yml").read_text())
    steps = wf["jobs"]["extract"]["steps"]
    names = [s.get("name", "") for s in steps]
    publish = next(i for i, n in enumerate(names) if n.startswith("Build table"))
    for i, n in enumerate(names):
        if n.startswith("Extract") or n.startswith("Second call"):
            assert i < publish and 'if [ "$rc" -gt 1 ]; then exit "$rc"; fi' in steps[i]["run"]
    inputs = wf[True]["workflow_dispatch"]["inputs"]
    assert inputs["max_usd"]["default"] == "5" and inputs["second_call_max_usd"]["default"] == "0.50"
    run = "\n".join(s.get("run", "") for s in steps)
    assert "inputs.max_usd || '5'" in run and "inputs.second_call_max_usd || '0.50'" in run


def test_tagging_workflow_does_not_swallow_a_cap_hit():
    wf = yaml.safe_load((ROOT / ".github/workflows/analysis.yml").read_text())
    run = next(s for s in wf["jobs"]["tag"]["steps"] if s.get("name") == "Tag")["run"]
    assert "|| echo" not in run and 'elif [ "$rc" -ne 0 ]; then exit "$rc"; fi' in run
