"""Shared test setup."""
import pytest


@pytest.fixture(autouse=True)
def _no_real_topic_lookup(monkeypatch):
    # buttondown.send_email looks up the "J&A digest" tag id over the network; tests never do.
    from federal_ja.digest import buttondown
    monkeypatch.setattr(buttondown, "_topic_tag_id", lambda topic: "sub_tag_test_ja")


@pytest.fixture(autouse=True)
def _dummy_anthropic_key(monkeypatch):
    # The digest's LLMCheck holds a send when ANTHROPIC_API_KEY is missing (2026-12-06). Tests mock every model
    # call; a dummy key keeps them off that path, and keeps a real key (CI sets one) out of the tests. A test of
    # the missing-key hold deletes it.
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-not-a-key")
