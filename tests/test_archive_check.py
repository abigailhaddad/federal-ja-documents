"""Abigail's rule (2026-12-01): a source that can't be read fails the run, so no digest goes out without it.
A yearly SAM archive whose HEAD check failed used to log a warning and carry on (collect/cli.py
_remote_sources). Now it fails the collection run, which blocks the digest's send (digest/upstream.py), except
for a 404 on the current fiscal year's archive in October, before SAM may have created the file."""
import argparse
import datetime as dt

import pytest
import requests

from federal_ja.collect import cli, config
from federal_ja.collect.store import Store


def _http_error(code):
    resp = requests.Response()
    resp.status_code = code
    return requests.HTTPError(f"{code} error", response=resp)


def _run(tmp_path, monkeypatch, today, fail, archives="always"):
    """fail: {substring of URL: exception}; other URLs answer with an etag."""
    monkeypatch.setattr(cli, "_today", lambda: today)
    monkeypatch.setattr(cli, "ARCHIVE_HEAD_WAIT_S", 0)

    def head(url):
        for key, exc in fail.items():
            if key in url:
                raise exc
        return {"etag": "same", "last_modified": "", "content_length": 1}

    monkeypatch.setattr(cli, "head_etag", head)
    monkeypatch.setattr(cli, "open_csv_url", lambda url: url)
    store = Store(str(tmp_path)).load()
    return cli._remote_sources(argparse.Namespace(archives=archives), store, dt.date(2025, 1, 20)), store


def test_all_archives_answer_nothing_held(tmp_path, monkeypatch):
    out, store = _run(tmp_path, monkeypatch, dt.date(2026, 12, 1), {})
    assert [l for l, _ in out] == [config.ACTIVE_LABEL] + [config.archive_label(fy) for fy in (2027, 2026, 2025)]
    assert "archives_not_published" not in store.state


def test_unchanged_archives_are_skipped_not_an_error(tmp_path, monkeypatch):
    # the normal day: every archive's ETag unchanged, so nothing but the active file is read, and no failure
    store = Store(str(tmp_path)).load()
    for fy in (2025, 2026, 2027):
        store.state["sources"][config.archive_label(fy)] = {"etag": "same"}
    store.save()
    out, store = _run(tmp_path, monkeypatch, dt.date(2026, 12, 1), {}, archives="auto")
    assert [l for l, _ in out] == [config.ACTIVE_LABEL]


def test_archive_404_fails_the_run(tmp_path, monkeypatch):
    with pytest.raises(SystemExit, match="FY2026_archived_opportunities.csv could not be checked"):
        _run(tmp_path, monkeypatch, dt.date(2026, 12, 1), {"FY2026": _http_error(404)})


def test_connection_reset_retries_then_fails(tmp_path, monkeypatch):
    # what happened on Nov 22 2026 (run 44992885549), which used to be logged and skipped
    with pytest.raises(SystemExit, match="could not be checked"):
        _run(tmp_path, monkeypatch, dt.date(2026, 11, 22), {"FY2026": requests.ConnectionError("reset by peer")})


def test_connection_reset_that_clears_on_retry_is_fine(monkeypatch):
    n = []

    def head(url):
        n.append(url)
        if len(n) == 1:
            raise requests.ConnectionError("reset")
        return {"etag": "x", "last_modified": "", "content_length": 1}

    monkeypatch.setattr(cli, "head_etag", head)
    assert cli._head_with_retries(config.archive_url(2026), wait_s=0)["etag"] == "x"
    assert len(n) == 2


def test_404_is_not_retried(monkeypatch):
    n = []

    def head(url):
        n.append(url)
        raise _http_error(404)

    monkeypatch.setattr(cli, "head_etag", head)
    with pytest.raises(requests.HTTPError):
        cli._head_with_retries("u", wait_s=0)
    assert len(n) == 1


def test_new_fiscal_year_archive_404_in_october_does_not_fail(tmp_path, monkeypatch):
    out, store = _run(tmp_path, monkeypatch, dt.date(2026, 10, 3), {"FY2027": _http_error(404)})
    assert config.archive_label(2027) not in [l for l, _ in out]
    assert config.archive_label(2027) in store.state["archives_not_published"]


def test_new_fiscal_year_archive_404_after_october_fails(tmp_path, monkeypatch):
    with pytest.raises(SystemExit):
        _run(tmp_path, monkeypatch, dt.date(2026, 11, 1), {"FY2027": _http_error(404)})


def test_earlier_year_archive_404_in_october_fails(tmp_path, monkeypatch):
    with pytest.raises(SystemExit):
        _run(tmp_path, monkeypatch, dt.date(2026, 10, 3), {"FY2026": _http_error(404)})


def test_new_fiscal_year_archive_server_error_in_october_fails(tmp_path, monkeypatch):
    # only a 404 means "not created yet"; a 500 is a failed check
    with pytest.raises(SystemExit):
        _run(tmp_path, monkeypatch, dt.date(2026, 10, 3), {"FY2027": _http_error(500)})


def test_active_csv_failure_still_raises(tmp_path, monkeypatch):
    with pytest.raises(requests.HTTPError):
        _run(tmp_path, monkeypatch, dt.date(2026, 12, 1), {"ContractOpportunitiesFullCSV": _http_error(404)})
