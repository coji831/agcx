"""`agcx init` and `agcx upgrade`, run as a host would run them."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
ENV = {**os.environ, "PYTHONPATH": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1", "AGCX_NO_UPDATE_CHECK": "1"}


def git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                          capture_output=True)


class Host(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)

    def agcx(self, *args: str, expect: int = 0) -> str:
        done = subprocess.run([sys.executable, "-m", "agcx", *args, "--repo", str(self.repo)], capture_output=True,
                              encoding="utf-8", env=ENV, cwd=self.repo, stdin=subprocess.DEVNULL, timeout=120)
        self.assertEqual(done.returncode, expect, done.stdout + done.stderr)
        return done.stdout + done.stderr

    def put(self, name: str, value: str) -> None:
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value, encoding="utf-8", newline="\n")

    def read(self, name: str) -> str:
        return (self.repo / name).read_text(encoding="utf-8")

    def snapshot(self) -> dict[str, bytes]:
        return {p.relative_to(self.repo).as_posix(): p.read_bytes() for p in self.repo.rglob("*")
                if p.is_file() and ".git" not in p.relative_to(self.repo).parts and "__pycache__" not in p.parts}


class Init(Host):
    def test_an_empty_folder_passes_the_gates(self) -> None:
        self.agcx("init", "--harness", "claude,copilot", "--hooks")
        done = subprocess.run([sys.executable, "scripts/contextctl.py", "check", "--all"], cwd=self.repo,
                              capture_output=True, encoding="utf-8", env=ENV)
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertIn("2 of 2 shells filled", done.stdout)
        self.assertTrue((self.repo / ".claude/skills/context-wrap/SKILL.md").is_file())
        self.assertIn(".claude/skills/context-wrap/SKILL.md", self.read(".github/skills/context-wrap/SKILL.md"))
        self.assertFalse((self.repo / "context/topics/widget").exists())

    def test_a_dry_run_writes_nothing(self) -> None:
        out = self.agcx("init", "--harness", "claude", "--dry-run")
        self.assertIn("create   scripts/contextctl.py", out)
        self.assertEqual(self.snapshot(), {})

    def test_the_hosts_own_files_survive(self) -> None:
        self.put("AGENTS.md", "# mine\n\nkeep me\n")
        self.put(".gitignore", "node_modules/\n")
        self.agcx("init", "--harness", "claude", expect=0)
        self.assertIn("keep me", self.read("AGENTS.md"))
        self.assertIn("context:begin", self.read("AGENTS.md"))
        self.assertFalse((self.repo / "CLAUDE.md").exists(), "a new CLAUDE.md would hide AGENTS.md")
        self.assertTrue(self.read(".gitignore").startswith("node_modules/\n"))

    def test_a_tree_that_exists_is_refused(self) -> None:
        self.put("context/MEMORY.md", "mine\n")
        self.assertIn("already exists", self.agcx("init", "--harness", "claude", expect=2))

    def test_without_a_terminal_an_unknown_agent_must_be_named(self) -> None:
        self.assertIn("--harness", self.agcx("init", expect=2))


    def test_crlf_files_keep_their_line_endings(self) -> None:
        for name in ("CLAUDE.md", ".gitignore"):
            (self.repo / name).write_bytes(b"# mine\r\n\r\nkeep/\r\n")
        self.agcx("init", "--harness", "claude")
        for name in ("CLAUDE.md", ".gitignore"):
            body = (self.repo / name).read_bytes()
            self.assertEqual(body.count(b"\r\n"), body.count(b"\n"), name)

    def test_a_host_script_of_the_same_name_stops_the_install(self) -> None:
        self.put("scripts/contextctl.py", "# mine\n")
        self.assertIn("scripts/contextctl.py already exists", self.agcx("init", "--harness", "claude", expect=2))
        self.assertEqual(list(self.snapshot()), ["scripts/contextctl.py"])

    def test_a_destination_that_cannot_be_written_leaves_no_half_tree(self) -> None:
        (self.repo / "CLAUDE.md").mkdir()
        out = self.agcx("init", "--harness", "claude", expect=2)
        self.assertIn("CLAUDE.md is a folder", out)
        self.assertNotIn("Traceback", out)
        self.assertFalse((self.repo / "context").exists())
        (self.repo / "CLAUDE.md").rmdir()
        self.agcx("init", "--harness", "claude")

    def test_a_write_that_fails_midway_is_undone(self) -> None:
        sys.path.insert(0, str(ROOT))
        from agcx import cli
        self.put("a.txt", "old\n")
        plan = cli.Plan(self.repo)
        plan.write("a.txt", "new\n", "update")
        plan.write("deep/er/b.txt", "b\n", "create")
        real = Path.write_text

        def fail(path: Path, *args, **kwargs):
            if path.name == "b.txt":
                raise OSError("disk full")
            return real(path, *args, **kwargs)

        with mock.patch.object(Path, "write_text", fail), self.assertRaises(cli.Stop):
            plan.apply()
        self.assertEqual(self.read("a.txt"), "old\n")
        self.assertFalse((self.repo / "deep").exists())


class Upgrade(Host):
    def test_right_after_init_there_is_nothing_to_do(self) -> None:
        self.agcx("init", "--harness", "claude")
        self.assertIn("nothing to change", self.agcx("upgrade"))

    def test_an_agent_and_hooks_can_be_added_later(self) -> None:
        self.put(".claude/settings.json", '{"permissions": {"allow": []}}\n')
        self.agcx("init", "--harness", "copilot")
        self.put(".git/hooks/pre-commit.ps1", "old\n")
        out = self.agcx("upgrade", "--harness", "claude", "--hooks", "--apply")
        self.assertIn("dropped  .git/hooks/pre-commit.ps1", out)
        settings = json.loads(self.read(".claude/settings.json"))
        self.assertIn("permissions", settings)
        self.assertIn("SessionStart", settings["hooks"])
        self.assertTrue((self.repo / "scripts/memory_hooks.py").is_file())
        self.assertTrue((self.repo / ".claude/rules/context.md").is_file())
        self.assertIn(".claude/skills/context-wrap/SKILL.md", self.read(".github/skills/context-wrap/SKILL.md"))
        self.assertIn("write 0 files", self.agcx("upgrade", "--hooks"))

    def test_a_host_gets_no_tool_settings_of_another(self) -> None:
        self.agcx("init", "--harness", "claude", "--pre-commit")
        self.assertNotIn("ruff", self.read(".gitignore"))
        self.assertFalse((self.repo / ".github/workflows").exists())

    def test_a_host_without_rule_shells_is_not_told_one_is_missing(self) -> None:
        self.agcx("init", "--harness", "claude")
        config = json.loads(self.read("context.config.json"))
        config.update(shells=[], port_target=None)
        self.put("context.config.json", json.dumps(config))
        self.assertNotIn("missing", self.agcx("upgrade"))

    def test_note_stays_inside_the_topics_folder(self) -> None:
        self.agcx("init", "--harness", "claude")
        journey = self.repo / "context/topics/demo/JOURNEY.md"
        journey.parent.mkdir()
        journey.write_bytes(b"# JOURNEY\r\n")

        def note(topic: str) -> int:
            return subprocess.run([sys.executable, "scripts/contextctl.py", "note", "--topic", topic, "--did", "x"],
                                  cwd=self.repo, capture_output=True, env=ENV).returncode

        for topic in ("../..", "..", ".", "demo/../.."):
            self.assertEqual(note(topic), 2, topic)
        self.assertEqual(sorted(self.repo.rglob("JOURNEY.md")), [journey])
        self.assertEqual(note("demo"), 0)
        forged = subprocess.run([sys.executable, "../../../scripts/contextctl.py", "note", "--topic", "demo",
                                 "--did", "x\n### J-9999"], cwd=journey.parent, capture_output=True, env=ENV)
        self.assertEqual(forged.returncode, 2, "found the root from inside the tree, and refused two lines")
        body = journey.read_bytes()
        self.assertEqual(body.count(b"\r\n"), body.count(b"\n"))

    def test_an_edited_pattern_file_is_shown_and_kept_until_forced(self) -> None:
        self.agcx("init", "--harness", "claude")
        edited = self.read("context/README.md") + "\nmy own rule\n"
        self.put("context/README.md", edited)
        out = self.agcx("upgrade", "--apply")
        self.assertIn("edited   context/README.md", out)
        self.assertIn("-my own rule", out)
        self.assertEqual(self.read("context/README.md"), edited)
        self.agcx("upgrade", "--apply", "--force")
        self.assertNotIn("my own rule", self.read("context/README.md"))

    @unittest.skipIf(git(ROOT, "rev-parse", "v1.5.0").returncode, "the v1.5.0 tag is not in this clone")
    def test_a_1_5_0_host_upgrades_and_keeps_its_memory(self) -> None:
        def old(name: str) -> str:
            return git(ROOT, "show", f"v1.5.0:{name}").stdout.decode("utf-8").replace("\r\n", "\n")

        self.put("scripts/contextctl.py", old("skeleton/scripts/contextctl.py"))
        self.put("context/README.md", old("skeleton/context/README.md"))
        self.put("context.config.json", old("skeleton/context.config.json"))
        self.put("AGENTS.md", old("skeleton/AGENTS.md"))
        rules = old("port/blocks/context-rules.md")
        self.put(".claude/rules/context.md", "---\npaths: context/**\n---\n\nported: 2026-01-01\n\n" + rules)
        self.put(".claude/skills/context-tree/SKILL.md", old("port/skill/context-tree/SKILL.md"))
        self.put("context/MEMORY.md", "- a fact only this host knows\n")
        config = json.loads(self.read("context.config.json"))
        config["port_target"] = ".claude/rules/context.md"
        config["shells"] = [".claude/rules/context.md"]  # ADOPT has a host delete what it did not copy
        self.put("context.config.json", json.dumps(config))
        before = self.snapshot()
        preview = self.agcx("upgrade")
        self.assertIn("update   scripts/contextctl.py", preview)
        self.assertNotIn("edited", preview)
        self.assertEqual(self.snapshot(), before, "a preview writes nothing")
        self.agcx("upgrade", "--apply")
        after = self.snapshot()
        for name in ("context/MEMORY.md", "context.config.json"):
            self.assertEqual(after[name], before[name], name)
        self.assertEqual(self.read("scripts/contextctl.py"),
                         (ROOT / "skeleton/scripts/contextctl.py").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
