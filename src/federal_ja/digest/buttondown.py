"""Sending through Buttondown's API (checked against its OpenAPI schema,
https://api.buttondown.com/v1/openapi.json, and changelog on 2026-10-21).

* ``POST https://api.buttondown.com/v1/emails`` with
  ``Authorization: Token <key>``; body ``subject``, ``body`` (Markdown is
  detected), ``status``, ``metadata``. Success is ``201`` with the Email.
* Every digest is created as a ``draft`` first, read back and checked, and only then PATCHed to ``about_to_send``
  (or ``scheduled`` with ``publish_date``). ``draft`` mode stops after the check. The
  request pins ``X-API-Version: 2026-04-01``, under which a missing status
  means ``draft`` (the older default was to send immediately), so nothing is
  sent by accident; and an explicit ``about_to_send`` needs the
  ``X-Buttondown-Live-Dangerously: true`` header the first time an API key
  sends (``sending_requires_confirmation`` otherwise). It is sent only on the
  final PATCH.
* ``GET /v1/emails?creation_date__start=...`` lists recent emails; run.py uses
  it to find a digest that was sent but whose state was never saved.

* Since 2026-11-27 the list (Federal Data Stories) carries several topics as subscriber-editable tags.
  Every digest carries ``filters`` so it goes only to subscribers tagged ``TOPIC``; the tag id is looked up
  by name through topic_mail, an unknown topic stops the send, and the draft must come back with that filter
  before it is sent (2026-11-29: it used to be created as scheduled and checked after).

The key comes from ``BUTTONDOWN_API_KEY`` and is never printed: errors show
the status code and Buttondown's ``code``/``detail`` only.
"""

from __future__ import annotations

import sys
import os
import time
from datetime import datetime, timedelta, timezone

import requests
from topic_mail.checks import list_problems
from topic_mail.core import TopicMailError
from topic_mail.core import topic_tag_id as _topic_tag_id

from .text import T

API = "https://api.buttondown.com/v1"
API_VERSION = "2026-04-01"
METADATA_KIND = "federal-ja-digest"
TOPIC = T["name"]   # the Buttondown tag: text.name in prompts.yaml


class SendError(RuntimeError):
    pass


def _headers(send_now: bool = False) -> dict:
    key = os.environ.get("BUTTONDOWN_API_KEY")
    if not key:
        raise SendError("BUTTONDOWN_API_KEY is not set")
    h = {"Authorization": f"Token {key}", "X-API-Version": API_VERSION, "Content-Type": "application/json",
         "User-Agent": "federal-ja-documents digest"}
    if send_now:
        h["X-Buttondown-Live-Dangerously"] = "true"
    return h


def _err(r) -> str:
    try:
        j = r.json()
        detail = j.get("detail") if isinstance(j, dict) else j
        code = j.get("code") if isinstance(j, dict) else None
    except ValueError:
        detail, code = r.text[:300], None
    return f"HTTP {r.status_code}" + (f" {code}" if code else "") + f": {str(detail)[:500]}"


def _request(method: str, url: str, *, attempts: int = 4, **kw):
    last = None
    for i in range(attempts):
        try:
            r = requests.request(method, url, timeout=60, **kw)
        except requests.RequestException as exc:
            last = f"{type(exc).__name__}"
            time.sleep(5 * (i + 1))
            continue
        if r.status_code == 429 or r.status_code >= 500:
            last = _err(r)
            time.sleep(min(int(r.headers.get("Retry-After") or 0) or 5 * (i + 1), 60))
            continue
        return r
    raise SendError(f"Buttondown {method} {url} failed after {attempts} attempts: {last}")


def topic_filters() -> dict:
    """Buttondown audience filter: subscribers tagged TOPIC. Raises SendError if the tag isn't there."""
    try:
        tag_id = _topic_tag_id(TOPIC)
    except TopicMailError as exc:
        raise SendError(str(exc)) from None
    return {"predicate": "and", "groups": [],
            "filters": [{"field": "subscriber.tags", "operator": "contains", "value": tag_id}]}


