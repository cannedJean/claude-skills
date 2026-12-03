import sandbox  # noqa: F401  (must stay the first import: blocks real-app access)
# test_bind_wait.py - G4 fix 2 (measured live 2026-12-02): right after a launch the window has no conversation document
# for a few seconds while the page loads. ensure_fresh_chat (and doctor's binding read) wait for exactly one
# conversation document up to bind_timeout_s; two fail at once; none after the wait is found 0; a surface failure stays
# immediate. Fakes only (FakeTree, fake clock: no real sleeping).
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

import deep_research as dr  # noqa: E402
import steps  # noqa: E402
from test_plan_steps import BOUND, AutoTree, Clock, cfg, load, locs  # noqa: E402

CRASH = "app://bundle/src/crash_reporting_dialog.html"


class LateTree(AutoTree):
    """documents() is [] for the first `empty` reads (the page is still loading), then the real documents."""

    def __init__(self, spec, empty):
        super().__init__(spec)
        self.empty, self.reads = empty, 0

    def documents(self):
        self.reads += 1
        if self.reads <= self.empty:
            return []
        return super().documents()


def fresh_spec():
    spec = load("plan_flow_ko.json")
    spec["state"] = "fresh_hydrogen_std"
    return spec


class EnsureFreshChatWaitTests(unittest.TestCase):
    def test_document_appearing_after_a_few_reads_proceeds(self):
        clock = Clock()
        tree = LateTree(fresh_spec(), empty=4)
        doc = steps.ensure_fresh_chat(tree, locs(), cfg(clock))
        self.assertEqual(doc.value, steps.FRESH_URL)
        self.assertGreater(tree.reads, 4)

    def test_two_conversation_documents_fail_at_once(self):
        spec = fresh_spec()
        spec["states"]["fresh_hydrogen_std"]["documents"].append(
            {"id": "second", "ct": "Document", "role": "RootWebArea", "value": BOUND, "children": []})
        clock = Clock()
        tree = LateTree(spec, empty=0)
        with self.assertRaises(steps.StepError) as cm:
            steps.ensure_fresh_chat(tree, locs(), cfg(clock))
        self.assertEqual(cm.exception.code, "CONVERSATION_MISMATCH")
        self.assertEqual(cm.exception.details, {"reason": "conversation_documents", "found": 2})
        self.assertEqual(tree.reads, 1)

    def test_never_appearing_document_fails_after_bind_timeout(self):
        clock = Clock()
        tree = LateTree(fresh_spec(), empty=10 ** 6)
        with self.assertRaises(steps.StepError) as cm:
            steps.ensure_fresh_chat(tree, locs(), cfg(clock, bind_timeout_s=30))
        self.assertEqual(cm.exception.code, "CONVERSATION_MISMATCH")
        self.assertEqual(cm.exception.details, {"reason": "conversation_documents", "found": 0})
        self.assertGreaterEqual(clock(), 30)
        self.assertGreater(tree.reads, 1)

    def test_surface_failure_stays_immediate(self):
        spec = fresh_spec()
        spec["states"]["fresh_hydrogen_std"]["documents"].append(
            {"id": "crash_dlg", "ct": "Document", "role": "RootWebArea", "value": CRASH, "children": []})
        clock = Clock()
        tree = LateTree(spec, empty=0)
        with self.assertRaises(steps.StepError) as cm:
            steps.ensure_fresh_chat(tree, locs(), cfg(clock))
        self.assertEqual(cm.exception.code, "UNEXPECTED_SURFACE")
        self.assertEqual(tree.reads, 1)


class DoctorBindingWaitTests(unittest.TestCase):
    def test_binding_waits_for_the_document(self):
        clock = Clock()
        tree = LateTree(fresh_spec(), empty=3)
        report, _snap = dr.doctor_report(tree, locs(), wait_s=60, cfg=cfg(clock))
        self.assertEqual(report["binding"], {"conversation_documents": 1, "bindable": True, "kind": "fresh"})

    def test_binding_without_a_wait_is_one_read(self):
        tree = LateTree(fresh_spec(), empty=3)
        report, snap = dr.doctor_report(tree, locs())
        self.assertEqual(report["binding"]["conversation_documents"], 0)
        self.assertIsNone(snap)
        self.assertEqual(tree.reads, 1)

    def test_binding_gives_up_after_the_wait(self):
        clock = Clock()
        tree = LateTree(fresh_spec(), empty=10 ** 6)
        report, _snap = dr.doctor_report(tree, locs(), wait_s=5, cfg=cfg(clock))
        self.assertEqual(report["binding"]["conversation_documents"], 0)
        self.assertGreaterEqual(clock(), 5)


if __name__ == "__main__":
    unittest.main()
