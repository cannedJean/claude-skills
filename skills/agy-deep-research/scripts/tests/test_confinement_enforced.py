"""agy runs with --dangerously-skip-permissions, so its confinement hook is the only barrier: a step whose hook did not
see every tool call is not trusted, and a folder name the hook refuses is reported before anything starts."""
from __future__ import annotations

import sandbox  # noqa: F401  (must stay the first import: blocks real-app access)
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_deep_research import DeepResearchTestBase  # noqa: E402

REASON = "the plan covers every goal item with sources"
OFF = {"FAKE_AGY_CONFINEMENT": "off"}
MISSING = {"FAKE_AGY_CONFINEMENT": "missing"}


class Enforced(DeepResearchTestBase):
    def init(self) -> Path:
        rc, out, err = self.run_dr(["init", "--job", "j1", "--prompt", "Compare A and B", "--goal", "covers A and B"])
        self.assertEqual(rc, 0, err)
        return Path(out["job_dir"])

    def test_plan_and_edit_fail_closed(self) -> None:
        job = self.init()
        for env in (OFF, MISSING):
            rc, out, _ = self.run_dr(["plan", "--job", "j1"], extra_env=env)
            self.assertEqual((rc, out.get("code")), (2, "CONFINEMENT_NOT_VERIFIED"), out)
            self.assertEqual(list(job.glob("plan_v*.md")), [])
        self.assertEqual(self.run_dr(["plan", "--job", "j1"])[0], 0)
        rc, out, _ = self.run_dr(["edit", "--job", "j1", "--feedback", "Add C."], extra_env=OFF)
        self.assertEqual((rc, out.get("code")), (2, "CONFINEMENT_NOT_VERIFIED"), out)
        self.assertFalse((job / "plan_v2.md").exists())

    def test_a_research_is_kept_and_flagged(self) -> None:
        job = self.init()
        self.assertEqual(self.run_dr(["plan", "--job", "j1"])[0], 0)
        rc, out, _ = self.run_dr(["approve", "--job", "j1", "--reason", REASON], extra_env=MISSING)
        self.assertEqual((rc, out.get("status")), (0, "completed"), out)
        self.assertEqual(out["report_warnings"], ["CONFINEMENT_NOT_VERIFIED"])
        meta = json.loads((job / "report.md.meta.json").read_text(encoding="utf-8"))
        self.assertIsNot(meta["confinement"]["enabled"], True)   # nothing reported it: never claimed
        rc, out, _ = self.run_dr(["auto", "--job", "j2", "--prompt", "Compare A and B", "--goal", "covers A and B"],
                                 extra_env=OFF)
        self.assertEqual((rc, out["report_warnings"]), (0, ["CONFINEMENT_NOT_VERIFIED"]), out)

    def test_collect_is_flagged_too(self) -> None:
        self.init()
        self.assertEqual(self.run_dr(["plan", "--job", "j1"])[0], 0)
        rc, out, _ = self.run_dr(["collect", "--job", "j1"], extra_env=OFF)
        self.assertEqual((rc, out["report_warnings"]), (0, ["CONFINEMENT_NOT_VERIFIED"]), out)


class FolderNames(DeepResearchTestBase):
    BAD = ("Élodie", "Ольга", "a&b", "a (x86)", "100%")

    def test_a_jobs_folder_the_hook_refuses(self) -> None:
        for name in self.BAD:
            env = {"AGY_DR_JOBS": str(self.tmp_root / name / "jobs")}
            rc, out, _ = self.run_dr(["preflight"], extra_env=env)
            self.assertEqual((rc, out["codes"]), (4, ["FOLDER_NAME_REFUSED"]), name)
            rc, out, _ = self.run_dr(["auto", "--job", "j1", "--prompt", "Compare A and B", "--goal", "covers A and B"],
                                     extra_env=env)
            self.assertEqual((rc, out.get("code")), (5, "FOLDER_NAME_REFUSED"), name)
            self.assertIn("AGY_DR_JOBS", out["hint"])
            self.assertFalse((self.tmp_root / name).exists())

    def test_a_skill_folder_the_hook_refuses(self) -> None:
        target = self.tmp_root / self.BAD[0] / "skill"
        self.assertEqual(self.run_dr(["setup", "--target-dir", str(target)])[0], 0)
        self.assertEqual(self.run_dr(["init", "--job", "j1", "--prompt", "Compare A", "--goal", "covers A and B"])[0], 0)
        env = {"AGY_DR_SKILL_DIR": str(target)}
        self.assertEqual(self.run_dr(["preflight"], extra_env=env)[1]["codes"], ["FOLDER_NAME_REFUSED"])
        rc, out, _ = self.run_dr(["plan", "--job", "j1"], extra_env=env)
        self.assertEqual((rc, out.get("code")), (5, "FOLDER_NAME_REFUSED"), out)
        self.assertIn("--dr-skill-dir", out["hint"])

    def test_spaces_hangul_and_lower_case_letters_keep_working(self) -> None:
        env = {"AGY_DR_JOBS": str(self.tmp_root / "김 민수 élodie" / "jobs")}
        self.assertEqual(self.run_dr(["preflight"], extra_env=env)[0], 0)
        self.assertEqual(self.run_dr(["init", "--job", "j1", "--prompt", "Compare A", "--goal", "covers A and B"],
                                     extra_env=env)[0], 0)
        self.assertEqual(self.run_dr(["plan", "--job", "j1"], extra_env=env)[0], 0)


if __name__ == "__main__":
    unittest.main()
