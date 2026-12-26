"""A newer release is announced from a local repository standing in for the public one."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / "skeleton/scripts/contextctl.py"
HAVE = (ROOT / "VERSION").read_text(encoding="utf-8").strip()


class Releases(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.releases = self.root / "releases"
        self.releases.mkdir()
        self.git("init", "-q")
        self.git("commit", "-q", "--allow-empty", "-m", "x")
        patch = mock.patch.dict(os.environ, {
            "AGCX_UPDATE_URL": self.releases.as_uri(), "AGCX_CACHE_DIR": str(self.root / "cache"), "CI": "",
            "AGCX_NO_UPDATE_CHECK": "", "PYTHONPATH": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1"})
        patch.start()
        self.addCleanup(patch.stop)
        self.host = self.root / "host"
        (self.host / "scripts").mkdir(parents=True)
        shutil.copy(RUNNER, self.host / "scripts/contextctl.py")

    def git(self, *args: str) -> None:
        subprocess.run(["git", "-C", str(self.releases), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                        *args], check=True, capture_output=True)

    def run_it(self, *args: str, stdin: str | None = None) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, *args], input=stdin, capture_output=True, encoding="utf-8",
                              cwd=self.host, timeout=120)

    def check(self) -> subprocess.CompletedProcess:
        return self.run_it("scripts/contextctl.py", "check", "--only", "caps", "--json")

    def test_the_same_release_is_silent(self) -> None:
        self.git("tag", f"v{HAVE}")
        self.assertNotIn("available", self.check().stderr)
        self.assertEqual(self.run_it("scripts/contextctl.py", "check-update").returncode, 0)

    def test_a_newer_one_follows_the_report_and_never_changes_it(self) -> None:
        self.git("tag", "v99.0.0")
        done = self.check()
        self.assertIn("agcx 99.0.0 is available", done.stderr)
        json.loads(done.stdout)
        self.assertEqual(self.run_it("scripts/contextctl.py", "check-update").returncode, 2)
        self.assertEqual(self.run_it("-m", "agcx", "check-update").returncode, 2)

    def test_ci_and_an_opt_out_do_not_ask(self) -> None:
        self.git("tag", "v99.0.0")
        for name in ("CI", "AGCX_NO_UPDATE_CHECK"):
            with mock.patch.dict(os.environ, {name: "1"}):
                self.assertNotIn("available", self.check().stderr)
        self.assertFalse((self.root / "cache").exists())

    def test_an_unreachable_source_is_silent(self) -> None:
        with mock.patch.dict(os.environ, {"AGCX_UPDATE_URL": (self.root / "gone").as_uri()}):
            self.assertNotIn("available", self.check().stderr)
            self.assertEqual(self.run_it("scripts/contextctl.py", "check-update").returncode, 1)

    def test_an_agent_is_told_over_mcp(self) -> None:
        self.git("tag", "v99.0.0")
        handoff = self.host / "context/topics/widget/HANDOFF.md"
        handoff.parent.mkdir(parents=True)
        handoff.write_text("## Now\n\n1. measure it\n", encoding="utf-8")
        calls = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                 {"jsonrpc": "2.0", "method": "notifications/initialized"},
                 {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                 *[{"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"name": name}}
                   for i, name in ((3, "check"), (4, "status"), (5, "check_update"), (6, "nope"))]]
        done = self.run_it("-m", "agcx", "mcp", stdin="".join(json.dumps(c) + "\n" for c in calls))
        replies = {r["id"]: r["result"] for r in map(json.loads, done.stdout.splitlines())}
        self.assertEqual(sorted(replies), [1, 2, 3, 4, 5, 6], done.stderr)
        self.assertEqual([t["name"] for t in replies[2]["tools"]], ["check", "status", "check_update"])
        self.assertIn("blocking", replies[3]["content"][0]["text"])
        self.assertIn("widget: 1. measure it", replies[4]["content"][0]["text"])
        for ident in (3, 4, 5):
            self.assertIn("99.0.0 is available", replies[ident]["content"][-1]["text"])
        self.assertTrue(replies[6]["isError"])


if __name__ == "__main__":
    unittest.main()
