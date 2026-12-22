"""Does a notice's own text say the agency plans a sole-source award? Text rules, no model."""

from __future__ import annotations

import html
import re

_WS = re.compile(r"\s+")
_TAGS = re.compile(r"<[^>]+>")


def plain(s: str | None) -> str:
    """SAM.gov description HTML as plain text, on one line."""
    return _WS.sub(" ", html.unescape(_TAGS.sub(" ", s or ""))).strip()


_SOLE = r"(?:sole|single)[\s-]*source"
_INTENT = re.compile(rf"\binten(?:ds?|t|tion|ded)\b.{{0,250}}?{_SOLE}|{_SOLE}.{{0,80}}\binten"
                     r"|\binten(?:ds?|t|tion) to (?:award|negotiate).{0,200}(?:only one|without (?:full|compet)|other than full)", re.I)


def sole_source_intent(text: str | None) -> bool:
    return bool(re.search(r"source|only one|other than full", text or "", re.I) and _INTENT.search(text or ""))