def send_email(subject: str, body: str, *, metadata: dict, status: str = "about_to_send",
               publish_date: str | None = None) -> dict:
    """Create one email as a draft, read it back, check that it goes to the TOPIC tag only, and only then (with
    about_to_send) switch it to about_to_send, or to scheduled with publish_date. Returns {id, status,
    absolute_url}. Raises SendError on any failure; a draft that fails the check is never sent.

    Only a 429 (nothing done) is retried on the POST and the final PATCH. A 5xx or a network error is not: it
    may have gone through, and a retry could send twice. The next run looks for this digest's metadata in
    Buttondown before sending again (run.py; drafts are ignored there)."""
    if status not in ("about_to_send", "draft"):
        raise SendError(f"unsupported status {status!r}")
    if body.lstrip().startswith("---"):
        raise SendError("body starts with '---' (Buttondown reads that as frontmatter)")
    problems = list_problems(body)   # the check topic-mail's send() makes; this sender posts without it
    if problems:
        raise SendError("body has a list Buttondown would fold into the paragraph above it (add a blank line "
                        "before the list):\n" + "\n".join(problems))
    filters = topic_filters()
    payload = {"subject": subject, "body": body, "status": "draft", "filters": filters,
               "metadata": {"kind": METADATA_KIND, **metadata}}
    # One draft per edition (2026-12-05): a held run repeats hourly, and each used to POST a new draft. With
    # metadata["edition"] set, a draft already made for that edition is updated in place (and is the one sent).
    existing = drafts_for_edition(metadata["edition"]) if metadata.get("edition") else []
    if existing:
        created = _write("PATCH", f"{API}/emails/{existing[0]['id']}", payload)
        for extra in existing[1:]:   # older duplicates from before this check: left alone, reported
            print(f"note: another draft for edition {metadata['edition']}: {extra['id']}", file=sys.stderr)
    else:
        created = _write("POST", f"{API}/emails", payload, ok=(201,))
    r = _request("GET", f"{API}/emails/{created.get('id')}", headers=_headers())
    if r.status_code != 200:
        raise SendError(f"Buttondown could not read back draft {created.get('id')}: {_err(r)}; nothing was sent")
    stored = r.json()
    if stored.get("filters") != filters:
        raise SendError(f"Buttondown saved draft {stored.get('id')} without the {TOPIC!r} topic filter "
                        f"(got {stored.get('filters')!r}); nothing was sent")
    if (stored.get("metadata") or {}).get("kind") != METADATA_KIND:
        raise SendError(f"Buttondown saved draft {stored.get('id')} with metadata {stored.get('metadata')!r}; "
                        "nothing was sent")
    out = {"id": stored.get("id"), "status": stored.get("status"), "absolute_url": stored.get("absolute_url")}
    if status == "draft":
        return out
    # 2026-10-21: deliver at a set time (the run itself finishes ~3am ET); Buttondown holds a "scheduled" email.
    final = {"status": "scheduled", "publish_date": publish_date} if publish_date else {"status": "about_to_send"}
    sent = _write("PATCH", f"{API}/emails/{stored.get('id')}", final, live=True)
    return out | {"status": sent.get("status"), "absolute_url": sent.get("absolute_url") or out["absolute_url"]}


def _write(method: str, url: str, payload: dict, live: bool = False, ok=(200,)) -> dict:
    """POST/PATCH. Retries only a 429, where Buttondown did nothing."""
    last = None
    for _ in range(4):
        try:
            r = requests.request(method, url, json=payload, headers=_headers(live), timeout=60)
        except requests.RequestException as exc:
            raise SendError(f"Buttondown {method} failed ({type(exc).__name__}); check the Buttondown dashboard "
                            "before rerunning") from None
        if r.status_code == 429:
            last = _err(r)
            time.sleep(min(int(r.headers.get("Retry-After") or 0) or 10, 60))
            continue
        if r.status_code not in ok:
            raise SendError(f"Buttondown refused the email ({method}): {_err(r)}")
        return r.json() if r.content else {}
    raise SendError(f"Buttondown {method} failed: {last}")


def drafts_for_edition(edition: str, days: int = 5) -> list[dict]:
    """This project's digest drafts (status draft, metadata.kind == METADATA_KIND) made in the last ``days`` days
    for that edition (an Eastern date), newest first."""
    start = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
    url, params, out = f"{API}/emails", {"creation_date__start": start, "ordering": "-creation_date"}, []
    for _ in range(20):
        r = _request("GET", url, headers=_headers(), params=params)
        if r.status_code != 200:
            raise SendError(f"Buttondown email list failed: {_err(r)}")
        j = r.json()
        for e in j.get("results") or []:
            md = e.get("metadata") or {}
            if e.get("status") == "draft" and md.get("kind") == METADATA_KIND and md.get("edition") == edition:
                out.append({"id": e.get("id"), "metadata": md})
        if not j.get("next"):
            break
        url, params = j["next"], None
    return out


def recent_digests(days: int = 10) -> list[dict]:
    """This project's digest emails created in the last ``days`` days
    (metadata.kind == METADATA_KIND), any status but draft."""
    # a plain date: Buttondown 422s a datetime here ("Datetimes provided to
    # dates should have zero time", first real run 2026-10-21)
    start = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
    url = f"{API}/emails"
    params = {"creation_date__start": start, "-status": "draft", "ordering": "-creation_date"}
    out = []
    for _ in range(20):
        r = _request("GET", url, headers=_headers(), params=params)
        if r.status_code != 200:
            raise SendError(f"Buttondown email list failed: {_err(r)}")
        j = r.json()
        for e in j.get("results") or []:
            md = e.get("metadata") or {}
            if md.get("kind") == METADATA_KIND:
                out.append({"id": e.get("id"), "subject": e.get("subject"), "status": e.get("status"),
                            "creation_date": e.get("creation_date"), "metadata": md})
        if not j.get("next"):
            break
        url, params = j["next"], None
    return out
