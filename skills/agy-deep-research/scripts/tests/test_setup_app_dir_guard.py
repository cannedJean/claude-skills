import sandbox  # noqa: F401  (must stay the first import: blocks real-app access)
# test_setup_app_dir_guard.py - X2-A-6 (adopted from the X2 cross-validation): `setup` never writes under the Gemini
# app directory (R1), neither the skill copy (--target-dir) nor the driver venv (AGY_DR_VENV); it refuses before
# anything is copied or any venv command runs. LOCALAPPDATA is the sandbox's temp dir, so the "app directory" here
# is a fake one; the venv runner is a recording lambda (no process).
import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

import deep_research as dr  # noqa: E402
import gemini_host as gh  # noqa: E402


class SetupAppDirGuardTests(unittest.TestCase):
    def _run(self, argv, runner=None):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                rc = dr.main(argv, platform="win32", runner=runner)
            except SystemExit as exc:
                rc = int(exc.code) if isinstance(exc.code, int) else 1
            except gh.HostRefused:
                rc = 3
        return rc, out.getvalue(), err.getvalue()

    def test_setup_refuses_target_dir_under_gemini_app_dir(self):
        base = os.environ["LOCALAPPDATA"]
        self.assertIn("agy-dr-sandbox-", base)
        app_root = Path(base) / "Google" / "Gemini"
        target = app_root / "injected-skill"
        rc, _, _ = self._run(["setup", "--target-dir", str(target)])
        self.assertNotEqual(rc, 0)
        self.assertFalse(target.exists())

    def test_setup_with_venv_refuses_venv_under_gemini_app_dir(self):
        base = os.environ["LOCALAPPDATA"]
        self.assertIn("agy-dr-sandbox-", base)
        app_root = Path(base) / "Google" / "Gemini"
        bad_venv = app_root / "venv"
        ran = []
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "target"
            with mock.patch.dict(os.environ, {"AGY_DR_VENV": str(bad_venv)}):
                rc, _, _ = self._run(
                    ["setup", "--target-dir", str(target), "--with-venv"],
                    runner=lambda argv: ran.append(argv) or 0,
                )
            self.assertFalse(target.exists())   # nothing is copied before the refusal
        self.assertNotEqual(rc, 0)
        self.assertEqual(ran, [])
        self.assertFalse(bad_venv.exists())


if __name__ == "__main__":
    unittest.main()
