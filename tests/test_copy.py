"""2026-11-28: every word a reader sees in the email and on the web archive lives in digest/prompts.yaml
(text:), once, including the name (the Buttondown tag and the sign-up form's tag). Fails if a text value is also
typed into the code as a string, or if a text key is never used. Comments and docstrings may name things."""
import ast
import re
from pathlib import Path

from federal_ja.digest.text import T as TEXT

ROOT = Path(__file__).resolve().parent.parent
PY = {p: p.read_text(encoding="utf-8") for p in (ROOT / "src").rglob("*.py")}


def _strings(src: str) -> list[str]:
    """Every string literal in the code (f-string pieces included), docstrings left out."""
    tree = ast.parse(src)
    docs = {id(n.body[0].value) for n in ast.walk(tree)
            if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef)) and n.body
            and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
    return [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)
            and id(n) not in docs]


LITERALS = {p.relative_to(ROOT).as_posix(): _strings(src) for p, src in PY.items()}


def _values():
    """The text values to look for in the code. value_basis labels are left out: they are short field
    vocabulary ("total", "ceiling") that the extraction prompts and checks use too."""
    return [(k, v) for k, v in TEXT.items() if not isinstance(v, dict)]


def test_every_text_key_is_used():
    code = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "src/federal_ja/digest").glob("*.py"))
    for k in TEXT:
        assert re.search(rf"""["']{k}["']""", code), f"text.{k} is never used"


def test_no_text_typed_into_code():
    for k, v in _values():
        head = v.split("{")[0].strip()[:40]   # the words before the first placeholder
        if len(head) < 4:
            continue
        for name, strings in LITERALS.items():
            for s in strings:
                # long text inside any string, unless quoted as a mention in help or log text ("the usual
                # 'nothing WOAH-worthy' email"); a short label ("Past emails") only as link, button or heading
                # text, since short words also appear in prompts, log lines and dict keys
                hit = (head in s and f"'{head}" not in s if len(head) >= 15 else
                       f">{head}<" in s or f"## {head}" in s)
                assert not hit, f"{name} repeats text.{k}: {head!r}"


def test_the_name_is_typed_only_in_the_yaml():
    for name, strings in LITERALS.items():
        assert not any(s.strip() == TEXT["name"] for s in strings), name
