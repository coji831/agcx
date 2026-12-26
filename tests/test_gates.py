#!/usr/bin/env python3
"""Tests for contextctl: every gate fails on its own defect and passes on a clean tree.

Run with:  python -m unittest discover -s tests -v
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skeleton" / "scripts"))

import contextctl  # noqa: E402

os.environ["AGCX_NO_UPDATE_CHECK"] = "1"  # no test asks the network for a release
TODAY = date.today().isoformat()

ENTRY = """# AGENTS.md

<!-- context:begin -->
**This repo's memory is `context/`, not your session.** Load `context/MEMORY.md` at the start, then
`context/topics/INDEX.md` when the task names no topic, then stop.
<!-- context:end -->
"""

MEMORY = """# MEMORY

- this repo is a test fixture
"""

ROOT_RULES = """# MUST-KNOW

1. **A rule that applies everywhere.**
"""

INDEX = """# Topic register

| Topic | What it covers | Verified |
| --- | --- | --- |
| `context/topics/widget/` | the widget | {today} |
"""

TOPIC_README = """# widget

Verified: {today}

## Leaves

| id | Leaf | Brief - what it answers |
| --- | --- | --- |
| `L-0001` | `L-0001-widget.md` | what the rig measured |
"""

HANDOFF = """# HANDOFF

## Now

read the scheduler's batch size
"""

DECISIONS = """# decisions

| id | Date | Decision | Why | Ruled out |
| --- | --- | --- | --- | --- |
| `D-0001` | {today} | measure before tuning | the rig disagreed with the spec | trusting the spec |
"""

TOPIC_RULES = """# MUST-KNOW

1. **A rule for this area only.**
"""

LEAF = """---
id: L-0001
brief: what the rig measured
---

# L-0001 - widget throughput

42/s.
"""

SHELL = """---
description: rules for the tree
---

The routing table lives here.

