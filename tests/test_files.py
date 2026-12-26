"""`files.json` is what an installer reads, so it may not drift from the tree."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

os.environ["AGCX_NO_UPDATE_CHECK"] = "1"  # no test asks the network for a release
ROOT = Path(__file__).resolve().parents[1]
DATA = json.loads((ROOT / "files.json").read_text(encoding="utf-8"))
ENTRIES = [(kind, entry) for kind in DATA["kinds"] for entry in DATA[kind]]
RUNNER = ROOT / "skeleton/scripts/contextctl.py"


def shipped() -> list[str]:
    """Every file under the two shipped folders, caches aside."""
    return sorted(path.relative_to(ROOT).as_posix() for folder in ("skeleton", "port")
                  for path in (ROOT / folder).rglob("*") if path.is_file() and "__pycache__" not in path.parts)


def covers(src: str, path: str) -> bool:
    return path.startswith(src) if src.endswith("/") else path == src


class FileList(unittest.TestCase):
    def test_every_shipped_file_is_listed_once(self) -> None:
        for path in shipped():
            found = [kind for kind, entry in ENTRIES if covers(entry["src"], path)]
            self.assertEqual(len(found), 1, f"{path} is listed {len(found)} times")

    def test_every_listed_source_exists(self) -> None:
        for _, entry in ENTRIES:
            for key in ("src", "fill"):
                if key in entry:
                    self.assertTrue((ROOT / entry[key]).exists(), entry[key])

    def test_installed_entries_have_one_destination_and_skipped_ones_a_reason(self) -> None:
        seen: set[str] = set()
        for kind, entry in ENTRIES:
            if kind == "skip":
                self.assertIn("why", entry, entry["src"])
                continue
            key = entry["dest"] + "|" + entry.get("option", "")
            self.assertNotIn(key, seen, key)
            seen.add(key)

    def test_the_runner_names_the_release(self) -> None:
        version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
        found = re.search(r'^__version__ = "([^"]+)"', RUNNER.read_text(encoding="utf-8"), re.M)
        self.assertEqual(found.group(1), version)
        out = subprocess.run([sys.executable, str(RUNNER), "--version"], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.stdout.strip(), f"contextctl {version}", out.stderr)

    def test_known_hashes_cover_what_ships_now(self) -> None:
        sys.path.insert(0, str(ROOT))
        from agcx.content import digest, entry_block
        known = json.loads((ROOT / "known.json").read_text(encoding="utf-8"))
        for name, values in known.items():
            body = (ROOT / name).read_text(encoding="utf-8").replace("\r\n", "\n")
            body = entry_block(body) if name == "skeleton/AGENTS.md" else body
            self.assertIn(digest(body), values, f"{name}: run python tools/known_hashes.py")

    def test_the_documented_install_lines_pin_this_release(self) -> None:
        version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
        for name in ("README.md", "ADOPT.md"):
            pins = re.findall(r"coji831/agcx@v([\d.]+)", (ROOT / name).read_text(encoding="utf-8"))
            self.assertTrue(pins, name)
            self.assertEqual(set(pins), {version}, name)


if __name__ == "__main__":
    unittest.main()
