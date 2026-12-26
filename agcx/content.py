"""What ships: the file list, the text of each piece, and the hashes of what earlier releases shipped."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
# A packaged copy carries the shipped files beside the code; a checkout has them one level up.
ROOT = HERE / "data" if (HERE / "data").is_dir() else HERE.parent
BEGIN, END = "<!-- context:begin -->", "<!-- context:end -->"
MARKER = "<!-- PORT: context-rules -->"


def text(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def source(name: str) -> str:
    return text(ROOT / name)


def digest(value: str) -> str:
    """Line endings and trailing blank lines are a checkout's business, not an edit."""
    return hashlib.sha256(value.replace("\r\n", "\n").rstrip().encode("utf-8")).hexdigest()


def files() -> dict:
    return json.loads(source("files.json"))


def known() -> dict[str, list[str]]:
    return json.loads(source("known.json"))


def version() -> str:
    return source("VERSION").strip()


def entry_block(value: str) -> str | None:
    """The marked block, markers included, or None when the file holds neither."""
    begins, ends = value.count(BEGIN), value.count(END)
    if not begins and not ends:
        return None
    if begins != 1 or ends != 1 or value.index(BEGIN) > value.index(END):
        raise ValueError("the context:begin / context:end markers are not one matching pair")
    return value[value.index(BEGIN):value.index(END) + len(END)]


def split_shell(value: str) -> tuple[str, str] | None:
    """A filled rule shell as (everything up to the `ported:` line, the rule body)."""
    found = re.search(r"^ported: \d{4}-\d\d-\d\d[^\n]*\n", value, re.M)
    if not found:
        return None
    return value[:found.end()], value[found.end():].lstrip("\n")