ported: {today}
"""


class Tree:
    """A throwaway tree that is a legal agcx tree, so a test can break one thing."""

    def __init__(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.files = {
            "AGENTS.md": ENTRY,
            "context/MEMORY.md": MEMORY,
            "context/MUST-KNOW.md": ROOT_RULES,
            "context/topics/INDEX.md": INDEX,
            "context/topics/widget/README.md": TOPIC_README,
            "context/topics/widget/HANDOFF.md": HANDOFF,
            "context/topics/widget/decisions.md": DECISIONS,
            "context/topics/widget/MUST-KNOW.md": TOPIC_RULES,
            "context/topics/widget/L-0001-widget.md": LEAF,
            ".claude/rules/context.md": SHELL,
        }
        for name, text in self.files.items():
            self.write(name, text)
        self.config({"shells": [".claude/rules/context.md"]})
        self.git()

    def write(self, name: str, text: str) -> None:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text.format(today=TODAY), encoding="utf-8")

    def read(self, name: str) -> str:
        return (self.root / name).read_text(encoding="utf-8")

    def append(self, name: str, text: str) -> None:
        self.write(name, self.read(name) + text.format(today=TODAY))

    def config(self, extra: dict) -> None:
        (self.root / "context.config.json").write_text(json.dumps(extra), encoding="utf-8")

    def git(self) -> None:
        for command in (["init", "-q"], ["add", "-A"],
                        ["-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-qm", "tree"]):
            subprocess.run(["git", "-C", str(self.root)] + command, capture_output=True, text=True)

    def run(self, *args: str) -> tuple[int, str]:
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):
            code = contextctl.main(["--root", str(self.root)] + list(args))
        return code, buffer.getvalue()

    def digest(self) -> str:
        hasher = hashlib.sha256()
        for path in sorted(self.root.rglob("*")):
            if path.is_file() and ".git" not in path.parts:
                hasher.update(path.as_posix().encode())
                hasher.update(path.read_bytes())
        return hasher.hexdigest()

    def close(self) -> None:
        self.tmp.cleanup()

    def clear(self) -> None:
        """Leave a root with a config and nothing else: the zero-denominator tree."""
        for path in sorted(self.root.rglob("*"), reverse=True):
            if path.is_file() and ".git" not in path.parts and path.name != "context.config.json":
                path.unlink()
            elif path.is_dir() and ".git" not in path.parts and path != self.root:
                try:
                    path.rmdir()
                except OSError:
                    pass


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tree = Tree()
        self.addCleanup(self.tree.close)

    def assert_passes(self, *args: str) -> None:
        code, out = self.tree.run(*args)
        self.assertEqual(code, 0, out)

    def assert_fails_with(self, needle: str, *args: str) -> str:
        code, out = self.tree.run(*args)
        self.assertEqual(code, 1, out)
        self.assertIn(needle, out)
        return out


class CleanTree(Base):
    def test_all_gates_pass(self) -> None:
        code, out = self.tree.run("check", "--all")
        self.assertEqual(code, 0, out)
        self.assertIn("0 blocking findings", out)
        self.assertIn("11 of 11 gates ran", out)

    def test_default_run_is_the_four(self) -> None:
        code, out = self.tree.run("check")
        self.assertEqual(code, 0, out)
        self.assertIn("5 of 11 gates ran", out)
        self.assertNotIn("briefs", out)

    def test_run_writes_nothing(self) -> None:
        before = self.tree.digest()
        self.tree.run("check", "--all")
        self.assertEqual(before, self.tree.digest())


class Plans(Base):
    def plan(self, head: str) -> None:
        self.tree.write("context/topics/widget/plan.md", f"---\n{head}---\n\n# plan\n")

    def run_plans(self) -> str:
        code, out = self.tree.run("check", "--only", "plans")
        self.assertEqual(code, 0, "advisory: it never fails a run by itself\n" + out)
        return out

    def test_an_unowned_unanchored_unnamed_plan_is_reported(self) -> None:
        self.plan("status: active\n")
        out = self.run_plans()
        for needle in ("no `owner:`", "no `goal:`", "not named in this topic's HANDOFF.md"):
            self.assertIn(needle, out)

    def test_an_owner_holds_one_plan(self) -> None:
        self.plan("status: active\nowner: a\ngoal: g\n")
        self.tree.write("context/topics/widget/other.md", "---\nstatus: active\nowner: a\ngoal: h\n---\n")
        self.assertIn('"a" already holds', self.run_plans())

    def test_a_closed_plan_is_not_counted(self) -> None:
        self.plan("status: done\n")
        self.assertIn("0 active plans", self.run_plans())


class NewTopic(Base):
    def test_it_creates_a_topic_the_gates_accept(self) -> None:
        code, out = self.tree.run("new-topic", "--topic", "pricing", "--covers", "how prices are set")
        self.assertEqual(code, 0, out)
        self.assert_passes("check")
        for name, covers in (("../up", "x"), ("pricing", "x"), ("other", "a | b")):
            self.assertEqual(self.tree.run("new-topic", "--topic", name, "--covers", covers)[0], 2, name)


class Register(Base):
    def test_row_without_folder(self) -> None:
        self.tree.append("context/topics/INDEX.md",
                         "| `context/topics/pricing/` | pricing | {today} |\n")
        self.assert_fails_with('row names "context/topics/pricing/", no such folder', "check")

    def test_folder_without_row(self) -> None:
        self.tree.write("context/topics/pricing/README.md", "# pricing\n\nVerified: " + TODAY + "\n")
        self.assert_fails_with("folder has no row", "check")

    def test_date_differs_from_the_topic_readme(self) -> None:
        readme = self.tree.read("context/topics/widget/README.md").replace(TODAY, "2020-01-01")
        self.tree.write("context/topics/widget/README.md", readme)
        self.assert_fails_with("differs from widget/README.md Verified", "check")


class UnreadableDates(Base):
    """A gate fails on an input it cannot read instead of skipping it.

    Failing case: two drained-topic shims put `Verified:` at the end of a line and one
    topic lowercased it, so `verified` reported 6 of 9 dated topics and printed no finding for the other three.
    """

    SHIM = ("# widget\n\n> last-updated {today} · Verified: {today}\n\n## Leaves\n\n"
            "| id | Leaf | Brief - what it answers |\n| --- | --- | --- |\n")

    def test_a_date_at_the_end_of_a_line_is_not_a_date(self) -> None:
        self.tree.write("context/topics/widget/README.md", self.SHIM)
        self.tree.git()
        out = self.assert_fails_with('has no "Verified:" line at the start of a line',
                                     "check", "--only", "register")
        self.assertIn("a date at the end of a line does not count", out)

    def test_verified_reports_the_topic_it_could_not_date(self) -> None:
        self.tree.write("context/topics/widget/README.md", self.SHIM)
        self.tree.git()
        out = self.assert_fails_with("so this topic was not dated", "check", "--only", "verified")
        self.assertIn("context/topics/widget/README.md", out)

    def test_a_lowercase_verified_is_not_a_verified(self) -> None:
        self.tree.write("context/topics/widget/README.md",
                        "# widget\n\nverified: {today}\n\n## Leaves\n\n"
                        "| id | Leaf | Brief - what it answers |\n| --- | --- | --- |\n")
        self.tree.git()
        self.assert_fails_with('no "Verified:" line at the start of a line', "check", "--only", "verified")

    def test_a_missing_readme_names_the_row_it_could_not_check(self) -> None:
        (self.tree.root / "context/topics/widget/README.md").unlink()
        self.tree.git()
        self.assert_fails_with("widget/README.md is missing, so this row's date was not checked",
                               "check", "--only", "register")


class LeafIndex(Base):
    def test_leaf_with_no_row(self) -> None:
        self.tree.write("context/topics/widget/L-0002-more.md",
                        "---\nid: L-0002\nbrief: another conclusion\n---\n")
        self.assert_fails_with("no row in context/topics/widget/README.md", "check")

    def test_row_with_no_file(self) -> None:
        self.tree.append("context/topics/widget/README.md",
                         "| `L-0009` | `L-0009-gone.md` | a leaf that is not there |\n")
        self.assert_fails_with('row names "L-0009-gone.md", no such file', "check")


class LeafColumns(Base):
    """The leaf column is read from the header, never assumed to be the second one.

    A host writes `| Leaf | What it answers |`, and a gate that took `cells[1]` read the *brief* as a
    file name and the header row itself as a row - two findings per table, neither true.
    """

    def leaves_section(self, table: str) -> None:
        self.tree.write("context/topics/widget/README.md",
                        "# widget\n\nVerified: {today}\n\n## Leaves\n\n" + table)

    def test_host_column_order(self) -> None:
        self.leaves_section("| Leaf | What it answers |\n| --- | --- |\n"
                            "| `L-0001-widget.md` | what the rig measured |\n")
        self.assert_passes("check", "--only", "leaf-index", "--only", "shape")

    def test_published_column_order(self) -> None:
        self.assert_passes("check", "--only", "leaf-index", "--only", "shape")

    def test_two_columns(self) -> None:
        self.leaves_section("| id | Leaf |\n| --- | --- |\n"
                            "| `L-0001` | `L-0001-widget.md` |\n")
        self.assert_passes("check", "--only", "leaf-index", "--only", "shape")

    def test_no_header_falls_back_to_the_documented_order(self) -> None:
        self.leaves_section("| `L-0001` | `L-0001-widget.md` | what the rig measured |\n")
        self.assert_passes("check", "--only", "leaf-index")

    def test_missing_file_is_still_found_in_the_leaf_column(self) -> None:
        self.leaves_section("| Leaf | What it answers |\n| --- | --- |\n"
                            "| `L-0009-gone.md` | a leaf that is not there |\n")
        self.assert_fails_with('row names "L-0009-gone.md", no such file', "check", "--only", "leaf-index")

    def test_a_prose_table_outside_the_leaves_section_is_ignored(self) -> None:
        self.tree.write("context/topics/widget/README.md",
                        "# widget\n\nVerified: {today}\n\n## What this is\n\n"
                        "| Project | Note |\n| --- | --- |\n| acme-app | ask before editing |\n\n"
                        "## Leaves\n\n| Leaf | What it answers |\n| --- | --- |\n"
                        "| `L-0001-widget.md` | what the rig measured |\n")
        self.assert_passes("check", "--only", "leaf-index", "--only", "shape")

    def test_a_family_index_is_the_first_table_naming_a_file(self) -> None:
        self.tree.write("context/topics/widget/plan/README.md",
                        "# plan/\n\n> written during the work.\n\n"
                        "| Phase | State |\n| --- | --- |\n| one | done |\n\n"
                        "| id | Leaf | Brief - what it answers |\n| --- | --- | --- |\n"
                        "| `L-0002` | `L-0002-plan.md` | the order of the phases |\n")
        self.tree.write("context/topics/widget/plan/L-0002-plan.md",
                        "---\nid: L-0002\nbrief: the order of the phases\n---\n")
        self.assert_passes("check", "--only", "leaf-index")

    def test_a_family_without_a_leaf_table_contributes_nothing(self) -> None:
        self.tree.write("context/topics/widget/plan/README.md",
                        "# plan/\n\n| Phase | State |\n| --- | --- |\n| one | done |\n")
        self.tree.write("context/topics/widget/plan/L-0002-plan.md",
                        "---\nid: L-0002\nbrief: the order of the phases\n---\n")
        self.assert_passes("check", "--only", "leaf-index")


class LinkCells(Base):
    """A table cell written as a markdown link names the link's target, not the whole cell.

    Writing ``[`01-clusters.md`](./01-clusters.md)`` is the ordinary habit, and it produced
    10 findings of ``row names "[`01-clusters.md`](./01-clusters.md)", no such file``. A bare backticked
    cell must behave exactly as it did.
    """

    def leaves_section(self, row: str) -> None:
        self.tree.write("context/topics/widget/README.md",
                        "# widget\n\nVerified: {today}\n\n## Leaves\n\n"
                        "| Leaf | What it answers |\n| --- | --- |\n" + row)

    def test_a_link_cell_resolves(self) -> None:
        self.leaves_section("| [`L-0001-widget.md`](./L-0001-widget.md) | what the rig measured |\n")
        self.assert_passes("check", "--only", "leaf-index", "--only", "shape")

    def test_a_link_cell_in_a_family_index_resolves(self) -> None:
        self.tree.write("context/topics/widget/plan/README.md",
                        "# plan/\n\n| id | Leaf | Brief |\n| --- | --- | --- |\n"
                        "| `L-0002` | [`L-0002-plan.md`](./L-0002-plan.md) | the order of the phases |\n")
        self.tree.write("context/topics/widget/plan/L-0002-plan.md",
                        "---\nid: L-0002\nbrief: the order of the phases\n---\n")
        self.assert_passes("check", "--only", "leaf-index")

    def test_a_link_to_a_missing_file_names_the_target(self) -> None:
        self.leaves_section("| [`L-0009-gone.md`](./L-0009-gone.md) | a leaf that is not there |\n")
        out = self.assert_fails_with('row names "L-0009-gone.md", no such file',
                                     "check", "--only", "leaf-index")
        self.assertEqual(out.count("no such file"), 1, out)
        self.assertNotIn("](", out)

    def test_a_bare_backtick_cell_is_unchanged(self) -> None:
        self.leaves_section("| `L-0001-widget.md` | what the rig measured |\n")
        self.assert_passes("check", "--only", "leaf-index", "--only", "shape")


class RootRelativeCells(Base):
    """A cell may name the leaf from the tree root when it lands in the index's own folder.

    A host whose law is root-relative citations writes `context/topics/<topic>/<leaf>.md` in the table;
    joining that onto the index folder reported a correct row as missing and the leaf as unlisted -
    three false findings on one correct table.
    """

    def leaves_section(self, row: str) -> None:
        self.tree.write("context/topics/widget/README.md",
                        "# widget\n\nVerified: {today}\n\n## Leaves\n\n"
                        "| id | Leaf | Brief - what it answers |\n| --- | --- | --- |\n" + row)

    def test_a_root_relative_cell_resolves_and_lists_the_leaf(self) -> None:
        self.leaves_section("| `L-0001` | `context/topics/widget/L-0001-widget.md` "
                            "| what the rig measured |\n")
        self.assert_passes("check", "--only", "leaf-index", "--only", "shape")

    def test_a_root_relative_cell_to_a_missing_file_still_fails(self) -> None:
        self.leaves_section("| `L-0001` | `context/topics/widget/L-0001-widget.md` | what the rig measured |\n"
                            "| `L-0009` | `context/topics/widget/L-0009-gone.md` | a leaf that is not there |\n")
        self.assert_fails_with('row names "context/topics/widget/L-0009-gone.md", no such file',
                               "check", "--only", "leaf-index")

    def test_a_root_relative_cell_outside_the_folder_is_reported_as_outside(self) -> None:
        self.leaves_section("| `L-0001` | `context/topics/widget/L-0001-widget.md` | what the rig measured |\n"
                            "| `L-0009` | `context/topics/elsewhere/L-0009-other.md` | another topic's leaf |\n")
        self.tree.write("context/topics/elsewhere/L-0009-other.md",
                        "---\nid: L-0009\nbrief: another topic's leaf\n---\n")
        out = self.assert_fails_with('row names "context/topics/elsewhere/L-0009-other.md", which resolves '
                                     "outside context/topics/widget/", "check", "--only", "leaf-index")
        self.assertNotIn('"context/topics/elsewhere/L-0009-other.md", no such file', out)

    def test_a_root_relative_cell_in_a_family_index_resolves(self) -> None:
        self.tree.write("context/topics/widget/plan/README.md",
                        "# plan/\n\n| id | Leaf | Brief |\n| --- | --- | --- |\n"
                        "| `L-0002` | `context/topics/widget/plan/L-0002-plan.md` | the order of the phases |\n")
        self.tree.write("context/topics/widget/plan/L-0002-plan.md",
                        "---\nid: L-0002\nbrief: the order of the phases\n---\n")
        self.assert_passes("check", "--only", "leaf-index")

    def test_briefs_locates_the_row_line_for_a_root_relative_cell(self) -> None:
        self.leaves_section("| `L-0001` | `context/topics/widget/L-0001-widget.md` | what the rig measured |\n"
                            "| `L-0002` | `context/topics/widget/L-0002-again.md` | what the rig measured |\n")
        self.tree.write("context/topics/widget/L-0002-again.md",
                        "---\nid: L-0002\nbrief: what the rig measured\n---\n")
        out = self.assert_fails_with("similar to L-0001", "check", "--all")
        self.assertIn("context/topics/widget/README.md:10", out)


ID_ONLY_README = ("# widget\n\nVerified: {today}\n\n## Leaves\n\n"
                  "| id | Brief |\n| --- | --- |\n| `NN-01` |  |\n")


class IdOnlyTable(Base):
    """A table whose only identifier is `id` cannot index leaves, and says so once.

    An `id` cell is an identity, not a file name: resolving it as one reports the row's leaf as missing
    and the leaf as unindexed - two false findings replacing one true fact. The gate reports that the
    table cannot index leaves, naming the header it saw, and resolves no row from it.
    """

    def id_only(self) -> None:
        self.tree.config({"shells": [".claude/rules/context.md"], "leaf_pattern": "^NN-\\d{2}"})
        self.tree.write("context/topics/widget/README.md", ID_ONLY_README)
        self.tree.write("context/topics/widget/NN-01-a.md", "---\nid: NN-01\nbrief: b\n---\n")

    def test_one_finding_and_neither_row_nor_leaf_is_reported(self) -> None:
        self.id_only()
        code, out = self.tree.run("check", "--only", "leaf-index")
        self.assertEqual(code, 1, out)
        self.assertEqual(out.count("cannot index leaves"), 1, out)
        self.assertEqual(out.count("no such file"), 0, out)
        self.assertEqual(out.count("no row in"), 0, out)

    def test_the_finding_names_the_header_it_saw(self) -> None:
        self.id_only()
        code, out = self.tree.run("check", "--only", "leaf-index")
        self.assertEqual(code, 1, out)
        self.assertIn("id | Brief", out)

    def test_the_documented_column_order_still_indexes(self) -> None:
        self.tree.write("context/topics/widget/README.md",
                        "# widget\n\nVerified: {today}\n\n## Leaves\n\n"
                        "| id | Leaf | Brief |\n| --- | --- | --- |\n"
                        "| `L-0001` | `L-0001-widget.md` | what the rig measured |\n")
        self.assert_passes("check", "--only", "leaf-index")

    def test_a_header_with_no_id_still_passes(self) -> None:
        self.tree.write("context/topics/widget/README.md",
                        "# widget\n\nVerified: {today}\n\n## Leaves\n\n"
                        "| Leaf | What |\n| --- | --- |\n"
                        "| `L-0001-widget.md` | what the rig measured |\n")
        self.assert_passes("check", "--only", "leaf-index")

    def test_a_family_readme_of_id_only_reports_once(self) -> None:
        self.tree.config({"shells": [".claude/rules/context.md"], "leaf_pattern": "^NN-\\d{2}"})
        self.tree.write("context/topics/widget/README.md",
                        "# widget\n\nVerified: {today}\n\n## Leaves\n\n"
                        "| id | Leaf | Brief |\n| --- | --- | --- |\n")
        self.tree.write("context/topics/widget/plan/README.md",
                        "# plan/\n\n| id | Brief |\n| --- | --- |\n| `NN-02` | the order |\n")
        self.tree.write("context/topics/widget/plan/NN-02-a.md", "---\nid: NN-02\nbrief: the order\n---\n")
        code, out = self.tree.run("check", "--only", "leaf-index")
        self.assertEqual(code, 1, out)
        self.assertEqual(out.count("cannot index leaves"), 1, out)
        self.assertEqual(out.count("no such file"), 0, out)
        self.assertEqual(out.count("no row in"), 0, out)

    def test_shape_does_not_report_the_same_false_fact(self) -> None:
        self.id_only()
        code, out = self.tree.run("check", "--only", "shape")
        self.assertEqual(code, 0, out)
        self.assertNotIn("leaf row has no brief", out)

    def test_a_leaves_section_with_no_table_is_unchanged(self) -> None:
        self.tree.write("context/topics/widget/README.md",
                        "# widget\n\nVerified: {today}\n\n## Leaves\n\nprose, and no table.\n")
        self.assert_fails_with("no row in context/topics/widget/README.md", "check", "--only", "leaf-index")

    def test_briefs_reads_no_line_from_a_table_it_cannot_resolve(self) -> None:
        self.tree.config({"shells": [".claude/rules/context.md"], "leaf_pattern": "^NN-\\d{2}",
                          "briefs": {"threshold": 0.6}})
        self.tree.write("context/topics/widget/README.md", ID_ONLY_README)
        self.tree.write("context/topics/widget/NN-01-a.md",
                        "---\nid: NN-01\nbrief: the rig measured 42 per second at batch sixteen\n---\n")
        self.tree.write("context/topics/widget/NN-02-b.md",
                        "---\nid: NN-02\nbrief: the rig measured 42 per second at batch twenty\n---\n")
        code, out = self.tree.run("check", "--only", "briefs")
        self.assertEqual(code, 1, out)
        self.assertIn("context/topics/widget/NN-02-b.md", out)
        self.assertNotIn("README.md:", out)


class LeafIdMessage(Base):
    """`shape` names the id the configured pattern asks for, not the default one a host does not use.

    `leaf_pattern` was honoured by the file matcher and not by this message, so a host numbering its notes
    `NN-name.md` was told to add `id: L-####` - an id shape its own config says it does not use.
    """

    def numbered(self, body: str) -> None:
        self.tree.config({"shells": [".claude/rules/context.md"], "leaf_pattern": "^\\d{2}-"})
        self.tree.write("context/topics/widget/01-scheduler.md", body)
        self.tree.write("context/topics/widget/README.md",
                        "# widget\n\nVerified: {today}\n\n## Leaves\n\n| Leaf | What it answers |\n"
                        "| --- | --- |\n| `01-scheduler.md` | what the batch size measured |\n")

    def test_a_configured_pattern_is_named_not_the_default(self) -> None:
        self.numbered("---\nbrief: what the batch size measured\n---\n")
        out = self.assert_fails_with("no leaf id in the frontmatter", "check", "--only", "shape")
        self.assertIn("\\d{2}-", out)
        self.assertNotIn("L-####", out)

    def test_the_message_names_both_legal_forms(self) -> None:
        self.numbered("---\nbrief: what the batch size measured\n---\n")
        code, out = self.tree.run("check", "--only", "shape")
        self.assertEqual(code, 1, out)
        self.assertIn("`01-`", out)
        self.assertIn("file stem `01-scheduler`", out)

    def test_either_form_is_accepted(self) -> None:
        self.numbered("---\nid: 01-scheduler\nbrief: what the batch size measured\n---\n")
        self.assert_passes("check", "--only", "shape")

    def test_the_default_pattern_still_names_L_hyphen(self) -> None:
        self.tree.write("context/topics/widget/L-0001-widget.md", "---\nbrief: b\n---\n")
        code, out = self.tree.run("check", "--only", "shape")
        self.assertEqual(code, 1, out)
        self.assertIn("`id: L-####`", out)
        self.assertIn("file stem `L-0001-widget`", out)


class Shape(Base):
    def test_leaf_without_brief(self) -> None:
        self.tree.write("context/topics/widget/L-0001-widget.md", "---\nid: L-0001\n---\nbody\n")
        self.assert_fails_with("no `brief:`", "check")

    def test_handoff_without_now(self) -> None:
        self.tree.write("context/topics/widget/HANDOFF.md", "# HANDOFF\n\n## State\n\nthe state\n")
        self.assert_fails_with('no "## Now" heading', "check")

    def test_memory_entry_on_two_lines(self) -> None:
        self.tree.write("context/MEMORY.md", "# MEMORY\n\n- a fact that keeps\n  going on\n")
        self.assert_fails_with("entry continues onto a second line", "check")

    def test_decision_row_without_id(self) -> None:
        self.tree.write("context/topics/widget/decisions.md",
                        "# decisions\n\n| id | Date | Decision | Why | Ruled out |\n"
                        "| --- | --- | --- | --- | --- |\n| 1 | today | x | y | z |\n")
        self.assert_fails_with("not a `D-####` id", "check")


class Caps(Base):
    def test_handoff_over_budget(self) -> None:
        self.tree.config({"shells": [".claude/rules/context.md"],
                          "artefacts": {"HANDOFF.md": {"max_lines": 3}}})
        self.assert_fails_with("lines, max 3", "check")

    def test_a_memory_entry_is_bounded_where_the_host_asks(self) -> None:
        self.tree.append("context/MEMORY.md", "- " + "x" * 700 + "\n")
        self.assert_passes("check", "--only", "caps")
        self.tree.config({"shells": [".claude/rules/context.md"],
                          "root_artefacts": {"MEMORY.md": {"max_lines": 150, "max_entry_chars": 640}}})
        self.assert_fails_with("entry is 702 characters, max 640", "check", "--only", "caps")

    def test_fan_out_past_ten(self) -> None:
        rows = "".join("| `L-00%02d` | `L-00%02d-x.md` | brief %d |\n" % (i, i, i) for i in range(2, 13))
        self.tree.append("context/topics/widget/README.md", rows)
        for i in range(2, 13):
            self.tree.write("context/topics/widget/L-00%02d-x.md" % i,
                            "---\nid: L-00%02d\nbrief: brief %d\n---\n" % (i, i))
        self.assert_fails_with("fan-out is 10", "check")

    def test_leaf_over_budget(self) -> None:
        self.tree.config({"shells": [".claude/rules/context.md"], "leaves": {"max_lines": 5}})
        self.assert_fails_with("lines, max 5", "check")

    def family_leaf(self, path: str, lines: int) -> None:
        self.tree.append("context/topics/widget/README.md",
                         "| `L-0002` | `plan/README.md` | the plan family |\n")
        self.tree.write("context/topics/widget/plan/README.md", "# plan\n")
        body = "".join(f"line {i}\n" for i in range(lines - 6))
        self.tree.write(path, "---\nid: L-0002\nbrief: the plan leaf\n---\n" + body)

    def test_family_leaf_uses_the_family_cap_and_its_own_sentence(self) -> None:
        self.tree.config({"shells": [".claude/rules/context.md"], "leaves": {"max_lines": 20}})
        self.family_leaf("context/topics/widget/plan/L-0002-plan.md", 30)
        self.assert_passes("check", "--only", "caps")

    def test_family_leaf_over_the_family_cap_names_the_family_remedy(self) -> None:
        self.tree.config({"shells": [".claude/rules/context.md"],
                          "leaves": {"max_lines": 20, "family_max_lines": 25}})
        self.family_leaf("context/topics/widget/plan/L-0002-plan.md", 30)
        self.assert_fails_with("a family leaf may be long - split it into a sub-index",
                               "check", "--only", "caps")

    def test_equal_caps_restore_one_budget(self) -> None:
        self.tree.config({"shells": [".claude/rules/context.md"],
                          "leaves": {"max_lines": 20, "family_max_lines": 20}})
        self.family_leaf("context/topics/widget/plan/L-0002-plan.md", 30)
        self.assert_fails_with("lines, max 20", "check", "--only", "caps")

    def test_a_nested_sub_folder_leaf_is_a_family_leaf(self) -> None:
        self.tree.config({"shells": [".claude/rules/context.md"],
                          "leaves": {"max_lines": 20, "family_max_lines": 25}})
        self.family_leaf("context/topics/widget/plan/v2/L-0002-plan.md", 30)
        self.assert_fails_with("a family leaf may be long", "check", "--only", "caps")

    def test_a_topic_override_lifts_one_topic_only(self) -> None:
        rules = "".join(f"{i}. **Rule {i}.**\n\n" for i in range(1, 5))
        self.tree.write("context/topics/widget/MUST-KNOW.md", "# MUST-KNOW\n\n" + rules)
        self.tree.write("context/topics/gadget/MUST-KNOW.md", "# MUST-KNOW\n\n" + rules)
        self.tree.config({"shells": [".claude/rules/context.md"],
                          "artefacts": {"MUST-KNOW.md": {"max_rules": 2}},
                          "topic_artefacts": {"widget": {"MUST-KNOW.md": {"max_rules": 5}}}})
        code, out = self.tree.run("check", "--only", "caps")
        self.assertEqual(code, 1, out)
        self.assertIn("gadget/MUST-KNOW.md: 4 rules, max 2", out)
        self.assertNotIn("widget/MUST-KNOW.md: 4 rules", out)

    def test_a_topic_override_changes_only_that_topics_rule_length(self) -> None:
        rule = "1. **A long rule.** " + "x" * 60 + "\n\n"
        self.tree.write("context/topics/widget/MUST-KNOW.md", "# MUST-KNOW\n\n" + rule)
        self.tree.write("context/topics/gadget/MUST-KNOW.md", "# MUST-KNOW\n\n" + rule)
        self.tree.config({"shells": [".claude/rules/context.md"],
                          "artefacts": {"MUST-KNOW.md": {"max_rules": 5, "max_rule_chars": 10}},
                          "topic_artefacts": {"widget": {"MUST-KNOW.md": {"max_rule_chars": 400}}}})
        code, out = self.tree.run("check", "--only", "caps")
        self.assertEqual(code, 1, out)
        self.assertIn("gadget/MUST-KNOW.md", out)
        self.assertIn("rule is 80 characters, max 10", out)
        self.assertNotIn("widget/MUST-KNOW.md", out)

    def test_an_override_naming_no_topic_is_a_finding(self) -> None:
        self.tree.config({"shells": [".claude/rules/context.md"],
                          "topic_artefacts": {"nowhere": {"MUST-KNOW.md": {"max_rules": 5}}}})
        self.assert_fails_with('topic_artefacts "nowhere" names no topic', "check", "--only", "caps")

    def test_an_override_outside_artefacts_is_a_finding(self) -> None:
        self.tree.config({"shells": [".claude/rules/context.md"],
                          "topic_artefacts": {"widget": {"NOPE.md": {"max_lines": 5}}}})
        self.assert_fails_with('topic_artefacts "widget": "NOPE.md" is not an artefacts entry',
                               "check", "--only", "caps")


class Briefs(Base):
    def test_two_leaves_one_conclusion(self) -> None:
        self.tree.append("context/topics/widget/README.md",
                         "| `L-0002` | `L-0002-again.md` | what the rig measured |\n")
        self.tree.write("context/topics/widget/L-0002-again.md",
                        "---\nid: L-0002\nbrief: what the rig measured\n---\n")
        self.assert_fails_with("similar to L-0001", "check", "--all")

    def test_short_briefs_are_not_similar(self) -> None:
        self.tree.append("context/topics/widget/README.md",
                         "| `L-0002` | `L-0002-other.md` | why the floor moved |\n")
        self.tree.write("context/topics/widget/L-0002-other.md",
                        "---\nid: L-0002\nbrief: why the floor moved\n---\n")
        self.tree.git()
        self.assert_passes("check", "--all")


class SupersededState(Base):
    """A leaf says what replaced it; `shape` checks the pair and `briefs` trusts the marker."""

    def add_leaf(self, name: str, ident: str, front: str) -> None:
        self.tree.append("context/topics/widget/README.md",
                         f"| `{ident}` | `{name}` | brief for {name} |\n")
        self.tree.write(f"context/topics/widget/{name}", f"---\n{front}\n---\n\nbody\n")

    def test_a_superseded_leaf_with_a_resolving_target_passes(self) -> None:
        self.add_leaf("L-0002-old.md", "L-0002",
                      "id: L-0002\nbrief: the old answer\nstatus: superseded\nsuperseded_by: L-0001")
        self.assert_passes("check", "--only", "shape")

    def test_superseded_without_a_target_is_a_finding(self) -> None:
        self.add_leaf("L-0002-old.md", "L-0002",
                      "id: L-0002\nbrief: the old answer\nstatus: superseded")
        self.assert_fails_with("status: superseded without superseded_by:; name the leaf that replaced it",
                               "check", "--only", "shape")

    def test_a_target_that_names_no_leaf_is_a_finding(self) -> None:
        self.add_leaf("L-0002-old.md", "L-0002",
                      "id: L-0002\nbrief: the old answer\nstatus: superseded\nsuperseded_by: L-0009")
        self.assert_fails_with('superseded_by "L-0009" names no leaf in widget',
                               "check", "--only", "shape")

    def test_a_target_without_the_status_is_a_finding(self) -> None:
        self.add_leaf("L-0002-old.md", "L-0002",
                      "id: L-0002\nbrief: the old answer\nsuperseded_by: L-0001")
        self.assert_fails_with("superseded_by: is set without status: superseded",
                               "check", "--only", "shape")

    def test_a_hosts_own_status_value_is_untouched(self) -> None:
        self.add_leaf("L-0002-old.md", "L-0002",
                      "id: L-0002\nbrief: the old answer\nstatus: current")
        self.assert_passes("check", "--only", "shape")

    def test_a_superseded_pair_is_skipped_by_briefs(self) -> None:
        self.add_leaf("L-0002-again.md", "L-0002",
                      "id: L-0002\nbrief: what the rig measured\nstatus: superseded\nsuperseded_by: L-0001")
        self.tree.git()
        self.assert_passes("check", "--all")

    def test_two_current_leaves_still_fail_briefs(self) -> None:
        self.add_leaf("L-0002-again.md", "L-0002",
                      "id: L-0002\nbrief: what the rig measured\nstatus: current")
        self.assert_fails_with("similar to L-0001", "check", "--only", "briefs")


class Pointers(Base):
    def test_dead_citation(self) -> None:
        self.tree.append("context/MEMORY.md", "\n- see `docs/runbook.md` for the rig\n")
        self.assert_fails_with('"docs/runbook.md" does not resolve', "check", "--all")

    def test_bare_names_are_prose(self) -> None:
        self.tree.append("context/MEMORY.md", "\n- see `HANDOFF.md` and `docs/` when in doubt\n")
        self.assert_passes("check", "--all")


class AcceptedAbsent(Base):
    """A gitignored directory and a home-relative path are permanent false findings without a list.

    A host may carry `repos/` and `state/` for real, `/`-anchored in `.gitignore`
    and so absent from every clone, plus two home-relative citations; the retired checker it replaced accepted
    32 entries and its summary printed how many it had accepted.
    """

    def cite(self, token: str) -> None:
        self.tree.append("context/MEMORY.md", "\n- see `" + token + "` for it\n")

    def configured(self, entries: list[str]) -> None:
        self.tree.config({"shells": [".claude/rules/context.md"], "accepted_absent": entries})

    def test_a_prefix_entry_accepts_and_is_counted(self) -> None:
        self.configured(["repos/"])
        self.cite("repos/acme-app/README.md")
        code, out = self.tree.run("check", "--only", "pointers")
        self.assertEqual(code, 0, out)
        self.assertIn("1 accepted absent", out)

    def test_a_glob_entry_accepts(self) -> None:
        self.configured(["reports/qa-*.md"])
        self.cite("reports/qa-2026-11.md")
        self.assert_passes("check", "--only", "pointers")

    def test_a_home_relative_path_needs_no_config(self) -> None:
        self.cite("~/.copilot/instructions/terminal-command-safety.instructions.md")
        self.cite("$HOME/.copilot/agents/reviewer.md")
        code, out = self.tree.run("check", "--only", "pointers")
        self.assertEqual(code, 0, out)
        self.assertIn("2 accepted absent", out)

    def test_a_citation_outside_the_list_still_fails(self) -> None:
        self.configured(["repos/"])
        self.cite("docs/runbook.md")
        self.assert_fails_with('"docs/runbook.md" does not resolve', "check", "--only", "pointers")

    def test_an_entry_that_matches_nothing_is_a_finding(self) -> None:
        self.configured(["repos/"])
        self.assert_fails_with('accepted_absent entry "repos/" matched no citation',
                               "check", "--only", "pointers")


class Installed(Base):
    def test_port_marker_survives(self) -> None:
        self.tree.append(".claude/rules/context.md", "\n<!-- PORT: context-rules -->\n")
        self.assert_fails_with("still contains", "check")

    def test_pointer_shell_to_a_missing_file(self) -> None:
        self.tree.write(".claude/rules/context.md",
                        "The rules for this tree are in `.github/nowhere.md`; read it before you write.\n")
        self.assert_fails_with("which does not resolve", "check")

    def test_missing_entry_block(self) -> None:
        self.tree.write("AGENTS.md", "# AGENTS.md\n\nno block here\n")
        self.assert_fails_with("no <!-- context:begin -->", "check")

    def test_second_entry_block(self) -> None:
        entry = self.tree.read("AGENTS.md")
        self.tree.write("AGENTS.md", entry + "\n" + entry)
        out = self.assert_fails_with("2 begin and 2 end markers", "check")
        self.assertIn("delete it", out)

    def test_markers_are_counted_not_merely_present(self) -> None:
        entry = self.tree.read("AGENTS.md")
        self.tree.write("AGENTS.md", entry + "\n<!-- context:begin -->\nanother block\n")
        self.assert_fails_with("2 begin and 1 end markers", "check")

    def test_empty_entry_block(self) -> None:
        self.tree.write("AGENTS.md",
                        "# AGENTS.md\n\n<!-- context:begin -->\n   \n<!-- context:end -->\n")
        self.assert_fails_with("the entry block is empty", "check")

    def test_end_marker_before_begin(self) -> None:
        self.tree.write("AGENTS.md",
                        "# AGENTS.md\n\n<!-- context:end -->\nx\n<!-- context:begin -->\n")
        self.assert_fails_with("comes before", "check")

    def test_missing_shell_is_not_counted_as_filled(self) -> None:
        (self.tree.root / ".claude/rules/context.md").unlink()
        out = self.assert_fails_with("named in shells, absent", "check", "--only", "installed")
        self.assertIn("0 of 1 shells filled", out)

    def test_nothing_to_check(self) -> None:
        self.tree.config({})
        (self.tree.root / "AGENTS.md").unlink()
        self.assert_fails_with("has not passed", "check", "--only", "installed")


class Ported(Base):
    def test_no_ported_line(self) -> None:
        self.tree.write(".claude/rules/context.md", "The routing table lives here.\n")
        self.assert_fails_with('no "ported:" line', "check", "--only", "ported")

    def test_zero_shells_passes_with_a_count(self) -> None:
        self.tree.config({})
        code, out = self.tree.run("check", "--only", "ported")
        self.assertEqual(code, 0, out)
        self.assertIn("0 shells configured", out)


class ShippedWorkflows(unittest.TestCase):
    """The workflows a host copies must be able to gate the merge they are copied to guard.

    Two lines are load-bearing and neither is visible in a review of a green run. A check-run is named by
    the job, so a job whose `name:` differs from the workflow's reports a check no branch protection
    requires - the pull request stays blocked forever. And the date gate reads each leaf's last commit,
    which a depth-1 clone cannot answer, so it reports the history as unavailable on every push. Both were
    missing from the adopter template once shipped, which is why they are tested rather than prose.
    """

    ROOT = Path(__file__).resolve().parents[1]
    WORKFLOWS = (".github/workflows/context.yml", "port/hooks/ci.yml")

    def read(self, name: str) -> str:
        path = self.ROOT / name
        self.assertTrue(path.is_file(), f"{name} is missing from the release")
        return path.read_text(encoding="utf-8")

    def job(self, name: str, text: str) -> tuple[str | None, str | None]:
        """(job id, its display name) for the single job under the top-level `jobs:` key."""
        lines = text.splitlines()
        starts = [i for i, line in enumerate(lines) if line.rstrip() == "jobs:"]
        self.assertEqual(len(starts), 1, f"{name}: expected exactly one top-level jobs: key")
        job_id = job_name = None
        for line in lines[starts[0] + 1:]:
            if not line.strip():
                continue
            if not line.startswith(" "):
                break
            indent = len(line) - len(line.lstrip())
            key, _, value = line.strip().partition(":")
            if indent == 2:
                job_id, job_name = key, None
            elif indent == 4 and key == "name":
                job_name = value.strip()
        return job_id, job_name

    def test_the_job_name_is_the_check_run_name(self) -> None:
        checked = 0
        for name in self.WORKFLOWS:
            text = self.read(name)
            workflow = re.search(r"(?m)^name:\s*(\S.*?)\s*$", text)
            self.assertIsNotNone(workflow, f"{name} has no top-level name:")
            job_id, job_name = self.job(name, text)
            self.assertIsNotNone(job_id, f"{name} has no job under jobs:")
            self.assertIsNotNone(job_name, f"{name}: job {job_id!r} has no name:, so the check-run is "
                                           f"named after the job id and never satisfies a required "
                                           f"status check named {workflow.group(1)!r}")
            self.assertEqual(job_name.strip("'\""), workflow.group(1).strip("'\""),
                             f"{name}: job {job_id!r} is named {job_name!r}, not the workflow's "
                             f"{workflow.group(1)!r}, so the required check never reports")
            checked += 1
        self.assertEqual(checked, len(self.WORKFLOWS),
                         f"only {checked} of {len(self.WORKFLOWS)} shipped workflows were read")

    def test_the_adopter_workflow_declares_itself_optional(self) -> None:
        """The owner's instruction: a tree must not affect an existing CI, so the example must say so."""
        text = self.read("port/hooks/ci.yml")
        for needle in ("EXAMPLE ONLY", "OPTIONAL", "NOT PART OF AN INSTALL",
                       "must not have this workflow added alongside its own or merged into it",
                       "fetch-depth: 0"):
            self.assertIn(needle, text, f"port/hooks/ci.yml does not state {needle!r}")

    def test_checkout_fetches_the_full_history(self) -> None:
        checked = 0
        for name in self.WORKFLOWS:
            text = self.read(name)
            self.assertIn("actions/checkout", text, f"{name} checks nothing out")
            self.assertRegex(text, r"(?m)^\s+fetch-depth:\s*['\"]?0\s*$",
                             f"{name}: checkout omits fetch-depth: 0, so a depth-1 clone dates no leaf "
                             f"and the date gate reports unavailable history on every push")
            checked += 1
        self.assertEqual(checked, len(self.WORKFLOWS),
                         f"only {checked} of {len(self.WORKFLOWS)} shipped workflows were read")


