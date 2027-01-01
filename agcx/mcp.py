"""`agcx mcp`: the gates, the open handoffs and the release check as MCP tools, over stdio.

Newline-delimited JSON-RPC 2.0, stdlib only; only the tool part of the protocol is implemented.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from . import runner
from .content import version

PROTOCOL = "2025-06-18"
TOOLS = [{"name": name, "description": description,
          "inputSchema": {"type": "object", "additionalProperties": False, "properties": {}}}
         for name, description in (
             ("check", "Run the memory-tree gates of this repo and return every finding."),
             ("status", "The installed release and the `## Now` of every open topic handoff."),
             ("check_update", "Is there a newer agcx release than the one this repo runs?"))]


def host_runner(repo: Path) -> Path:
    path = repo / "scripts/contextctl.py"
    if not path.is_file():
        raise ValueError(f"no scripts/contextctl.py in {repo}; run `agcx init` there")
    return path


def host_version(repo: Path) -> str:
    found = re.search(r'^__version__ = "([^"]+)"', host_runner(repo).read_text(encoding="utf-8"), re.M)
    return found.group(1) if found else "0"  # a runner from before 2.0 does not say


def check(repo: Path) -> str:
    done = subprocess.run([sys.executable, str(host_runner(repo)), "check", "--all", "--warn"], cwd=repo,
                          capture_output=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
                          env={**os.environ, "AGCX_NO_UPDATE_CHECK": "1", "PYTHONIOENCODING": "utf-8"}, timeout=120)
    return (done.stdout + done.stderr).strip()


def status(repo: Path) -> str:
    have = host_version(repo)
    lines = [f"installed: {have if have != '0' else 'older than 2.0'}"]
    for handoff in sorted(repo.glob("context/topics/*/HANDOFF.md")):
        inside = False
        for line in handoff.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            if line.startswith("## "):
                inside = line.strip() == "## Now"
            elif inside and line.strip():
                lines.append(f"{handoff.parent.name}: {line.strip()}")
    return "\n".join(lines[:41])


def release_state(have: str) -> tuple[int, str]:
    """Ask now. 0 up to date, 2 a release newer than `have`, 1 could not ask; and what to say."""
    module = runner.load()
    newer, important = module.releases(force=True)
    if newer is None:
        return 1, f"could not reach {module.update_source()}"
    if newer and module.release_number(newer) > module.release_number(have):
        return 2, module.update_message(newer, have, important)
    return 0, f"up to date ({have})"


def check_update(repo: Path) -> str:
    return release_state(host_version(repo))[1]


def call(repo: Path, name: str) -> dict:
    tools = {"check": check, "status": status, "check_update": check_update}
    try:
        if name not in tools:
            raise ValueError(f"unknown tool: {name}")
        content = [tools[name](repo)]
        if name != "check_update":
            notice = runner.load().update_notice(host_version(repo))
            content += [notice] if notice else []
        failed = False
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        content, failed = [str(error)], True
    return {"content": [{"type": "text", "text": text} for text in content], "isError": failed}


def answer(repo: Path, message: dict) -> dict | None:
    method, ident = message.get("method"), message.get("id")
    if ident is None:
        return None  # a notification takes no reply
    if method == "initialize":
        asked = (message.get("params") or {}).get("protocolVersion")
        result = {"protocolVersion": asked or PROTOCOL, "capabilities": {"tools": {}},
                  "serverInfo": {"name": "agcx", "version": version()}}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        result = call(repo, str((message.get("params") or {}).get("name")))
    elif method == "ping":
        result = {}
    else:
        return {"jsonrpc": "2.0", "id": ident, "error": {"code": -32601, "message": f"unknown method: {method}"}}
    return {"jsonrpc": "2.0", "id": ident, "result": result}


def serve(repo: Path) -> int:
    for stream in (sys.stdin, sys.stdout):
        stream.reconfigure(encoding="utf-8", newline="\n")
    for line in sys.stdin:
        try:
            message = json.loads(line)
        except ValueError:
            continue
        reply = answer(repo, message) if isinstance(message, dict) else None
        if reply:
            print(json.dumps(reply), flush=True)
    return 0
