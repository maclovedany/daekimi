"""상태 기계 테스트. 가짜 모델로 돈다."""
import os
import sys
import tempfile
import threading
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from agent_core.pipeline import NotAllowed, Pipeline, parse_return, parse_review  # noqa: E402
from agent_core.runtime import build  # noqa: E402

PASS = "## 검토 결과\n- 판정: 통과\n"


def fail(severity="상", fixer=""):
    return ("## 검토 결과\n- 판정: %s\n\n| # | 위치(파일·장) | 문제 | 심각도(상/중/하) | 고칠 에이전트 | 고칠 방향 |\n"
            "|---|---|---|---|---|---|\n| 1 | 02 3장 | 출처 없음 | %s | %s | 출처를 단다 |\n"
            % ("불통과" if severity == "상" else "통과", severity, fixer))


class FakeModel:
    """에이전트처럼 행동하는 가짜 모델. 작업 에이전트는 파일을 하나 쓰고 반환 형식으로 답한다."""
    def __init__(self, ws):
        self.ws, self.lock = ws, threading.Lock()
        self.calls, self.pending, self.n = [], {}, 0
        self.reviews = {}        # {단계: [검증 답, ...]} 차례로 쓰고, 다 쓰면 통과
        self.broken = set()      # 이 문구가 든 일은 한 번 실패한다
        self.content = {}        # {할 일에 든 문구: 쓸 파일 내용}

    def _plan(self, task):
        stage = task.split("단계: ")[1].split(".")[0].split(" ")[0]
        year = task.split("연도: ")[1].split(".")[0]
        if "단계 검증." in task.split("\n")[0]:      # 검증 요청은 첫 줄이 "… 단계: S2 단계 검증." 이다
            queue = self.reviews.get(stage, [])
            return {}, (queue.pop(0) if queue else PASS)
        base = "../대사투/%s/" % year
        files = {}
        for name in ("01_기획조건표", "03_기획안", "04_운영결과", "05_차년도과제"):
            if "양식/%s.md" % name in task:
                files[base + name + ".md"] = self.ws.read_file_full("양식/%s.md" % name)
        if not files:
            with self.lock:
                self.n += 1
                files[base + "03_파트/결과%d.md" % self.n] = next(
                    (c for k, c in self.content.items() if k in task), "# 결과\n")
        return files, "## 반환\n- 상태: 완료\n- 결과 파일: %s\n- 요약: 함\n- 질문: 없음\n- 영향 파트: 없음\n- 가정값: 없음\n" % ", ".join(files)

    def complete(self, system, messages, tools):
        task = messages[0]["text"]
        key = (system, task)
        if len(messages) > 1:
            return {"role": "assistant", "text": self.pending.pop(key), "tool_calls": []}
        with self.lock:
            self.calls.append(task)
            hit = next((b for b in self.broken if b in task), None)
            if hit:
                self.broken.discard(hit)
                raise RuntimeError("모델 호출 실패")
        files, reply = self._plan(task)
        if not files:
            return {"role": "assistant", "text": reply, "tool_calls": []}
        self.pending[key] = reply
        return {"role": "assistant", "text": "", "tool_calls": [
            {"id": "c%d" % i, "name": "write_file", "args": {"path": p, "content": c}}
            for i, (p, c) in enumerate(files.items())]}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ws, self.agents, self.facts = build(self.tmp.name)
        self.model = FakeModel(self.ws)
        self.p = self.new()
        self.p.start({"주최": "대구광역시"})

    def new(self):
        return Pipeline(2027, self.model, self.ws, self.agents, self.facts, log=lambda m: None)

    def run_to(self, stage_id):
        """stage_id 단계에 들어가기 직전까지 진행한다 (게이트는 승인)."""
        while self.p.current()["id"] != stage_id:
            if self.p.advance() == "waiting_approval":
                self.p.approve("시험 담당")
        self.model.calls.clear()