class LeafPattern(Base):
    """Leaf naming is a config value: a host that numbers its notes `01-name.md` had no leaves at all.

    Failing case: `L-####-*.md` = 0, `NN-*.md` = 87, and `verified` printed
    `ok 11 dated topics, 0 leaves without history` - a green gate over an empty set.
    """

    def numbered(self) -> None:
        (self.tree.root / "context/topics/widget/L-0001-widget.md").unlink()
        self.tree.write("context/topics/widget/01-scheduler.md",
                        "---\nid: 01-scheduler\nbrief: what the batch size measured\n---\n")
        self.tree.write("context/topics/widget/README.md",
                        "# widget\n\nVerified: {today}\n\n## Leaves\n\n| Leaf | What it answers |\n"
                        "| --- | --- |\n| `01-scheduler.md` | what the batch size measured |\n")
        self.tree.git()

    def test_the_default_pattern_is_unchanged(self) -> None:
        self.assert_passes("check", "--all")

    def test_a_configured_pattern_finds_the_hosts_leaves(self) -> None:
        self.numbered()
        self.tree.config({"shells": [".claude/rules/context.md"], "leaf_pattern": "^\\d{2}-"})
        code, out = self.tree.run("check", "--only", "leaf-index", "--only", "verified")
        self.assertEqual(code, 0, out)
        self.assertIn("1 topics, 1 leaves", out)

    def test_nothing_matching_the_pattern_is_reported(self) -> None:
        self.numbered()
        code, out = self.tree.run("check", "--only", "verified")
        self.assertEqual(code, 0, out)
        self.assertIn('leaf_pattern "^L-\\d{4}" matches none of', out)
        self.assertIn("the leaf gates checked nothing", out)

    def test_a_broken_pattern_is_a_config_error(self) -> None:
        self.tree.config({"shells": [".claude/rules/context.md"], "leaf_pattern": "("})
        code, out = self.tree.run("check", "--only", "verified")
        self.assertEqual(code, 2, out)
        self.assertIn("not a valid regular expression", out)


