"""Rewrite `known.json`: the hash of every replaceable text each tagged release shipped.

Run before a release, from a checkout that has the tags: python tools/known_hashes.py [other-checkout ...]
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from agcx.content import digest, entry_block, files  # noqa: E402


def git(repo: Path, *args: str) -> str | None:
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, encoding="utf-8")
    return done.stdout if done.returncode == 0 else None


def shipped(name: str, body: str) -> str:
    """The hash `upgrade` compares: of the marked block for the entry file, else of the whole text."""
    body = body.replace("\r\n", "\n")
    return digest(entry_block(body) or body if name == "skeleton/AGENTS.md" else body)


def main(argv: list[str]) -> None:
    data = files()
    names = [entry["src"] for entry in data["owned"]] + ["skeleton/AGENTS.md", "port/blocks/context-rules.md"]
    found: dict[str, set[str]] = {name: set() for name in names}
    path = ROOT / "known.json"
    if path.is_file():
        for name, values in json.loads(path.read_text(encoding="utf-8")).items():
            found.setdefault(name, set()).update(values)
    for name in names:  # what this checkout ships, so the next release carries its own hashes
        found[name].add(shipped(name, (ROOT / name).read_text(encoding="utf-8")))
    for repo in [ROOT, *map(Path, argv)]:
        for tag in (git(repo, "tag") or "").split():
            for name in names:
                body = git(repo, "show", f"{tag}:{name}")
                if body is None:
                    continue
                found[name].add(shipped(name, body))
    path.write_text(json.dumps({name: sorted(found[name]) for name in names}, indent=2) + "\n",
                    encoding="utf-8", newline="\n")
    print({name: len(found[name]) for name in names})


if __name__ == "__main__":
    main(sys.argv[1:])