class Flow(Base):
    def test_full_run_stops_at_five_gates_and_records_approvals(self):
        gates = []
        while True:
            status = self.p.advance()
            if status == "done":
                break
            self.assertEqual(status, "waiting_approval")
            gates.append(self.p.current()["id"])
            self.p.approve("시험 담당", "시험")
        self.assertEqual(gates, ["S1", "S4", "S6", "S10", "S11"])
        record = self.ws.read_file("../대사투/2027/00_결정기록.md")
        self.assertEqual(record.count("| 게이트 S"), 5)
        self.assertIn("| D-03 |", record)                       # 원본의 D-01 · D-02 다음 번호부터
        self.assertIn("| D-01 |", record)
        self.assertIn("모든 단계 끝", self.ws.read_file("../대사투/2027/00_진행상태.md"))
        self.assertFalse(os.path.exists(os.path.join(HERE, "..", "대사투", "2027", "00_진행상태.md")))

    def test_gate_blocks_until_approved(self):
        self.assertEqual(self.p.advance(), "waiting_approval")
        calls = len(self.model.calls)
        self.assertEqual(self.p.advance(), "waiting_approval")
        self.assertEqual(self.new().advance(), "waiting_approval")     # 새로 불러와도 같다
        self.assertEqual(len(self.model.calls), calls)                 # 승인 전에는 아무 에이전트도 부르지 않는다
        self.assertEqual(self.p.current()["id"], "S1")

    def test_approval_needs_a_name_and_a_waiting_gate(self):
        with self.assertRaises(NotAllowed):
            self.p.approve("시험 담당")                                # 아직 게이트가 아니다
        self.p.advance()
        with self.assertRaises(NotAllowed):
            self.p.approve("  ")                                       # 결정자를 비워 둘 수 없다
        self.assertEqual(self.p.approve("시험 담당"), "D-03")

    def test_parallel_work_and_inputs_reach_agents(self):
        self.p.advance()
        writer = next(c for c in self.model.calls if "S1 조건 정리" in c)
        self.assertIn("주최 = 대구광역시", writer)
        self.p.approve("시험 담당")
        self.model.calls.clear()
        self.p.advance()
        s2 = [c for c in self.model.calls if "단계: S2." in c and "검증" not in c]
        self.assertEqual(len(s2), 4)                                   # researcher + 파트 F · G · J


class Rework(Base):
    def test_two_failures_then_pass(self):
        self.run_to("S2")
        self.model.reviews["S2"] = [fail(), fail()]
        self.p.advance()
        st = self.p.state["stages"]["S2"]
        self.assertEqual((st["rework"], st["status"]), (2, "통과"))
        self.assertTrue(any("## 재작업 (2회째)" in c for c in self.model.calls))

    def test_third_failure_blocks_and_override_needs_a_decision(self):
        self.run_to("S2")
        self.model.reviews["S2"] = [fail(), fail(), fail()]
        self.assertEqual(self.p.advance(), "blocked")
        self.assertEqual(self.p.state["stages"]["S2"]["rework"], 2)
        calls = len(self.model.calls)
        self.assertEqual(self.p.advance(), "blocked")                  # 사람이 정하기 전에는 멈춰 있다
        self.assertEqual(len(self.model.calls), calls)
        with self.assertRaises(NotAllowed):
            self.p.override("")
        number = self.p.override("시험 담당", "출처 문제는 다음 단계에서 보완")
        self.assertIn("| %s |" % number, self.ws.read_file("../대사투/2027/00_결정기록.md"))
        self.p.advance()
        self.assertEqual(self.p.state["stages"]["S2"]["status"], "통과")
        self.assertIn("출처 없음", self.ws.read_file("../대사투/2027/00_진행상태.md"))   # 남은 지적이 보인다

    def test_medium_issue_is_fixed_once_only(self):
        self.run_to("S2")
        self.model.reviews["S2"] = [fail("중"), fail("중")]
        self.p.advance()
        st = self.p.state["stages"]["S2"]
        self.assertEqual((st["rework"], st["status"]), (1, "통과"))
        self.assertEqual([i["severity"] for i in st["left"]], ["중"])

    def test_only_the_named_agent_is_called_again(self):
        self.run_to("S2")
        self.model.reviews["S2"] = [fail(fixer="`part-agent F`")]
        self.p.advance()
        redo = [c for c in self.model.calls if "## 재작업" in c]
        self.assertEqual(len(redo), 1)
        self.assertIn("파트 F.", redo[0])
        self.assertIn("출처 없음", redo[0])                            # 검토 결과표를 같이 넘긴다

    def test_code_check_catches_wrong_fact_without_any_model_review(self):
        self.run_to("S2")
        self.model.content = {"파트 G.": "플리마켓 수수료는 매출의 10%다.\n"}
        self.assertEqual(self.p.advance(), "blocked")                  # 가짜 에이전트는 고치지 못한다
        blocked = self.p.state["stages"]["S2"]["blocked"]
        self.assertEqual({(i["by"], i["fixer"]) for i in blocked}, {("코드 검증", "part-agent G")})   # 가짜는 매번 새 파일을 쓴다
        redo = [c for c in self.model.calls if "## 재작업" in c]
        self.assertTrue(redo and all("파트 G." in c for c in redo))