class Verified(Base):
    def test_stale_date(self) -> None:
        readme = self.tree.read("context/topics/widget/README.md").replace(TODAY, "2020-01-01")
        self.tree.write("context/topics/widget/README.md", readme)
        index = self.tree.read("context/topics/INDEX.md").replace(TODAY, "2020-01-01")
        self.tree.write("context/topics/INDEX.md", index)
        self.tree.git()
        self.assert_fails_with("days behind L-0001", "check", "--only", "verified")


class Freshness(Base):
    def leaf(self, extra: str) -> None:
        name = "context/topics/widget/L-0001-widget.md"
        self.tree.write("src/rate.py", "RATE = 42\n")
        self.tree.write(name, self.tree.read(name).replace("brief:", extra + "\nbrief:", 1))
        self.tree.git()

    def digest(self) -> str:
        return hashlib.sha1(b"blob 10\0RATE = 42\n").hexdigest()[:10]

    def check(self, expected: str) -> None:
        self.assert_fails_with(expected, "check", "--only", "verified")

    def test_unchanged_evidence_and_a_future_day_pass(self) -> None:
        self.leaf(f"evidence: src/rate.py@{self.digest()}\nexpires: 2999-01-01")
        self.assert_passes("check", "--only", "verified")

    def test_changed_evidence_is_named(self) -> None:
        self.leaf(f"evidence: src/rate.py@{self.digest()}")
        self.tree.write("src/rate.py", "RATE = 43\n")
        self.check('evidence "src/rate.py" changed since it was read')

    def test_missing_evidence_is_named(self) -> None:
        self.leaf("evidence: src/gone.py@0123456789")
        self.check('evidence "src/gone.py" is gone')

    def test_evidence_outside_the_tree_is_refused(self) -> None:
        self.leaf("evidence: ../other.py@0123456789")
        self.check("is outside this tree")

    def test_evidence_without_a_hash_is_refused(self) -> None:
        self.leaf("evidence: src/rate.py")
        self.check("is not <path>@<hash>")

    def test_a_past_day_is_named(self) -> None:
        self.leaf("expires: 2020-01-01")
        self.check("expired 2020-01-01")

    def test_a_malformed_day_is_named(self) -> None:
        self.leaf("expires: soon")
        self.check("is not a YYYY-MM-DD date")

    def test_a_superseded_leaf_is_skipped(self) -> None:
        self.leaf("status: superseded\nsuperseded_by: L-0001\nexpires: 2020-01-01")
        self.assert_passes("check", "--only", "verified")


