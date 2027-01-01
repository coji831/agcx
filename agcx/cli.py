"""`agcx init` installs into a host that has no tree; `agcx upgrade` brings an installed one forward.

Nothing a host wrote is overwritten: `init` only creates and appends, `upgrade` previews unless `--apply`, and a
pattern file the host edited is shown as a difference and left alone unless `--force`.
"""
from __future__ import annotations

import argparse
import difflib
import json
import os
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

from . import mcp, runner
from .content import (MARKER, digest, entry_block, files, known, source, split_shell, text, version)

HARNESSES = ("claude", "copilot", "cursor")  # rank order: the first present holds the rules
SKILL_DIR = {"claude": ".claude/skills", "copilot": ".github/skills"}
OPTIONS = ("hooks", "pre-commit")
RECORD = ".agcx.json"


class Stop(Exception):
    pass


class Plan:
    """Writes are collected and reported before any happens."""

    def __init__(self, repo: Path) -> None:
        self.repo = repo
        self.writes: dict[str, str] = {}
        self.notes: list[str] = []
        self.hashes: dict[str, str] = {}
        self.edited = 0

    def read(self, dest: str) -> str | None:
        path = self.repo / dest
        return text(path) if path.is_file() else None

    def write(self, dest: str, value: str, verb: str) -> None:
        self.writes[dest] = value
        self.notes.append(f"  {verb:<8} {dest}")

    def blocked(self) -> list[str]:
        """Destinations that cannot be written, found before anything is."""
        found = []
        for dest in self.writes:
            path = self.repo / dest
            above = next((p for p in path.parents if p.exists()), self.repo)
            if path.is_dir():
                found.append(f"{dest} is a folder")
            elif not above.is_dir():
                found.append(f"{above.relative_to(self.repo).as_posix()} is a file, so {dest} cannot be made")
            elif path.is_file() and not os.access(path, os.W_OK):
                found.append(f"{dest} is read-only")
        return found

    def apply(self) -> None:
        """Write everything or nothing; a file that already uses CRLF keeps it."""
        blocked = self.blocked()
        if blocked:
            raise Stop("nothing written: " + "; ".join(blocked))
        before: dict[Path, bytes | None] = {}
        made: list[Path] = []
        try:
            for dest, value in self.writes.items():
                path = self.repo / dest
                old = path.read_bytes() if path.is_file() else None
                for folder in reversed([p for p in path.parents if not p.exists()]):
                    folder.mkdir()
                    made.append(folder)
                before[path] = old
                crlf = old is not None and old.count(b"\r\n") * 2 > old.count(b"\n")
                path.write_text(value, encoding="utf-8", newline="\r\n" if crlf else "\n")
                if value.startswith("#!"):
                    path.chmod(0o755)
        except OSError as error:
            for path, old in before.items():
                try:
                    if old is None:
                        path.unlink(missing_ok=True)
                    else:
                        path.write_bytes(old)
                except OSError:
                    pass
            for folder in reversed(made):
                try:
                    folder.rmdir()
                except OSError:
                    pass
            raise Stop(f"nothing written: {error}") from error


def detect(repo: Path) -> list[str]:
    signs = {"claude": ("CLAUDE.md", ".claude"),
             "copilot": (".github/copilot-instructions.md", ".github/instructions", ".github/skills"),
             "cursor": (".cursor",)}
    return [name for name in HARNESSES if any((repo / sign).exists() for sign in signs[name])]


def applies(entry: dict, harnesses: list[str], options: set[str]) -> bool:
    return entry.get("harness") in (None, *harnesses) and entry.get("option") in (None, *options)


def skill_homes(harnesses: list[str]) -> list[str]:
    """Skill folders in rank order: the first holds each body, the rest a stub."""
    return [SKILL_DIR[name] for name in harnesses if name in SKILL_DIR]


