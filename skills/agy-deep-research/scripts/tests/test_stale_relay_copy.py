"""The agy-side copy of the relay: a leftover copy of an older release (its driver patched and relaunched the user's
Gemini app) must never run a job step, whatever the request says."""
from __future__ import annotations

import sandbox  # noqa: F401  (must stay the first import: blocks real-app access)
import contextlib
import io
import json
import shutil
import sys
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import deep_research as dr  # noqa: E402
import relay_step  # noqa: E402
from test_deep_research import DeepResearchTestBase  # noqa: E402

REASON = "the plan covers every goal item with sources"


class StaleRelayCopy(DeepResearchTestBase):
    def copy_skill(self) -> None:
        scripts = self.target_skill_dir / "scripts"
        scripts.mkdir(parents=True)
        for name in dr.BUNDLED_SCRIPTS:
            shutil.copy2(dr.SCRIPT_DIR / name, scripts / name)
        shutil.copy2(dr.BUNDLED_REF_SKILL, self.target_skill_dir / "SKILL.md")

    def job(self) -> Path:
        rc, out, err = self.run_dr(["init", "--job", "j1", "--prompt", "Compare A and B", "--goal", "covers A and B"])
        self.assertEqual(rc, 0, err)
        return Path(out["job_dir"])

    def assert_refused(self, job: Path, steps) -> None:
        before = (job / "job.json").read_bytes()
        for args in steps:
            rc, out, _ = self.run_dr(args)
            self.assertEqual((rc, out.get("code")), (3, "SKILL_COPY_OUT_OF_SYNC"), (args, out))
            self.assertIn("setup", out["hint"])
            self.assertIn("--dr-skill-dir", out["hint"])
        self.assertEqual((job / "job.json").read_bytes(), before)          # no state change
        self.assertEqual(list((job / "relay").iterdir()), [])              # no request, relay or tracer
        self.assertFalse((self.jobs_dir / "j2").exists())

    STEPS = (["plan", "--job", "j1"], ["edit", "--job", "j1", "--feedback", "Add C."],
             ["approve", "--job", "j1", "--reason", REASON], ["collect", "--job", "j1"],
             ["auto", "--job", "j2", "--prompt", "Compare A and B", "--goal", "covers A and B"])

    def test_an_out_of_date_copy_refuses_every_job_step(self) -> None:
        self.copy_skill()
        job = self.job()
        relay = self.target_skill_dir / "scripts" / "relay_step.py"
        relay.write_text(relay.read_text(encoding="utf-8") + "# older\n", encoding="utf-8")
        self.assert_refused(job, self.STEPS)

    def test_a_copy_with_the_old_app_patcher_refuses(self) -> None:
        self.copy_skill()
        job = self.job()
        (self.target_skill_dir / "scripts" / dr.OBSOLETE_SCRIPTS[0]).write_text("", encoding="utf-8")
        self.assert_refused(job, self.STEPS[:1])

    def test_a_synced_copy_and_this_skills_own_folder_run(self) -> None:
        self.copy_skill()
        self.job()
        rc, out, _ = self.run_dr(["plan", "--job", "j1"])
        self.assertEqual((rc, out.get("status")), (0, "plan_ready"), out)
        (self.target_skill_dir / "SKILL.md").write_text("older", encoding="utf-8")
        rc, out, _ = self.run_dr(["plan", "--job", "j1", "--dr-skill-dir", str(dr.SKILL_DIR)])
        self.assertEqual((rc, out.get("status")), (0, "plan_ready"), out)

    def test_preflight_fails_on_the_same_condition(self) -> None:
        self.copy_skill()
        rc, out, _ = self.run_dr(["preflight"])
        self.assertEqual(rc, 0, out)
        (self.target_skill_dir / "scripts" / "steps.py").write_text("# older\n", encoding="utf-8")
        rc, out, _ = self.run_dr(["preflight"])
        self.assertEqual((rc, out["ok"]), (4, False))
        self.assertIn("SKILL_COPY_OUT_OF_SYNC", out["codes"])


class RelayVersion(unittest.TestCase):
    def test_a_relay_of_the_previous_release_refuses_todays_request(self) -> None:
        """2 is the version of the release whose driver patched the app: its relay answers BAD_REQUEST to a newer one."""
        self.assertEqual((dr.RELAY_VERSION, relay_step.RELAY_VERSION), (3, 3))
        job = Path(sandbox.tempfile.mkdtemp(prefix="dr_ver_"))
        self.addCleanup(shutil.rmtree, job, True)
        (job / "relay").mkdir()
        (job / "relay" / "request.json").write_text(json.dumps({"relay_version": dr.RELAY_VERSION, "step": "plan",
                                                                "seq": 1}), encoding="utf-8")
        with unittest.mock.patch.object(relay_step, "RELAY_VERSION", 2), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(relay_step.main(["--job", str(job)]), 5)
        res = json.loads((job / "relay" / "result.json").read_text(encoding="utf-8"))
        self.assertEqual(res["code"], "BAD_REQUEST")


if __name__ == "__main__":
    unittest.main()
