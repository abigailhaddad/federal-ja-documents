import re
from federal_ja.digest import buttondown


def test_recent_digests_sends_a_plain_date(monkeypatch):
    seen = {}

    class R:
        status_code = 200
        def json(self):
            return {"results": [], "next": None}

    def fake(method, url, headers=None, params=None, **k):
        seen.update(params or {})
        return R()

    monkeypatch.setattr(buttondown, "_request", fake)
    monkeypatch.setattr(buttondown, "_headers", lambda: {})
    buttondown.recent_digests()
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", seen["creation_date__start"])


def test_send_email_refuses_a_list_with_no_blank_line_above_it(monkeypatch):
    import pytest
    monkeypatch.setattr(buttondown.requests, "request",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("nothing may reach Buttondown")))
    monkeypatch.setattr(buttondown, "_topic_tag_id",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("refuse before the tag lookup")))
    for status in ("draft", "about_to_send"):
        with pytest.raises(buttondown.SendError, match="blank line"):
            buttondown.send_email("Subject", "## Top\n\n*Documents*\n- one\n- two\n", metadata={}, status=status)


class _FakeButtondown:
    """An in-memory Buttondown: POST /emails makes a draft, PATCH changes one, GET lists or reads."""
    def __init__(self):
        self.emails, self.posts, self.patches = {}, 0, 0

    def request(self, method, url, headers=None, params=None, json=None, **k):
        fake = self

        class R:
            def __init__(s, code, body):
                s.status_code, s._b, s.content, s.headers = code, body, b"x", {}

            def json(s):
                return s._b
        if method == "POST":
            self.posts += 1
            e = {"id": f"em_{self.posts}", "absolute_url": "https://example.invalid/x", **json}
            self.emails[e["id"]] = e
            return R(201, e)
        eid = url.rsplit("/", 1)[-1]
        if method == "PATCH":
            self.patches += 1
            self.emails[eid].update(json)
            return R(200, self.emails[eid])
        if url.endswith("/emails"):
            return R(200, {"results": list(self.emails.values()), "next": None})
        return R(200, self.emails[eid])


def test_a_repeated_held_run_updates_one_draft_instead_of_making_new_ones(monkeypatch):
    fb = _FakeButtondown()
    monkeypatch.setattr(buttondown.requests, "request", fb.request)
    monkeypatch.setattr(buttondown, "_headers", lambda live=False: {})
    monkeypatch.setattr(buttondown, "topic_filters", lambda: {"f": 1})
    md = {"edition": "2026-12-05", "picks": []}
    first = buttondown.send_email("S1", "body one", metadata=md, status="draft")
    second = buttondown.send_email("S2", "body two", metadata=md, status="draft")
    assert fb.posts == 1 and fb.patches == 1 and first["id"] == second["id"]
    assert fb.emails[first["id"]]["subject"] == "S2" and fb.emails[first["id"]]["status"] == "draft"
    # another day's edition is its own draft; with no edition nothing is reused
    buttondown.send_email("S3", "b", metadata={"edition": "2026-12-06"}, status="draft")
    buttondown.send_email("S4", "b", metadata={}, status="draft")
    assert fb.posts == 3
    # the held draft is the one a later successful run sends
    sent = buttondown.send_email("S5", "b", metadata=md, status="about_to_send")
    assert sent["id"] == first["id"] and fb.posts == 3 and fb.emails[first["id"]]["status"] == "about_to_send"
