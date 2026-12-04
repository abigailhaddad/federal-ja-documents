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