class Baseline(Base):
    HANDOFF = "context/topics/widget/HANDOFF.md"

    def test_an_old_finding_is_hidden_and_a_new_advisory_one_blocks(self) -> None:
        self.tree.write(self.HANDOFF, "# no next step\n")
        self.tree.git()
        code, out = self.tree.run("check", "--only", "shape", "--base", "HEAD")
        self.assertEqual(code, 0, out)
        self.assertIn("1 already at HEAD", out)
        config = json.loads(self.tree.read("context.config.json"))
        config["checks_advisory"] = ["shape"]
        (self.tree.root / "context.config.json").write_text(json.dumps(config), encoding="utf-8")
        self.tree.write("context/topics/widget/L-0002-bare.md", "no frontmatter\n")
        out = self.assert_fails_with("L-0002-bare.md", "check", "--only", "shape", "--base", "HEAD")
        self.assertNotIn('no "## Now"', out)

    def test_an_unknown_ref_is_an_error(self) -> None:
        self.tree.git()
        code, out = self.tree.run("check", "--base", "no-such-ref")
        self.assertEqual(code, 2, out)
        self.assertIn("is not a commit", out)


class VerifiedHistory(Base):
    """A leaf with no commit history is named, not left in the summary count alone.

    The gates-table ruling already says an uncommitted leaf is reported and a commit clears it; the
    code silently skipped it.
    """

    def add_leaf(self, name: str, ident: str) -> None:
        self.tree.write(f"context/topics/widget/{name}",
                        f"---\nid: {ident}\nbrief: another conclusion\n---\n")
        self.tree.append("context/topics/widget/README.md",
                         f"| `{ident}` | `{name}` | another conclusion |\n")

    def test_an_untracked_leaf_is_named_while_the_count_stays(self) -> None:
        self.add_leaf("L-0002-more.md", "L-0002")
        out = self.assert_fails_with("no commit history yet (untracked or uncommitted)",
                                     "check", "--only", "verified")
        self.assertIn("context/topics/widget/L-0002-more.md", out)
        self.assertIn("1 dated topics, 1 leaves without history", out)

    def test_a_committed_leaf_is_clean(self) -> None:
        self.add_leaf("L-0002-more.md", "L-0002")
        self.tree.git()
        self.assert_passes("check", "--only", "verified")

    def test_all_leaves_undated_keeps_the_one_whole_tree_finding(self) -> None:
        git = self.tree.root / ".git"
        for path in [git, *git.rglob("*")]:
            if path.is_file():
                os.chmod(path, 0o700)
        shutil.rmtree(git)
        out = self.assert_fails_with("git history unavailable for all 1 leaves",
                                     "check", "--only", "verified")
        self.assertEqual(out.count("no commit history yet"), 0, out)

    def test_a_mixed_tree_reports_the_stale_date_beside_the_untracked_leaf(self) -> None:
        readme = self.tree.read("context/topics/widget/README.md").replace(TODAY, "2020-01-01")
        self.tree.write("context/topics/widget/README.md", readme)
        index = self.tree.read("context/topics/INDEX.md").replace(TODAY, "2020-01-01")
        self.tree.write("context/topics/INDEX.md", index)
        self.tree.git()
        self.add_leaf("L-0002-more.md", "L-0002")
        out = self.assert_fails_with("days behind L-0001", "check", "--only", "verified")
        self.assertIn("no commit history yet", out)
        self.assertIn("context/topics/widget/L-0002-more.md", out)