def expand(entry: dict, harnesses: list[str]) -> list[tuple[str, str]]:
    """(destination, text) for one file entry; a skill goes where the harnesses read skills."""
    dest, body, homes = entry["dest"], source(entry["src"]), skill_homes(harnesses)
    if dest.startswith("{skills}"):
        return [(dest.replace("{skills}", homes[0]), body)] if homes else []
    if dest.startswith("{other_skills}"):
        name = dest.split("/")[1]
        canonical = f"{homes[0]}/{name}/SKILL.md" if homes else ""
        return [(dest.replace("{other_skills}", home), body.replace("<canonical skill path>", canonical))
                for home in homes[1:]]
    return [(dest, body)]


def shell_for(harness: str) -> dict:
    return next(entry for entry in files()["shared"] if entry.get("harness") == harness)


def fill(shell: str, block: str) -> str:
    head = shell.split(MARKER)[0]
    return f"{head}ported: {date.today().isoformat()}\n\n{block}"


def pointer(shell: str, target: str) -> str:
    head = shell.split(MARKER)[0]
    return f"{head}ported: {date.today().isoformat()}\n\nThe rules for this tree are in `{target}`; read it before you write.\n"


def append_lines(plan: Plan, dest: str, wanted: str) -> None:
    have = plan.read(dest) or ""
    missing = [line for line in wanted.splitlines()
               if line and not line.startswith("#") and line not in have.splitlines()]
    if missing:
        head = have if not have or have.endswith("\n") else have + "\n"
        plan.write(dest, head + "\n".join(missing) + "\n", "append" if have else "create")


def plan_init(repo: Path, harnesses: list[str], options: set[str]) -> Plan:
    if (repo / "context").exists():
        raise Stop("context/ already exists. For an installed tree run `agcx upgrade`; to merge a tree "
                   "written by hand, follow ADOPT.md.")
    plan, listed = Plan(repo), files()
    target = shell_for(harnesses[0])["dest"]
    # Claude reads CLAUDE.md in place of AGENTS.md, so a new CLAUDE.md would hide a host's existing AGENTS.md.
    hides = not (repo / "CLAUDE.md").is_file() and (repo / "AGENTS.md").is_file()
    entry_file = "CLAUDE.md" if "claude" in harnesses and not hides else "AGENTS.md"

    for entry in listed["owned"]:
        if entry.get("option") == "agents-stub" or not applies(entry, harnesses, options):
            continue
        for dest, body in expand(entry, harnesses):
            have = plan.read(dest)
            if have is None:
                plan.write(dest, body, "create")
                plan.hashes[dest] = digest(body)
            elif digest(have) != digest(body):
                if dest.startswith("scripts/"):
                    raise Stop(f"{dest} already exists and is not this release's, so the tree would run it. "
                               "Nothing written; move it aside, or follow ADOPT.md.")
                plan.notes.append(f"  keep     {dest} (yours differs; not overwritten)")

    block = entry_block(source("skeleton/AGENTS.md"))
    have = plan.read(entry_file)
    if have is None:
        plan.write(entry_file, f"# {entry_file} - entry point\n\n{block}\n", "create")
    elif entry_block(have) is None:
        plan.write(entry_file, have.rstrip("\n") + f"\n\n{block}\n", "append")
    elif entry_block(have) != block:
        raise Stop(f"{entry_file} already holds a different context block; run `agcx upgrade`")
    plan.hashes[entry_file + "#block"] = digest(block)
    if entry_file == "CLAUDE.md" and len(harnesses) > 1:
        if plan.read("AGENTS.md") is None:
            plan.write("AGENTS.md", source("port/AGENTS-stub.md"), "create")
        else:
            plan.notes.append("  keep     AGENTS.md (add a line there that points at CLAUDE.md)")

    shells = add_shells(plan, harnesses, target)
    ignore = source("skeleton/.gitignore") + (".context-loads.log\n" if "hooks" in options else "")
    append_lines(plan, ".gitignore", ignore)

    for entry in listed["seed"]:
        if not applies(entry, harnesses, options):
            continue
        if entry["dest"] != "context.config.json":
            add_seed(plan, entry)
        elif plan.read(entry["dest"]) is None:
            config = json.loads(source(entry["src"]))
            config.update(entry_file=entry_file, shells=shells, port_target=target)
            config.pop("_comment", None)
            plan.write(entry["dest"], json.dumps(config, indent=2) + "\n", "create")
        else:
            plan.notes.append(f"  keep     {entry['dest']} (yours; merge by hand if you want the pattern's)")
    return plan


