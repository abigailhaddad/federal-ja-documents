"""2026-12-01 (billions to one decimal from the second change that day): dollar amounts in the email are rounded one way (digest/money.py), and the checks on model-written
text pass a figure rounded that way and fail one rounded any other way (digest/verify.py figure_problem); the
pick, sentence or gist is not dropped for precision alone: round_figures rewrites the figure first."""

import pytest

from federal_ja.digest import verify
from federal_ja.digest.money import money, round_money_parts


@pytest.mark.parametrize("x, words, letters", [
    (9_940_000, "$9.9 million", "$9.9M"),
    (9_950_000, "$10 million", "$10M"),          # one-decimal rounding reaches 10.0: whole millions
    (10_000_000, "$10 million", "$10M"),
    (10_400_000, "$10 million", "$10M"),
    (10_500_000, "$11 million", "$11M"),         # half up, not to even
    (135_600_000, "$136 million", "$136M"),
    (315_700_000, "$316 million", "$316M"),
    (999_400_000, "$999 million", "$999M"),
    (999_500_000, "$1 billion", "$1B"),          # whole-million rounding reaches 1,000: billions
    (999_600_000, "$1 billion", "$1B"),
    (1_050_000_000, "$1.1 billion", "$1.1B"),    # half up on the decimal value (float round() gives 1.0)
    (1_005_000_000, "$1 billion", "$1B"),
    (1_200_000_000, "$1.2 billion", "$1.2B"),
    (1_533_124_563, "$1.5 billion", "$1.5B"),
    (63_550_000_000, "$63.6 billion", "$63.6B"),
    (264_834_000_000, "$264.8 billion", "$264.8B"),
    (2_200_000_000, "$2.2 billion", "$2.2B"),
    (40_000_000_000, "$40 billion", "$40B"),
    (28_950_000_000, "$29 billion", "$29B"),
    (4_700_000, "$4.7 million", "$4.7M"),
    (5_000_000, "$5 million", "$5M"),            # ".0" dropped
    (1_000_000, "$1 million", "$1M"),
    (-845_200_000, "-$845 million", "-$845M"),
    (782_650.53, "$782,651", "$782,651"),        # under $1 million: in full, as before
])
def test_rule(x, words, letters):
    assert money(x) == words and money(x, "letters") == letters


def test_parts():
    assert round_money_parts(135.6e6) == ("", "136", "M")
    assert round_money_parts(-1.05e9) == ("-", "1.1", "B")


def problems(text, sources):
    return verify.check_text(text, sources, "")


def test_check_passes_the_rule_and_fails_other_precision():
    # a correctly rounded figure passes, in words or letters
    for ok in ("$316 million", "$316M", "$316 Million"):
        assert problems(f"Worth {ok}.", [315_700_000.0]) == [], ok
    assert problems("Worth $1.5 billion.", [1_533_124_563.0]) == []
    assert problems("Worth $1 billion.", [999_600_000.0]) == []
    assert problems("Worth $10 million.", [9_950_000.0]) == []
    assert problems("Worth $4.7M.", [4_712_345.0]) == []
    # wrongly rounded figures fail, with the right form named
    for bad, right in (("$315.7 million", "$316 million"), ("$315,700,000", "$316 million"),
                       ("$315.7M", "$316M"), ("$1.53 billion", "$1.5 billion"), ("$999.6 million", "$1 billion"),
                       ("$28.95B", "$29B"),
                       ("$10.0 million", "$10 million"), ("$4.71M", "$4.7M"), ("$5.0 million", "$5 million")):
        src = {"$315.7 million": 315.7e6, "$315,700,000": 315.7e6, "$315.7M": 315.7e6, "$1.53 billion": 1_533_124_563.0,
               "$28.95B": 28.95e9,
               "$999.6 million": 999.6e6, "$10.0 million": 10e6, "$4.71M": 4_712_345.0, "$5.0 million": 5e6}[bad]
        p = problems(f"Worth {bad}.", [src])
        assert p == [f"dollar figure {bad!r} is not rounded the way the email writes amounts (write {right!r})"], bad
    # a figure that matches no source amount is unsupported, as before
    assert problems("Worth $400 million.", [315_700_000.0]) == ["unsupported dollar figure '$400 million'"]
    assert problems("Worth $57.9 billion.", [28.95e9]) == ["unsupported dollar figure '$57.9 billion'"]


def test_what_the_rule_leaves_alone():
    # under $10 million an amount may be written in full
    assert problems("Worth $4,712,345.", [4_712_345.0]) == []
    # under $1 million: the old check only (the amount at the precision written)
    assert problems("Worth $782,650.53.", [782_650.53]) == []
    assert problems("Worth $782,651.", [782_650.53]) == []
    # a figure inside quotation marks is the document's, word for word
    assert problems('The document says "an additional $498,000,000 in capacity".', [498e6]) == []
    assert problems("The document says “an additional $498,000,000 in capacity”.", [498e6]) == []


def test_round_figures_rewrites_only_supported_figures_in_the_same_style():
    t, ch = verify.round_figures("Raytheon gets $20.7B; ceiling $489.86M and $99,971,714 more; also $31 billion.",
                                 [20_699_334_581.0, 489_860_000.0, 99_971_714.0])
    assert t == "Raytheon gets $20.7B; ceiling $490M and $100 million more; also $31 billion."
    assert ch == [{"from": "$489.86M", "to": "$490M"}, {"from": "$99,971,714", "to": "$100 million"}]
    # "$20.7B" was already right (20.70 -> "20.7"); "$31 billion" matches nothing and is left for the check to fail
    assert problems(t, [20_699_334_581.0, 489_860_000.0, 99_971_714.0]) == ["unsupported dollar figure '$31 billion'"]
    # a comma after the figure stays (Nov 4: "from $450,000,000 to $948,000,000, for the Missile Defense Agency")
    assert verify.round_figures("from $450,000,000 to $948,000,000, for the", [450e6, 948e6])[0] == \
        "from $450 million to $948 million, for the"
    # a figure without "$" stays without it
    assert verify.round_figures("a 29 billion deal", [28.95e9])[0] == "a 29 billion deal"
    assert verify.round_figures("a 28.95 billion deal", [28.95e9])[0] == "a 29 billion deal"
    # several matching amounts: the closest one
    assert verify.round_figures("$1.23B", [1_229_179_038.0, 1_150_000_000.0])[0] == "$1.2B"
    assert verify.round_figures("$1.2B", [1_229_179_038.0, 1_150_000_000.0]) == ("$1.2B", [])
    # quoted figures are never rewritten
    q = 'it says "$315,700,000 in total"'
    assert verify.round_figures(q, [315.7e6]) == (q, [])


def test_headline_at_old_precision_keeps_the_pick():
    """The pick is not dropped because the model wrote "$28.95 billion" for $28,950,000,000 (test_digest has the
    full pick fixtures); a headline with an unsupported figure still drops it."""
    sources = [28_950_000_000.0]
    head, _ = verify.round_figures("VA extends Optum, worth $28.95 billion", sources)
    assert head == "VA extends Optum, worth $29 billion" and problems(head, sources) == []