class ShallowClone(Base):
    """A depth-1 clone must not turn the clone boundary into every leaf's last-commit date.

    Failing case: a depth-1 clone of a 97-commit repo dated every sampled leaf at the
    boundary commit instead of its true date, and printed
    `0 leaves without history`. The guard `undated == len(leaves)` cannot fire there, because the
    boundary commit has no parent and git presents it as the root commit that added every file.
    A silent wrong answer is worse than a loud failure, so the shallow case is one blocking finding.
    """

    def aged_tree(self) -> None:
        """The leaf last changed 2020-01-01; a later commit touches only `MEMORY.md`."""
        for name in ("context/topics/widget/README.md", "context/topics/INDEX.md"):
            self.tree.write(name, self.tree.read(name).replace(TODAY, "2020-06-01"))
        git = self.tree.root / ".git"
        for path in [git, *git.rglob("*")]:
            if path.is_file():
                os.chmod(path, 0o700)
        shutil.rmtree(git)
        self.git_at("old tree", "2020-01-01T00:00:00")
        self.tree.append("context/MEMORY.md", "- the tree was aged for a clone test\n")
        self.git_at("later edit", TODAY + "T00:00:00")

    def git_at(self, message: str, when: str) -> None:
        env = dict(os.environ, GIT_AUTHOR_DATE=when, GIT_COMMITTER_DATE=when)
        for command in (["init", "-q"], ["add", "-A"],
                        ["-c", "user.email=t@example.com", "-c", "user.name=t",
                         "commit", "-qm", message]):
            subprocess.run(["git", "-C", str(self.tree.root)] + command,
                           capture_output=True, text=True, env=env)

    def clone(self, depth: str | None) -> Path:
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        target = Path(holder.name) / "clone"
        command = ["git", "clone", "-q"]
        command += ["--depth", depth] if depth else []
        done = subprocess.run(command + [self.tree.root.as_uri(), str(target)],
                              capture_output=True, text=True)
        if done.returncode != 0:
            self.skipTest(f"git clone is unavailable here: {done.stderr.strip()}")
        return target

    def run_at(self, root: Path, *args: str) -> tuple[int, str]:
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):
            code = contextctl.main(["--root", str(root)] + list(args))
        return code, buffer.getvalue()

    def test_the_premise_the_boundary_commit_dates_an_old_file(self) -> None:
        self.aged_tree()
        full = subprocess.run(["git", "-C", str(self.tree.root), "log", "-1", "--format=%cs",
                               "--", "context/topics/widget/L-0001-widget.md"],
                              capture_output=True, text=True).stdout.strip()
        shallow = subprocess.run(["git", "-C", str(self.clone("1")), "log", "-1", "--format=%cs",
                                  "--", "context/topics/widget/L-0001-widget.md"],
                                 capture_output=True, text=True).stdout.strip()
        self.assertEqual(full, "2020-01-01")
        self.assertEqual(shallow, TODAY)

    def test_one_finding_says_the_dates_were_not_checked(self) -> None:
        self.aged_tree()
        code, out = self.run_at(self.clone("1"), "check", "--only", "verified")
        self.assertEqual(code, 1, out)
        self.assertIn("shallow", out)
        self.assertEqual(out.count("shallow clone"), 1, out)
        self.assertNotIn("days behind", out)
        self.assertNotIn("leaves without history", out)
        self.assertIn("fetch-depth: 0", out)
        self.assertIn("git fetch --unshallow", out)

    def test_the_finding_is_blocking_and_its_advisory_opt_out_exists(self) -> None:
        self.aged_tree()
        target = self.clone("1")
        code, out = self.run_at(target, "check", "--only", "verified", "--warn")
        self.assertEqual(code, 0, out)
        self.assertIn("shallow", out)
        self.tree.config({"shells": [".claude/rules/context.md"], "checks_advisory": ["verified"]})
        (target / "context.config.json").write_text(
            (self.tree.root / "context.config.json").read_text(encoding="utf-8"), encoding="utf-8")
        code, out = self.run_at(target, "check", "--only", "verified")
        self.assertEqual(code, 0, out)
        self.assertIn("shallow", out)

    def test_a_full_clone_is_unchanged_and_compares_dates(self) -> None:
        self.aged_tree()
        target = self.clone(None)
        code, out = self.run_at(target, "check", "--only", "verified")
        self.assertEqual(code, 0, out)
        self.assertNotIn("shallow", out)
        self.assertIn("1 dated topics, 0 leaves without history", out)

    def test_a_full_clone_prints_the_same_run_as_the_source_tree(self) -> None:
        code, source = self.tree.run("check", "--all")
        cloned, out = self.run_at(self.clone(None), "check", "--all")
        self.assertEqual((code, cloned), (0, 0), source + out)
        self.assertEqual(source, out)


class Liveness(Base):
    def test_empty_tree_fails_every_gate(self) -> None:
        self.tree.config({})
        self.tree.clear()
        for gate in ("register", "leaf-index", "shape", "caps"):
            code, out = self.tree.run("check", "--only", gate)
            self.assertEqual(code, 1, f"{gate} passed on an empty tree: {out}")
            self.assertIn("has not passed", out)

    def test_empty_but_present_tree_passes(self) -> None:
        """A location that exists and holds nothing yet is a count, not a defect.

        This is a fresh install before its first topic, and it is the state that made four
        blocking findings teach an operator to switch correct gates off.
        """
        self.tree.clear()
        topics = self.tree.root / "context" / "topics"
        topics.mkdir(parents=True)
        (topics / "INDEX.md").write_text("# Topic register\n", encoding="utf-8")
        self.tree.write("AGENTS.md", ENTRY)
        self.tree.config({})
        for gate in ("register", "leaf-index", "briefs", "verified"):
            code, out = self.tree.run("check", "--only", gate)
            self.assertEqual(code, 0, f"{gate} failed on an empty but present tree: {out}")
            self.assertIn("nothing here yet", out)

    def test_drained_topic_still_passes_briefs(self) -> None:
        """Drain archives the leaves; the gate counts topics, so finished work can go green."""
        (self.tree.root / "context/topics/widget/L-0001-widget.md").unlink()
        (self.tree.root / "context/topics/widget/HANDOFF.md").unlink()
        self.tree.write("context/topics/widget/README.md",
                        "# widget\n\nVerified: {today}\n\n## Leaves\n\n| id | Leaf | Brief - what it answers |\n"
                        "| --- | --- | --- |\n")
        self.tree.git()
        code, out = self.tree.run("check", "--only", "briefs")
        self.assertEqual(code, 0, out)
        self.assertIn("0 briefs in 1 topics", out)


