import sandbox  # noqa: F401  (must stay the first import: blocks real-app access)
# test_locator_override_path.py - X2-A-7 (first test adopted from the X2 cross-validation): the locator override is
# read from ONE place, the tool folder (`%LOCALAPPDATA%\agy-deep-research\locators.local.json`, the folder of
# host.json, spec R4), by the driver and by doctor alike; the script folder is no longer read. LOCALAPPDATA is the
# sandbox's temp dir.
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

import deep_research as dr  # noqa: E402
import gemini_host as gh  # noqa: E402
import run_deep_research as rdr  # noqa: E402


def write_override(path, names):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": 1, "locators": {"plan_start": {"names": names}}}, ensure_ascii=False),
                    encoding="utf-8")


class LocatorOverridePathTests(unittest.TestCase):
    def test_override_loaded_from_localappdata_tool_dir(self):
        base = os.environ["LOCALAPPDATA"]
        self.assertIn("agy-dr-sandbox-", base)
        ov_path = Path(base) / "agy-deep-research" / "locators.local.json"
        write_override(ov_path, ["연구 시작", "Start research", "조사 시작"])
        self.addCleanup(lambda: ov_path.unlink() if ov_path.exists() else None)

        loaded = rdr.load_bundled_locators()
        self.assertIn("조사 시작", loaded["locators"]["plan_start"]["names"])
        self.assertIn("plan_start", dr._override_keys())

    def test_one_helper_names_the_tool_dir_and_the_script_folder_is_not_read(self):
        self.assertEqual(Path(rdr.locator_override_path()),
                         Path(gh.default_state_path()).parent / "locators.local.json")
        with tempfile.TemporaryDirectory() as tmp:   # a script folder (a skill copy) holding a stale override
            shutil.copy2(Path(rdr.SCRIPT_DIR) / "locators.json", Path(tmp) / "locators.json")
            write_override(Path(tmp) / "locators.local.json", ["스크립트 폴더"])
            with mock.patch.object(rdr, "SCRIPT_DIR", tmp):
                self.assertNotIn("스크립트 폴더", rdr.load_bundled_locators()["locators"]["plan_start"]["names"])
                self.assertEqual(dr._override_keys(), [])

    def test_no_localappdata_means_no_override(self):
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": ""}):
            self.assertIsNone(rdr.locator_override_path())
            self.assertEqual(rdr.load_bundled_locators()["locators"]["plan_start"]["names"],
                             ["연구 시작", "Start research"])
            self.assertEqual(dr._override_keys(), [])


if __name__ == "__main__":
    unittest.main()
