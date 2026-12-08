"""Verify exported tag placement and filtering by executing the standalone page's JavaScript."""

from pathlib import Path
import json
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from ruamel.yaml import YAML

from casebook.exporter import generate_export
from test_i18n import ParsedPage


@unittest.skipUnless(shutil.which("node"), "Node.js is required to execute the exported review UI")
class ExportTagTests(unittest.TestCase):
    def setUp(self):
        """Prepare tagged and untagged cases with a shared file-level filter."""
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.source = self.root / "releases/todos.yaml"
        self.source.parent.mkdir()
        data = {"metadata": {"module": "Todo", "feature": "Review", "owner": "qa", "last_reviewed": "2026-12-08", "tags": ["shared"]},
                "test_cases": [{"id": f"TC_TODOMVC_{index:03}", "title": f"Scenario {index}",
                                "priority": "P1", "type": "functional", "steps": ["Perform the action"],
                                "expected_results": ["Observe the result"], "tags": tags}
                               for index, tags in enumerate((["smoke", "<unsafe>"], []), 1)]}
        with self.source.open("w", encoding="utf-8") as stream:
            YAML().dump(data, stream)

    def render(self, language):
        """Run the generated script with lightweight controls and return observable review behavior."""
        output = generate_export(self.source, self.root / f"review-{language}.html", project_root=self.root, language=language)
        page = ParsedPage(output.read_text(encoding="utf-8"))
        runner = r"""
const fs = require('node:fs');
const vm = require('node:vm');
const nodes = {};
const context = vm.createContext({
  document: { getElementById(id) {
    return nodes[id] ||= { innerHTML: '', textContent: '', addEventListener() {} };
  } },
  window: { localStorage: { getItem() { return null; }, setItem() {} } },
});
vm.runInContext(fs.readFileSync(0, 'utf8'), context);
const result = vm.runInContext(`(() => {
  state.open.add(allCases()[0].key);
  const unmarked = renderCase(exportData.files[0], allCases()[0]);
  const untagged = renderCase(exportData.files[0], allCases()[1]);
  ensureReviewItem(allCases()[0].key).marked = true;
  render();
  const marked = els.content.innerHTML;
  state.tag = 'smoke';
  const byTag = allCases().filter(matchesCase).map(item => item.id);
  state.tag = 'shared';
  const byFileTag = allCases().filter(matchesCase).map(item => item.id);
  state.tag = 'all'; state.query = '<unsafe>';
  const bySearch = allCases().filter(matchesCase).map(item => item.id);
  state.query = ''; state.mark = 'marked';
  const byMark = allCases().filter(matchesCase).map(item => item.id);
  return {unmarked, untagged, marked, byTag, byFileTag, bySearch, byMark};
})()`, context);
process.stdout.write(JSON.stringify(result));
"""
        process = subprocess.run([shutil.which("node"), "-e", runner], input=page.scripts[-1],
                                 text=True, capture_output=True, timeout=5, check=True)
        return json.loads(process.stdout)

    def test_tags_are_inside_details_with_icon_and_no_summary_column(self):
        """Tags must follow expected results in the details card and remain escaped in both languages."""
        for language, label, expected in (("en", "Tags", "Expected Results"), ("zh-CN", "标签", "预期结果")):
            with self.subTest(language=language):
                rendered = self.render(language)
                summary = re.search(r'<button class="case-summary".*?</button>', rendered["unmarked"], re.S).group()
                self.assertNotIn("smoke", summary)
                self.assertNotIn("case-tags-cell", rendered["marked"])
                header = re.search(r'<div class="case-table-head".*?</div>', rendered["marked"], re.S).group()
                self.assertNotIn(f"<span>{label}</span>", header)
                self.assertEqual(header.count("<span>"), 6)
                details = rendered["unmarked"].partition('<div class="detail-grid">')[2].partition('<aside class="review-panel">')[0]
                self.assertLess(details.index(expected), details.index('case-details-tags'))
                self.assertRegex(details, re.compile(rf'case-details-tags.*?<h5><svg.*?</svg><span>{label}</span>', re.S))
                self.assertIn('<span class="tag">smoke</span>', details)
                self.assertIn("&lt;unsafe&gt;", details)
                self.assertNotIn("<unsafe>", details)
                self.assertNotIn("case-details-tags", rendered["untagged"])

    def test_tag_search_file_tag_and_mark_filters_still_work(self):
        """Moving tags must not change searchable data, review flags, or filter membership."""
        rendered = self.render("en")
        self.assertEqual(rendered["byTag"], ["TC_TODOMVC_001"])
        self.assertEqual(rendered["byFileTag"], ["TC_TODOMVC_001", "TC_TODOMVC_002"])
        self.assertEqual(rendered["bySearch"], ["TC_TODOMVC_001"])
        self.assertEqual(rendered["byMark"], ["TC_TODOMVC_001"])
        self.assertIn('class="tag mark-tag">Mark</span>', rendered["marked"])


if __name__ == "__main__":
    unittest.main()
