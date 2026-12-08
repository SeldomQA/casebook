"""Keep report AI execution counts consistent with scoped plan attribution."""

import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest

from casebook.report import build_report_data, generate_report, render_report_html
from casebook.runs import AI_REVIEW_MARKER
from test_core import write_cases


class ReportAiExecutionTests(unittest.TestCase):
    def setUp(self):
        """Prepare an isolated report project without calling an Agent or browser."""
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()

    def plan(self, results):
        """Build snapshots and scope independently of the report's computed statistics."""
        cases = {f"releases/todos.yaml#TC_TODOMVC_{index:03}": {
            "id": f"TC_TODOMVC_{index:03}", "title": f"Todo scenario {index}", "priority": "P1",
        } for index in range(1, len(results) + 1)}
        return {"schema_version": "2.0", "run": {"id": "report-fixture", "case_scope": list(cases)},
                "cases": cases, "results": dict(zip(cases, results))}

    def test_only_ai_passes_count_and_explicit_manual_source_overrides_legacy_marker(self):
        """Failed, blocked, deferred, untested and manually attributed results are not AI coverage."""
        plan = self.plan([
            {"status": "passed", "execution_source": "ai"},
            {"status": "passed", "actual_result": "Observed\n" + AI_REVIEW_MARKER},
            {"status": "passed", "execution_source": "manual", "actual_result": AI_REVIEW_MARKER},
            {"status": "passed"},
            {"status": "failed", "execution_source": "ai"},
            {"status": "blocked", "execution_source": "ai"},
            {"status": "deferred", "execution_source": "ai"},
            {"status": "untested", "execution_source": "ai"},
            {"status": "passed", "execution_source": "manual"},
            {"status": "passed", "execution_source": "ai"},
        ])
        # A result outside the selected case scope must never inflate report totals.
        plan["results"]["releases/other.yaml#TC_OTHER_001"] = {"status": "passed", "execution_source": "ai"}
        data = build_report_data(plan, self.root)
        self.assertEqual(data["stats"]["ai_passed"], 3)
        self.assertEqual(data["stats"]["total"], 10)
        self.assertEqual(data["stats"]["executed"], 9)
        self.assertEqual(data["stats"]["passed"], 6)

    def test_report_replaces_only_the_summary_card_and_keeps_completion_information(self):
        """English and Chinese reports retain seven cards and the original completion summary."""
        data = build_report_data(self.plan([
            {"status": "passed", "execution_source": "ai"},
            {"status": "failed", "execution_source": "manual"},
            {},
        ]), self.root)
        for language, label, summary in (("en", "AI Executed", "2 of 3 executed"),
                                         ("zh-CN", "AI 执行数", "已执行 2 / 3")):
            with self.subTest(language=language):
                html = render_report_html(data, language)
                self.assertRegex(html, re.compile(
                    rf'<div class="stat ai-executed">\s*<div>\s*<strong>1</strong>\s*<small>{label}</small>', re.S))
                self.assertNotIn('class="stat executed"', html)
                self.assertEqual(html.count('<div class="stat '), 7)
                self.assertIn(summary, html)

    def test_reports_without_ai_attribution_and_empty_reports_show_zero(self):
        """Legacy manual results and an empty scope must not be inferred as AI execution."""
        for results in ([], [{"status": "passed"}, {"status": "failed"}]):
            with self.subTest(results=results):
                data = build_report_data(self.plan(results), self.root)
                self.assertEqual(data["stats"]["ai_passed"], 0)
                self.assertRegex(render_report_html(data), re.compile(
                    r'class="stat ai-executed">\s*<div>\s*<strong>0</strong>', re.S))

    def test_execution_details_show_localized_source_beside_each_result(self):
        """Source badges describe attribution for passed, failed, and blocked results independently."""
        data = build_report_data(self.plan([
            {"status": "passed", "execution_source": "ai"},
            {"status": "failed", "execution_source": "ai"},
            {"status": "blocked", "execution_source": "manual"},
            {"status": "passed", "execution_source": "manual", "actual_result": AI_REVIEW_MARKER},
            {"status": "passed", "actual_result": AI_REVIEW_MARKER},
            {"status": "passed"},
            {},
        ]), self.root)
        for language, manual, ai_title, manual_title in (
            ("en", "Manual", "AI-executed result", "Manually executed result"),
            ("zh-CN", "人工", "AI 执行结果", "人工执行结果"),
        ):
            with self.subTest(language=language):
                html = render_report_html(data, language)
                rows = re.findall(r'<article class="execution-case">(.*?)</article>', html, re.S)
                self.assertEqual(len(rows), 7)
                for index in (0, 1, 4):
                    self.assertRegex(rows[index], re.compile(
                        rf'class="execution-result">.*?class="result-pill .*?</span>'
                        rf'<span class="execution-source ai" aria-label="{ai_title}"[^>]*>AI</span>', re.S))
                for index in (2, 3):
                    self.assertRegex(rows[index], re.compile(
                        rf'class="execution-result">.*?class="result-pill .*?</span>'
                        rf'<span class="execution-source manual" aria-label="{manual_title}"[^>]*>{manual}</span>', re.S))
                for index in (5, 6):
                    self.assertNotIn('class="execution-source ', rows[index])
                self.assertEqual(data["stats"]["ai_passed"], 2)

    def test_legacy_yaml_report_uses_the_same_source_rules(self):
        """Reports without v2 snapshots still recognize reviewed AI results in their selected scope."""
        write_cases(self.root)
        run = {"run": {"id": "legacy", "scope": ["releases"], "case_scope": [
            "releases/login.yaml#TC_LOGIN_001", "releases/login.yaml#TC_LOGIN_004",
        ]}, "results": {
            "releases/login.yaml#TC_LOGIN_001": {"status": "passed", "actual_result": AI_REVIEW_MARKER},
            "releases/login.yaml#TC_LOGIN_004": {"status": "blocked", "execution_source": "ai"},
        }}
        source = self.root / "test-runs/legacy.json"
        source.parent.mkdir()
        source.write_text(json.dumps(run), encoding="utf-8")
        output = generate_report(source, project_root=self.root, language="zh-CN")
        html = output.read_text(encoding="utf-8")
        self.assertRegex(html, re.compile(r'class="stat ai-executed">\s*<div>\s*<strong>1</strong>', re.S))
        self.assertIn("AI 执行数", html)

    def test_expanded_details_group_timestamp_with_file_and_defects_below_actual_result(self):
        """Metadata belongs at the top; defects remain with the actual result, not a separate column."""
        data = build_report_data(self.plan([{
            "status": "failed", "execution_source": "ai", "executed_at": "2026-12-08T10:28:21+00:00",
            "actual_result": "Observed <unexpected> content", "notes": "Review note", "defects": ["BUG-101"],
        }]), self.root)
        for language, labels in (("en", ("File", "Executed At", "Actual Result", "Defects")),
                                  ("zh-CN", ("文件", "执行时间", "实际结果", "缺陷"))):
            with self.subTest(language=language):
                html = render_report_html(data, language)
                metadata = re.search(r'<div class="execution-detail-meta">(.*?)<div class="execution-detail-column">', html, re.S).group(1)
                self.assertIn(f"<span>{labels[0]}</span>", metadata)
                self.assertIn(f"<span>{labels[1]}</span>", metadata)
                self.assertIn("2026-12-08T10:28:21+00:00", metadata)
                self.assertNotIn(f"<span>{labels[2]}</span>", metadata)
                result_column = re.search(r'<div class="execution-detail-column execution-detail-results">(.*?)</article>', html, re.S).group(1)
                self.assertLess(result_column.index(f"<span>{labels[2]}</span>"), result_column.index(f"<span>{labels[3]}</span>"))
                self.assertIn("Observed &lt;unexpected&gt; content", result_column)
                self.assertIn("BUG-101", result_column)


if __name__ == "__main__":
    unittest.main()
