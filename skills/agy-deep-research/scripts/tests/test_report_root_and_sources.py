import sandbox  # noqa: F401  (must stay the first import: blocks real-app access)
# test_report_root_and_sources.py - the report body and its source count (agy's X2 tests, adapted).
# X2-C-4: with only `보고서에서 사용된 소스` matching (both other report-control labels drifted) the report root must
#         still be the whole body: the S8 dump keeps its 33 cited links, research_flow keeps its body and links.
# X2-C-5: the relay's sources_count counts the http(s) links of a report_md report (which has no legacy
#         `## 참고 출처 (Sources)` numbered list), so deep_research.py records 33 sources and no NO_SOURCES warning.
# Fakes only (FakeTree fixtures; probe_page and run_driver are mocked).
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
import privacy  # noqa: E402
import relay_step  # noqa: E402
import report_md  # noqa: E402
from test_conversation_identity import A_ID, A_URL, FAKE_DRIVER_SRC, driver_stdout, make_run  # noqa: E402
from test_steps_research import load, remove  # noqa: E402
from uitree import FakeTree  # noqa: E402


class ReportRootWithSourcesControlOnlyTests(unittest.TestCase):
    def test_s8_fixture_keeps_all_33_source_links_when_only_sources_used_matches(self):
        spec = load("report_sql_ko.json")
        remove(spec, "n133")  # 목차 메뉴
        remove(spec, "n134")  # 공유 및 내보내기
        doc = FakeTree(spec).snapshot("doc")
        allowed = privacy.allowed_ids(doc)
        root = report_md.find_report_root(doc, allowed)
        self.assertIsNotNone(root)
        md = report_md.to_markdown(root, allowed)
        stats = report_md.report_stats(md)
        self.assertEqual(stats["links"], 33)
        self.assertEqual(report_md.structural_check(md, stats), [])

    def test_research_flow_keeps_report_body_and_links_when_only_sources_used_matches(self):
        spec = load("research_flow_ko.json")
        spec["state"] = "complete_chip"
        remove(spec, "rep_toc", ["complete_chip"])
        remove(spec, "rep_share", ["complete_chip"])
        doc = FakeTree(spec).snapshot("doc")
        allowed = privacy.allowed_ids(doc)
        root = report_md.find_report_root(doc, allowed)
        self.assertIsNotNone(root)
        md = report_md.to_markdown(root, allowed)
        self.assertIn("ANSI X3.135-1986", md)
        self.assertIn("## 버전별 공개 연도", md)
        self.assertGreaterEqual(report_md.report_stats(md)["links"], 1)

    def test_all_three_controls_still_give_the_live_root(self):
        doc = FakeTree(load("report_sql_ko.json")).snapshot("doc")
        allowed = privacy.allowed_ids(doc)
        root = report_md.find_report_root(doc, allowed)
        self.assertEqual(root.id, "n139")


class SourcesCountOfReportMdTests(unittest.TestCase):
    def test_count_sources_falls_back_to_links(self):
        md = "# T\n\n본문 [a](https://example.org/a) 그리고 [b](http://example.org/b)\n\n- [c](https://example.org/c)\n"
        self.assertEqual(relay_step.count_sources(md), 3)
        legacy = "# T\n\n## 참고 출처 (Sources)\n1. [a](https://example.org/a)\n2. [b](https://example.org/b)\n"
        self.assertEqual(relay_step.count_sources(legacy), 2)
        self.assertEqual(relay_step.count_sources("# T\n\n본문만 있습니다.\n"), 0)
        bulleted = ("# T\n\n본문 [x](https://example.org/x)\n\n## 참고 출처 (Sources)\n\n"
                    "- [a](https://example.org/a)\n- [b](https://example.org/b)\n")
        self.assertEqual(relay_step.count_sources(bulleted), 2)
        self.assertEqual(relay_step.count_sources(bulleted + "\n## 부록\n\n[z](https://example.org/z)\n"), 2)
        self.assertEqual(relay_step.count_sources("# T\n\n## 참고 출처 (Sources)\n\n없음\n"), 0)
        for text in (md, legacy, bulleted):
            self.assertEqual(relay_step.count_sources(text), dr.enforce_report_quality_gate(
                text + "\n" + "x" * dr.REPORT_MIN_CHARS)["sources_count"])

    def test_uia_report_preserves_sources_count_and_does_not_flag_no_sources(self):
        doc = FakeTree(load("report_sql_ko.json")).snapshot("doc")
        allowed = privacy.allowed_ids(doc)
        root = report_md.find_report_root(doc, allowed)
        md = report_md.to_markdown(root, allowed)
        self.assertEqual(report_md.report_stats(md)["links"], 33)

        with tempfile.TemporaryDirectory() as tmp:
            job_dir = Path(tmp) / "job_src"
            relay_dir = job_dir / "relay"
            relay_dir.mkdir(parents=True)
            job = {"job_id": "job_src", "seq": 2, "url": A_URL, "status": "running", "host": "uia"}
            dr.save_job(job_dir, job)

            driver = job_dir / "run_deep_research.py"
            driver.write_text(FAKE_DRIVER_SRC, encoding="utf-8")
            staged = dr.staged_report_path(job_dir, 2)
            staged.write_text(md + "\n", encoding="utf-8")

            req = {"relay_version": 2, "step": "collect", "seq": 2, "driver": str(driver), "resume_url": A_URL,
                   "output": str(staged), "timeout": 60}
            probe = {"url": A_URL, "active_confirm": 0, "plan_cards": 1, "error": None}
            run = make_run(driver_stdout(provenance_id=A_ID, title="SQL", report=md))
            with mock.patch.object(relay_step, "probe_page", return_value=probe), \
                    mock.patch.object(relay_step, "run_driver", return_value=run):
                res, code = relay_step.do_step(str(job_dir), req, str(relay_dir), str(relay_dir / "result.json"))
            self.assertEqual((res["status"], code), ("completed", 0), res)
            self.assertEqual(res["sources_count"], 33)

            out_path = Path(tmp) / "final.md"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
                rc = dr.finalize_completed_report(job_dir, job, res, out_path)
            self.assertEqual(rc, 0)

            summary = json.loads(buf.getvalue())
            meta = json.loads(Path(str(out_path) + ".meta.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["sources_count"], 33)
            self.assertNotIn("NO_SOURCES", summary["report_warnings"])
            self.assertEqual(meta["sources_count"], 33)
            self.assertNotIn("NO_SOURCES", meta["report_warnings"])


if __name__ == "__main__":
    unittest.main()