class Archive(Base):
    """A drained topic's files live at context/archive/, outside every gate's scan."""

    def drain(self) -> None:
        root = self.tree.root
        archive = root / "context" / "archive"
        archive.mkdir(parents=True, exist_ok=True)
        for name in ("L-0001-widget.md", "decisions.md", "JOURNEY.md"):
            source = root / "context" / "topics" / "widget" / name
            if source.exists():
                (archive / f"widget-{name}").write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
                source.unlink()
        (root / "context/topics/widget/HANDOFF.md").unlink()
        self.tree.write("context/topics/widget/README.md",
                        "# widget\n\nVerified: {today}\n\n> shim: the work moved to `context/MEMORY.md`.\n\n"
                        "## Leaves\n\n| id | Leaf | Brief - what it answers |\n| --- | --- | --- |\n")
        self.tree.git()

    def test_archive_at_the_root_passes_every_gate(self) -> None:
        self.drain()
        code, out = self.tree.run("check", "--all")
        self.assertEqual(code, 0, out)
        self.assertIn("0 blocking findings", out)

    def test_archive_inside_topics_is_a_finding(self) -> None:
        """The failure the default location exists to prevent: an archive under topics/ reads as a topic."""
        self.drain()
        misplaced = self.tree.root / "context" / "topics" / "archive"
        misplaced.mkdir()
        (misplaced / "widget-L-0001-widget.md").write_text(LEAF, encoding="utf-8")
        self.tree.git()
        code, out = self.tree.run("check")
        self.assertEqual(code, 1, out)
        self.assertIn("context/topics/archive: folder has no row", out)
        self.assertIn("context/topics/archive: topic has no README.md", out)


class DrainedRows(Base):
    """A drain leaves an address in the register, not a folder.

    Failing case: two drained-topic shims made `register` report `9 folders, 9 rows` for
    seven topics and two receipts, and `briefs` divide by nine for a denominator of seven.
    """

    def drain(self, archive: str = "context/archive", name: str = "widget", keep_folder: bool = False) -> Path:
        root = self.tree.root
        target = root / archive / name
        target.mkdir(parents=True, exist_ok=True)
        source = root / "context" / "topics" / name
        for path in sorted(source.rglob("*")):
            if path.is_file():
                (target / path.name).write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
        if not keep_folder:
            shutil.rmtree(source)
        index = self.tree.read("context/topics/INDEX.md").replace(
            f"| `context/topics/{name}/` | the {name} | {TODAY} |",
            f"| `{archive}/{name}/` | drained - the {name} | {TODAY} |")
        self.tree.write("context/topics/INDEX.md", index)
        self.tree.git()
        return target

    def test_an_address_row_passes_every_gate(self) -> None:
        self.drain()
        code, out = self.tree.run("check", "--all")
        self.assertEqual(code, 0, out)
        self.assertIn("1 rows, 0 folders, 1 drained", out)

    def test_a_missing_archive_folder_is_a_finding(self) -> None:
        target = self.drain()
        shutil.rmtree(target)
        self.tree.git()
        self.assert_fails_with("an archive folder that does not exist", "check")

    def test_a_drained_row_needs_a_date(self) -> None:
        self.drain()
        index = self.tree.read("context/topics/INDEX.md").replace(
            f"| `context/archive/widget/` | drained - the widget | {TODAY} |",
            "| `context/archive/widget/` | drained - the widget |  |")
        self.tree.write("context/topics/INDEX.md", index)
        self.tree.git()
        self.assert_fails_with('drained row "widget" has no date', "check")

    def test_a_receipt_and_a_live_topic_cannot_share_a_name(self) -> None:
        self.drain(keep_folder=True)
        self.assert_fails_with("a receipt and a live topic cannot share a name", "check")

    def test_archive_dir_is_the_hosts_to_set(self) -> None:
        self.drain(archive="_archive")
        self.tree.config({"archive_dir": "_archive"})
        self.tree.git()
        code, out = self.tree.run("check", "--all")
        self.assertEqual(code, 0, out)
        self.assertIn("1 drained", out)

    def test_an_archive_inside_topics_is_a_config_error(self) -> None:
        self.tree.config({"archive_dir": "context/topics/archive"})
        code, out = self.tree.run("check")
        self.assertEqual(code, 2, out)
        self.assertIn("is inside topics_dir", out)


class Leaks(Base):
    """Rule 2 as a shape: no citation leaves the tree, no denied name appears in it."""

    def leaks(self, extra: dict | None = None) -> None:
        self.tree.config(dict({"leaks": {"roots": ["context"]}}, **(extra or {})))
        self.tree.git()

    def test_an_absolute_citation_is_a_finding(self) -> None:
        self.leaks()
        self.tree.append("context/topics/widget/README.md", "\nsee `C:\\work\\runbook.md`\n")  # leaks:ok
        self.tree.git()
        self.assert_fails_with("is an absolute or home-relative path", "check", "--only", "leaks")

    def test_a_home_relative_citation_is_a_finding(self) -> None:
        self.leaks()
        self.tree.append("context/topics/widget/README.md", "\nsee `~/notes/rig.md`\n")  # leaks:ok
        self.tree.git()
        self.assert_fails_with("is an absolute or home-relative path", "check", "--only", "leaks")

    def test_a_dotdot_that_escapes_is_a_finding(self) -> None:
        self.leaks()
        self.tree.append("context/topics/widget/README.md", "\nsee `../../../../outside.md`\n")  # leaks:ok
        self.tree.git()
        self.assert_fails_with("escapes the tree", "check", "--only", "leaks")

    def test_a_dotdot_that_stays_inside_is_not(self) -> None:
        self.leaks()
        self.tree.append("context/topics/widget/README.md", "\nsee `../README.md`\n")
        self.tree.git()
        code, out = self.tree.run("check", "--only", "leaks")
        self.assertEqual(code, 0, out)

    def test_the_marker_skips_a_line_and_the_count_is_printed(self) -> None:
        self.leaks()
        self.tree.append("context/topics/widget/README.md",
                         "\nthe rule forbids `C:\\` <!-- leaks:ok -->\n")
        self.tree.git()
        code, out = self.tree.run("check", "--only", "leaks")
        self.assertEqual(code, 0, out)
        self.assertIn("1 lines exempt", out)

    def test_a_deny_term_is_a_finding(self) -> None:
        self.leaks()
        (self.tree.root / ".leaks-deny.txt").write_text("acme-hub\n", encoding="utf-8")
        self.tree.append("context/topics/widget/README.md", "\nmeasured on acme-hub last week\n")
        self.tree.git()
        self.assert_fails_with("is on this host's deny list", "check", "--only", "leaks")

    def test_an_absent_deny_file_is_counted_not_hidden(self) -> None:
        self.leaks()
        code, out = self.tree.run("check", "--only", "leaks")
        self.assertEqual(code, 0, out)
        self.assertIn("0 deny terms", out)

    def test_a_scope_that_does_not_exist_is_a_finding(self) -> None:
        self.tree.config({"leaks": {"roots": ["nowhere"]}})
        self.tree.git()
        self.assert_fails_with("that location does not exist", "check", "--only", "leaks")

    def test_an_allowed_path_is_suppressed_and_counted(self) -> None:
        self.tree.config({"leaks": {"roots": ["context"], "allow": [
            {"path": "~/notes/", "reason": "the host's notes folder is a documented fact"}]}})
        self.tree.append("context/topics/widget/README.md", "\nsee `~/notes/rig.md`\n")  # leaks:ok
        self.tree.git()
        code, out = self.tree.run("check", "--only", "leaks")
        self.assertEqual(code, 0, out)
        self.assertIn("1 allowed", out)

    def test_an_allow_entry_without_a_reason_exits_two(self) -> None:
        self.tree.config({"leaks": {"roots": ["context"], "allow": [{"path": "~/notes/"}]}})
        code, out = self.tree.run("check", "--only", "leaks")
        self.assertEqual(code, 2, out)
        self.assertIn("leaks.allow", out)
        self.assertIn("reason", out)

    def test_an_allow_entry_that_matches_nothing_is_a_finding(self) -> None:
        self.tree.config({"leaks": {"roots": ["context"], "allow": [
            {"path": "~/nowhere/", "reason": "a class that no longer appears"}]}})
        self.tree.git()
        self.assert_fails_with('leaks.allow entry "~/nowhere/" matched no citation',  # leaks:ok
                               "check", "--only", "leaks")

    def test_a_deny_term_on_an_allowed_path_line_still_reports(self) -> None:
        self.tree.config({"leaks": {"roots": ["context"], "allow": [
            {"path": "~/notes/", "reason": "the host's notes folder is a documented fact"}]}})
        (self.tree.root / ".leaks-deny.txt").write_text("acme-hub\n", encoding="utf-8")
        self.tree.append("context/topics/widget/README.md",
                         "\n`~/notes/rig.md` was written while on acme-hub\n")  # leaks:ok
        self.tree.git()
        self.assert_fails_with("is on this host's deny list", "check", "--only", "leaks")

    def test_a_prefix_or_glob_allow_entry_matches(self) -> None:
        self.tree.config({"leaks": {"roots": ["context"], "allow": [
            {"path": "C:\\work\\*", "reason": "the deployment host is a documented fact"}]}})
        self.tree.append("context/topics/widget/README.md", "\nsee `C:\\work\\runbook.md`\n")  # leaks:ok
        self.tree.git()
        code, out = self.tree.run("check", "--only", "leaks")
        self.assertEqual(code, 0, out)
        self.assertIn("1 allowed", out)


