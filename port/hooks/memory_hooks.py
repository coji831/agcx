#!/usr/bin/env python3
"""Session hooks for the memory tree. `agcx init --hooks` installs this as scripts/memory_hooks.py.

Reads the harness's JSON payload on stdin. Stdlib only.

    session-start   print the `## Now` section of every topic HANDOFF.md (capped), then any release notice
    after-edit      after a write under context/, run the gates; exit 2 hands the findings to the agent
    log-load        append a loaded rule file, or a read under context/, to .context-loads.log
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

LOG_NAME = ".context-loads.log"  # add it to the host's .gitignore
NOW_CAP = 40  # lines of session-start context, all topics together
PATH_KEYS = ("file_path", "filePath", "path")


def read_payload() -> dict:
    try:
        data = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def find_root(payload: dict) -> Path:
    return Path(os.environ.get("CLAUDE_PROJECT_DIR") or payload.get("cwd") or os.getcwd()).resolve()


def edited_path(payload: dict) -> str:
    """The file a tool touched. Harnesses disagree on the key names, so try each."""
    args = payload.get("tool_input") or payload.get("toolArgs") or payload
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            return ""
    if not isinstance(args, dict):
        return ""
    return next((str(args[key]) for key in PATH_KEYS if args.get(key)), "")


def relative(root: Path, name: str) -> str:
    """`name` as a path from the root, or "" when it is outside the root."""
    if not name:
        return ""
    try:
        return (root / name).resolve().relative_to(root).as_posix()
    except (ValueError, OSError):
        return ""


def release_notice(root: Path) -> str:
    """The host runner's notice of a newer release, or "". A session start never fails for it."""
    try:
        spec = importlib.util.spec_from_file_location("contextctl", root / "scripts" / "contextctl.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module  # its dataclasses look themselves up there
        sys.dont_write_bytecode = True
        spec.loader.exec_module(module)
        return module.update_notice() or ""
    except (Exception, SystemExit):  # no runner, or one from before `update_notice`
        return ""


def session_start(root: Path) -> int:
    lines: list[str] = []
    for handoff in sorted(root.glob("context/topics/*/HANDOFF.md")):
        section, inside = [], False
        for line in handoff.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            if line.startswith("## "):
                inside = line.strip() == "## Now"
                continue
            if inside and line.strip():
                section.append(line.rstrip())
        if section:
            lines += [f"{handoff.parent.name}:"] + section
    if len(lines) > NOW_CAP:
        lines = lines[:NOW_CAP] + [f"... {len(lines) - NOW_CAP} more lines in context/topics/*/HANDOFF.md"]
    sys.stdout.reconfigure(encoding="utf-8")
    if lines:
        print("Open handoffs (## Now):\n" + "\n".join(lines), flush=True)
    notice = release_notice(root)
    if notice:
        print(notice)
    return 0


def after_edit(root: Path, payload: dict) -> int:
    runner = root / "scripts" / "contextctl.py"
    if not relative(root, edited_path(payload)).startswith("context/") or not runner.is_file():
        return 0
    done = subprocess.run(
        [sys.executable, str(runner), "check", "--root", str(root)],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, "PYTHONIOENCODING": "utf-8", "AGCX_NO_UPDATE_CHECK": "1"},
    )
    if done.returncode == 0:
        return 0
    sys.stderr.write(done.stdout + done.stderr)
    return 2


def log_load(root: Path, payload: dict) -> int:
    name = relative(root, edited_path(payload))
    rule_load = payload.get("hook_event_name") == "InstructionsLoaded"
    if not name or not (rule_load or name.startswith("context/")):
        return 0
    kind = payload.get("load_reason") or "read"
    with (root / LOG_NAME).open("a", encoding="utf-8") as log:
        log.write(f"{datetime.now().isoformat(timespec='seconds')}\t{kind}\t{name}\n")
    return 0


def main(argv: list[str]) -> int:
    action = argv[0] if argv else ""
    if action not in ("session-start", "after-edit", "log-load"):
        print("usage: memory_hooks.py session-start|after-edit|log-load", file=sys.stderr)
        return 1
    payload = read_payload()
    root = find_root(payload)
    if action == "session-start":
        return session_start(root)
    if action == "after-edit":
        return after_edit(root, payload)
    return log_load(root, payload)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
