#!/usr/bin/env python3
"""contextctl - the gate runner for an agcx tree.

Built to GATES.md. `check` reads and reports; it never writes, moves or deletes a file,
because draining a topic, trimming a leaf and retiring a family are judgements no
script makes. A check leaves the repository byte-identical. `note` is the one command
that writes: it appends a single entry to one topic's JOURNEY.md and touches nothing
else.

    python scripts/contextctl.py check            # the four default gates
    python scripts/contextctl.py check --all      # plus the four opt-in gates
    python scripts/contextctl.py check --all --warn
    python scripts/contextctl.py check --only register --only leaf-index
    python scripts/contextctl.py note --topic widget --did "..." --produced L-0001

Exit codes: 0 no blocking finding, 1 blocking findings, 2 usage or config error.
"""

from __future__ import annotations

import argparse
import fnmatch
import importlib
import importlib.util
import json
import os
import re
import shutil
import tempfile
import subprocess
import sys
import time
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path

__version__ = "2.1.2"  # the release this copy came from; a test holds it equal to VERSION

FAN_OUT = 10
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
VERIFIED_RE = re.compile(r"(?m)^\s*Verified:\s*(\d{4}-\d{2}-\d{2})")
LEAF_PATTERN = r"^L-\d{4}"
DECISION_RE = re.compile(r"^D-\d{4}$")
RULE_START = re.compile(r"^(?:[-*+]|\d+\.)\s+\S")
BACKTICK = re.compile(r"`([^`\n]+)`")
PORT_MARKER = re.compile(r"<!--\s*PORT:[^>]*-->")
ENTRY_BEGIN = "<!-- context:begin -->"
ENTRY_END = "<!-- context:end -->"
PORTED = re.compile(r"(?m)^\s*(?:<!--\s*)?ported:\s*(\d{4}-\d{2}-\d{2})")
POINTER = re.compile(r"The rules for this tree are in\s+`([^`]+)`")
LEAK_ABS = re.compile(r"^(?:[A-Za-z]:[\\/]|/(?:Users|home|root)/|~/|~$|\$HOME[/\\])")
LEAK_SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".mypy_cache"}
HEADING = re.compile(r"^##\s+(.*?)\s*$")
PATH_SUFFIXES = (".md", ".py", ".json", ".yml", ".yaml", ".sh", ".ps1", ".toml", ".txt")
JOURNEY_HEADING = re.compile(r"(?m)^### J-(\d+)")
NOTE_DID_MAX = 200
JOURNEY_HEADER = """# JOURNEY

> Append-only. One entry per turn: what happened, and what it produced.
> The entry shape is in `context/README.md`.
"""

DEFAULTS = {
    "memory": "context/MEMORY.md",
    "root_rules": "context/MUST-KNOW.md",
    "index_of_topics": "context/topics/INDEX.md",
    "topics_dir": "context/topics",
    "archive_dir": "context/archive",
    "entry_file": "AGENTS.md",
    "shells": [],
    "port_target": None,
    "accepted_absent": [],
    "checks_disabled": [],
    "checks_advisory": [],
    "extra_checks": [],
    "leaves": {"max_lines": 120, "family_max_lines": 400},
    "leaks": {"roots": ["context"], "suffixes": list(PATH_SUFFIXES),
              "deny_file": ".leaks-deny.txt", "marker": "leaks:ok", "allow": []},
    "leaf_pattern": LEAF_PATTERN,
    "briefs": {"threshold": 0.82},
    "plans": {"stale_days": 30},
    "artefacts": {
        "README.md": {"max_lines": 80,
                      "over": "move the detail to a leaf and let the entry name it"},
        "HANDOFF.md": {"max_lines": 90, "requires": ["## Now"],
                       "over": "move the history to JOURNEY.md and rewrite the snapshot"},
        "MUST-KNOW.md": {"max_rules": 25, "max_rule_chars": 640,
                         "over": "distil the weakest rule away; a rule that never prevented a mistake is not one"},
        "JOURNEY.md": {},
        "decisions.md": {},
    },
    "root_artefacts": {
        "MEMORY.md": {"max_lines": 150,
                      "over": "demote the prose to a leaf and leave its pointer here"},
        "MUST-KNOW.md": {"max_rules": 10, "max_rule_chars": 640,
                         "over": "prune; the cap is ten because the first rule is the one that costs most"},
    },
    "topic_artefacts": {},
}


# --------------------------------------------------------------------------- config


def merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for key, value in (over or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = merge(out[key], value)
        else:
            out[key] = value
    return out


def known_names() -> list[str]:
    """Registry order, with the install precondition first: the order a run prints."""
    return ["installed"] + [name for name, _, _ in CHECKS]


def load_config(root: Path, explicit: str | None) -> tuple[dict, list[str]]:
    """Return the merged config and any complaint about a name it mentions."""
    path = Path(explicit) if explicit else root / "context.config.json"
    # utf-8-sig, not utf-8: Windows PowerShell 5.1's `Set-Content -Encoding utf8` writes a BOM, and a
    # config that cannot be read is an install that cannot be proven.
    raw = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
    cfg = merge(DEFAULTS, raw)
    for key in ("artefacts", "root_artefacts"):
        cfg[key] = {name: spec for name, spec in cfg[key].items() if spec is not None}
    problems = []
    try:
        re.compile(str(cfg["leaf_pattern"]))
    except re.error as error:
        problems.append(f'leaf_pattern "{cfg["leaf_pattern"]}" is not a valid regular expression: {error}')
    known = set(known_names())
    for key in ("checks_disabled", "checks_advisory"):
        for name in cfg.get(key) or []:
            if name not in known:
                problems.append(f'{key}: "{name}" is not a gate this tool has')
    for spec in cfg.get("extra_checks") or []:
        module_name, _, function_name = str(spec).partition(":")
        if not module_name.strip() or not function_name.strip():
            problems.append(f'extra_checks: "{spec}" is not "module:function"')
    archive = str(cfg.get("archive_dir") or "").strip("/")
    topics = str(cfg.get("topics_dir") or "").strip("/")
    if archive and (archive == topics or archive.startswith(topics + "/")):
        problems.append(f'archive_dir "{archive}" is inside topics_dir "{topics}"; every gate scopes to '
                        "topics_dir, so an archive there reads as a live topic")
    for entry in (cfg.get("leaks") or {}).get("allow") or []:
        path = str(entry.get("path") or "").strip() if isinstance(entry, dict) else ""
        reason = str(entry.get("reason") or "").strip() if isinstance(entry, dict) else ""
        if not path or not reason:
            problems.append(f"leaks.allow: an entry needs a \"path\" and a non-empty \"reason\"; "
                            f"got {json.dumps(entry, ensure_ascii=False)}")
    return cfg, problems


# --------------------------------------------------------------------------- model


@dataclass(frozen=True)
class Finding:
    gate: str
    path: str
    line: int | None
    message: str
    advisory: bool = False

    def render(self) -> str:
        where = self.path if self.line is None else f"{self.path}:{self.line}"
        return f"  {where}: {self.message}"


@dataclass
class Result:
    gate: str
    findings: list[Finding]
    count: int
    detail: str
    advisory: bool = False


@dataclass
class Leaf:
    path: Path
    rel: str
    id: str
    brief: str
    lines: list[str]
    status: str = ""
    superseded_by: str = ""
    evidence: str = ""
    expires: str = ""


@dataclass
class Topic:
    name: str
    dir: Path
    readme: Path
    families: list[Path] = field(default_factory=list)


SEPARATOR_CELL = re.compile(r"^:?-{2,}:?$")
HEADER_WORDS = ("id", "topic", "what", "leaf")
FILE_HEADERS = ("leaf", "leaves", "file", "files", "filename")
BRIEF_HEADERS = ("what", "what it answers", "answers")


def split_row(text: str) -> list[str]:
    return [cell.strip() for cell in text.strip().strip("|").split("|")]


def is_separator(cells: list[str]) -> bool:
    filled = [cell for cell in cells if cell]
    return bool(filled) and all(SEPARATOR_CELL.match(cell) for cell in filled)


def is_header_word(cells: list[str]) -> bool:
    return bool(cells) and cells[0].strip("`").strip().lower() in HEADER_WORDS


def row_lines(lines: list[str]) -> list[tuple[int, list[str]]]:
    return [(number, split_row(raw.strip())) for number, raw in enumerate(lines, 1)
            if raw.strip().startswith("|")]


def table_parts(lines: list[str],
                offset: int = 0) -> list[tuple[list[str] | None, list[tuple[int, list[str]]]]]:
    """Every markdown table as (header cells or None, body rows with real line numbers).

    A header is the row-line a separator line follows - the markdown definition - so the header's
    column names are available to the caller and the header itself is never a body row. A run of rows
    with no separator anywhere is one headerless table: there is no column name to read, and a caller
    falls back to the documented column order rather than inventing one.
    """
    lines_of = row_lines(lines)
    starts = [index for index in range(len(lines_of) - 1)
              if is_separator(lines_of[index + 1][1]) and not is_separator(lines_of[index][1])]
    if not starts:
        rows = [(number + offset, cells) for number, cells in lines_of
                if not is_separator(cells) and not is_header_word(cells)]
        return [(None, rows)]
    tables = []
    for position, start in enumerate(starts):
        end = starts[position + 1] if position + 1 < len(starts) else len(lines_of)
        header = lines_of[start][1]
        rows = [(number + offset, cells) for number, cells in lines_of[start + 1:end]
                if not is_separator(cells)]
        tables.append((header, rows))
    return tables


def table_rows(lines: list[str]) -> list[tuple[int, list[str]]]:
    """Body rows of every markdown table; header and separator lines dropped."""
    return [row for _, rows in table_parts(lines) for row in rows]


def section_parts(lines: list[str],
                  heading: str) -> list[tuple[list[str] | None, list[tuple[int, list[str]]]]]:
    """Every table inside one `## heading`, with real line numbers."""
    start = None
    for index, raw in enumerate(lines):
        match = HEADING.match(raw)
        if match and f"## {match.group(1)}" == heading:
            start = index + 1
            break
    if start is None:
        return []
    end = len(lines)
    for index in range(start, len(lines)):
        if HEADING.match(lines[index]):
            end = index
            break
    return table_parts(lines[start:end], offset=start)


def section_rows(lines: list[str], heading: str) -> list[tuple[int, list[str]]]:
    """Body rows of the tables inside one `## heading`, with real line numbers."""
    return [row for _, rows in section_parts(lines, heading) for row in rows]


def header_name(cell: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z ]", " ", cell.strip().strip("`").lower())).strip()


def file_column(header: list[str] | None) -> int | None:
    """Index of the column naming a leaf file, from the header row - or None when none names one."""
    if not header:
        return None
    for index, cell in enumerate(header):
        name = header_name(cell)
        if name in FILE_HEADERS or "leaf" in name or "file" in name:
            return index
    return None


def leaf_column(header: list[str] | None) -> int | None:
    """Index of the column naming a leaf file, from the header row - or None if none names one.

    `Leaf`, `Leaves`, `File` and any header containing one of those words win over `id`, because the
    row's *file name* is what the gate resolves: `| id | Leaf | Brief |` puts the id first and the file
    second, and reading the id as the file reports a leaf as missing. `id` is used only when no column
    names a file.
    """
    if not header:
        return None
    column = file_column(header)
    if column is not None:
        return column
    for index, cell in enumerate(header):
        if header_name(cell) == "id":
            return index
    return None


def cannot_index(header: list[str] | None) -> bool:
    """True when the header names no file column and the only identity it offers is `id`.

    An `id` cell is an identity, never a file name: resolving it as one reports the row's leaf as
    missing and the leaf as unlisted, two false findings replacing one true fact. Such a table cannot
    index leaves, and every gate reading it says that once instead of resolving its rows.
    """
    return bool(header) and file_column(header) is None and leaf_column(header) is not None


def header_text(header: list[str] | None) -> str:
    """The header row as a reader sees it, for a finding that has to name what it read."""
    return " | ".join(cell.strip() for cell in header or [])


def brief_column(header: list[str] | None, leaf: int) -> int:
    """Index of the column saying what the leaf answers; the one after the leaf when it is unlabelled."""
    for index, cell in enumerate(header or []):
        name = header_name(cell)
        if "brief" in name or name in BRIEF_HEADERS:
            return index
    return leaf + 1


LINK_CELL = re.compile(r"^\s*\[[^\]]*\]\(\s*([^)\s]+)[^)]*\)\s*$")


def cell_name(cell: str) -> str:
    """The file name a table cell names: a markdown link's target, else the cell's own text.

    ``[`01-clusters.md`](./01-clusters.md)`` is the ordinary way to write a link in a table, and reading
    the whole cell as a file name reported every such row as a missing file. A cell with no link keeps
    today's reading exactly: backticks stripped, whitespace trimmed.
    """
    text = cell.strip()
    link = LINK_CELL.match(text)
    if link:
        text = link.group(1)
    text = text.strip("`").strip().split("#")[0]
    return text[2:] if text.startswith("./") else text


def index_cell(ctx: "Ctx", index: Path, cell: str) -> tuple[str, str]:
    """Resolve one leaf-index cell to a name relative to the index's own folder.

    Folder-relative is tried first, so every form accepted before keeps its reading. A path from the
    tree root that resolves to a file inside that folder is accepted too: a host whose convention is
    root-relative citations writes `context/topics/<topic>/<leaf>.md` in the table, and joining that
    onto the index folder reported a correct row as missing.

    Returns (name, problem). `problem` is "" when the cell names a file in the folder, "missing" when
    no file is found, and "outside" when a tree-root path exists but resolves outside the folder.
    """
    if (index.parent / cell).exists():
        return cell, ""
    target = ctx.root / cell
    if target.exists():
        try:
            inside = target.resolve().relative_to(index.parent.resolve()).as_posix()
        except ValueError:
            return cell, "outside"
        return inside, ""
    return cell, "missing"


def rule_blocks(lines: list[str]) -> list[tuple[int, list[str]]]:
    """Top-level list items with their indented continuation lines."""
    blocks: list[tuple[int, list[str]]] = []
    current = None
    for number, raw in enumerate(lines, 1):
        if RULE_START.match(raw) and not raw[:1].isspace():
            current = [raw]
            blocks.append((number, current))
        elif current is not None and raw.strip() and raw[:1].isspace():
            current.append(raw)
        elif not raw.strip():
            current = None
    return blocks


def parse_leaf(text: str) -> tuple[str, str, str, str, str, str]:
    """`id`, `brief`, `status`, `superseded_by`, `evidence` and `expires`: frontmatter or first lines."""
    lines = text.splitlines()
    body = lines
    if lines and lines[0].strip() == "---":
        for index in range(1, len(lines)):
            if lines[index].strip() == "---":
                body = lines[1:index]
                break
    found: dict[str, str] = {}
    for raw in body:
        match = re.match(r"^(id|brief|status|superseded_by|evidence|expires):\s*(.*?)\s*$", raw)
        if match and match.group(1) not in found:
            found[match.group(1)] = match.group(2)
    return (found.get("id", ""), found.get("brief", ""),
            unquote(found.get("status", "")), unquote(found.get("superseded_by", "")),
            unquote(found.get("evidence", "")), unquote(found.get("expires", "")))


def unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1].strip()
    return value


class Ctx:
    def __init__(self, root: Path, cfg: dict):
        self.root = root
        self.cfg = cfg
        self.tree_root = (root / cfg["memory"]).parent
        self.topics_dir = root / cfg["topics_dir"]
        # Compiled once, in one place: every gate that asks "is this a leaf" asks this pattern.
        self.leaf_file = re.compile(str(cfg["leaf_pattern"]))
        self._leaf_warned = False
        self.topics = self._topics()
        self.leaves = self._leaves()

    def _topics(self) -> list[Topic]:
        if not self.topics_dir.is_dir():
            return []
        topics = []
        for entry in sorted(self.topics_dir.iterdir()):
            if not entry.is_dir() or entry.name.startswith("."):
                continue
            families = sorted(p for p in entry.iterdir() if p.is_dir() and (p / "README.md").exists())
            topics.append(Topic(entry.name, entry, entry / "README.md", families))
        return topics

    def _leaves(self) -> list[Leaf]:
        leaves = []
        for path in sorted(self.topics_dir.rglob("*.md")):
            if not self.leaf_file.match(path.name):
                continue
            text = self.read(path) or ""
            ident, brief, status, superseded_by, evidence, expires = parse_leaf(text)
            leaves.append(Leaf(path, self.rel(path), ident, brief, text.splitlines(),
                               status, superseded_by, evidence, expires))
        return leaves

    def leaf_warning(self) -> Finding | None:
        """The liveness finding, reported once per run by the first leaf gate that asks.

        A tree of numbered notes under the default `^L-\\d{4}` has no leaves at all, and the leaf gates
        then measure nothing while printing `ok`. Advisory, not blocking: a fully drained tree is
        legitimately leaf-free, and failing a correct drain teaches an operator to switch a gate off.
        """
        if self._leaf_warned:
            return None
        self._leaf_warned = True
        if not self.topics_dir.is_dir() or self.leaves:
            return None
        files = [path for path in self.topics_dir.rglob("*") if path.is_file()]
        if not files:
            return None
        return Finding("", self.rel(self.topics_dir), None,
                       f'leaf_pattern "{self.cfg["leaf_pattern"]}" matches none of {len(files)} files '
                       f'under {self.rel(self.topics_dir)}; the leaf gates checked nothing', advisory=True)

    def rel(self, path: Path) -> str:
        try:
            return path.relative_to(self.root).as_posix()
        except ValueError:
            return path.as_posix()

    def read(self, path: Path) -> str | None:
        try:
            return path.read_text(encoding="utf-8")
        except OSError:
            return None

    def topics_of(self, topic: Topic) -> list[Leaf]:
        return [leaf for leaf in self.leaves if topic.dir in leaf.path.parents]


def topic_verified(readme: Path) -> str:
    try:
        text = readme.read_text(encoding="utf-8")
    except OSError:
        return ""
    match = VERIFIED_RE.search(text)
    return match.group(1) if match else ""


def zero(gate: str, where: str, what: str, exists: bool = True) -> Result:
    """Zero subjects, reported rather than silently passed.

    The liveness rule exists because a gate that scanned nothing used to print OK. Reporting the
    count is that rule; failing the run is right only when the reason is a misconfiguration. So an
    absent location blocks - the config points where the tree has nothing - while a location that
    exists and is legitimately empty passes with its count printed: a fresh install before its first
    topic, a drained topic whose leaves have been archived. Neither case is silent, and neither
    teaches an operator to switch a correct gate off.
    """
    if exists:
        return Result(gate, [], 0, f"0 {what} - nothing here yet")
    return Result(gate, [Finding(gate, where, None,
                                 f"0 {what}; that location does not exist, and a gate that scanned "
                                 f"nothing has not passed")], 0, f"0 {what}")


# ---------------------------------------------------------------------- the gates


def archive_root(ctx: Ctx) -> str:
    """The archive root as a register row writes it: no leading or trailing slash."""
    return str(ctx.cfg.get("archive_dir") or "context/archive").strip("/").rstrip("/")


