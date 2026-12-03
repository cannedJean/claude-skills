import sandbox  # noqa: F401  (must stay the first import: blocks real-app access)
# test_composer_wait.py - G4 fix 5 (measured live 2026-12-02): on a freshly launched instance the fresh-chat document
# exists before the composer has rendered. ensure_fresh_chat returns only once prompt_input, tools and mode_button all
# resolve in the returned document (up to bind_timeout_s); after the wait it raises the normal LocatorMiss of the first
# key that still misses. Fakes only (AutoTree, fake clock: no real sleeping).
import copy
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

import steps  # noqa: E402
from locators import LocatorContext, LocatorMiss, resolve  # noqa: E402
from test_plan_steps import AutoTree, Clock, cfg, load, locs  # noqa: E402


def _drop_composer(node):
    node["children"] = [_drop_composer(c) for c in node.get("children") or ()
                        if c.get("id") != "composer_outer"]
    return node


def loading_spec(after):
    """A fresh chat whose composer is missing for `after` snapshots (None: forever)."""
    spec = load("plan_flow_ko.json")
    fresh = spec["states"]["fresh_hydrogen_std"]
    loading = copy.deepcopy(fresh)
    loading["documents"] = [_drop_composer(d) for d in loading["documents"]]
    spec["states"]["fresh_loading"] = loading
    spec["state"] = "fresh_loading"
    if after is not None:
        spec["auto"] = [{"from": "fresh_loading", "to": "fresh_hydrogen_std", "after_snapshots": after}]
    else:
        spec["auto"] = []
    return spec


class ComposerWaitTests(unittest.TestCase):
    def test_composer_rendering_late_is_waited_for(self):
        clock = Clock()
        tree = AutoTree(loading_spec(3))
        doc = steps.ensure_fresh_chat(tree, locs(), cfg(clock))
        self.assertEqual(doc.value, steps.FRESH_URL)
        ctx = LocatorContext(tree, doc, locs(), None)
        for key in ("prompt_input", "tools", "mode_button"):
            self.assertTrue(resolve(key, ctx), key)
        self.assertEqual(tree.seen[0], "fresh_loading")
        self.assertEqual(tree.seen[-1], "fresh_hydrogen_std")

    def test_composer_never_appearing_misses_after_bind_timeout(self):
        clock = Clock()
        tree = AutoTree(loading_spec(None))
        with self.assertRaises(LocatorMiss) as cm:
            steps.ensure_fresh_chat(tree, locs(), cfg(clock, bind_timeout_s=30))
        self.assertEqual(cm.exception.payload["code"], "UI_LOCATOR_MISS")
        self.assertEqual(cm.exception.payload["locator"], "prompt_input")
        self.assertGreaterEqual(clock(), 30)
        self.assertLess(clock(), 120)


if __name__ == "__main__":
    unittest.main()
