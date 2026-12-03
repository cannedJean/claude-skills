import sandbox  # noqa: F401  (must stay the first import: blocks real-app access)
# test_post_docs_minors.py - small code/doc agreements found by the docs rewrite.
# * uia_backend.SETUP_HINT names `setup --with-venv` (plain `setup` does not create the venv).
# * `--gemini-model carbon` / `카본` is accepted like argon: the 카본 menu item, Argon's long settings, and the auto
#   warning / composed reasoning line key on the normalized model (the Argon family), not on the literal "argon".
# * confine_hook's docstring says the relay worker starts through WMI first, then Popen.
# * relay_step's docstring lists every request.json field deep_research.py writes.
import contextlib
import io
import json
import os
import re
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "..", "..", "agy-delegate", "scripts"))

import confine_hook  # noqa: E402  (docstring only)
import deep_research as dr  # noqa: E402
import relay_step  # noqa: E402
import steps  # noqa: E402
import uia_backend  # noqa: E402
import locators  # noqa: E402


class MinorsTests(unittest.TestCase):
    def test_setup_hint_names_with_venv(self):
        self.assertIn("setup --with-venv", uia_backend.SETUP_HINT)

    def test_carbon_is_the_argon_family(self):
        with open(os.path.join(HERE, "..", "locators.json"), encoding="utf-8") as fh:
            aliases = json.load(fh)["model_aliases"]
        for raw in ("carbon", "Carbon", "카본"):
            with self.subTest(raw=raw):
                model, thinking = dr.normalize_gemini_model(raw)
                self.assertEqual(thinking, "high")
                self.assertTrue(dr._argon_family(model))
                self.assertEqual(dr.resolve_effective_deadline(None, model), dr.ARGON_PLAN_DEADLINE)
                self.assertEqual(steps.match_names(["Neon", "카본"], model, aliases), ["카본"])

    def test_argon_lines_key_on_the_normalized_model(self):
        for raw in ("argon", "카본", "carbon"):
            model, _ = dr.normalize_gemini_model(raw)
            with self.subTest(raw=raw):
                self.assertIn("Reasoning Mode", dr.compose_xml_prompt("An objective for the research.",
                                                                      gemini_model=model))
                self.assertTrue(dr.auto_argon_warning(model))
        self.assertFalse(dr.auto_argon_warning("Pro"))
        self.assertNotIn("Reasoning Mode", dr.compose_xml_prompt("An objective for the research.", gemini_model="Pro"))

    def test_confine_hook_doc_names_the_wmi_worker_start(self):
        doc = confine_hook.__doc__
        self.assertIn("WMI", doc)
        self.assertLess(doc.index("WMI"), doc.index("Popen"))

    def test_relay_doc_lists_every_request_field(self):
        src = open(dr.__file__, encoding="utf-8").read()
        written = set(re.findall(r'^\s+"([a-z_]+)":', "\n".join(
            m.group(0) for m in re.finditer(r"req = \{.*?\n    \}", src, re.S)), re.M))
        written |= set(re.findall(r'req\["([a-z_]+)"\]\s*=', src))
        self.assertGreaterEqual(written, {"python", "driver", "step", "seq", "env"})
        fields = relay_step.__doc__.split("request.json fields", 1)[1].split("\n\n", 1)[0]
        listed = set(re.findall(r"^  ([a-z_]+)\s", fields, re.M))
        self.assertEqual(sorted(written - listed), [])


if __name__ == "__main__":
    unittest.main()