def add_shells(plan: Plan, harnesses: list[str], target: str) -> list[str]:
    """A rule shell per agent: the rules in `target`, a pointer to it in the others."""
    rules, written = source("port/blocks/context-rules.md"), []
    for name in harnesses:
        entry = shell_for(name)
        shell, dest = source(entry["src"]), entry["dest"]
        if plan.read(dest) is not None:
            plan.notes.append(f"  keep     {dest} (already there; fill it by hand)")
            continue
        written.append(dest)
        plan.write(dest, fill(shell, rules) if dest == target else pointer(shell, target), "create")
        if dest == target:
            plan.hashes[dest + "#rules"] = digest(rules)
    return written


def interpreter(body: str) -> str:
    """Hook files call `python`; a machine that only has `python3` gets that name."""
    if shutil.which("python") or not shutil.which("python3"):
        return body
    return body.replace('"python ', '"python3 ')


def merge_hooks(have: str, shipped: str) -> str | None:
    """`have` with the shipped hooks added to it, or None when `have` is not a settings object."""
    try:
        mine, theirs = json.loads(have), json.loads(shipped)
        hooks = mine.setdefault("hooks", {})
        for event, entries in theirs["hooks"].items():
            present = hooks.setdefault(event, [])
            present += [entry for entry in entries if entry not in present]
    except (ValueError, TypeError, AttributeError, KeyError):
        return None
    return json.dumps(mine, indent=2) + "\n"


def add_seed(plan: Plan, entry: dict) -> None:
    dest, body = entry["dest"], source(entry["src"])
    if dest.startswith(".git/") and not (plan.repo / ".git").is_dir():
        plan.notes.append(f"  skip     {dest} (not a git repository)")
        return
    if entry.get("option") == "hooks":
        body = interpreter(body)
    have = plan.read(dest)
    if have is None:
        if dest == "context/topics/INDEX.md":
            body = "".join(line for line in body.splitlines(True) if "topics/widget/" not in line)
        plan.write(dest, body, "create")
    elif entry.get("option") == "hooks" and dest.endswith(".json") and (merged := merge_hooks(have, body)):
        if json.loads(merged) != json.loads(have):
            plan.write(dest, merged, "merge")
    else:
        plan.notes.append(f"  keep     {dest} (yours; merge by hand if you want the pattern's)")


def installed_harnesses(repo: Path, record: dict) -> list[str]:
    if record.get("harnesses"):
        return record["harnesses"]
    return [name for name in HARNESSES if (repo / shell_for(name)["dest"]).is_file()]


def installed_options(repo: Path, record: dict) -> set[str]:
    if "options" in record:
        return set(record["options"])
    return {"hooks"} if (repo / "scripts/memory_hooks.py").is_file() else set()


def replace(plan: Plan, record: dict, key: str, have: str, new: str, shipped: str, force: bool, label: str) -> bool:
    """Say whether `have` may become `new`: unchanged, untouched since install, or forced."""
    if digest(have) == digest(new):
        plan.hashes[key] = digest(new)
        return False
    if digest(have) == record.get("hashes", {}).get(key) or digest(have) in known().get(shipped, []) or force:
        plan.hashes[key] = digest(new)
        return True
    plan.edited += 1
    diff = difflib.unified_diff(have.splitlines(), new.splitlines(), "yours", "new release", lineterm="", n=1)
    lines = list(diff)
    plan.notes.append(f"  edited   {label} (left alone; --force replaces it)")
    plan.notes += ["           " + line for line in lines[:40]]
    if len(lines) > 40:
        plan.notes.append(f"           ... {len(lines) - 40} more lines")
    return False


