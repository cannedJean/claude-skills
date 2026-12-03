"""fake_venv.py - the driver venv as a file layout only (never a real venv, never executed).

deep_research.py names the venv's interpreter in every job step's request.json and refuses the step with
UIA_UNAVAILABLE without it (uia_check: the interpreter file and the pinned comtypes' files). Tests that run job steps
in-process point AGY_DR_VENV at this layout.
"""
from __future__ import annotations

import os
from pathlib import Path

COMTYPES_VERSION = "1.4.11"


def make_fake_venv(root) -> str:
    """Create <root>/venv with an empty interpreter file and the pinned comtypes' files -> the venv dir (str)."""
    venv = Path(root) / "venv"
    site = venv / "Lib" / "site-packages"
    (site / "comtypes").mkdir(parents=True, exist_ok=True)
    (site / "comtypes" / "__init__.py").write_text("", encoding="utf-8")
    (site / f"comtypes-{COMTYPES_VERSION}.dist-info").mkdir(exist_ok=True)
    scripts = venv / ("Scripts" if os.name == "nt" else "bin")
    scripts.mkdir(exist_ok=True)
    (scripts / ("python.exe" if os.name == "nt" else "python")).write_bytes(b"")
    return str(venv)
