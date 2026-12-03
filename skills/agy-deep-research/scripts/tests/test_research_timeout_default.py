import sandbox  # noqa: F401  (must stay the first import: blocks real-app access)
# test_research_timeout_default.py - the default research --timeout (approve / collect / auto) covers at least twice
# the measured ~19-minute research and lets the single stall recovery (stall_s 3600 s) happen, while the relay's
# deadline of a `collect` that waits inside agy (timeout + 180) plus room for agy's own turns stays inside agy_task.py's
# shortest deep-research print timeout (90 min at low effort; medium x1.5, high x2). approve and auto run in a detached
# worker, which that timeout does not bound.
import argparse
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "..", "..", "agy-delegate", "scripts"))

import agy_task  # noqa: E402  (read-only: resolve_timeout)
import deep_research as dr  # noqa: E402
import relay_step  # noqa: E402
import run_deep_research as rdr  # noqa: E402
import steps  # noqa: E402

MEASURED_RESEARCH_S = 19 * 60      # spec 23: one live research took about 19 minutes
AGY_HEADROOM_S = 10 * 60           # agy's own model turns around the relay command


def shortest_agy_print_timeout_s() -> int:
    ns = argparse.Namespace(timeout="auto", deep_research=True, effort="low")
    value, _src = agy_task.resolve_timeout(ns, False, 0)
    return int(agy_task.timeout_minutes(value) * 60)


class DefaultResearchTimeoutTests(unittest.TestCase):
    def test_default_covers_twice_the_measured_research(self):
        for model in ("Pro", "Argon", "카본"):
            with self.subTest(model=model):
                self.assertGreaterEqual(dr.resolve_effective_timeout(None, model), max(2400, 2 * MEASURED_RESEARCH_S))

    def test_relay_deadline_fits_agy_print_timeout(self):
        cap = shortest_agy_print_timeout_s()
        self.assertEqual(cap, 90 * 60)
        for model in ("Pro", "Argon"):
            t = dr.resolve_effective_timeout(None, model)
            with self.subTest(model=model):
                self.assertLessEqual(t + relay_step.RESEARCH_DEADLINE_MARGIN + AGY_HEADROOM_S, cap)

    def test_autos_plan_part_leaves_room_for_the_reload_recovery(self):
        with mock.patch.dict(os.environ, {}):
            os.environ.pop(relay_step.STEP_DEADLINE_ENV, None)
            os.environ.pop("GEMINI_DR_PLAN_MAX_WAIT", None)
            c = rdr.default_step_config("auto", timeout_s=dr.DEFAULT_TIMEOUT)
        self.assertGreater(c.card_timeout_s, c.render_stall_s + steps.recovery_budget_s(c))
        self.assertLessEqual(rdr.step_budget_s(c, "plan"), relay_step.AUTO_PLAN_DEADLINE)
        self.assertEqual(relay_step.AUTO_PLAN_DEADLINE, dr.DEFAULT_PLAN_DEADLINE)

    def test_relay_and_driver_defaults_follow(self):
        self.assertEqual(relay_step.REPORT_TIMEOUT, dr.DEFAULT_TIMEOUT)
        self.assertEqual(rdr.DEFAULT_TIMEOUT_S, dr.DEFAULT_TIMEOUT)
        self.assertEqual(steps.StepConfig.stall_s, 3600)

    def test_default_lets_the_stall_recovery_happen(self):
        with mock.patch.dict(os.environ, {}):
            os.environ.pop(relay_step.STEP_DEADLINE_ENV, None)
            os.environ.pop("GEMINI_DR_PLAN_MAX_WAIT", None)
            for step in ("approve", "collect", "auto"):
                with self.subTest(step=step):
                    c = rdr.default_step_config(step, timeout_s=dr.DEFAULT_TIMEOUT)
                    self.assertGreater(c.max_wait_s, c.stall_s)


if __name__ == "__main__":
    unittest.main()
