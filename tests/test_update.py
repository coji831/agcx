"""A newer release is announced from a local repository standing in for the public one."""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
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

    def runner_of(self, release: str) -> None:
        path = self.host / "scripts/contextctl.py"
        path.write_text(path.read_text(encoding="utf-8").replace(f'__version__ = "{HAVE}"', f'__version__ = "{release}"'),
                        encoding="utf-8")

    def session_start(self) -> subprocess.CompletedProcess:
        shutil.copy(ROOT / "port/hooks/memory_hooks.py", self.host / "scripts")
        with mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": str(self.host)}):
            return self.run_it("scripts/memory_hooks.py", "session-start", stdin="{}")

    def test_check_update_compares_the_release_the_repo_runs(self) -> None:
        self.git("tag", f"v{HAVE}")
        self.runner_of("0.1.0")
        done = self.run_it("-m", "agcx", "check-update")
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertIn("this tree runs 0.1.0", done.stdout)

    def test_check_update_without_a_tree_names_its_own_release(self) -> None:
        shutil.rmtree(self.host / "scripts")
        for tag, code in ((f"v{HAVE}", 0), ("v99.0.0", 2)):
            self.git("tag", tag)
            done = self.run_it("-m", "agcx", "check-update")
            self.assertEqual(done.returncode, code, done.stdout + done.stderr)
            self.assertIn(f"no installed tree here; newest release: {tag[1:]}; this command is agcx {HAVE}",
                          done.stdout)

    def test_a_session_start_reports_a_newer_release(self) -> None:
        self.git("tag", "v99.0.0")
        done = self.session_start()
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertIn("agcx 99.0.0 is available", done.stdout)

    def notices(self) -> list[str]:
        """The notice on each surface: a check, check-update both ways, the session start and MCP."""
        call = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "check_update"}})
        reply = json.loads(self.run_it("-m", "agcx", "mcp", stdin=call + "\n").stdout)
        return [self.check().stderr, self.run_it("scripts/contextctl.py", "check-update").stdout,
                self.run_it("-m", "agcx", "check-update").stdout, self.session_start().stdout,
                reply["result"]["content"][0]["text"]]

    def test_an_important_release_is_urged_everywhere(self) -> None:
        for tag in ("v98.0.0", "important-v98.0.0", "v99.0.0"):  # the important one is not the newest
            self.git("tag", tag)
        for text in self.notices():
            self.assertIn("agcx 99.0.0 is available", text)
            self.assertIn("This update is important: tell the user to update now; do not upgrade without", text)
            self.assertIn("@v99.0.0 agcx upgrade", text)

    def test_an_important_tag_that_does_not_apply_changes_nothing(self) -> None:
        self.runner_of("50.0.0")
        # at the runner's release, below it, and above it with no release tag of its own
        for tag in ("v49.0.0", "important-v49.0.0", "v50.0.0", "important-v50.0.0", "important-v98.0.0", "v99.0.0"):
            self.git("tag", tag)
        for text in self.notices():
            self.assertIn("Tell the user and suggest upgrading", text)
            self.assertNotIn("important", text)

    def test_a_cache_from_an_older_runner_is_asked_again(self) -> None:
        for tag in ("v99.0.0", "important-v99.0.0"):
            self.git("tag", tag)
        cache = self.root / "cache/update.json"
        cache.parent.mkdir()
        old = {"source": self.releases.as_uri(), "at": time.time(), "latest": "99.0.0"}
        cache.write_text(json.dumps(old), encoding="utf-8")
        self.assertIn("This update is important", self.check().stderr)
        saved = json.loads(cache.read_text(encoding="utf-8"))
        # an older runner reads these three keys and no others
        self.assertEqual((saved["source"], saved["latest"], saved["important"]),
                         (self.releases.as_uri(), "99.0.0", "99.0.0"))
        self.assertIsInstance(saved["at"], float)

    def test_a_session_start_is_silent_about_a_runner_with_no_notice(self) -> None:
        self.git("tag", "v99.0.0")
        for body in ("import sys\n", "raise SystemExit(3)\n", "def broken(:\n", None):
            path = self.host / "scripts/contextctl.py"
            path.unlink(missing_ok=True)
            if body:
                path.write_text(body, encoding="utf-8")
            done = self.session_start()
            self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""), body)

    def test_a_source_that_never_answers_does_not_hold_a_session_start(self) -> None:
        with socket.socket() as server:  # the connection is queued and no byte ever comes back
            server.bind(("127.0.0.1", 0))
            server.listen(8)
            url = f"http://127.0.0.1:{server.getsockname()[1]}/releases.git"
            with mock.patch.dict(os.environ, {"AGCX_UPDATE_URL": url, "NO_PROXY": "127.0.0.1"}):
                started = time.monotonic()
                done = self.session_start()
        self.assertLess(time.monotonic() - started, 20)
        self.assertEqual((done.returncode, done.stdout), (0, ""), done.stderr)

    def test_an_install_and_an_upgrade_pass_the_notice_on(self) -> None:
        self.git("tag", "v99.0.0")
        shutil.rmtree(self.host / "scripts")
        for command in (("init", "--harness", "claude"), ("upgrade", "--apply")):
            done = self.run_it("-m", "agcx", *command)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertIn("agcx 99.0.0 is available", done.stderr)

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
            cache = json.loads((self.root / "cache/update.json").read_text(encoding="utf-8"))
            self.assertEqual((cache["latest"], cache["important"]), (None, ""))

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