class ExtraChecks(Base):
    """A host attaches its own rules through `extra_checks`; the published tool rejected the key outright.

    Failing case: three unique rules (`shell_checks:refs`, `:one_home`, `:briefing_current`)
    were refused as gate names, so the coverage its retired checker was retired *into* became unreachable.
    """

    def module(self, source: str) -> None:
        path = self.tree.root / "scripts" / "host_checks.py"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")

    def configured(self, *specs: str) -> None:
        self.tree.config({"shells": [".claude/rules/context.md"], "extra_checks": list(specs)})

    def test_a_host_check_reports_under_its_own_name(self) -> None:
        self.module('def policy(root, cfg):\n'
                    '    return [{"message": "policy.md is missing", "rel": "docs/policy.md", "line": 3}]\n')
        self.configured("host_checks:policy")
        code, out = self.tree.run("check", "--all")
        self.assertEqual(code, 1, out)
        self.assertIn("extra:host_checks.policy", out)
        self.assertIn("docs/policy.md:3: policy.md is missing", out)

    def test_plain_strings_are_accepted(self) -> None:
        self.module('def shallow(root, cfg):\n    return ["a plain sentence"]\n')
        self.configured("host_checks:shallow")
        self.assert_fails_with("a plain sentence", "check", "--all")

    def test_a_clean_check_raises_the_denominator(self) -> None:
        self.module('def clean(root, cfg):\n    return []\n')
        self.configured("host_checks:clean")
        code, out = self.tree.run("check", "--all")
        self.assertEqual(code, 0, out)
        self.assertIn("extra:host_checks.clean", out)
        self.assertIn("12 of 12 gates ran", out)

    def test_it_runs_only_with_all(self) -> None:
        self.module('def clean(root, cfg):\n    return ["should not run"]\n')
        self.configured("host_checks:clean")
        code, out = self.tree.run("check")
        self.assertEqual(code, 0, out)
        self.assertNotIn("extra:", out)
        self.assertIn("5 of 11 gates ran", out)

    def test_zero_extras_keeps_the_denominator(self) -> None:
        self.configured()
        code, out = self.tree.run("check", "--all")
        self.assertEqual(code, 0, out)
        self.assertIn("11 of 11 gates ran", out)

    def test_a_missing_module_is_a_finding_not_a_traceback(self) -> None:
        self.configured("nowhere:policy")
        self.assert_fails_with('no "nowhere" module under scripts/', "check", "--all")

    def test_a_missing_function_is_a_finding(self) -> None:
        self.module('def other(root, cfg):\n    return []\n')
        self.configured("host_checks:policy")
        self.assert_fails_with('has no callable "policy"', "check", "--all")

    def test_a_raising_function_is_a_finding(self) -> None:
        self.module('def boom(root, cfg):\n    raise ValueError("spec broke")\n')
        self.configured("host_checks:boom")
        self.assert_fails_with("raised ValueError: spec broke", "check", "--all")

    def test_a_spec_without_a_function_is_a_config_error(self) -> None:
        self.configured("host_checks")
        code, out = self.tree.run("check", "--all")
        self.assertEqual(code, 2, out)
        self.assertIn('is not "module:function"', out)


class InstallProof(Base):
    """`check --only installed` is the runbook's install proof, so a legacy config may not preempt it.

    Failing case: seven `is not a gate this tool has` errors and exit 2 for `--all` **and**
    for `--only installed` - the command ADOPT step 6 tells an adopter to run.
    """

    def legacy(self) -> None:
        self.tree.config({"shells": [".claude/rules/context.md"],
                          "checks_advisory": ["budget", "journey"],
                          "checks_disabled": ["leaves"],
                          "extra_checks": ["shell_checks:refs"]})

    def test_only_installed_runs_despite_unknown_names(self) -> None:
        self.legacy()
        code, out = self.tree.run("check", "--only", "installed")
        self.assertEqual(code, 0, out)
        self.assertIn("installed    ok", out)

    def test_the_ignored_names_are_printed_not_swallowed(self) -> None:
        self.legacy()
        code, out = self.tree.run("check", "--only", "installed")
        self.assertEqual(code, 0, out)
        self.assertIn("note:", out)
        self.assertIn('"budget" is not a gate this tool has', out)

    def test_any_other_invocation_keeps_todays_strictness(self) -> None:
        self.legacy()
        code, out = self.tree.run("check")
        self.assertEqual(code, 2, out)
        self.assertIn("error:", out)

    def test_a_bom_encoded_config_is_read(self) -> None:
        path = self.tree.root / "context.config.json"
        payload = {"shells": [".claude/rules/context.md"]}
        path.write_bytes(b"\xef\xbb\xbf" + json.dumps(payload).encode("utf-8"))
        self.assert_passes("check")


class Cli(Base):
    def test_unknown_gate_exits_two(self) -> None:
        code, out = self.tree.run("check", "--only", "registr")
        self.assertEqual(code, 2, out)
        self.assertIn("unknown gate", out)
        self.assertIn("known gates", out)

    def test_disabled_gate_cannot_be_asked_for(self) -> None:
        self.tree.config({"checks_disabled": ["installed"]})
        code, out = self.tree.run("check", "--only", "installed")
        self.assertEqual(code, 2, out)
        self.assertIn("disabled", out)

    def test_unknown_name_in_config_exits_two(self) -> None:
        self.tree.config({"checks_advisory": ["shappe"]})
        code, out = self.tree.run("check")
        self.assertEqual(code, 2, out)
        self.assertIn("not a gate this tool has", out)

    def test_warn_exits_zero_with_the_same_finding(self) -> None:
        self.tree.append("context/topics/INDEX.md",
                         "| `context/topics/pricing/` | pricing | {today} |\n")
        code, out = self.tree.run("check", "--all", "--warn")
        self.assertEqual(code, 0, out)
        self.assertIn("no such folder", out)

    def test_advisory_prints_and_does_not_block(self) -> None:
        self.tree.config({"shells": [".claude/rules/context.md"], "checks_advisory": ["register"]})
        self.tree.append("context/topics/INDEX.md",
                         "| `context/topics/pricing/` | pricing | {today} |\n")
        code, out = self.tree.run("check")
        self.assertEqual(code, 0, out)
        self.assertIn("1 advisory", out)

    def test_json_is_parseable(self) -> None:
        code, out = self.tree.run("check", "--all", "--json")
        self.assertEqual(code, 0, out)
        payload = json.loads(out)
        self.assertEqual(payload["exit"], 0)
        self.assertEqual(len(payload["gates"]), 11)
        self.assertEqual(payload["gates"][0]["gate"], "installed")

    def test_disabled_names_are_echoed(self) -> None:
        self.tree.config({"shells": [".claude/rules/context.md"], "checks_disabled": ["ported"]})
        code, out = self.tree.run("check", "--all")
        self.assertEqual(code, 0, out)
        self.assertIn("disabled: ported", out)

    def test_installed_cannot_be_skipped(self) -> None:
        code, out = self.tree.run("check", "--skip", "installed")
        self.assertEqual(code, 2, out)
        self.assertIn("cannot be skipped", out)

    def test_partial_run_declares_the_full_denominator(self) -> None:
        code, out = self.tree.run("check", "--only", "register")
        self.assertEqual(code, 0, out)
        self.assertIn("2 of 11 gates ran", out)


class NoteCommand(Base):
    """`note` is the one command that writes: one entry appended to one topic's JOURNEY.md."""

    JOURNEY = "context/topics/widget/JOURNEY.md"

    def snapshots(self) -> dict[str, bytes]:
        return {path.relative_to(self.tree.root).as_posix(): path.read_bytes()
                for path in self.tree.root.rglob("*") if path.is_file() and ".git" not in path.parts}

    def test_note_creates_the_journey_and_appends_one_entry(self) -> None:
        code, out = self.tree.run("note", "--topic", "widget", "--did", "measured the batch size",
                                  "--produced", "L-0001")
        self.assertEqual(code, 0, out)
        self.assertIn("J-0001 appended to context/topics/widget/JOURNEY.md", out)
        text = self.tree.read(self.JOURNEY)
        self.assertRegex(text, r"(?m)^### J-0001 · \S+ · widget$")
        self.assertIn("- did: measured the batch size", text)
        self.assertIn("- produced: L-0001", text)

    def test_ids_increment_and_existing_lines_are_untouched(self) -> None:
        self.tree.write(self.JOURNEY,
                        "# JOURNEY\n\n### J-0007 · 2026-01-01T00:00:00+07:00 · widget\n"
                        "- did: an earlier turn\n- produced: -\n")
        before = self.tree.read(self.JOURNEY)
        code, out = self.tree.run("note", "--topic", "widget", "--did", "the next turn")
        self.assertEqual(code, 0, out)
        self.assertIn("J-0008 appended", out)
        after = self.tree.read(self.JOURNEY)
        self.assertTrue(after.startswith(before), "an existing line was edited")
        self.assertIn("- produced: -", after)

    def test_optional_fields_are_written_only_when_given(self) -> None:
        self.tree.run("note", "--topic", "widget", "--did", "bare turn")
        bare = self.tree.read(self.JOURNEY)
        self.assertNotIn("- expect:", bare)
        self.assertNotIn("- observed:", bare)
        self.assertNotIn("- refs:", bare)
        code, out = self.tree.run("note", "--topic", "widget", "--did", "full turn",
                                  "--produced", "L-0001", "--expect", "42/s",
                                  "--observed", "41/s", "--refs", "context/topics/widget/README.md")
        self.assertEqual(code, 0, out)
        full = self.tree.read(self.JOURNEY)
        self.assertIn("- expect: 42/s", full)
        self.assertIn("- observed: 41/s", full)
        self.assertIn("- refs: context/topics/widget/README.md", full)

    def test_refuses_a_missing_topic(self) -> None:
        code, out = self.tree.run("note", "--topic", "nowhere", "--did", "x")
        self.assertEqual(code, 2, out)
        self.assertIn("no topic folder at context/topics/nowhere/", out)

    def test_refuses_an_empty_did(self) -> None:
        code, out = self.tree.run("note", "--topic", "widget", "--did", "  ")
        self.assertEqual(code, 2, out)
        self.assertIn("needs --did", out)

    def test_refuses_a_did_over_the_cap(self) -> None:
        code, out = self.tree.run("note", "--topic", "widget", "--did", "x" * 201)
        self.assertEqual(code, 2, out)
        self.assertIn("over the 200-char limit", out)
        self.assertFalse((self.tree.root / self.JOURNEY).exists(), "a refused note wrote the file")

    def test_note_touches_only_the_journey_file_and_writes_lf(self) -> None:
        before = self.snapshots()
        code, out = self.tree.run("note", "--topic", "widget", "--did", "one turn")
        self.assertEqual(code, 0, out)
        after = self.snapshots()
        changed = sorted(set(after) ^ set(before)) + \
            sorted(name for name in after if name in before and after[name] != before[name])
        self.assertEqual(changed, [self.JOURNEY])
        self.assertNotIn(b"\r", (self.tree.root / self.JOURNEY).read_bytes())


if __name__ == "__main__":
    unittest.main()