class Resume(Base):
    def test_finished_work_is_not_repeated_after_a_failure(self):
        self.run_to("S2")
        self.model.broken = {"S2 자료 조사"}
        with self.assertRaises(RuntimeError):
            self.p.advance()
        self.assertEqual(sorted(self.p.state["stages"]["S2"]["done"]), ["part-agent F", "part-agent G", "part-agent J"])
        self.model.calls.clear()
        again = self.new()                                             # 프로그램을 다시 켠 것처럼
        again.advance()
        work = [c for c in self.model.calls if "단계: S2." in c and "검증" not in c]
        self.assertEqual(len(work), 1)
        self.assertIn("S2 자료 조사", work[0])


    def test_interrupted_rework_is_redone_before_verifying_again(self):
        self.run_to("S2")
        self.model.reviews["S2"] = [fail(fixer="part-agent F")]
        self.model.broken = {"## 재작업"}                              # 재작업 도중 끊긴다
        with self.assertRaises(RuntimeError):
            self.p.advance()
        self.model.calls.clear()
        again = self.new()
        again.advance()
        s2 = [c for c in self.model.calls if "단계: S2" in c]
        self.assertIn("## 재작업 (1회째)", s2[0])                      # 검증보다 재작업이 먼저다
        self.assertIn("단계 검증", s2[1])
        self.assertEqual(again.state["stages"]["S2"]["rework"], 1)     # 횟수를 두 번 세지 않는다


class Parsing(unittest.TestCase):
    def test_parse_return(self):
        r = parse_return("## 반환\n- 상태: 질문 필요\n- 결과 파일: `../대사투/2027/03_파트/B_10미7구.md`\n"
                         "  ../대사투/2027/03_파트/B_부록.md\n- 요약: 함\n- 질문: 입점비는 얼마인가요?\n")
        self.assertEqual(r["status"], "질문 필요")
        self.assertEqual(r["files"], ["../대사투/2027/03_파트/B_10미7구.md", "../대사투/2027/03_파트/B_부록.md"])
        self.assertEqual(r["question"], "입점비는 얼마인가요?")
        self.assertEqual(parse_return("- 질문: 없음")["question"], "")

    def test_parse_review(self):
        r = parse_review(fail("상", "researcher"))
        self.assertEqual(r["verdict"], "불통과")
        self.assertEqual(r["issues"], [{"file": "02 3장", "problem": "출처 없음", "severity": "상",
                                        "fixer": "researcher", "how": "출처를 단다"}])
        self.assertEqual(parse_review("- 판정: **통과**")["verdict"], "통과")
        self.assertIsNone(parse_review("문제 없어 보입니다.")["verdict"])


