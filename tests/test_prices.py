"""Every price table is Anthropic's list price per million tokens (claude-api pricing table, cached 2026-11-03),
checked 2026-12-01: Claude Haiku 5.5 $0.10 input / $0.50 output for prompts up to 100K tokens and $0.50 / $2.50 above
(for the whole request), Claude Sonnet 5.5 $2 / $10; the Message Batches API bills every token at half price, cache
writes at 1.25x and reads at 0.1x the input price. The spending caps are counted at these prices."""
import yaml
from pathlib import Path

import pytest

from federal_ja.analysis import llm
from federal_ja.collect import config as collect_config, transcribe

ROOT = Path(__file__).resolve().parents[1]


def test_analysis_and_digest_prices():
    assert llm.PRICES_PER_M == {"claude-haiku-5-5": (0.10, 0.50), "claude-sonnet-5-5": (2.00, 10.00)}
    assert llm.LONG_PRICES_PER_M == {"claude-haiku-5-5": (0.50, 2.50)} and llm.LONG_PROMPT_TOKENS == 100_000
    assert llm.BATCH_PRICE_MULT == 0.5
    assert (llm.CACHE_WRITE_MULT, llm.CACHE_READ_MULT) == (1.25, 0.10)
    assert llm.cost_usd("claude-sonnet-5-5", 1_000_000, 1_000_000) == pytest.approx(12.0)
    assert llm.cost_usd("claude-haiku-5-5", 100_000, 0) == pytest.approx(0.01)        # up to 100K: $0.10
    assert llm.cost_usd("claude-haiku-5-5", 200_000, 0) == pytest.approx(0.10)        # above: $0.50, whole request


def test_every_configured_model_has_a_price():
    assert llm.DEFAULT_MODEL in llm.PRICES_PER_M
    digest = yaml.safe_load((ROOT / "src/federal_ja/digest/prompts.yaml").read_text(encoding="utf-8"))
    models = {v["model"] for v in digest.values() if isinstance(v, dict) and "model" in v}
    assert models and models <= set(llm.PRICES_PER_M)


def test_transcription_prices():
    c = collect_config
    assert c.TRANSCRIBE_MODEL == "claude-haiku-5-5"
    assert (c.PRICE_INPUT_PER_M, c.PRICE_OUTPUT_PER_M) == (0.10, 0.50)
    assert (c.PRICE_INPUT_PER_M_LONG, c.PRICE_OUTPUT_PER_M_LONG) == (0.50, 2.50) and c.PRICE_TIER_THRESHOLD == 100_000
    assert transcribe.cost_usd(100_000, 1_000) == pytest.approx((100_000 * 0.10 + 1_000 * 0.50) / 1e6)
    assert transcribe.cost_usd(100_001, 1_000) == pytest.approx((100_001 * 0.50 + 1_000 * 2.50) / 1e6)