def row_target(ctx: Ctx, raw: str) -> tuple[str, str]:
    """("live" | "drained", name) for a register row's first cell.

    A live row names a folder under `topics_dir`; a drained row names a folder under `archive_dir`. A bare
    name reads as live, so a register written before addresses existed still resolves.
    """
    address = raw.strip("`").strip().rstrip("/")
    for kind, prefix in (("live", ctx.rel(ctx.topics_dir).rstrip("/")), ("drained", archive_root(ctx))):
        if address == prefix or address.startswith(prefix + "/"):
            return kind, address[len(prefix):].strip("/")
    return "live", address.split("/")[-1]


def gate_register(ctx: Ctx) -> Result:
    gate = "register"
    index = ctx.root / ctx.cfg["index_of_topics"]
    folders = {topic.name: topic for topic in ctx.topics}
    archive = archive_root(ctx)
    text = ctx.read(index)
    rows = []
    findings = []
    drained = 0
    if text is None:
        findings.append(Finding(gate, ctx.rel(index), None, "register file not found"))
    else:
        for number, cells in table_rows(text.splitlines()):
            raw = cells[0].strip("`").strip()
            when = cells[-1].strip("`") if len(cells) > 1 else ""
            rows.append((number, raw, when))
    for number, raw, when in rows:
        kind, name = row_target(ctx, raw)
        if kind == "drained":
            drained += 1
            if not name:
                findings.append(Finding(gate, ctx.rel(index), number,
                                        f'row names "{raw}", the archive root itself, which is not a topic'))
                continue
            if not (ctx.root / archive / name).is_dir():
                findings.append(Finding(gate, ctx.rel(index), number,
                                        f'row names "{raw}", an archive folder that does not exist'))
            if not when:
                findings.append(Finding(gate, ctx.rel(index), number,
                                        f'drained row "{name}" has no date; a receipt needs the day it was checked'))
            if name in folders:
                findings.append(Finding(gate, ctx.rel(index), number,
                                        f'drained row "{name}" also has a folder under {ctx.rel(ctx.topics_dir)}; '
                                        "the drain deletes it - a receipt and a live topic cannot share a name"))
            continue
        if name not in folders:
            findings.append(Finding(gate, ctx.rel(index), number, f'row names "{raw}", no such folder'))
            continue
        readme = folders[name].readme
        if not readme.exists():
            findings.append(Finding(gate, ctx.rel(index), number,
                                    f"{name}/README.md is missing, so this row's date was not checked"))
            continue
        verified = topic_verified(readme)
        if not verified:
            findings.append(Finding(gate, ctx.rel(index), number,
                                    f'{name}/README.md has no "Verified:" line at the start of a line, so this '
                                    "row's date was not checked; a date at the end of a line does not count"))
            continue
        if when and when != verified:
            findings.append(Finding(gate, ctx.rel(index), number,
                                    f"row date {when} differs from {name}/README.md Verified: {verified}"))
    seen: dict[tuple[str, str], list[int]] = {}
    for number, raw, _ in rows:
        seen.setdefault(row_target(ctx, raw), []).append(number)
    for (kind, name), numbers in seen.items():
        if len(numbers) > 1:
            findings.append(Finding(gate, ctx.rel(index), numbers[1],
                                    f'duplicate {kind} rows for "{name}"'))
    for name, topic in sorted(folders.items()):
        if ("live", name) not in seen:
            findings.append(Finding(gate, ctx.rel(topic.dir), None, "folder has no row; add one dated row"))
    count = len(rows) + len(folders)
    if count == 0:
        return zero(gate, ctx.rel(index), "rows and folders", ctx.topics_dir.is_dir())
    return Result(gate, findings, count, f"{len(rows)} rows, {len(folders)} folders, {drained} drained")


def gate_leaf_index(ctx: Ctx) -> Result:
    gate = "leaf-index"
    findings = []
    scanned = 0
    for topic in ctx.topics:
        if not topic.readme.exists():
            findings.append(Finding(gate, ctx.rel(topic.dir), None,
                                    "topic has no README.md, so nothing indexes it"))
            continue
        indexes = [topic.readme] + [family / "README.md" for family in topic.families]
        for index in indexes:
            lines = (ctx.read(index) or "").splitlines()
            if index == topic.readme:
                tables = section_parts(lines, "## Leaves") or [(None, [])]
            else:
                tables = []
                for header, rows in table_parts(lines):
                    if leaf_column(header) is not None:
                        tables = [(header, rows)]
                        break
            if not tables:
                continue
            scanned += 1
            blind = [header for header, _ in tables if cannot_index(header)]
            if blind:
                findings.append(Finding(gate, ctx.rel(index), None,
                                        f'no column names a file, so this table cannot index leaves; '
                                        f'its header is "{header_text(blind[0])}"'))
                continue
            listed = []
            for header, rows in tables:
                column = leaf_column(header)
                if column is None:
                    column = 1
                for number, cells in rows:
                    if len(cells) <= column:
                        continue
                    raw = cell_name(cells[column])
                    leaf_name, problem = index_cell(ctx, index, raw)
                    listed.append(leaf_name)
                    if problem == "outside":
                        findings.append(Finding(gate, ctx.rel(index), number,
                                                f'row names "{raw}", which resolves outside '
                                                f"{ctx.rel(index.parent)}/"))
                    elif problem == "missing":
                        findings.append(Finding(gate, ctx.rel(index), number,
                                                f'row names "{leaf_name}", no such file'))
            for leaf in ctx.leaves:
                if leaf.path.parent == index.parent and leaf.path.name not in listed:
                    findings.append(Finding(gate, leaf.rel, None, f"no row in {ctx.rel(index)}"))
        for family in sorted(p for p in topic.dir.iterdir() if p.is_dir()):
            owned = [p for p in family.glob("*.md") if ctx.leaf_file.match(p.name)]
            if owned and not (family / "README.md").exists():
                for leaf in owned:
                    findings.append(Finding(gate, ctx.rel(leaf), None,
                                            f"leaf sits in {ctx.rel(family)}/, which has no README.md"))
    if scanned == 0:
        return zero(gate, ctx.rel(ctx.topics_dir), "topic READMEs", ctx.topics_dir.is_dir())
    stale = ctx.leaf_warning()
    if stale is not None:
        findings.append(stale)
    return Result(gate, findings, scanned, f"{len(ctx.topics)} topics, {len(ctx.leaves)} leaves")


def is_superseded(leaf: Leaf) -> bool:
    return leaf.status.casefold() == "superseded"


def topic_of(ctx: Ctx, leaf: Leaf) -> Topic | None:
    return next((topic for topic in ctx.topics if topic.dir in leaf.path.parents), None)


def superseded_names_leaf(ctx: Ctx, leaf: Leaf, value: str) -> bool:
    """True when `superseded_by` names another leaf in this topic by id, file name or path."""
    topic = topic_of(ctx, leaf)
    pool = ctx.topics_of(topic) if topic else [other for other in ctx.leaves
                                                if other.path.parent == leaf.path.parent]
    wanted = value.strip().strip("`").strip().replace("\\", "/").casefold()
    if wanted.startswith("./"):
        wanted = wanted[2:]
    for other in pool:
        if other is leaf:
            continue
        names = {other.id, other.path.name, other.path.stem}
        if topic:
            try:
                names.add(other.path.relative_to(topic.dir).as_posix())
            except ValueError:
                pass
        if any(name and name.casefold() == wanted for name in names):
            return True
    return False


def leaf_id_message(cfg: dict, leaf: Leaf, match: "re.Match[str] | None") -> str:
    """What a leaf's id must be, stated in the terms of the `leaf_pattern` actually in force.

    The rule is `id == the pattern's match` or `id == the file stem`. A hardcoded `L-####` told a host
    numbering its notes `NN-name.md` to add an id shape its own config says it does not use.
    """
    pattern = str(cfg["leaf_pattern"])
    if pattern == LEAF_PATTERN:
        lead = "no `id: L-####` in the frontmatter or the first two lines"
    else:
        lead = f'no leaf id in the frontmatter or the first two lines; `leaf_pattern` is "{pattern}"'
    matched = f"`{match.group(0)}`" if match else "the file name"
    return f"{lead}: the id must be {matched} (what `leaf_pattern` matches) or the file stem `{leaf.path.stem}`"