def plan_upgrade(repo: Path, force: bool, more: list[str] = [], extra: set[str] = frozenset()
                 ) -> tuple[Plan, list[str], set[str]]:
    if not (repo / "context").is_dir() or not (repo / "scripts/contextctl.py").is_file():
        raise Stop("no installed tree here (context/ and scripts/contextctl.py); run `agcx init`")
    plan, listed = Plan(repo), files()
    record = json.loads(plan.read(RECORD) or "{}")
    newer = tuple(map(int, record.get("version", "0").split("."))) > tuple(map(int, version().split(".")))
    if newer:
        raise Stop(f"this tree was written by agcx {record['version']}, newer than {version()}")
    installed, had = installed_harnesses(repo, record), installed_options(repo, record)
    harnesses = [name for name in HARNESSES if name in (*installed, *more)]
    options = had | extra
    new = [name for name in harnesses if name not in installed]
    config = json.loads(plan.read("context.config.json") or "{}")
    entry_file = config.get("entry_file", "AGENTS.md")

    for entry in listed["owned"]:
        if entry.get("option") == "agents-stub" or not applies(entry, harnesses, options):
            continue
        for dest, body in expand(entry, harnesses):
            have = plan.read(dest)
            if have is None:
                plan.write(dest, body, "add")
                plan.hashes[dest] = digest(body)
            elif replace(plan, record, dest, have, body, entry["src"], force, dest):
                plan.write(dest, body, "update")

    have = plan.read(entry_file)
    block = entry_block(source("skeleton/AGENTS.md"))
    old = entry_block(have) if have is not None else None
    if old is None:
        plan.notes.append(f"  missing  the context block in {entry_file}; add it by hand (ADOPT.md step 5)")
    elif replace(plan, record, entry_file + "#block", old, block, "skeleton/AGENTS.md", force,
                 f"the block in {entry_file}"):
        plan.write(entry_file, have.replace(old, block), "update")

    target = config.get("port_target")
    parts = split_shell(plan.read(target) or "") if target else None
    if not target and config.get("shells") == []:
        pass  # this host keeps no rule shell, and says so
    elif parts is None:
        plan.notes.append("  missing  a filled rule shell at `port_target`; fill it by hand (ADOPT.md step 6)")
    else:
        rules = source("port/blocks/context-rules.md")
        if replace(plan, record, target + "#rules", parts[1], rules, "port/blocks/context-rules.md", force,
                   f"the rules in {target}"):
            head = fill(parts[0].split("ported: ")[0] + MARKER, rules)
            plan.write(target, head, "update")

    if new:
        fallback = shell_for(harnesses[0])["dest"]
        add_shells(plan, new, target or fallback)
        plan.notes.append("  note     list the new rule shell in `shells` in context.config.json"
                          + ("" if target else f" and set `port_target` to {fallback}"))
    for entry in listed["seed"]:
        if entry.get("option") and applies(entry, harnesses, options) and (
                entry["option"] in extra or entry.get("harness") in new):
            add_seed(plan, entry)
    for gone in listed.get("removed", []):
        if (repo / gone["dest"]).is_file():
            plan.notes.append(f"  dropped  {gone['dest']} ({gone['why']}; delete it unless you made it yours)")

    append_lines(plan, ".gitignore", source("skeleton/.gitignore")
                 + (".context-loads.log\n" if "hooks" in options else ""))
    shipped = json.loads(source("skeleton/context.config.json"))
    absent = [key for key in shipped if key not in config and key != "_comment"]
    if absent:
        plan.notes.append(f"  note     context.config.json has no {', '.join(absent)}; defaults apply")
    return plan, harnesses, options


def finish(plan: Plan, harnesses: list[str], options: set[str]) -> int:
    record = {"version": version(), "harnesses": harnesses, "options": sorted(options), "hashes": plan.hashes}
    changed = len(plan.writes)
    plan.writes[RECORD] = json.dumps(record, indent=2, sort_keys=True) + "\n"
    plan.apply()
    return changed


def ask(question: str, default: str) -> str:
    try:
        return input(f"{question} [{default}]: ").strip() or default
    except EOFError:  # the Windows null device claims to be a terminal
        print()
        return default


