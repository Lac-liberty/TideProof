"""Regression tests for TideProof.

Run with the DSH bundled Python:
    python -m unittest discover -s tideproof/tests -v

The real-course regression uses the private materials already in the workspace and
is skipped when the plugin is distributed without them. No original file is changed.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from contextlib import contextmanager
import os
from pathlib import Path


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = PLUGIN_ROOT.parent
ENGINE = PLUGIN_ROOT / "engine"
MATERIALS = WORKSPACE / "materials"
TEST_TMP = PLUGIN_ROOT / "tests" / ".work"
TEST_TMP.mkdir(parents=True, exist_ok=True)
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from audit import run_audit  # noqa: E402
from render import render_html, render_markdown  # noqa: E402


def by_id(result: dict) -> dict:
    return {item["id"]: item for item in result["checks"]}


@contextmanager
def case_dir(name: str):
    """Use a pre-created writable dir when the Windows test sandbox restricts mkdtemp."""
    override = os.environ.get("TIDEPROOF_TEST_TMP")
    if override:
        temp = Path(override) / name
        if not temp.is_dir():
            raise RuntimeError(f"pre-created test directory is missing: {temp}")
    else:
        temp = Path(tempfile.mkdtemp(prefix=f"tideproof-{name}-", dir=TEST_TMP))
    try:
        yield temp
    finally:
        if not override:
            shutil.rmtree(temp, ignore_errors=True)


@unittest.skipUnless(MATERIALS.is_dir(), "private course-design materials are not present")
class RealCourseRegression(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = run_audit(MATERIALS)
        cls.checks = by_id(cls.result)

    def test_real_run_summary_and_verdict(self):
        self.assertEqual(self.result["counts"], {"pass": 16, "warn": 11, "fail": 3, "manual": 1})
        self.assertEqual(self.result["verdict"]["code"], "stop")
        self.assertIn("先别交", self.result["verdict"]["label"])

    def test_three_high_risk_findings(self):
        fails = {item["id"] for item in self.result["checks"] if item["status"] == "fail"}
        self.assertEqual(fails, {"RUL-01", "RUL-04", "RUL-09"})
        self.assertIn("0.084", self.checks["RUL-01"]["summary"])
        self.assertIn("0.30", self.checks["RUL-04"]["summary"])
        self.assertIn("仓库", self.checks["RUL-09"]["summary"])

    def test_arithmetic_findings_are_independently_recomputed(self):
        for cid in [f"CAL-{i:02d}" for i in range(1, 13)]:
            self.assertEqual(self.checks[cid]["status"], "pass", cid)
            self.assertTrue(self.checks[cid]["calculation"], cid)
        self.assertIn("499,578", self.checks["CAL-02"]["summary"])
        self.assertIn("168173", self.checks["CAL-11"]["summary"])
        self.assertIn("1858", self.checks["CAL-05"]["summary"])

    def test_findings_have_citations_and_actions(self):
        for cid in ["RUL-01", "RUL-02", "RUL-04", "RUL-05", "RUL-06", "RUL-09", "RUL-11"]:
            item = self.checks[cid]
            self.assertTrue(item["basis"], cid)
            self.assertTrue(item["evidence"], cid)
            self.assertTrue(item["action"], cid)
            self.assertIn("JTS 165—2025", item["basis"], cid)

    def test_reports_are_complete_offline_html(self):
        html = render_html(self.result, "TP-TEST-0001", "2026-12-22 18:00:00 +0800")
        md = render_markdown(self.result, "TP-TEST-0001", "2026-12-22 18:00:00 +0800")
        self.assertNotIn("$HERO_", html)
        self.assertEqual(html.count('<details class="check pass"'), 16)
        self.assertEqual(html.count('<summary><span class="pass-line"'), 16)
        self.assertIn("先别交", html)
        self.assertIn("RUL-04", html)
        self.assertIn("https://xxgk.mot.gov.cn/2020/jigou/syj/202512/t20251231_4194886.html", html)
        self.assertNotIn("<script src", html)
        self.assertIn("先处理高风险项", md)
        self.assertIn("RUL-09", md)

    def test_tampered_arithmetic_is_caught(self):
        import docx

        with case_dir("tamper") as temp:
            source = next(MATERIALS.glob("*计算书.docx"))
            document = docx.Document(str(source))
            changed = False
            for paragraph in document.paragraphs:
                if "0.15 + 0.40 = 11.19" in paragraph.text:
                    paragraph.text = paragraph.text.replace("0.15 + 0.40 = 11.19", "0.15 + 0.40 = 11.09")
                    changed = True
            self.assertTrue(changed, "fixture string not found")
            document.save(str(temp / "烟台港件杂货作业区500万吨港口平面布置设计-计算书.docx"))
            result = run_audit(temp)
            checks = by_id(result)
            self.assertEqual(checks["CAL-07"]["status"], "fail")
            self.assertIn("11.09", checks["CAL-07"]["evidence"][0]["quote"])

    def test_changing_z1_to_table_minimum_clears_red_but_keeps_soil_question(self):
        import docx

        with case_dir("z1") as temp:
            for path in MATERIALS.iterdir():
                if path.is_file():
                    shutil.copy2(path, temp / path.name)
            source = next(temp.glob("*计算书.docx"))
            document = docx.Document(str(source))
            changed = False
            for paragraph in document.paragraphs:
                if "Z1为航行时龙骨下最小富裕深度，取0.20 m" in paragraph.text:
                    paragraph.text = paragraph.text.replace("取0.20 m", "取0.30 m")
                    changed = True
            self.assertTrue(changed)
            document.save(str(source))
            result = run_audit(temp)
            checks = by_id(result)
            self.assertEqual(checks["RUL-04"]["status"], "warn")
            self.assertIn("0.40", checks["RUL-04"]["summary"])

    def test_missing_optional_files_degrade_to_manual_not_crash(self):
        with case_dir("missing") as temp:
            source = next(MATERIALS.glob("*计算书.docx"))
            shutil.copy2(source, temp / "calculation.docx")
            result = run_audit(temp)
            checks = by_id(result)
            self.assertEqual(checks["VER-02"]["status"], "manual")
            self.assertEqual(checks["MAP-01"]["status"], "manual")
            self.assertEqual(checks["CAL-02"]["status"], "pass")


if __name__ == "__main__":
    unittest.main()
