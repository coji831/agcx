"""The shipped runner, loaded as a module, so that version and release checks have one implementation."""
from __future__ import annotations

import importlib.util
import sys

from .content import ROOT


def load():
    if "agcx_contextctl" not in sys.modules:
        spec = importlib.util.spec_from_file_location("agcx_contextctl", ROOT / "skeleton/scripts/contextctl.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
    return sys.modules["agcx_contextctl"]
