import sandbox  # noqa: F401  (must stay the first import: blocks real-app access)
# test_driver_python.py - job steps run the driver with the skill venv's interpreter, isolated (spec 8 / 20.12).
# * deep_research.py writes request.json's `python` (the venv interpreter) for every job step (plan, edit, approve,
#   collect, auto) and refuses the step with UIA_UNAVAILABLE (setup command) before any relay or tracer starts when
#   the venv is missing.
# * relay_step.py validates `python` (absolute, an existing python executable outside the job dir) and runs the driver
#   and the probe as `<python> -I <driver> ...`; a named interpreter that fails validation is DRIVER_PYTHON_INVALID
#   (never a silent fall back to the relay's own interpreter).
# Fakes only: the driver is never started (run_driver / subprocess.run are mocked), the venv is a file layout only.
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

import relay_step  # noqa: E402
from test_deep_research import DeepResearchTestBase  # noqa: E402

DRIVER_SRC = '# fake driver source: "--step" "--prompt-file" "--edit-prompt-file" "--job-dir"\n'
ISO = list(relay_step.ISOLATION_FLAGS)   # ["-I", "-X", "utf8"]
BOUND = "https://gemini.google.com/app/0011223344556677"


class _Run(relay_step.Run):
    def __init__(self):
        super().__init__()
        self.rc = 0


class RelayDriverPythonTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="drv_py_")
        self.job = os.path.join(self.tmp, "job")
        self.relay = os.path.join(self.job, "relay")
        os.makedirs(self.relay)
        self.driver = os.path.join(self.job, "run_deep_research.py")
        with open(self.driver, "w", encoding="utf-8") as f:
            f.write(DRIVER_SRC)
        self.prompt = os.path.join(self.job, "prompt.md")
        with open(self.prompt, "w", encoding="utf-8") as f:
            f.write("a research prompt")
        venv = os.path.join(self.tmp, "venv", "Scripts")
        os.makedirs(venv)
        self.py = os.path.join(venv, "python.exe")
        open(self.py, "wb").close()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def plan_req(self, **kw):
        req = {"relay_version": 2, "step": "plan", "seq": 1, "driver": self.driver, "prompt_file": self.prompt}
        req.update(kw)
        return req

    def do(self, req):
        with mock.patch.object(relay_step, "run_driver", return_value=_Run()) as rd, \
                mock.patch.object(relay_step, "probe_page", return_value={"error": "x"}) as pp:
            res, code = relay_step.do_step(self.job, req, self.relay, os.path.join(self.relay, "result.json"))
        return res, code, rd, pp

    def test_driver_runs_with_the_requested_interpreter_isolated(self):
        _res, _code, rd, _pp = self.do(self.plan_req(python=self.py))
        argv = rd.call_args.args[0]
        self.assertEqual(argv[:5], [os.path.abspath(self.py), *ISO, self.driver])

    def test_request_without_python_isolates_the_relay_interpreter(self):
        _res, _code, rd, _pp = self.do(self.plan_req())
        self.assertEqual(rd.call_args.args[0][:5], [sys.executable, *ISO, self.driver])

    def test_invalid_interpreter_fails_closed_before_the_driver(self):
        inside = os.path.join(self.job, "python.exe")
        open(inside, "wb").close()
        notpy = os.path.join(self.tmp, "venv", "Scripts", "cmd.exe")
        open(notpy, "wb").close()
        for bad in ("python.exe", os.path.join(self.tmp, "missing", "python.exe"), inside, notpy, 7, ""):
            with self.subTest(python=bad):
                with open(os.path.join(self.relay, "request.json"), "w", encoding="utf-8") as f:
                    json.dump(self.plan_req(python=bad), f)
                with mock.patch.object(relay_step, "run_driver") as rd,                         mock.patch.object(relay_step, "probe_page") as pp,                         mock.patch("sys.stdout", new_callable=io.StringIO):
                    code = relay_step.main(["--job", self.job])
                rd.assert_not_called()
                pp.assert_not_called()
                with open(os.path.join(self.relay, "result.json"), encoding="utf-8") as f:
                    res = json.load(f)
                self.assertEqual((res["status"], res["code"], code), ("error", "DRIVER_PYTHON_INVALID", 3))
                self.assertIn("setup --with-venv", res["hint"])

    def test_probe_runs_with_the_interpreter_isolated(self):
        done = subprocess.CompletedProcess([], 0, stdout='{"start_enabled": false, "url": "%s"}\n' % BOUND, stderr="")
        req = {"relay_version": 2, "step": "probe", "seq": 1, "driver": self.driver, "resume_url": BOUND,
               "python": self.py}
        with mock.patch.object(relay_step.subprocess, "run", return_value=done) as run:
            res, code = relay_step.do_step(self.job, req, self.relay, os.path.join(self.relay, "result.json"))
        self.assertEqual((res["status"], code), ("probed", 0), res)
        self.assertEqual(run.call_args.args[0][:5], [os.path.abspath(self.py), *ISO, self.driver])

    def test_approve_probe_uses_the_same_interpreter(self):
        done = subprocess.CompletedProcess([], 0, stdout='{"start_enabled": false, "plan_cards": 1, "url": "%s"}\n'
                                           % BOUND, stderr="")
        req = {"relay_version": 2, "step": "approve", "seq": 1, "driver": self.driver, "resume_url": BOUND,
               "output": os.path.join(self.job, "r.md"), "timeout": 1200, "python": self.py}
        with mock.patch.object(relay_step.subprocess, "run", return_value=done) as run, \
                mock.patch.object(relay_step, "run_driver") as rd:
            res, _code = relay_step.do_step(self.job, req, self.relay, os.path.join(self.relay, "result.json"))
        rd.assert_not_called()   # no active start button: CONFIRM_MISSING before the driver
        self.assertEqual(res["code"], "CONFIRM_MISSING")
        self.assertEqual(run.call_args.args[0][:5], [os.path.abspath(self.py), *ISO, self.driver])


