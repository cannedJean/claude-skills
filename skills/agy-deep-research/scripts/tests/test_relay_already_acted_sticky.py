import sandbox  # noqa: F401  (must stay the first import: blocks real-app access)
# test_relay_already_acted_sticky.py - X2-A-3 (first test adopted from the X2 cross-validation): the STEP_ALREADY_ACTED
# gate reads prompt_sent / edit_button_clicked / confirm_clicked from the previous result.json of the same seq, so
# every result written for that seq keeps them (the gate's own result and a Fail result of main() alike). Otherwise a
# third run of the same relay command sends the prompt or the feedback again. Fakes only: run_driver is mocked.
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

import relay_step  # noqa: E402
import run_deep_research as rdr  # noqa: E402


def fake_run_driver(*args, **kwargs):
    run = relay_step.Run()
    run.rc = 2
    run.prompt_sent = True
    run.err = [rdr.DRIVER_ERROR_PREFIX + json.dumps({"status": "error", "code": "PLAN_TIMEOUT", "exit_code": 2}) + "\n"]
    return run


class StepAlreadyActedPersistenceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.job = tmp.name
        self.relay_dir = os.path.join(self.job, "relay")
        os.makedirs(self.relay_dir)
        prompt = os.path.join(self.job, "prompt.md")
        with open(prompt, "w", encoding="utf-8") as fh:
            fh.write("Research battery recycling market.")
        self.result_path = os.path.join(self.relay_dir, "result.json")
        self.req = {"relay_version": 2, "step": "plan", "seq": 1, "driver": rdr.__file__, "prompt_file": prompt,
                    "deadline": 420}

    def do(self):
        return relay_step.do_step(self.job, self.req, self.relay_dir, self.result_path)

    def test_third_call_for_same_seq_still_refuses_second_send(self):
        with mock.patch.object(relay_step, "run_driver", side_effect=fake_run_driver) as rd:
            res1, rc1 = self.do()
            res2, rc2 = self.do()
            res3, rc3 = self.do()
        self.assertEqual((rc1, res1["code"]), (2, "PLAN_TIMEOUT"))
        self.assertEqual((rc2, res2["code"]), (2, "STEP_ALREADY_ACTED"))
        self.assertEqual((rc3, res3["code"]), (2, "STEP_ALREADY_ACTED"))
        self.assertEqual(rd.call_count, 1)

    def test_a_fail_result_of_main_keeps_the_flags(self):
        with mock.patch.object(relay_step, "run_driver", side_effect=fake_run_driver):
            self.do()
        with open(os.path.join(self.relay_dir, "request.json"), "w", encoding="utf-8") as fh:
            json.dump(self.req, fh)
        with mock.patch.object(relay_step, "resolve_driver",
                               side_effect=relay_step.Fail("DRIVER_NOT_FOUND", "not found", 3)), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(relay_step.main(["--job", self.job]), 3)
        with open(self.result_path, encoding="utf-8") as fh:
            res = json.load(fh)
        self.assertEqual(res["code"], "DRIVER_NOT_FOUND")
        self.assertIs(res["prompt_sent"], True)
        with mock.patch.object(relay_step, "run_driver", side_effect=fake_run_driver) as rd:
            res4, rc4 = self.do()
        self.assertEqual((rc4, res4["code"]), (2, "STEP_ALREADY_ACTED"))
        self.assertEqual(rd.call_count, 0)

    def test_another_seq_starts_clean(self):
        with mock.patch.object(relay_step, "run_driver", side_effect=fake_run_driver):
            self.do()
        relay_step.write_result(self.result_path, {"seq": 2, "step": "plan", "status": "error", "code": "X"})
        with open(self.result_path, encoding="utf-8") as fh:
            self.assertNotIn("prompt_sent", json.load(fh))


if __name__ == "__main__":
    unittest.main()
