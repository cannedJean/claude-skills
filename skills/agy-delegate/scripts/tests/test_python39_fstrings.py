"""Both skills support Python 3.9+: no f-string may need 3.12 (PEP 701). In confine_hook.py it would break every agy call."""
import io
import sys
import tokenize
import unittest
from pathlib import Path

SKILLS = Path(__file__).resolve().parents[3]


def new_fstrings(source: str) -> list:
    """Lines with a backslash, a comment or the outer quote inside an f-string's braces."""
    bad, quotes = set(), []   # quotes of the f-strings around the current token
    for t in tokenize.generate_tokens(io.StringIO(source).readline):
        outer = quotes
        if t.type == tokenize.FSTRING_END:
            quotes.pop()
        elif t.type == tokenize.FSTRING_MIDDLE:
            outer = quotes[:-1]   # literal text of the innermost f-string, expression text of the others
        if outer and (t.type == tokenize.COMMENT or "\\" in t.string or any(q in t.string for q in outer)):
            bad.add(t.start[0])
        if t.type == tokenize.FSTRING_START:
            quotes.append(t.string.lstrip("fFrR"))
    return sorted(bad)


@unittest.skipUnless(sys.version_info >= (3, 12), "older versions refuse such code themselves")
class Python39FStrings(unittest.TestCase):
    def test_the_scan_finds_each_form(self):
        for src in (r"""f"{a.replace('\\', '/')}" """, 'f"{a["k"]}"', "f'''{a  # c\n}'''", r"""f"{f'\n{a}'}" """):
            with self.subTest(src=src):
                self.assertTrue(new_fstrings(src))
        for src in (r"""f"\n{a['k']}\\{b!r:>{w}}" """, '''f"""{a["k"]}"""''', """f"{f'{a}'}" """):
            with self.subTest(src=src):
                self.assertEqual(new_fstrings(src), [])

    def test_no_script_of_either_skill_needs_python_312(self):
        files = [p for s in ("agy-delegate", "agy-deep-research") for p in sorted((SKILLS / s).rglob("*.py"))]
        self.assertGreater(len({p.relative_to(SKILLS).parts[0] for p in files}), 1)
        bad = [f"{p.relative_to(SKILLS).as_posix()}:{n}" for p in files
               for n in new_fstrings(p.read_text(encoding="utf-8"))]
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