class JobStepsWriteTheVenvPythonTests(DeepResearchTestBase):
    def request(self, job_id):
        return json.loads((self.jobs_dir / job_id / "relay" / "request.json").read_text(encoding="utf-8"))

    def venv_py(self):
        return str(self.venv_dir / "Scripts" / "python.exe") if os.name == "nt" else str(self.venv_dir / "bin" / "python")

    def test_every_job_step_names_the_venv_interpreter(self):
        if os.name != "nt":   # the fake venv layout is the Windows one
            (self.venv_dir / "bin").mkdir()
            (self.venv_dir / "bin" / "python").write_bytes(b"")
        self.run_dr(["init", "--job", "py_job", "--prompt", "Vector search.", "--goal", "Benchmarks and memory."])
        for step in (["plan", "--job", "py_job"],
                     ["edit", "--job", "py_job", "--feedback", "IVF-PQ 비교 항목을 추가해 주세요."],
                     ["approve", "--job", "py_job", "--reason", "The plan covers every benchmark in goal.md."],
                     ["collect", "--job", "py_job"]):
            if step[0] == "collect":   # the approve result is finalized: collect runs its own relay step (Case 3)
                (self.jobs_dir / "py_job" / "relay" / "result.json").unlink()
            rc, res, _ = self.run_dr(step)
            with self.subTest(step=step[0]):
                self.assertEqual(rc, 0, res)
                req = self.request("py_job")
                self.assertEqual(req["step"], step[0])
                self.assertEqual(os.path.normcase(req["python"]), os.path.normcase(self.venv_py()))
                self.assertTrue(os.path.isabs(req["python"]))
        rc, res, _ = self.run_dr(["auto", "--job", "py_auto", "--prompt", "Vector search.", "--goal", "Benchmarks."])
        self.assertEqual(rc, 0, res)
        self.assertEqual(os.path.normcase(self.request("py_auto")["python"]), os.path.normcase(self.venv_py()))

    def test_missing_venv_refuses_before_any_relay(self):
        self.run_dr(["init", "--job", "no_venv", "--prompt", "Vector search.", "--goal", "Benchmarks and memory."])
        self.run_dr(["plan", "--job", "no_venv"])
        job_before = json.loads((self.jobs_dir / "no_venv" / "job.json").read_text(encoding="utf-8"))
        req_before = (self.jobs_dir / "no_venv" / "relay" / "request.json").read_text(encoding="utf-8")
        shutil.rmtree(self.venv_dir)
        steps = (["plan", "--job", "no_venv"],
                 ["edit", "--job", "no_venv", "--feedback", "IVF-PQ 비교 항목을 추가해 주세요."],
                 ["approve", "--job", "no_venv", "--reason", "The plan covers every benchmark in goal.md."],
                 ["collect", "--job", "no_venv"])
        for step in steps:
            with self.subTest(step=step[0]):
                rc, res, _ = self.run_dr(step)
                self.assertEqual((rc, res.get("code")), (3, "UIA_UNAVAILABLE"), res)
                self.assertIn("setup --with-venv", res.get("setup_command", ""))
                job = json.loads((self.jobs_dir / "no_venv" / "job.json").read_text(encoding="utf-8"))
                self.assertEqual((job["seq"], job["status"]), (job_before["seq"], job_before["status"]))
                self.assertNotIn("fg_tracer", set(job) - set(job_before))
                self.assertEqual((self.jobs_dir / "no_venv" / "relay" / "request.json").read_text(encoding="utf-8"),
                                 req_before)
        rc, res, _ = self.run_dr(["auto", "--job", "no_venv_auto", "--prompt", "Vector search.", "--goal", "B."])
        self.assertEqual((rc, res.get("code")), (3, "UIA_UNAVAILABLE"), res)
        self.assertFalse((self.jobs_dir / "no_venv_auto").exists())


if __name__ == "__main__":
    unittest.main()
