"""Every word a reader sees in the email and on the web archive: the `text:` section of prompts.yaml
(2026-11-28). Loaded here, not in model.py, because candidates.py and verify.py need it too."""

from __future__ import annotations

from importlib.resources import files

import yaml

T: dict = yaml.safe_load(files(__package__).joinpath("prompts.yaml").read_text(encoding="utf-8"))["text"]


def notices(n) -> str:
    """'notice' or 'notices' for a count."""
    return T["notice"] if n == 1 else T["notices"]