def gate_shape(ctx: Ctx) -> Result:
    gate = "shape"
    findings = []
    examined = 0
    for leaf in ctx.leaves:
        examined += 1
        match = ctx.leaf_file.match(leaf.path.name)
        if not leaf.id:
            findings.append(Finding(gate, leaf.rel, 1, leaf_id_message(ctx.cfg, leaf, match)))
        elif match and leaf.id != match.group(0) and leaf.id != leaf.path.stem:
            findings.append(Finding(gate, leaf.rel, 1,
                                    f"id {leaf.id} does not match the file name ({match.group(0)})"))
        if not leaf.brief:
            findings.append(Finding(gate, leaf.rel, 2,
                                    "no `brief:`; the index cannot say what this leaf answers"))
        if is_superseded(leaf):
            if not leaf.superseded_by.strip():
                findings.append(Finding(gate, leaf.rel, 1,
                                        "status: superseded without superseded_by:; name the leaf that replaced it"))
        elif leaf.superseded_by.strip():
            findings.append(Finding(gate, leaf.rel, 1,
                                    "superseded_by: is set without status: superseded"))
        if leaf.superseded_by.strip() and not superseded_names_leaf(ctx, leaf, leaf.superseded_by):
            topic = topic_of(ctx, leaf)
            where = topic.name if topic else ctx.rel(leaf.path.parent)
            findings.append(Finding(gate, leaf.rel, 1,
                                    f'superseded_by "{leaf.superseded_by}" names no leaf in {where}'))
    for topic in ctx.topics:
        handoff = topic.dir / "HANDOFF.md"
        if handoff.exists():
            examined += 1
            if not re.search(r"(?m)^##\s+Now\s*$", ctx.read(handoff) or ""):
                findings.append(Finding(gate, ctx.rel(handoff), None,
                                        'no "## Now" heading; the next session has no first action'))
        readme = ctx.read(topic.readme)
        if readme is not None:
            examined += 1
            for header, rows in section_parts(readme.splitlines(), "## Leaves"):
                if cannot_index(header):
                    continue
                column = leaf_column(header)
                if column is None:
                    column = 1
                brief = brief_column(header, column)
                for number, cells in rows:
                    if len(cells) <= brief or cells[brief].strip("`").strip():
                        continue
                    findings.append(Finding(gate, ctx.rel(topic.readme), number,
                                            "leaf row has no brief; the table exists so the leaf stays shut"))
        decisions = topic.dir / "decisions.md"
        if decisions.exists():
            examined += 1
            for number, cells in table_rows((ctx.read(decisions) or "").splitlines()):
                ident = cells[0].strip("`").strip()
                if not DECISION_RE.match(ident):
                    findings.append(Finding(gate, ctx.rel(decisions), number,
                                            f'row starts with "{ident}", not a `D-####` id'))
    memory = ctx.tree_root / "MEMORY.md"
    if memory.exists():
        examined += 1
        lines = (ctx.read(memory) or "").splitlines()
        for index, raw in enumerate(lines):
            if not RULE_START.match(raw) or raw[:1].isspace():
                continue
            after = index + 1
            if (after < len(lines) and lines[after].strip() and lines[after][:1].isspace()
                    and not RULE_START.match(lines[after])):
                findings.append(Finding(gate, ctx.rel(memory), index + 1,
                                        "entry continues onto a second line; a fact is one line, its body is a leaf"))
    index_file = ctx.root / ctx.cfg["index_of_topics"]
    if index_file.exists():
        examined += 1
        for number, cells in table_rows((ctx.read(index_file) or "").splitlines()):
            when = cells[-1].strip("`") if len(cells) > 1 else ""
            if not DATE_RE.match(when):
                findings.append(Finding(gate, ctx.rel(index_file), number,
                                        f'row has no date ({when or "empty"}); expected YYYY-MM-DD'))
    if examined == 0:
        return zero(gate, ctx.rel(ctx.tree_root), "files", ctx.tree_root.is_dir())
    stale = ctx.leaf_warning()
    if stale is not None:
        findings.append(stale)
    return Result(gate, findings, examined, f"{examined} files")


def gate_caps(ctx: Ctx) -> Result:
    gate = "caps"
    findings = []
    examined = 0

    def check(path: Path, spec: dict) -> None:
        nonlocal examined
        if not spec or not path.exists():
            return
        examined += 1
        lines = (ctx.read(path) or "").splitlines()
        budget = spec.get("max_lines")
        if budget and len(lines) > budget:
            findings.append(Finding(gate, ctx.rel(path), None,
                                    f"{len(lines)} lines, max {budget}; {spec.get('over', 'trim it')}"))
        longest = spec.get("max_entry_chars")
        if longest:
            for number, line in enumerate(lines, 1):
                if line.startswith("- ") and len(line) > longest:
                    findings.append(Finding(gate, ctx.rel(path), number,
                                            f"entry is {len(line)} characters, max {longest}; "
                                            "move the detail to a leaf and keep the pointer"))
        budget = spec.get("max_rules")
        if budget:
            blocks = rule_blocks(lines)
            if len(blocks) > budget:
                findings.append(Finding(gate, ctx.rel(path), None,
                                        f"{len(blocks)} rules, max {budget}; {spec.get('over', 'prune')}"))
            longest = spec.get("max_rule_chars")
            if longest:
                for number, block in blocks:
                    size = sum(len(part) for part in block)
                    if size > longest:
                        findings.append(Finding(gate, ctx.rel(path), number,
                                                f"rule is {size} characters, max {longest}"))
    overrides = ctx.cfg.get("topic_artefacts") or {}
    if not isinstance(overrides, dict):
        overrides = {}
    for topic in ctx.topics:
        own = overrides.get(topic.name) if isinstance(overrides.get(topic.name), dict) else {}
        for name, spec in ctx.cfg["artefacts"].items():
            check(topic.dir / name, {**spec, **(own.get(name) or {})})
        readme = ctx.read(topic.readme)
        if readme is not None:
            rows = section_rows(readme.splitlines(), "## Leaves")
            if len(rows) > FAN_OUT:
                findings.append(Finding(gate, ctx.rel(topic.readme), None,
                                        f"{len(rows)} leaves, fan-out is {FAN_OUT}; add a family index and group within it"))
    for topic_name, files in overrides.items():
        if not (ctx.topics_dir / str(topic_name)).is_dir():
            findings.append(Finding(gate, "context.config.json", None,
                                    f'topic_artefacts "{topic_name}" names no topic'))
            continue
        for file_name in files if isinstance(files, dict) else {}:
            if file_name not in ctx.cfg["artefacts"]:
                findings.append(Finding(gate, "context.config.json", None,
                                        f'topic_artefacts "{topic_name}": "{file_name}" is not an artefacts entry'))
    budget = int(ctx.cfg["leaves"]["max_lines"])
    family_budget = int(ctx.cfg["leaves"].get("family_max_lines", budget))
    for leaf in ctx.leaves:
        examined += 1
        topic = topic_of(ctx, leaf)
        in_family = topic is not None and leaf.path.parent != topic.dir
        limit = family_budget if in_family else budget
        if len(leaf.lines) > limit:
            remedy = ("a family leaf may be long - split it into a sub-index" if in_family
                      else "a leaf is a conclusion, not a diary")
            findings.append(Finding(gate, leaf.rel, None,
                                    f"{len(leaf.lines)} lines, max {limit}; {remedy}"))
    for name, spec in ctx.cfg["root_artefacts"].items():
        check(ctx.tree_root / name, spec)
    if examined == 0:
        return zero(gate, ctx.rel(ctx.tree_root), "artefacts", ctx.tree_root.is_dir())
    stale = ctx.leaf_warning()
    if stale is not None:
        findings.append(stale)
    return Result(gate, findings, examined, f"{examined} artefacts")


def gate_briefs(ctx: Ctx) -> Result:
    gate = "briefs"
    threshold = float(ctx.cfg["briefs"]["threshold"])
    findings = []
    briefs = 0
    for topic in ctx.topics:
        lines = (ctx.read(topic.readme) or "").splitlines()
        row_line = {}
        for header, rows in section_parts(lines, "## Leaves"):
            if cannot_index(header):
                continue
            column = leaf_column(header)
            if column is None:
                column = 1
            for number, cells in rows:
                if len(cells) > column:
                    name, _ = index_cell(ctx, topic.readme, cell_name(cells[column]))
                    row_line[name] = number
        own = [leaf for leaf in ctx.topics_of(topic) if leaf.brief]
        briefs += len(own)
        compared = [leaf for leaf in own if not is_superseded(leaf)]
        for index, first in enumerate(compared):
            for second in compared[index + 1:]:
                ratio = SequenceMatcher(None, first.brief.lower(), second.brief.lower()).ratio()
                if ratio < threshold:
                    continue
                number = row_line.get(second.path.name)
                where = ctx.rel(topic.readme) if number else second.rel
                findings.append(Finding(gate, where, number,
                                        f"brief of {second.id or second.path.stem} is {ratio:.2f} similar to "
                                        f"{first.id or first.path.stem}; one conclusion, two leaves?"))
    if not ctx.topics:
        return zero(gate, ctx.rel(ctx.topics_dir), "topics", ctx.topics_dir.is_dir())
    stale = ctx.leaf_warning()
    if stale is not None:
        findings.append(stale)
    return Result(gate, findings, len(ctx.topics), f"{briefs} briefs in {len(ctx.topics)} topics")


