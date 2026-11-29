"""코드 검증 · 확정값 · 버전 색인 · 평가 세트 테스트 (모델 없이 돈다)"""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)

from agent_core import checks, evals, index  # noqa: E402
from agent_core.runtime import build  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ws, self.agents, self.facts = build(self.tmp.name)

    def issues(self, text, name="03_파트/X.md"):
        path = "../대사투/2027/" + name
        self.ws.write_file(path, text)
        return checks.check_files(self.ws, [path], self.facts)


class Checks(Base):
    def test_clean_file_has_no_issues(self):
        self.assertEqual(self.issues("# 제목\n플리마켓 수수료는 매출의 5.3%다. [결정](../00_결정기록.md)\n"), [])

    def test_broken_link_is_found(self):
        found = self.issues("[없는 파일](없음.md) [웹](https://example.com) [있는 파일](../00_결정기록.md)")
        self.assertEqual([(i["kind"], i["severity"]) for i in found], [("links", "중")])
        self.assertIn("없음.md", found[0]["problem"])

    def test_wrong_total_is_found(self):
        table = "| 항목 | 금액 |\n|---|---|\n| 무대 | 1,000,000 |\n| 홍보 | 500,000 |\n| **합계** | **1,600,000** |\n"
        found = self.issues(table)
        self.assertEqual([(i["kind"], i["severity"]) for i in found], [("sums", "상")])
        self.assertIn("1,500,000", found[0]["problem"])
        self.assertEqual(self.issues(table.replace("1,600,000", "1,500,000")), [])

    def test_table_with_text_cells_or_no_total_is_skipped(self):
        self.assertEqual(self.issues("| 항목 | 금액 |\n|---|---|\n| 무대 | 미입력 |\n| 홍보 | 500 |\n| 합계 | 500 |\n"), [])
        self.assertEqual(self.issues("| 구역 | 부스 |\n|---|---|\n| 가 | 10 |\n| 나 | 20 |\n| 다 | 5 |\n"), [])

    def test_value_that_contradicts_confirmed_fact_is_found(self):
        found = self.issues("플리마켓 수수료는 매출의 10%다.\n매일 15:00 개장한다.\n7구 맛집거리 40~50부스\n")
        self.assertEqual(sorted(i["problem"].split(":")[0] for i in found), ["1번째 줄", "2번째 줄", "3번째 줄"])
        self.assertTrue(all(i["severity"] == "상" and i["kind"] == "facts" for i in found))

    def test_correct_values_and_history_lines_pass(self):
        self.assertEqual(self.issues("매일 12:00 개장, 금·토 22:00 폐막, 일요일은 20:00 폐막\n"
                                     "플리마켓 최소 50~최대 60부스, 7구 맛집거리 60~70부스, 10미 포장마차 25~30부스\n"
                                     "개장 시각을 15:00 개장 → 12:00 개장으로 바꿨다.\n"), [])

    def test_missing_template_heading_is_found(self):
        text = self.ws.read_file_full("양식/01_기획조건표.md")
        self.assertEqual(self.issues(text, "01_기획조건표.md"), [])
        found = self.issues(text.replace("## 5. 이번 연도 범위", "## 5. 다른 제목"), "01_기획조건표.md")
        self.assertEqual([(i["kind"], i["severity"]) for i in found], [("headings", "중")])

    def test_reported_file_that_does_not_exist_is_found(self):
        found = checks.check_files(self.ws, ["../대사투/2027/03_파트/없음.md"], self.facts)
        self.assertEqual(found[0]["severity"], "상")


class Facts(Base):
    def test_every_fact_evidence_is_in_its_source_file(self):
        for f in self.facts:
            with open(os.path.join(REPO, f["source"]), encoding="utf-8") as src:
                self.assertIn(f["evidence"], src.read(), f["key"])

    def test_original_plan_is_checked_against_facts(self):
        # 구버전 기획안(2027/03)은 토론 16팀 · 다른 부스 수를 쓴다. 검사가 실제 파일에서도 돈다는 것만 확인한다.
        found = checks.check_files(self.ws, ["../대사투/2027/03_기획안.md"], self.facts)
        self.assertIsInstance(found, list)


class VersionIndex(Base):
    def test_latest_part_folders_are_found(self):
        parts = index.find_parts(REPO)
        self.assertEqual(parts["A"][0], "세부지침안/A파트v6")
        self.assertEqual(parts["B"][0], "세부지침안/B파트v8")
        self.assertEqual(parts["P"][0], "세부지침안/P파트/P세부지침안V14")
        self.assertEqual(parts["K"], ("세부지침안/K파트v1", ["K00_목차.md"]))
        for folder, tocs in parts.values():
            for toc in tocs:
                self.assertTrue(os.path.exists(os.path.join(REPO, folder, toc)), toc)

    def test_agents_read_generated_index_instead_of_stale_original(self):
        text = self.ws.read_file("지침/세부지침안_버전.md")
        self.assertIn("세부지침안/A파트v6/", text)
        self.assertNotIn("A파트v5", text)
        with open(os.path.join(REPO, "순환형축제에이전트", "지침", "세부지침안_버전.md"), encoding="utf-8") as f:
            self.assertIn("A파트v5", f.read())          # 원본은 그대로다

    def test_builtin_definitions_are_loaded(self):
        self.assertEqual(len(self.agents), 17)
        self.assertNotIn("write_file", self.agents["answerer"]["tools"])
        self.assertIn("write_file", self.agents["writer"]["tools"])


class Evals(unittest.TestCase):
    def test_every_question_evidence_is_in_its_source_file(self):
        items = evals.load()
        self.assertGreaterEqual(len(items), 30)
        for item in items:
            with open(os.path.join(REPO, item["source"]), encoding="utf-8") as src:
                self.assertIn(item["evidence"], src.read(), item["q"])

    def test_grading(self):
        item = {"expect": ["5.3%", ["3m×3m", "3×3"]]}
        self.assertEqual(evals.grade(item, "수수료는 **5.3 %**, 규격은 3m x 3m 입니다."), [])
        self.assertEqual(evals.grade(item, "수수료는 5%입니다."), ["5.3%", "3m×3m / 3×3"])


if __name__ == "__main__":
    unittest.main()