def choose(args: argparse.Namespace, repo: Path) -> tuple[list[str], set[str]]:
    found = detect(repo)
    options = {name for name in OPTIONS if getattr(args, name.replace("-", "_"))}
    interactive = sys.stdin.isatty() and not args.yes
    picked = args.harness
    if not picked and interactive:
        picked = ask(f"Which agents use this repo ({', '.join(HARNESSES)}), comma separated", ",".join(found))
        if not options and ask("Wire the hooks that check memory writes (y/n)", "n").lower() == "y":
            options.add("hooks")
    names = [name.strip() for name in (picked or ",".join(found)).split(",") if name.strip()]
    unknown = sorted(set(names) - set(HARNESSES))
    if unknown or not names:
        raise Stop(f"say which agents use this repo: --harness {','.join(HARNESSES)}")
    return [name for name in HARNESSES if name in names], options


def check_update(start: Path) -> int:
    """Compare the release the tree at `start` runs; with no tree there, this command's own."""
    module = runner.load()
    repo = module.find_root(start)
    if (repo / "scripts/contextctl.py").is_file():
        code, message = mcp.release_state(mcp.host_version(repo))
    else:
        code, message = mcp.release_state(version())
        if code != 1:
            newest = module.latest_release() or "none found"
            message = f"no installed tree here; newest release: {newest}; this command is agcx {version()}"
    print(message)
    return code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="agcx", description="Install or upgrade the context/ memory tree.")
    parser.add_argument("--version", action="version", version=f"agcx {version()}")
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init", help="install into a repo that has no context/")
    init.add_argument("--harness", help=f"comma separated: {', '.join(HARNESSES)}")
    for name in OPTIONS:
        init.add_argument(f"--{name}", action="store_true", help=f"also install the {name} sample")
    init.add_argument("--yes", action="store_true", help="ask nothing")
    init.add_argument("--dry-run", action="store_true", help="show what would be written")
    upgrade = commands.add_parser("upgrade", help="bring an installed tree to this release (previews by default)")
    upgrade.add_argument("--apply", action="store_true", help="write the changes")
    upgrade.add_argument("--force", action="store_true", help="also replace pattern files you edited")
    server = commands.add_parser("mcp", help="serve the gates and handoffs to an agent over stdio")
    commands.add_parser("check-update", help="ask whether a newer release exists (exit 2 when it does)")
    upgrade.add_argument("--harness", help="also set up these agents, comma separated")
    for name in OPTIONS:
        upgrade.add_argument(f"--{name}", action="store_true", help=f"also add the {name} sample")
    for sub in (init, upgrade, server):
        sub.add_argument("--repo", default=".", help="the host repo (default: current directory)")
    args = parser.parse_args(argv)
    if args.command == "check-update":
        return check_update(Path.cwd().resolve())
    repo = Path(args.repo).resolve()
    if args.command == "mcp":
        return mcp.serve(repo)

    try:
        if not repo.is_dir():
            raise Stop(f"{repo} is not a folder")
        if args.command == "init":
            harnesses, options = choose(args, repo)
            plan, write = plan_init(repo, harnesses, options), not args.dry_run
        else:
            more = [name.strip() for name in (args.harness or "").split(",") if name.strip()]
            if set(more) - set(HARNESSES):
                raise Stop(f"--harness takes: {', '.join(HARNESSES)}")
            extra = {name for name in OPTIONS if getattr(args, name.replace("-", "_"))}
            plan, harnesses, options = plan_upgrade(repo, args.force, more, extra)
            write = args.apply
    except (Stop, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    print("\n".join(plan.notes) or "  nothing to change")
    if not write:
        hint = "--apply" if args.command == "upgrade" else "the same command without --dry-run"
        print(f"nothing written; run {hint} to write {len(plan.writes)} files")
        return 0
    try:
        changed = finish(plan, harnesses, options)
    except Stop as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    print(f"agcx {version()}: {changed} files written, {plan.edited} left alone")
    check = subprocess.run([sys.executable, "scripts/contextctl.py", "check", "--only", "installed"],
                           cwd=repo, capture_output=True, text=True)
    print(check.stdout.strip())
    sys.stdout.flush()
    sys.stderr.write(check.stderr)  # the release notice is printed there
    return check.returncode


if __name__ == "__main__":
    sys.exit(main())
