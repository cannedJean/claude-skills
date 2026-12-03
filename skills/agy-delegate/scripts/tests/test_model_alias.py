"""agy_cmd maps the flash aliases to a model agy still has."""
import argparse
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agy_task  # noqa: E402


def model(name, effort=None):
    cmd = agy_task.agy_cmd("agy", "p", Path("w"), argparse.Namespace(model=name, effort=effort))
    return cmd[cmd.index("--model") + 1]


class ModelAliases(unittest.TestCase):
    def test_flash_aliases_name_the_hydrogen_model_of_the_effort(self):
        for alias in ("hydrogen", "Hydrogen", "flash", "flash 3.8", "Flash-3.8", "3.8 flash", "gemini 3.8 flash", "gemini-3.8-flash"):
            for effort, want in ((None, "high"), ("low", "low"), ("medium", "medium"), ("high", "high")):
                with self.subTest(alias=alias, effort=effort):
                    self.assertEqual(model(alias, effort), "gemini-4-hydrogen-" + want)

    def test_other_names_are_unchanged(self):
        self.assertEqual(model("pro", "low"), "gemini-4-argon")
        self.assertEqual(model("gemini-4-hydrogen-low", "high"), "gemini-4-hydrogen-low")


if __name__ == "__main__":
    unittest.main()
