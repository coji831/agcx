#!/usr/bin/env python3
"""Tests for the example hook handler: fed sample payloads, run as a harness runs it."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

os.environ["AGCX_NO_UPDATE_CHECK"] = "1"  # no test asks the network for a release
REPO = Path(__file__).resolve().parents[1]


class Hooks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        shutil.copytree(REPO / "skeleton", self.root, dirs_exist_ok=True)
        shutil.copy(REPO / "port" / "hooks" / "memory_hooks.py", self.root / "scripts")
        # The shipped shells still hold markers, so `installed` would fail every run and prove nothing.
        config = self.root / "context.config.json"
        cfg = json.loads(config.read_text(encoding="utf-8"))
        cfg["checks_disabled"] = ["installed", "ported"]
        config.write_text(json.dumps(cfg), encoding="utf-8")

    def hook(self, action, payload):
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
        return subprocess.run(
            [sys.executable, str(self.root / "scripts" / "memory_hooks.py"), action],
            input=json.dumps({"cwd": str(self.root), **payload}),
            capture_output=True, encoding="utf-8", env=env,
        )

    def log(self):
        path = self.root / ".context-loads.log"
        return path.read_text(encoding="utf-8") if path.exists() else ""

    def test_session_start_prints_each_now_section_and_no_other(self):
        (self.root / "context/topics/widget/HANDOFF.md").write_text(
            "# H\n\n## Now\n\n1. ship it\n\n## State\n\nsecret state\n", encoding="utf-8")
        done = self.hook("session-start", {})
        self.assertEqual(done.returncode, 0)
        self.assertIn("widget:\n1. ship it", done.stdout)
        self.assertNotIn("secret state", done.stdout)

    def test_session_start_is_capped(self):
        (self.root / "context/topics/widget/HANDOFF.md").write_text(
            "## Now\n" + "line\n" * 100, encoding="utf-8")
        self.assertLessEqual(len(self.hook("session-start", {}).stdout.splitlines()), 42)

    def test_an_edit_to_a_clean_tree_is_silent(self):
        done = self.hook("after-edit", {"tool_input": {"file_path": "context/MEMORY.md"}})
        self.assertEqual((done.returncode, done.stderr), (0, ""))

    def test_an_edit_that_breaks_the_tree_is_handed_back(self):
        readme = self.root / "context/topics/widget/HANDOFF.md"
        readme.write_text("# no next step\n", encoding="utf-8")
        done = self.hook("after-edit", {"tool_input": {"file_path": str(readme)}})
        self.assertEqual(done.returncode, 2)
        self.assertIn("## Now", done.stderr)

    def test_an_edit_outside_the_tree_runs_nothing(self):
        (self.root / "context/topics/widget/HANDOFF.md").write_text("# broken\n", encoding="utf-8")
        done = self.hook("after-edit", {"tool_input": {"file_path": "src/app.py"}})
        self.assertEqual((done.returncode, done.stderr), (0, ""))

    def test_copilot_style_string_arguments_are_read(self):
        (self.root / "context/topics/widget/HANDOFF.md").write_text("# broken\n", encoding="utf-8")
        args = json.dumps({"path": "context/topics/widget/HANDOFF.md"})
        self.assertEqual(self.hook("after-edit", {"toolArgs": args}).returncode, 2)

    def test_reads_under_context_and_rule_loads_are_logged(self):
        self.hook("log-load", {"tool_input": {"file_path": "context/MEMORY.md"}})
        self.hook("log-load", {"tool_input": {"file_path": "src/app.py"}})
        self.hook("log-load", {"hook_event_name": "InstructionsLoaded", "load_reason": "session_start",
                               "file_path": str(self.root / "AGENTS.md")})
        log = self.log()
        self.assertIn("read\tcontext/MEMORY.md", log)
        self.assertIn("session_start\tAGENTS.md", log)
        self.assertNotIn("app.py", log)


if __name__ == "__main__":
    unittest.main()