def git_date(root: Path, rel: str) -> str | None:
    try:
        done = subprocess.run(["git", "-C", str(root), "log", "-1", "--format=%cs", "--", rel],
                              capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    out = done.stdout.strip()
    return out if DATE_RE.match(out) else None


def git_blob_hash(root: Path, path: Path) -> str | None:
    """The hash git would store for the file, so line-ending rules do not change the answer."""
    try:
        done = subprocess.run(["git", "-C", str(root), "hash-object", "--", str(path)],
                              capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def freshness_findings(ctx: Ctx, gate: str) -> list[Finding]:
    """A leaf's own claims about when to re-read it: `evidence:` files and an `expires:` day."""
    findings = []
    root = ctx.root.resolve()
    for leaf in ctx.leaves:
        if is_superseded(leaf):
            continue

        def report(message: str) -> None:
            findings.append(Finding(gate, leaf.rel, None, message))

        if leaf.expires:
            try:
                expired = date.fromisoformat(leaf.expires) < date.today()
            except ValueError:
                report(f'expires: "{leaf.expires}" is not a YYYY-MM-DD date')
            else:
                if expired:
                    report(f"expired {leaf.expires}; re-read the leaf, then move the date or supersede it")
        for entry in filter(None, (part.strip() for part in leaf.evidence.split(","))):
            name, _, recorded = entry.rpartition("@")
            if not name or not re.fullmatch(r"[0-9a-f]{7,64}", recorded):
                report(f'evidence "{entry}" is not <path>@<hash> with at least 7 hex characters')
                continue
            path = (root / name).resolve()
            if not path.is_relative_to(root):
                report(f'evidence "{name}" is outside this tree')
            elif not path.is_file():
                report(f'evidence "{name}" is gone; re-read the leaf')
            else:
                current = git_blob_hash(root, path)
                if current is None:
                    report(f'evidence "{name}" could not be hashed; git is unavailable')
                elif not current.startswith(recorded):
                    report(f'evidence "{name}" changed since it was read ({recorded[:7]} -> {current[:7]}); '
                           "re-read the leaf, then record the new hash")
    return findings


def git_shallow(root: Path) -> bool:
    """True when the clone is shallow, so no file's last-commit date can be trusted.

    In a depth-1 clone the boundary commit has no parent, so git presents it as the root commit that
    added every file and `git log -1 -- <path>` returns that one commit's date for every path. The
    `undated == len(leaves)` guard never fires there, because nothing is undated - which is why the
    caller must ask this question *before* comparing any date.
    """
    try:
        done = subprocess.run(["git", "-C", str(root), "rev-parse", "--is-shallow-repository"],
                              capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        done = None
    if done is not None and done.returncode == 0:
        answer = done.stdout.strip().lower()
        if answer in ("true", "false"):
            return answer == "true"
    # git older than 2.15 has no such query: the marker file is the only signal it offers.
    try:
        done = subprocess.run(["git", "-C", str(root), "rev-parse", "--git-dir"],
                              capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return False
    if done.returncode != 0:
        return False
    git_dir = Path(done.stdout.strip() or ".git")
    if not git_dir.is_absolute():
        git_dir = root / git_dir
    return (git_dir / "shallow").exists()


def gate_verified(ctx: Ctx) -> Result:
    gate = "verified"
    findings = []
    undated_leaves: list[Leaf] = []
    for topic in ctx.topics:
        where = ctx.rel(topic.readme)
        if not topic.readme.exists():
            findings.append(Finding(gate, where, None,
                                    "README.md is missing, so this topic was not dated"))
        elif not topic_verified(topic.readme):
            findings.append(Finding(gate, where, None,
                                    'no "Verified:" line at the start of a line, so this topic was not dated; '
                                    "a date at the end of a line does not count"))
    findings.extend(freshness_findings(ctx, gate))
    dated = [topic for topic in ctx.topics if topic_verified(topic.readme)]
    if not dated:
        if not ctx.topics:
            return zero(gate, ctx.rel(ctx.topics_dir), "dated topics")
        return Result(gate, findings, 0, f"0 dated topics, {len(ctx.topics)} without a readable date")
    if git_shallow(ctx.root):
        findings.append(Finding(gate, ctx.rel(ctx.tree_root), None,
                                "the clone is shallow, so the last-commit date git reports for a leaf "
                                "is the clone boundary's, not the leaf's; no date was checked. "
                                "Fetch the full history and run again (fetch-depth: 0 on checkout, or "
                                "git fetch --unshallow); a host that cannot provide history can list "
                                "verified in checks_advisory"))
        stale = ctx.leaf_warning()
        if stale is not None:
            findings.append(stale)
        return Result(gate, findings, len(dated),
                      f"{len(dated)} dated topics, no date compared: shallow clone")
    scanned = 0
    for topic in dated:
        verified = topic_verified(topic.readme)
        scanned += 1
        newest = None
        newest_leaf = None
        for leaf in ctx.topics_of(topic):
            when = git_date(ctx.root, leaf.rel)
            if when is None:
                undated_leaves.append(leaf)
                continue
            if newest is None or when > newest:
                newest, newest_leaf = when, leaf
        if newest and newest > verified:
            days = (date.fromisoformat(newest) - date.fromisoformat(verified)).days
            findings.append(Finding(gate, ctx.rel(topic.readme), None,
                                    f"Verified: {verified}, {days} days behind "
                                    f"{newest_leaf.id or newest_leaf.path.stem} ({newest})"))
    if scanned == 0:
        return zero(gate, ctx.rel(ctx.topics_dir), "dated topics")
    if undated_leaves and len(undated_leaves) == len(ctx.leaves):
        findings.append(Finding(gate, ctx.rel(ctx.tree_root), None,
                                f"git history unavailable for all {len(undated_leaves)} leaves, "
                                "so no date was checked"))
    else:
        for leaf in undated_leaves:
            findings.append(Finding(gate, leaf.rel, None,
                                    "no commit history yet (untracked or uncommitted), so no date was "
                                    "checked; a commit dates it"))
    stale = ctx.leaf_warning()
    if stale is not None:
        findings.append(stale)
    return Result(gate, findings, scanned,
                  f"{scanned} dated topics, {len(undated_leaves)} leaves without history")


def path_like(token: str) -> bool:
    """A citation is a relative path with a file suffix; a bare name is prose."""
    if any(ch in token for ch in "*{}<> :|") or "://" in token:
        return False
    if token.startswith("#") or token.startswith("-") or "/" not in token:
        return False
    last = token.rstrip("/").split("/")[-1]
    return last.lower().endswith(PATH_SUFFIXES)


def resolves(ctx: Ctx, source: Path, token: str) -> bool:
    token = token.strip().strip("`").split("#")[0]
    if not token:
        return True
    bases = [ctx.tree_root, ctx.tree_root.parent, source.parent, ctx.root]
    return any((base / token).exists() for base in bases)


def accepts_absent(entry: str, token: str) -> bool:
    """A citation matches an `accepted_absent` entry as an exact path, a prefix, or a glob."""
    prefix = entry.rstrip("/")
    if token in (entry, prefix) or token.startswith(prefix + "/"):
        return True
    return fnmatch.fnmatchcase(token, entry)


def gate_pointers(ctx: Ctx) -> Result:
    gate = "pointers"
    findings = []
    tokens = 0
    accepted = 0
    entries = [str(entry) for entry in ctx.cfg.get("accepted_absent") or []]
    used: set[str] = set()
    files = [ctx.root / ctx.cfg["memory"], ctx.root / ctx.cfg["root_rules"],
             ctx.root / ctx.cfg["entry_file"]] + [topic.readme for topic in ctx.topics]
    for path in files:
        text = ctx.read(path)
        if text is None:
            continue
        for number, raw in enumerate(text.splitlines(), 1):
            for token in BACKTICK.findall(raw):
                if not path_like(token):
                    continue
                tokens += 1
                clean = token.strip().strip("`").split("#")[0]
                if clean.startswith(("~/", "$HOME/")):
                    accepted += 1
                    continue
                hit = next((entry for entry in entries if accepts_absent(entry, clean)), None)
                if hit is not None:
                    used.add(hit)
                    accepted += 1
                    continue
                if not resolves(ctx, path, token):
                    findings.append(Finding(gate, ctx.rel(path), number, f'"{token}" does not resolve'))
    for entry in entries:
        if entry not in used:
            findings.append(Finding(gate, "context.config.json", None,
                                    f'accepted_absent entry "{entry}" matched no citation'))
    if tokens == 0:
        return zero(gate, ctx.rel(ctx.tree_root), "cited paths", ctx.tree_root.is_dir())
    detail = f"{tokens} cited paths in {len(files)} files"
    if accepted:
        detail += f", {accepted} accepted absent"
    return Result(gate, findings, tokens, detail)


def leaves_tree(ctx: Ctx, source: Path, token: str) -> str:
    """The reason a backticked token leaves the tree, or "" when it stays inside."""
    if not token:
        return ""
    if LEAK_ABS.match(token):
        return "is an absolute or home-relative path; a citation must resolve inside this repo"
    flat = token.replace("\\", "/")
    if ".." not in flat.split("/"):
        return ""
    try:
        resolved = os.path.normpath(os.path.join(str(source.parent), flat))
        inside = os.path.commonpath([str(ctx.root), resolved]) == str(ctx.root)
    except ValueError:
        inside = False
    if inside:
        return ""
    return "escapes the tree; a citation must resolve inside this repo"


def gate_leaks(ctx: Ctx) -> Result:
    """No citation leaves the tree, and no denied name appears in it.

    Rule 2 of `CONTRIBUTING.md` as a shape: an absolute path, a home-relative one, a `..` that resolves
    outside the root, or a term from the host's own untracked deny file. Whether an in-tree relative citation
    exists in *arbitrary* prose is deliberately unchecked - a document about another tree names paths that are
    absent here, common in a runbook about another tree - so `pointers` keeps that job for the four files where a
    citation is tree-root-relative by convention. A host documents a class of machine paths as facts through
    `leaks.allow`, where each entry carries the reason it is exempt; a deny term is never allowlisted.
    """
    gate = "leaks"
    spec = ctx.cfg.get("leaks") or {}
    suffixes = tuple(str(s).lower() for s in spec.get("suffixes") or PATH_SUFFIXES)
    marker = str(spec.get("marker") or "leaks:ok")
    deny = ctx.root / str(spec.get("deny_file") or ".leaks-deny.txt")
    roots = [str(r) for r in (spec.get("roots") or ["context"])]
    allow = [str(entry.get("path") or "").strip()
             for entry in spec.get("allow") or [] if isinstance(entry, dict)]
    used_allow: set[str] = set()
    terms: list[str] = []
    if deny.exists():
        terms = [line.strip() for line in deny.read_text(encoding="utf-8", errors="ignore").splitlines()
                 if line.strip() and not line.strip().startswith("#")]
    archive = ctx.root / archive_root(ctx)
    findings = []
    files = 0
    exempt = 0
    allowed = 0
    for base in (ctx.root / root for root in roots):
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in suffixes:
                continue
            if LEAK_SKIP_DIRS & set(path.parts) or archive == path or archive in path.parents:
                continue
            text = ctx.read(path)
            if text is None:
                continue
            files += 1
            for number, raw in enumerate(text.splitlines(), 1):
                if marker in raw:
                    exempt += 1
                    continue
                for token in BACKTICK.findall(raw):
                    clean = token.strip()
                    reason = leaves_tree(ctx, path, clean)
                    if reason:
                        hit = next((entry for entry in allow if accepts_absent(entry, clean)), None)
                        if hit is not None:
                            used_allow.add(hit)
                            allowed += 1
                            continue
                        findings.append(Finding(gate, ctx.rel(path), number,
                                                f'"{clean}" {reason}'))
                for term in terms:
                    if term.lower() in raw.lower():
                        findings.append(Finding(gate, ctx.rel(path), number,
                                                f'"{term}" is on this host\'s deny list; a pointer out of the repo'))
    for entry in allow:
        if entry not in used_allow:
            findings.append(Finding(gate, "context.config.json", None,
                                    f'leaks.allow entry "{entry}" matched no citation'))
    if files == 0:
        exists = any((ctx.root / root).is_dir() for root in roots)
        return zero(gate, roots[0] if roots else ".", "files", exists)
    detail = f"{files} files, {len(terms)} deny terms"
    if allowed:
        detail += f", {allowed} allowed"
    if exempt:
        detail += f", {exempt} lines exempt"
    return Result(gate, findings, files, detail)


def head_fields(text: str) -> dict[str, str]:
    """`status`, `owner` and `goal` from a file's frontmatter, or from its first two lines."""
    lines = text.lstrip("\ufeff").splitlines()
    if lines[:1] == ["---"]:
        end = next((i for i, line in enumerate(lines[1:], 1) if line == "---"), len(lines))
        lines = lines[1:end]
    else:
        lines = lines[:2]
    found = re.findall(r"(?m)^(status|owner|goal):[ \t]*(.*)$", "\n".join(lines))
    return {key: value.strip().strip("\"'") for key, value in found}


def now_section(text: str) -> str:
    found = re.search(r"(?ms)^##[ \t]+Now[ \t]*$(.*?)(?=^##[ \t]|\Z)", text)
    return found.group(1) if found else ""


def gate_plans(ctx: Ctx) -> Result:
    """Every `status: active` file is a plan an agent will act on, so it must be owned, anchored and current.

    Always advisory on its own: a tree that predates it has many such files, and only their owner can say
    which are finished. It sees shape and age, never whether a plan is wrong.
    """
    gate = "plans"
    if not ctx.topics_dir.is_dir():
        return zero(gate, ctx.rel(ctx.topics_dir), "active plans", exists=False)
    stale_days = int((ctx.cfg.get("plans") or {}).get("stale_days", 30))
    dated = not git_shallow(ctx.root)
    findings: list[Finding] = []
    owners: dict[str, str] = {}
    count = 0
    for topic in ctx.topics:
        handoff = ctx.read(topic.dir / "HANDOFF.md")
        for path in sorted(topic.dir.rglob("*.md")):
            text = ctx.read(path) or ""
            fields = head_fields(text)
            if fields.get("status") != "active":
                continue
            count += 1
            where = ctx.rel(path)

            def report(message: str) -> None:
                findings.append(Finding(gate, where, None, message, advisory=True))

            owner = fields.get("owner", "")
            if not owner:
                report("active with no `owner:`; close it (done, superseded, parked) or say who holds it")
            elif owner in owners:
                report(f'"{owner}" already holds {owners[owner]}; one active plan per owner')
            else:
                owners[owner] = where
            if not fields.get("goal"):
                report("active with no `goal:`; a new instruction has nothing to be compared with")
            if handoff is not None:
                now = now_section(handoff)
                ident = re.search(r"(?m)^id:[ \t]*(\S+)", text)
                if not any(name and name in now for name in (path.name, path.stem, ident and ident.group(1))):
                    report("active but not named in this topic's HANDOFF.md `## Now`")
            changed = git_date(ctx.root, where) if dated and stale_days > 0 else None
            if changed and (date.today() - date.fromisoformat(changed)).days > stale_days:
                report(f"active and unchanged since {changed} (over {stale_days} days); close it or update it")
    return Result(gate, findings, count, f"{count} active plans")


def gate_ported(ctx: Ctx) -> Result:
    gate = "ported"
    findings = []
    shells = [ctx.root / name for name in ctx.cfg["shells"]]
    for shell in shells:
        text = ctx.read(shell)
        if text is None:
            findings.append(Finding(gate, ctx.rel(shell), None, "named in shells, absent"))
        elif not PORTED.search(text):
            findings.append(Finding(gate, ctx.rel(shell), None,
                                    'no "ported:" line; nothing dates this copy against the block'))
    if not shells:
        return Result(gate, [], 0, "0 shells configured")
    return Result(gate, findings, len(shells), f"{len(shells)} shells")


def gate_installed(ctx: Ctx) -> Result:
    gate = "installed"
    findings = []
    shells = [ctx.root / name for name in ctx.cfg["shells"]]
    filled = 0
    for shell in shells:
        text = ctx.read(shell)
        if text is None:
            findings.append(Finding(gate, ctx.rel(shell), None, "named in shells, absent"))
            continue
        marker = PORT_MARKER.search(text)
        if marker:
            number = text[:marker.start()].count("\n") + 1
            findings.append(Finding(gate, ctx.rel(shell), number,
                                    f'still contains "{marker.group(0)}"; the routing table never reached the agent'))
        else:
            filled += 1
        pointer = POINTER.search(text)
        if pointer and not resolves(ctx, shell, pointer.group(1)):
            findings.append(Finding(gate, ctx.rel(shell), None,
                                    f'pointer names "{pointer.group(1)}", which does not resolve'))
    entry = ctx.root / ctx.cfg["entry_file"]
    text = ctx.read(entry)
    present = False
    if text is None:
        findings.append(Finding(gate, ctx.rel(entry), None, "entry file not found"))
    else:
        where = ctx.rel(entry)
        begins = [m.start() for m in re.finditer(re.escape(ENTRY_BEGIN), text)]
        ends = [m.start() for m in re.finditer(re.escape(ENTRY_END), text)]
        if not begins or not ends:
            findings.append(Finding(gate, where, None,
                                    f"no {ENTRY_BEGIN} ... {ENTRY_END} block"))
        elif len(begins) > 1 or len(ends) > 1:
            # The upsert's own failure: step 5 says a second block is what the markers exist to prevent,
            # and the block is appended, so the copy it hides is never read again.
            second = sorted(begins)[1] if len(begins) > 1 else sorted(ends)[1]
            findings.append(Finding(gate, where, text[:second].count("\n") + 1,
                                    f"{len(begins)} begin and {len(ends)} end markers; exactly one block per "
                                    "repo, so a second block is an upsert that ran twice - delete it"))
        elif ends[0] < begins[0]:
            findings.append(Finding(gate, where, text[:ends[0]].count("\n") + 1,
                                    f"{ENTRY_END} comes before {ENTRY_BEGIN}; no block reaches the agent"))
        elif not text[begins[0] + len(ENTRY_BEGIN):ends[0]].strip():
            findings.append(Finding(gate, where, text[:begins[0]].count("\n") + 1,
                                    "the entry block is empty; the routing table never reached the agent"))
        else:
            present = True
    if not shells and text is None:
        return zero(gate, ctx.rel(ctx.root), "shells and entry file", entry.exists())
    return Result(gate, findings, len(shells) + 1,
                  f"{filled} of {len(shells)} shells filled, entry block {'present' if present else 'missing'}")


CHECKS = [
    ("register", gate_register, "default"),
    ("leaf-index", gate_leaf_index, "default"),
    ("shape", gate_shape, "default"),
    ("caps", gate_caps, "default"),
    ("briefs", gate_briefs, "opt-in"),
    ("verified", gate_verified, "opt-in"),
    ("plans", gate_plans, "opt-in"),
    ("pointers", gate_pointers, "opt-in"),
    ("leaks", gate_leaks, "opt-in"),
    ("ported", gate_ported, "opt-in"),
]
GATES = {name: fn for name, fn, _ in CHECKS}


# ------------------------------------------------------------------- a host's own checks


def resolve_extra(root: Path, spec: str) -> tuple[object | None, str]:
    """(callable, "") from `<root>/scripts/<module>.py`, or (None, the reason it is unusable).

    A host's module is not this tool's to trust: an import that raises, a function that is absent and a
    function that raises all become findings. A traceback-and-exit would take the green run with it, and
    an adopter would learn to delete the check instead of fixing it.
    """
    module_name, _, function_name = spec.partition(":")
    scripts = root / "scripts"
    path = scripts / (module_name.replace(".", "/") + ".py")
    if not path.is_file():
        return None, f'no "{module_name}" module under scripts/'
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    try:
        loader = importlib.util.spec_from_file_location(f"contextctl_extra_{module_name}", path)
        module = importlib.util.module_from_spec(loader)
        loader.loader.exec_module(module)
    except Exception as error:  # a host module may import anything, and fail
        return None, f'importing "{module_name}" raised {type(error).__name__}: {error}'
    function = getattr(module, function_name, None)
    if not callable(function):
        return None, f'"{module_name}" has no callable "{function_name}"'
    return function, ""


def extra_finding(gate: str, item, where: str) -> Finding:
    """A host's finding: a dict with `message` and optional `rel` and `line`, or a plain string."""
    if isinstance(item, str):
        return Finding(gate, where, None, item)
    if isinstance(item, dict):
        line = item.get("line")
        try:
            line = int(line) if line is not None else None
        except (TypeError, ValueError):
            line = None
        return Finding(gate, str(item.get("rel") or where), line, str(item.get("message") or item))
    return Finding(gate, where, None,
                   f'returned {type(item).__name__} {item!r}; a finding is a dict with a message or a string')


def gate_extra(ctx: Ctx, spec: str) -> Result:
    module_name, _, function_name = spec.partition(":")
    gate = f"extra:{module_name}.{function_name}"
    where = ctx.rel(ctx.root / "scripts" / (module_name.replace(".", "/") + ".py"))
    function, problem = resolve_extra(ctx.root, spec)
    if function is None:
        return Result(gate, [Finding(gate, where, None, problem)], 0, "not run")
    try:
        value = function(ctx.root, ctx.cfg)
    except Exception as error:  # a host check failing is a finding, not the end of the run
        return Result(gate, [Finding(gate, where, None,
                                     f"{function_name} raised {type(error).__name__}: {error}")],
                      0, "raised")
    if isinstance(value, (str, bytes)) or not isinstance(value, list):
        return Result(gate, [Finding(gate, where, None,
                                     f"returned {type(value).__name__}; expected a list of findings")],
                      0, "not a list")
    findings = [extra_finding(gate, item, where) for item in value]
    noun = "finding" if len(value) == 1 else "findings"
    return Result(gate, findings, len(value), f"{len(value)} {noun} from {module_name}.py")


# ---------------------------------------------------------------------------- cli


def select(cfg: dict, args) -> tuple[list[str], list[str]]:
    disabled = list(cfg["checks_disabled"])
    if args.only:
        refused = [name for name in args.only if name in disabled]
        if refused:
            raise SystemExit(f'error: {", ".join(refused)} is disabled in context.config.json')
        chosen = ["installed"] + [name for name in args.only if name != "installed"]
    elif args.all:
        chosen = known_names()
    else:
        chosen = ["installed"] + [name for name, _, kind in CHECKS if kind == "default"]
    if args.skip:
        if "installed" in args.skip:
            raise SystemExit("error: installed runs on every invocation and cannot be skipped; "
                             "disable it in checks_disabled with the reason recorded")
        chosen = [name for name in chosen if name not in args.skip]
    return [name for name in chosen if name not in disabled], disabled


def find_root(start: Path) -> Path:
    """The nearest folder upward that holds a tree, without leaving the repository."""
    for folder in (start, *start.parents):
        if (folder / "context.config.json").is_file() or (folder / "context/topics/INDEX.md").is_file():
            return folder
        if (folder / ".git").exists():
            break
    return start


def command_new_topic(root: Path, args: argparse.Namespace) -> int:
    """Create a topic folder, its README and handoff, and its register row, in one step."""
    try:
        cfg, problems = load_config(root, args.config)
    except json.JSONDecodeError as error:
        print(f"error: context.config.json is not valid JSON: {error}", file=sys.stderr)
        return 2
    topic, covers = (args.topic or "").strip(), (args.covers or "").strip()
    index = root / cfg["index_of_topics"]
    folder = root / cfg["topics_dir"] / topic
    error = next(iter(problems), None)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", topic):
        error = "new-topic needs --topic <folder name>: letters, digits, dot, dash or underscore"
    elif not covers or "\n" in covers or "|" in covers:
        error = "new-topic needs --covers <one line, without a pipe>"
    elif folder.exists():
        error = f"{cfg['topics_dir']}/{topic}/ already exists"
    elif not index.is_file():
        error = f"no topic register at {cfg['index_of_topics']}"
    if error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    today = date.today().isoformat()
    raw = index.read_bytes()
    newline = "\r\n" if b"\r\n" in raw else "\n"
    folder.mkdir(parents=True)
    (folder / "README.md").write_text(
        f"# {topic}\n\nVerified: {today}\n\n{covers}\n\n## Leaves\n\n| Leaf | What it answers |\n| --- | --- |\n",
        encoding="utf-8", newline=newline)
    (folder / "HANDOFF.md").write_text(f"Written {today}\n\n## Now\n\n1. {covers}\n", encoding="utf-8",
                                       newline=newline)
    lines = index.read_text(encoding="utf-8").rstrip("\n").split("\n")
    rows = [number for number, line in enumerate(lines) if line.startswith("|")]
    row = f"| `{cfg['topics_dir'].rstrip('/')}/{topic}/` | {covers} | {today} |"
    lines.insert(rows[-1] + 1 if rows else len(lines), row)
    index.write_text("\n".join(lines) + "\n", encoding="utf-8", newline=newline)
    print(f"created {cfg['topics_dir']}/{topic}/ and its register row")
    return 0


def command_note(root: Path, args: argparse.Namespace) -> int:
    """Append one journey entry to one topic's JOURNEY.md."""
    try:
        cfg, problems = load_config(root, args.config)
    except json.JSONDecodeError as error:
        print(f"error: context.config.json is not valid JSON: {error}", file=sys.stderr)
        return 2
    for line in problems:
        print(f"error: {line}", file=sys.stderr)
    if problems:
        return 2
    topic = (args.topic or "").strip()
    if not topic:
        print("error: note needs --topic <topic folder>", file=sys.stderr)
        return 2
    topics_dir = root / cfg["topics_dir"]
    folder = topics_dir / topic
    if topic in (".", "..") or Path(topic).name != topic or not folder.is_dir():
        known = sorted(p.name for p in topics_dir.iterdir() if p.is_dir()) if topics_dir.is_dir() else []
        print(f"error: no topic folder at {cfg['topics_dir']}/{topic}/", file=sys.stderr)
        if known:
            print(f"topics: {', '.join(known)}", file=sys.stderr)
        return 2
    did = (args.did or "").strip()
    if not did:
        print("error: a journey entry needs --did: one sentence on what happened this turn",
              file=sys.stderr)
        return 2
    if len(did) > NOTE_DID_MAX:
        print(f"error: `did` is {len(did)} chars, over the {NOTE_DID_MAX}-char limit - this is a note, "
              "not a leaf: move the detail into a leaf and let `produced` point at it", file=sys.stderr)
        return 2
    values = [did, args.expect or "", args.observed or "", *(args.produced or []), *(args.refs or [])]
    if any(len(value.strip().splitlines()) > 1 for value in values):
        print("error: each note value is one line; a new line could forge another entry", file=sys.stderr)
        return 2
    path = folder / "JOURNEY.md"
    existing = path.read_text(encoding="utf-8") if path.exists() else JOURNEY_HEADER
    newline = "\r\n" if path.exists() and b"\r\n" in path.read_bytes() else "\n"
    ids = [int(match.group(1)) for match in JOURNEY_HEADING.finditer(existing)]
    next_id = f"J-{max(ids, default=0) + 1:04d}"
    stamp = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    rows = [f"### {next_id} · {stamp} · {folder.name}", f"- did: {did}"]
    produced = [item.strip() for item in (args.produced or []) if item.strip()]
    rows.append("- produced: " + (", ".join(produced) if produced else "-"))
    for key in ("expect", "observed"):
        value = (getattr(args, key) or "").strip()
        if value:
            rows.append(f"- {key}: {value}")
    refs = [item.strip() for item in (args.refs or []) if item.strip()]
    if refs:
        rows.append("- refs: " + ", ".join(refs))
    path.write_text(existing.rstrip("\n") + "\n\n" + "\n".join(rows) + "\n",
                    encoding="utf-8", newline=newline)
    print(f"{next_id} appended to {path.relative_to(root).as_posix()}")
    return 0


def finding_key(finding: Finding) -> tuple[str, str, str]:
    """What makes a finding the same one in two trees: a moved line or a changed count is not new."""
    return finding.gate, finding.path, re.sub(r"\d+", "N", finding.message)


def findings_at(root: Path, ref: str, cfg: dict, names: list[str], extras: list) -> list[Finding] | str:
    """The findings the same gates give at `ref`, run in a temporary clone; a string says why not."""
    def git(where: Path, *args: str) -> str | None:
        try:
            done = subprocess.run(["git", "-C", str(where), *args], capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.SubprocessError):
            return None
        return done.stdout.strip() if done.returncode == 0 else None

    top = git(root, "rev-parse", "--show-toplevel")
    commit = git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    if not top or not commit:
        return f'"{ref}" is not a commit in this repository (a shallow clone may not hold it)'
    with tempfile.TemporaryDirectory() as temp:
        clone = Path(temp) / "base"
        if git(root, "clone", "--quiet", "--shared", "--no-checkout", top, str(clone)) is None \
                or git(clone, "checkout", "--quiet", commit) is None:
            return f'could not check out "{ref}" in a temporary clone'
        base = clone / root.resolve().relative_to(Path(top).resolve())
        # The deny list is never committed, so without this copy every term it finds would look new.
        deny = str((cfg.get("leaks") or {}).get("deny_file") or ".leaks-deny.txt")
        if (root / deny).is_file() and base.is_dir():
            shutil.copy(root / deny, base / deny)
        ctx = Ctx(base, cfg)
        results = [GATES[name](ctx) if name in GATES else gate_installed(ctx) for name in names]
        results += [gate_extra(ctx, str(spec)) for spec in extras]
        return [finding for result in results for finding in result.findings]


# A newer release is announced after a report, never inside one: nothing a gate decides depends on the network.
UPDATE_SOURCE = "https://github.com/coji831/agcx"
UPDATE_EVERY = 24 * 60 * 60


def update_source() -> str:
    return os.environ.get("AGCX_UPDATE_URL") or UPDATE_SOURCE


def release_number(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", version)[:3])


def releases(force: bool = False) -> tuple[str | None, str]:
    """The newest `vX.Y.Z` tag ("" when there is none, None when the source could not be asked), and the newest
    release a maintainer also tagged `important-vX.Y.Z` ("" when there is none). Cached a day."""
    base = os.environ.get("AGCX_CACHE_DIR")
    if not base:
        home = os.environ.get("LOCALAPPDATA") if sys.platform == "win32" else os.environ.get("XDG_CACHE_HOME")
        base = str(Path(home or Path.home() / ".cache") / "agcx")
    cache, now = Path(base) / "update.json", time.time()
    try:
        saved = json.loads(cache.read_text(encoding="utf-8"))
        if not force and saved["source"] == update_source() and 0 <= now - saved["at"] < UPDATE_EVERY:
            return saved["latest"], saved["important"]  # a cache from an older runner has no key: ask again
    except (OSError, ValueError, KeyError, TypeError):
        pass
    found, important = None, ""
    try:
        # A file, not a pipe: on Windows git's HTTP child holds a pipe open, and the timeout then waits for it.
        with tempfile.TemporaryFile() as listed:
            done = subprocess.run(["git", "-c", "http.lowSpeedLimit=1", "-c", "http.lowSpeedTime=3", "ls-remote",
                                   "--tags", "--refs", update_source()], stdout=listed, stderr=subprocess.DEVNULL,
                                  timeout=3, stdin=subprocess.DEVNULL,
                                  env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
            listed.seek(0)
            output = listed.read().decode("utf-8", "replace")
        if done.returncode == 0:
            tags, marked = ({tuple(map(int, m.groups())) for m in
                             re.finditer(rf"refs/tags/{prefix}v(\d+)\.(\d+)\.(\d+)\r?$", output, re.M)}
                            for prefix in ("", "important-"))
            found = ".".join(map(str, max(tags))) if tags else ""
            important = ".".join(map(str, max(tags & marked))) if tags & marked else ""
    except (OSError, subprocess.SubprocessError):
        pass
    try:  # a failure is cached too, so being offline costs the timeout once a day
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps({"source": update_source(), "at": now, "latest": found, "important": important}),
                         encoding="utf-8")
    except OSError:
        pass
    return found, important


def update_message(newer: str, have: str = __version__, important: str = "") -> str:
    urged = important and release_number(important) > release_number(have)
    advice = ("This update is important: tell the user to update now; do not" if urged
              else "Tell the user and suggest upgrading; do not")
    return (f"agcx {newer} is available; this tree runs {have}. {advice} "
            f"upgrade without their approval.\n  preview: uvx --from git+{update_source()}@v{newer} agcx upgrade\n"
            f"  apply:   the same command with --apply")


def update_notice(have: str = __version__) -> str | None:
    if os.environ.get("CI") or os.environ.get("AGCX_NO_UPDATE_CHECK"):
        return None
    newer, important = releases()
    if newer and release_number(newer) > release_number(have):
        return update_message(newer, have, important)
    return None


def command_check_update() -> int:
    """Ask now. 0 up to date, 2 a newer release, 1 could not ask."""
    newer, important = releases(force=True)
    if newer is None:
        print(f"contextctl {__version__}: could not reach {update_source()}")
        return 1
    if newer and release_number(newer) > release_number(__version__):
        print(update_message(newer, important=important))
        return 2
    print(f"contextctl {__version__} is up to date")
    return 0


def report_exit(code: int) -> int:
    notice = update_notice()
    if notice:
        sys.stdout.flush()
        print(notice, file=sys.stderr)
    return code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="contextctl",
                                     description="Run the gates in GATES.md over an agcx tree.")
    parser.add_argument("command", nargs="?", default="check", choices=["check", "note", "new-topic", "check-update"],
                        help="check (default) runs the gates; note appends a journey entry; new-topic creates a topic and its register row; "
                             "check-update asks for a newer release")
    parser.add_argument("--all", action="store_true", help="run the opt-in gates too")
    parser.add_argument("--only", action="append", metavar="GATE", help="run only this gate (repeatable)")
    parser.add_argument("--skip", action="append", metavar="GATE", help="leave this gate out (repeatable)")
    parser.add_argument("--warn", action="store_true", help="print every finding and exit 0")
    parser.add_argument("--base", metavar="REF",
                        help="report only findings the tree at this git ref did not have; each one blocks")
    parser.add_argument("--root", default=None, help="tree root (default: the nearest tree at or above here)")
    parser.add_argument("--config", default=None, help="path to context.config.json")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--topic", help="with note or new-topic: the topic folder under topics_dir")
    parser.add_argument("--covers", help="with new-topic: one line on what the topic covers")
    parser.add_argument("--did", help="with note: one sentence on what happened this turn")
    parser.add_argument("--produced", action="append", metavar="ID",
                        help="with note: what the turn produced (repeatable)")
    parser.add_argument("--expect", help="with note: what the turn expects")
    parser.add_argument("--observed", help="with note: what was observed")
    parser.add_argument("--refs", action="append", metavar="PATH",
                        help="with note: a reference (repeatable)")
    parser.add_argument("--version", action="version", version=f"contextctl {__version__}")
    args = parser.parse_args(argv)

    if args.command == "check-update":
        return command_check_update()

    root = Path(args.root).resolve() if args.root else find_root(Path.cwd().resolve())
    if args.command == "new-topic":
        return command_new_topic(root, args)
    if args.command == "note":
        return command_note(root, args)
    try:
        cfg, problems = load_config(root, args.config)
    except json.JSONDecodeError as error:
        print(f"error: context.config.json is not valid JSON: {error}", file=sys.stderr)
        return 2

    requested = list(args.only or []) + list(args.skip or [])
    unknown = sorted(set(requested) - set(known_names()))
    if unknown:
        print(f'error: unknown gate(s): {", ".join(unknown)}', file=sys.stderr)
        print(f"known gates: {', '.join(known_names())}", file=sys.stderr)
        return 2
    # `--only installed` is the install proof ADOPT tells an adopter to run, and it consults no list the
    # problems can name: a host's legacy config must not preempt it. Any other invocation stays strict.
    install_proof = bool(args.only) and set(args.only) == {"installed"} and not args.skip
    if problems:
        if install_proof:
            for line in problems:
                print(f"note: {line} (ignored: --only installed never consults it)", file=sys.stderr)
        else:
            for line in problems:
                print(f"error: {line}", file=sys.stderr)
            print(f"known gates: {', '.join(known_names())}", file=sys.stderr)
            return 2

    try:
        chosen, disabled = select(cfg, args)
    except SystemExit as error:
        print(error, file=sys.stderr)
        return 2

    ctx = Ctx(root, cfg)
    advisory = set(cfg["checks_advisory"])
    results: list[Result] = []
    blocking = 0
    advisory_findings = 0

    extras = list(cfg.get("extra_checks") or []) if args.all else []
    known: Counter = Counter()
    hidden = 0
    if args.base:
        earlier = findings_at(root, args.base, cfg, chosen, extras)
        if isinstance(earlier, str):
            print(f"error: --base: {earlier}", file=sys.stderr)
            return 2
        known = Counter(finding_key(finding) for finding in earlier)
        advisory = set()  # a new finding blocks, whichever gate found it

    def record(result: Result, forced: bool) -> None:
        nonlocal blocking, advisory_findings, hidden
        if args.base:
            fresh = []
            for finding in result.findings:
                key = finding_key(finding)
                if known[key]:
                    known[key] -= 1
                    hidden += 1
                else:
                    fresh.append(replace(finding, advisory=False))
            result.findings = fresh
        blocking_findings = [] if forced else [f for f in result.findings if not f.advisory]
        result.advisory = forced or (bool(result.findings) and not blocking_findings)
        blocking += len(blocking_findings)
        advisory_findings += len(result.findings) - len(blocking_findings)
        results.append(result)

    for name in chosen:
        record(GATES[name](ctx) if name in GATES else gate_installed(ctx),
               bool(args.warn) or name in advisory)
    # A host's own checks are opt-in like the four opt-in gates: `--all` runs them, nothing else does,
    # so a tree with no `extra_checks` still prints the same denominator it always printed.
    for spec in extras:
        record(gate_extra(ctx, str(spec)), bool(args.warn))

    if args.json:
        payload = {
            "root": root.as_posix(),
            "gates": [{"gate": result.gate,
                       "status": ("ok" if not result.findings
                                  else ("warn" if result.advisory else "fail")),
                       "advisory": result.advisory,
                       "subjects": result.count,
                       "detail": result.detail,
                       "findings": [{"path": f.path, "line": f.line, "message": f.message,
                                     "advisory": f.advisory}
                                    for f in result.findings]}
                      for result in results],
            "blocking": blocking,
            "advisory_findings": advisory_findings,
            "disabled": disabled,
            "base": args.base,
            "hidden_by_base": hidden,
            "exit": 1 if blocking else 0,
        }
        print(json.dumps(payload, indent=2))
        return report_exit(1 if blocking else 0)

    for result in results:
        status = "ok" if not result.findings else ("FAIL" if not result.advisory else "warn")
        print(f"{result.gate:<12} {status:<5} {result.detail}")
        for finding in result.findings:
            print(finding.render())
    noun = "finding" if blocking == 1 else "findings"
    ran_text = f"{len(results)} of {len(known_names()) + len(extras)} gates ran"
    print(f"{blocking} blocking {noun}; {ran_text}; "
          f"{advisory_findings} advisory; disabled: {', '.join(disabled) if disabled else 'none'}"
          + (f"; {hidden} already at {args.base}" if args.base else ""))
    return report_exit(1 if blocking else 0)


if __name__ == "__main__":
    sys.exit(main())
