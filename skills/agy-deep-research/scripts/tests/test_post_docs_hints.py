import sandbox  # noqa: F401  (must stay the first import: blocks real-app access)
# test_post_docs_hints.py - the hints say only what the code does (post-docs review).
# * No step navigates to a conversation (spec 21.3): a CONVERSATION_MISMATCH hint never promises that repeating or
#   collecting "when no other job drives the app" works; it says the step works only while the app shows the job's
#   conversation, and that a replaced conversation ends the job (start a new job; the user reads the research in the
#   app). A plan step makes its own new chat, so repeating it stays true.
# * No relay hint names `--show` (no command takes it).
# * JOB_WORKER_RUNNING without a pid never suggests `collect --url` in a new job (CONVERSATION_URL_CONFLICT).
# * UNEXPECTED_SURFACE: nobody can close a dialog in the hidden instance; the hint never says it gets closed.
import contextlib
import io
import json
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
import relay_step  # noqa: E402

PROMISES = ("no other job is driving", "no other job drives", "when the app is free", "once the dialog is closed",
            "settle")


def die_payload(fn, *args, **kw):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()), \
            mock.patch.object(dr, "save_job"):
        with unittest.TestCase().assertRaises(SystemExit):
            fn(*args, **kw)
    return json.loads(out.getvalue())


class MismatchHintsTests(unittest.TestCase):
    def assert_truthful(self, hint, *, new_job=True):
        low = hint.lower()
        for bad in PROMISES:
            self.assertNotIn(bad, low, hint)
        if new_job:
            self.assertIn("new job", low, hint)
            self.assertIn("shows", low, hint)   # works only while the app shows the job's conversation

    def test_orchestrator_mismatch_hints(self):
        for hint in (dr.MISMATCH_HINT, dr.APPROVE_AGAIN_HINT, dr.PLAN_STEP_HINT):
            with self.subTest(hint=hint[:40]):
                self.assert_truthful(hint)
        self.assertIn("in the gemini app", dr.MISMATCH_HINT.lower())   # a running research: the user reads it there

    def test_failure_hint_for_each_step(self):
        for res in ({"step": "approve", "code": "CONVERSATION_MISMATCH"},
                    {"step": "collect", "code": "CONVERSATION_MISMATCH"},
                    {"step": "edit", "code": "CONVERSATION_MISMATCH"},
                    {"step": "auto", "code": "CONVERSATION_MISMATCH"}):
            with self.subTest(step=res["step"]):
                self.assert_truthful(dr.failure_hint(res, "CONVERSATION_MISMATCH"), new_job=res["step"] != "auto")

    def test_relay_mismatch_hints(self):
        self.assert_truthful(relay_step.MISMATCH_HINT)
        self.assert_truthful(relay_step.PLAN_MISMATCH_HINT)

    def test_relay_gate_hints_of_approve_and_collect(self):
        with tempfile.TemporaryDirectory() as tmp:
            job = os.path.join(tmp, "job")
            relay = os.path.join(job, "relay")
            os.makedirs(relay)
            drv = os.path.join(job, "run_deep_research.py")
            Path(drv).write_text('"--step"\n', encoding="utf-8")
            base = {"relay_version": 2, "seq": 1, "driver": drv, "output": os.path.join(job, "r.md"),
                    "resume_url": "https://gemini.google.com/app/aaaa1111bbbb2222", "timeout": 1200}
            probe = {"url": "https://gemini.google.com/app/cccc3333dddd4444", "start_enabled": True,
                     "active_confirm": 1, "plan_cards": 1, "research_started": False}
            for step in ("approve", "collect"):
                with self.subTest(step=step), mock.patch.object(relay_step, "probe_page", return_value=probe):
                    res, _ = relay_step.do_step(job, dict(base, step=step), relay, os.path.join(relay, "result.json"))
                self.assertEqual(res["code"], "CONVERSATION_MISMATCH")
                self.assert_truthful(res["hint"])

    def test_probe_docstring_does_not_promise_navigation(self):
        self.assertNotIn("settles the page", relay_step.probe_page.__doc__)
        self.assertNotIn("could not settle", relay_step.__doc__)


class ShowHintTests(unittest.TestCase):
    def test_no_relay_hint_names_show(self):
        for _needle, code, _rc, hint in relay_step.FAILURES:
            with self.subTest(code=code):
                self.assertNotIn("--show", hint)


class WorkerRunningHintTests(unittest.TestCase):
    def test_no_pid_hint_names_a_route_that_works(self):
        with tempfile.TemporaryDirectory() as tmp:
            job_dir = Path(tmp)
            (job_dir / "relay").mkdir()
            job = {"job_id": "j1", "status": "running", "worker_pid": None}
            hints = [
                die_payload(dr._worker_may_run_without_record, job_dir, dict(job), "approve", 2, 0)["hint"],
                die_payload(dr._refuse_if_worker_running, job_dir, dict(job), {"detached_worker": True})["hint"],
            ]
        for hint in hints:
            with self.subTest(hint=hint[:40]):
                self.assertNotIn("collect --url", hint)
                self.assertIn("`collect`", hint)       # a later collect of this job finalizes a written result
                self.assertIn("new job", hint)
                self.assertIn("in the gemini app", hint.lower())


class SurfaceHintTests(unittest.TestCase):
    def test_surface_hints_never_promise_a_closed_dialog(self):
        for res in ({"step": "collect"}, {"step": "approve", "confirm_clicked": True},
                    {"step": "auto", "confirm_clicked": True}, {"step": "plan"}, {"step": "edit"},
                    {"step": "approve", "confirm_clicked": False}):
            with self.subTest(res=res):
                hint = dr.failure_hint(dict(res, code="UNEXPECTED_SURFACE"), "UNEXPECTED_SURFACE")
                self.assertIsNotNone(hint)
                low = hint.lower()
                for bad in ("once the dialog is closed", "signin", "doctor"):
                    self.assertNotIn(bad, low)
                self.assertIn("app close", low)
                self.assertIn("new job", low)


if __name__ == "__main__":
    unittest.main()