class Partial(Base):
    """부분 요청 (`지침/라우팅표.md`). 누구를 부를지는 밖에서 정해 오고, 상태 기계는 허용 여부 · 검증 · 재작업 · ⚠ 를 맡는다."""
    STEP = [{"agent": "part-agent", "part": "c", "task": "수수료 부분만 다시 조사"}]

    def test_runs_agent_then_verifier_and_keeps_main_flow_where_it_was(self):
        self.assertEqual(self.p.advance(), "waiting_approval")           # 전체 진행은 게이트 S1 에서 대기 중
        self.model.calls.clear()
        pid = self.p.add_partial("플리마켓 수수료 부분만 다시 조사해 줘", "양유현", "수수료 재조사", self.STEP, ["conflict-checker"])
        self.p.run_partials()
        self.assertEqual(pid, "R1")
        self.assertEqual(len(self.model.calls), 2)                        # 작업 1 + 검증 1
        self.assertIn("파트 C. 부분 요청: 수수료 부분만 다시 조사", self.model.calls[0])
        self.assertIn("단계: R1 단계 검증.", self.model.calls[1])
        self.assertEqual(self.p.state["partials"][0]["status"], "끝")
        self.assertEqual((self.p.state["status"], self.p.current()["id"]), ("waiting_approval", "S1"))
        shown = self.ws.read_file("../대사투/2027/00_진행상태.md")
        self.assertIn("| R1 |", shown)
        self.assertIn("part-agent C → conflict-checker", shown)

    def test_changed_part_puts_warning_on_integrated_plan_and_clears_when_rewritten(self):
        pid = self.p.add_partial("수수료 다시", "양유현", "수수료 재조사", self.STEP, ["conflict-checker"])
        self.p.run_partials()
        plan = "../대사투/2027/03_기획안.md"
        self.assertTrue(self.ws.read_file_full(plan).startswith("> ⚠ "))
        self.assertIn("부분 요청 %s(수수료 재조사) 이후 갱신 필요" % pid, self.ws.read_file_full(plan))
        self.assertEqual([w["file"] for w in self.p.state["warnings"]], [plan])
        self.assertIn("03_기획안.md — ", self.ws.read_file("../대사투/2027/00_진행상태.md"))
        self.ws.write_file(plan, "# 다시 쓴 기획안\n")                    # 그 파일을 다시 쓰면 경고가 풀린다
        self.p.save()
        self.assertEqual(self.p.state["warnings"], [])

    def test_failed_review_reworks_only_the_partial_agent_and_never_blocks_main_flow(self):
        self.model.reviews["R1"] = [fail("상", "part-agent C")] * 3      # 끝까지 불통과
        self.p.add_partial("수수료 다시", "양유현", "수수료", self.STEP, ["conflict-checker"])
        self.p.run_partials()
        work = [c for c in self.model.calls if "단계 검증." not in c.split("\n")[0]]
        self.assertEqual(len(work), 3)                                    # 처음 1 + 재작업 2 (상한)
        self.assertTrue(all("파트 C. 부분 요청" in c for c in work))
        self.assertEqual(self.p.state["partials"][0]["status"], "남은 지적 있음")
        self.assertEqual(self.p.state["status"], "ready")                 # 전체 진행은 막히지 않는다
        self.assertEqual(self.p.advance(), "waiting_approval")

    def test_refuses_agents_outside_the_routing_table(self):
        for steps, verify in (([{"agent": "writer", "task": "기획안 다시"}], ["reviewer"]),
                              ([{"agent": "part-agent", "part": "Z", "task": "x"}], ["reviewer"]),
                              (self.STEP, ["writer"]), (self.STEP, []), ([], ["reviewer"])):
            with self.assertRaises(NotAllowed):
                self.p.add_partial("요청", "양유현", "요약", steps, verify)
        with self.assertRaises(NotAllowed):
            self.p.add_partial("요청", "", "요약", self.STEP, ["reviewer"])
        self.assertEqual(self.p.state.get("partials", []), [])

    def test_interrupted_partial_continues_without_redoing_finished_work(self):
        self.model.broken.add("단계: R1 단계 검증.")
        self.p.add_partial("수수료 다시", "양유현", "수수료", self.STEP, ["conflict-checker"])
        with self.assertRaises(RuntimeError):
            self.p.run_partials()
        self.model.calls.clear()
        self.p = self.new()                                               # 다시 켜짐
        self.p.run_partials()
        self.assertEqual(len(self.model.calls), 1)                        # 검증만 다시
        self.assertEqual(self.p.state["partials"][0]["status"], "끝")

    def test_decision_is_recorded_under_the_person_and_warns_named_files(self):
        plan = "../대사투/2027/03_기획안.md"
        number, files = self.p.decide("연도 주제", "A안으로 확정", "양유현", "채팅 요청", [plan, "../대사투/2027/없는파일.md"])
        self.assertEqual(files, [plan])
        record = self.ws.read_file("../대사투/2027/00_결정기록.md")
        self.assertIn("| %s |" % number, record)
        self.assertIn("| 연도 주제 | A안으로 확정 | 양유현 |", record)
        self.assertIn("결정 %s(연도 주제) 이후 갱신 필요" % number, self.ws.read_file_full(plan))
        with self.assertRaises(NotAllowed):
            self.p.decide("주제", "B안", "", "", [])


if __name__ == "__main__":
    unittest.main()
