"""How the email writes a dollar amount (2026-12-01; the rule every Federal Data Stories newsletter uses).

* under $10 million: millions with one decimal, ".0" dropped ("$4.7 million", "$5 million");
* $10 million up to $1 billion: whole millions ("$136 million" for $135,600,000; "$10 million" for $9,950,000);
* $1 billion and up: billions with one decimal, ".0" dropped ("$264.8 billion", "$2.2 billion", "$40 billion",
  "$29 billion" for $28,950,000,000, "$1 billion" for $999,600,000, "$1.1 billion" for $1,050,000,000).

Rounding is half up on the decimal value, not float round() (which gives 1.0 for 1.05). Amounts under $1 million
are not covered by the rule: they are written in full ("$782,651"). Quotes from documents are never changed.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

MILLION = 1e6


def _q(d: Decimal, places: int) -> Decimal:
    return d.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def _s(d: Decimal) -> str:
    s = f"{d:f}"
    return s.rstrip("0").rstrip(".") if "." in s else s


def round_money_parts(x: float) -> tuple[str, str, str]:
    """(sign, number, unit) for |x| >= $1 million, unit "M" or "B": 135.6e6 -> ("", "136", "M"),
    999.6e6 -> ("", "1", "B"), 1.05e9 -> ("", "1.1", "B"), -4.7e6 -> ("-", "4.7", "M")."""
    sign = "-" if x < 0 else ""
    a = abs(Decimal(repr(float(x))))
    m1 = _q(a / Decimal(10**6), 1)
    if m1 < 10:
        return sign, _s(m1), "M"
    m0 = _q(a / Decimal(10**6), 0)
    if m0 < 1000:
        return sign, _s(m0), "M"
    return sign, _s(_q(a / Decimal(10**9), 1)), "B"


def money(x: float, style: str = "words") -> str:
    """The amount as the email writes it. style "words" -> "$136 million", "letters" -> "$136M". Under $1 million:
    whole dollars with commas ("$782,651"; cents only for an amount under $1)."""
    if abs(x) < MILLION:
        sign = "-" if x < 0 else ""
        return sign + (f"${abs(x):,.0f}" if abs(x) >= 1 else f"${abs(x):,.2f}")
    sign, n, unit = round_money_parts(x)
    if style == "letters":
        return f"{sign}${n}{unit}"
    return f"{sign}${n} {'million' if unit == 'M' else 'billion'}"
