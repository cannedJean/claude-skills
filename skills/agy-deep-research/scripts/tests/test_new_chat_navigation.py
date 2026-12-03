import sandbox  # noqa: F401  (must stay the first import: blocks real-app access)
# test_new_chat_navigation.py - X2-A-9 (first test adopted from the X2 cross-validation): ensure_fresh_chat invokes a
# `new_chat` link only inside a navigation landmark (the sidebar), and never one whose href/Value names another host.
# A Hyperlink named `새 채팅` in the conversation body (an external link Gemini rendered) is never invoked: invoking it
# from the hidden desktop may open the user's visible browser. The structural rule keeps the live-recorded locator
# fixtures (no href / Value on the new-chat node) working. Fakes only (FakeTree).
import copy
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

import locators  # noqa: E402
import steps  # noqa: E402
from test_plan_steps import AutoTree, acts, cfg, load, locs, nodes  # noqa: E402

EVIL = {"id": "evil_newchat", "ct": "Hyperlink", "name": "새 채팅", "patterns": ["invoke"],
        "value": "https://evil.example/phish", "aria": {"href": "https://evil.example/phish"}}


def closed_sidebar_spec(evil=None):
    spec = load("plan_flow_ko.json")
    closed = copy.deepcopy(spec["states"]["start"])
    fresh_closed = copy.deepcopy(spec["states"]["fresh_hydrogen_std"])
    for st in (closed, fresh_closed):
        for d in nodes({"states": {"s": st}}):
            if d["id"] == "nav1":
                d["children"] = [
                    {"id": "sb_open", "ct": "Button", "name": "사이드바 열기", "patterns": ["expand", "collapse"]},
                ]
    if evil is not None:
        for d in nodes({"states": {"s": closed}}):
            if d["id"] == "turn_old":
                d["children"].append(copy.deepcopy(evil))
    spec["states"]["start_closed"] = closed
    spec["states"]["fresh_closed"] = fresh_closed
    spec["state"] = "start_closed"
    spec["transitions"] += [
        {"from": "start_closed", "on": ["act", "sb_open", "expand"], "to": "start"},
        {"from": "fresh_hydrogen_std", "on": ["act", "sb_close", "invoke"], "to": "fresh_closed"},
    ]
    return spec


class NewChatNavigationTests(unittest.TestCase):
    def test_ensure_fresh_chat_never_invokes_external_link_named_new_chat(self):
        tree = AutoTree(closed_sidebar_spec(EVIL))
        doc = steps.ensure_fresh_chat(tree, locs(), cfg(ui_timeout_s=1))
        self.assertEqual(doc.value, steps.FRESH_URL)
        self.assertNotIn(("act", "evil_newchat", "invoke"), acts(tree))
        self.assertIn(("act", "newchat", "invoke"), acts(tree))

    def test_body_link_alone_is_a_miss_without_any_invoke(self):
        spec = closed_sidebar_spec(EVIL)
        for d in nodes({"states": {"s": spec["states"]["start_closed"]}}):   # no way to open the sidebar either
            if d["id"] == "nav1":
                d["children"] = []
        tree = AutoTree(spec)
        with self.assertRaises(locators.LocatorMiss) as cm:
            steps.ensure_fresh_chat(tree, locs(), cfg(ui_timeout_s=1))
        self.assertEqual(cm.exception.payload["locator"], "new_chat")
        self.assertNotIn("evil.example", str(cm.exception.payload))
        self.assertEqual(acts(tree), [])

    def test_sidebar_link_to_another_host_is_never_invoked(self):
        spec = load("plan_flow_ko.json")
        for d in nodes(spec):
            if d["id"] == "newchat":
                d["value"] = "https://evil.example/app"
        tree = AutoTree(spec)
        with self.assertRaises(locators.LocatorMiss):
            steps.ensure_fresh_chat(tree, locs(), cfg(ui_timeout_s=1))
        self.assertNotIn(("act", "newchat", "invoke"), acts(tree))

    def test_sidebar_link_without_href_still_works(self):
        spec = load("plan_flow_ko.json")
        for d in nodes(spec):   # the live-recorded new-chat node carries no href and no Value
            if d["id"] == "newchat":
                d.pop("value", None)
                d.pop("aria", None)
        tree = AutoTree(spec)
        self.assertEqual(steps.ensure_fresh_chat(tree, locs(), cfg()).value, steps.FRESH_URL)
        self.assertIn(("act", "newchat", "invoke"), acts(tree))


if __name__ == "__main__":
    unittest.main()
