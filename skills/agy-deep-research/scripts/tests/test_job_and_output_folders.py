"""Where a job and the user's output files may never lie: the Gemini app's folder and the tool's own data folder."""
from __future__ import annotations

import sandbox  # noqa: F401  (must stay the first import: blocks real-app access)
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_deep_research import DeepResearchTestBase  # noqa: E402

TEXTS = ["--prompt", "Compare A and B", "--goal", "covers A and B"]


class Folders(DeepResearchTestBase):
    def setUp(self) -> None:
        super().setUp()
        self.local = Path(os.environ["LOCALAPPDATA"])   # the sandbox's
        self.app = self.local / "Google" / "Gemini"
        self.tool = self.local / "agy-deep-research"

    def test_job_folders(self) -> None:
        for folder in (self.app / "job", self.local, self.tool, self.tool / "venv" / "job", self.tool / "fg"):
            rc, out, _ = self.run_dr(["init", "--job", str(folder), *TEXTS])
            self.assertEqual((rc, out.get("code")), (5, "INVALID_JOB_DIR"), folder)
            self.assertFalse((folder / "job.json").exists())
        for folder in (self.tool / "jobs" / "j1", self.tmp_root / "elsewhere"):
            rc, out, _ = self.run_dr(["init", "--job", str(folder), *TEXTS])
            self.assertEqual(rc, 0, out)

    def test_output_files(self) -> None:
        target = self.app / "r.md"
        for args in (["init", "--job", "j1", *TEXTS, "--out", str(target)], ["collect", "--job", "j1", "--out", str(target)],
                     ["compose-prompt", "--objective", "Compare A and B", "--prompt-out", str(target)],
                     ["compose-prompt", "--objective", "Compare A and B", "--goal-out", str(target)]):
            rc, out, _ = self.run_dr(args)
            self.assertEqual((rc, out.get("code")), (3, "HOST_REFUSED"), (args, out))
            self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main()
