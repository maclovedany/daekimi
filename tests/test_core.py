"""핵심부 테스트. 실제 모델 없이 돈다.  실행: python3 -m unittest discover -s tests -v  (시스템_수정본/ 에서)"""
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = os.path.dirname(HERE)
AGENT_DIR = os.path.join(REPO, "순환형축제에이전트")
sys.path.insert(0, HERE)

from agent_core import loop, models  # noqa: E402
from agent_core.agents import load_agents, run_agent, system_prompt  # noqa: E402
from agent_core.tools import SPECS, Workspace, calculate, today  # noqa: E402


class ScriptedModel:
    """정해 둔 답을 차례로 내는 가짜 모델. 받은 요청을 기록한다."""
    def __init__(self, answers):
        self.answers, self.seen = list(answers), []

    def complete(self, system, messages, tools):
        self.seen.append({"system": system, "messages": list(messages), "tools": tools})
        return self.answers.pop(0)


def call(name, **args):
    return {"role": "assistant", "text": "", "tool_calls": [{"id": "c1", "name": name, "args": args}]}


def say(text):
    return {"role": "assistant", "text": text, "tool_calls": []}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ws = Workspace(REPO, AGENT_DIR, self.tmp.name)


class AgentDefinitions(Base):
    def test_loads_all_twelve_md_agents(self):
        agents = load_agents(os.path.join(AGENT_DIR, ".claude", "agents"))
        self.assertEqual(len(agents), 12)
        self.assertIn("part-agent", agents)
        self.assertIn("conflict-checker", agents)

    def test_tool_names_are_mapped(self):
        agents = load_agents(os.path.join(AGENT_DIR, ".claude", "agents"))
        part = agents["part-agent"]
        self.assertEqual(part["tools"], ["read_file", "find_files", "search_text", "write_file",
                                         "edit_file", "calculate", "today"])
        self.assertEqual(part["missing"], ["WebSearch", "WebFetch"])
        self.assertNotIn("edit_file", agents["reviewer"]["tools"])   # 검증 에이전트는 Edit가 없다
        for a in agents.values():
            self.assertTrue(set(a["tools"]) <= set(SPECS))

    def test_system_prompt_keeps_md_body_and_adds_environment_note(self):
        agents = load_agents(os.path.join(AGENT_DIR, ".claude", "agents"))
        prompt = system_prompt(agents["part-agent"])
        self.assertIn("파트 서브에이전트", prompt)
        self.assertIn("read_file", prompt)
        self.assertIn("WebSearch, WebFetch은(는) 이 환경에 없다", prompt)


class Tools(Base):
    def test_reads_original_guideline_files(self):
        self.assertIn("세부지침안 버전 색인", self.ws.read_file("지침/세부지침안_버전.md"))
        self.assertIn("결정", self.ws.read_file("../대사투/2027/00_결정기록.md"))

    def test_find_files_with_glob(self):
        out = self.ws.find_files("../세부지침안/A파트*/A0*.md")
        self.assertIn("A00_목차.md", out)
        self.assertIn("../세부지침안/", out)

    def test_search_text_reports_path_and_line(self):
        out = self.ws.search_text("H-10", "지침/원본지정표.md")
        self.assertRegex(out, r"지침/원본지정표\.md:\d+: ")

    def test_write_goes_to_workspace_not_original(self):
        path = "../대사투/2027/03_파트/테스트.md"
        self.ws.write_file(path, "새 내용")
        self.assertTrue(os.path.exists(os.path.join(self.tmp.name, "대사투", "2027", "03_파트", "테스트.md")))
        self.assertFalse(os.path.exists(os.path.join(REPO, "대사투", "2027", "03_파트", "테스트.md")))
        self.assertEqual(self.ws.read_file(path), "새 내용")
        self.assertIn("테스트.md", self.ws.find_files("../대사투/2027/03_파트/*.md"))

    def test_workspace_copy_wins_over_original(self):
        path = "../대사투/2027/00_결정기록.md"
        self.ws.write_file(path, "덮어쓴 내용")
        self.assertEqual(self.ws.read_file(path), "덮어쓴 내용")
        with open(os.path.join(REPO, "대사투", "2027", "00_결정기록.md"), encoding="utf-8") as f:
            self.assertNotEqual(f.read(), "덮어쓴 내용")

    def test_write_outside_output_folder_is_refused(self):
        with self.assertRaises(ValueError):
            self.ws.write_file("../세부지침안/A파트v6/A00_목차.md", "x")
        with self.assertRaises(ValueError):
            self.ws.write_file("지침/근거규칙.md", "x")

    def test_paths_outside_repo_are_refused(self):
        with self.assertRaises(ValueError):
            self.ws.read_file("../../.zshrc")
        with self.assertRaises(ValueError):
            self.ws.write_file("../대사투/../../밖.md", "x")

    def test_edit_file_requires_unique_match(self):
        path = "../대사투/2027/메모.md"
        self.ws.write_file(path, "가 나 가")
        self.assertIn("2번", self.ws.edit_file(path, "가", "다"))
        self.ws.edit_file(path, "나", "라")
        self.assertEqual(self.ws.read_file(path), "가 라 가")

    def test_calculate_does_arithmetic_only(self):
        self.assertTrue(calculate("1,200,000+350000*3").endswith("= 2250000"))
        with self.assertRaises(Exception):
            calculate("__import__('os').system('ls')")

    def test_today_gives_weekday_of_target(self):
        self.assertIn("2027-08-20 (금)", today("2027-08-20"))


class Loop(Base):
    def test_agent_reads_then_writes_then_reports(self):
        agents = load_agents(os.path.join(AGENT_DIR, ".claude", "agents"))
        model = ScriptedModel([
            call("read_file", path="지침/세부지침안_버전.md"),
            call("write_file", path="../대사투/2027/03_파트/C_플리마켓.md", content="# C"),
            say("## 반환\n- 상태: 완료"),
        ])
        result = run_agent(agents["part-agent"], "2027, S7, 파트 C", model, self.ws)
        self.assertTrue(result["finished"])
        self.assertEqual([s["tool"] for s in result["steps"]], ["read_file", "write_file"])
        self.assertIn("세부지침안 버전 색인", result["steps"][0]["result"])
        self.assertEqual(self.ws.read_file("../대사투/2027/03_파트/C_플리마켓.md"), "# C")
        # 모델은 도구 결과를 다음 차례에 돌려받는다
        self.assertEqual(model.seen[1]["messages"][-1]["role"], "tool")
        self.assertEqual({t["name"] for t in model.seen[0]["tools"]}, set(agents["part-agent"]["tools"]))

    def test_tool_error_is_returned_to_model_not_raised(self):
        model = ScriptedModel([call("write_file", path="지침/x.md", content="x"), say("끝")])
        result = loop.run(model, "s", "t", [SPECS["write_file"]], self.ws.funcs())
        self.assertIn("도구 실행 오류", result["steps"][0]["result"])
        self.assertTrue(result["finished"])

    def test_stops_at_max_steps(self):
        model = ScriptedModel([call("today")] * 3)
        result = loop.run(model, "s", "t", [SPECS["today"]], self.ws.funcs(), max_steps=3)
        self.assertFalse(result["finished"])
        self.assertEqual(len(result["steps"]), 3)


class ModelAdapters(unittest.TestCase):
    MESSAGES = [
        {"role": "user", "text": "질문"},
        {"role": "assistant", "text": "", "tool_calls": [{"id": "c1", "name": "read_file", "args": {"path": "a.md"}}],
         "raw": {"role": "model", "parts": [{"functionCall": {"name": "read_file", "args": {"path": "a.md"}}}]}},
        {"role": "tool", "results": [{"id": "c1", "name": "read_file", "content": "내용"}]},
    ]

    def test_gemini_request_and_response(self):
        body = models.to_gemini("시스템", self.MESSAGES, [SPECS["read_file"]])
        self.assertEqual(body["systemInstruction"]["parts"][0]["text"], "시스템")
        self.assertEqual([c["role"] for c in body["contents"]], ["user", "model", "user"])
        self.assertEqual(body["contents"][2]["parts"][0]["functionResponse"],
                         {"name": "read_file", "response": {"result": "내용"}})
        self.assertEqual(body["tools"][0]["functionDeclarations"][0]["name"], "read_file")
        answer = models.from_gemini({"candidates": [{"content": {"role": "model", "parts": [
            {"text": "생각", "thought": True}, {"text": "답"},
            {"functionCall": {"name": "today", "args": {}}}]}}]})
        self.assertEqual(answer["text"], "답")
        self.assertEqual(answer["tool_calls"][0]["name"], "today")
        with self.assertRaises(RuntimeError):
            models.from_gemini({"promptFeedback": {"blockReason": "SAFETY"}})

    def test_openai_request_and_response(self):
        body = models.to_openai("m", "시스템", self.MESSAGES, [SPECS["read_file"]])
        self.assertEqual([m["role"] for m in body["messages"]], ["system", "user", "assistant", "tool"])
        self.assertEqual(json.loads(body["messages"][2]["tool_calls"][0]["function"]["arguments"]), {"path": "a.md"})
        self.assertEqual(body["messages"][3]["tool_call_id"], "c1")
        self.assertEqual(body["tools"][0]["function"]["name"], "read_file")
        answer = models.from_openai({"choices": [{"message": {"content": None, "tool_calls": [
            {"id": "x", "function": {"name": "today", "arguments": "{\"target\": \"2027-08-20\"}"}}]}}]})
        self.assertEqual(answer["tool_calls"], [{"id": "x", "name": "today", "args": {"target": "2027-08-20"}}])

    def test_model_is_chosen_by_environment(self):
        env = {"AGENT_PROVIDER": "openai", "AGENT_MODEL": "m", "OPENAI_API_KEY": "k", "OPENAI_BASE_URL": "http://local/v1/"}
        m = models.get_model(env)
        self.assertIsInstance(m, models.OpenAICompatModel)
        self.assertEqual(m.base_url, "http://local/v1")
        self.assertIsInstance(models.get_model({"AGENT_PROVIDER": "gemini", "AGENT_MODEL": "m", "GEMINI_API_KEY": "k"}),
                              models.GeminiModel)
        with self.assertRaises(RuntimeError):
            models.get_model({"AGENT_PROVIDER": "gemini"})


class ClaudeCLI(unittest.TestCase):
    """Claude 구독(CLI) 연결부. 실제 CLI 를 부르지 않고 주고받는 모양만 확인한다."""

    def model(self, outputs):
        import json as j
        import tempfile
        from agent_core.models import ClaudeCLIModel
        self.calls = []

        def run(args, **kw):
            self.calls.append((args, kw))
            class Done:
                stdout = j.dumps(outputs.pop(0), ensure_ascii=False)
            return Done()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return ClaudeCLIModel("sonnet", tmp.name, run=run, sleep=lambda s: None)

    def test_tool_call_then_resume_sends_only_new_messages(self):
        m = self.model([
            {"is_error": False, "session_id": "S1", "structured_output": {"text": "", "tool_calls": [{"name": "today", "args": {}}]}},
            {"is_error": False, "session_id": "S1", "structured_output": {"text": "끝", "tool_calls": []}}])
        first = m.complete("시스템", [{"role": "user", "text": "할 일"}], [{"name": "today", "description": "", "parameters": {}}])
        self.assertEqual(first["tool_calls"][0]["name"], "today")
        args, kw = self.calls[0]
        self.assertIn("--system-prompt", args)
        self.assertEqual(args[args.index("--tools") + 1], "")            # Claude Code 내장 도구는 끈다
        self.assertNotIn("ANTHROPIC_API_KEY", kw["env"])                 # 구독 로그인만 쓴다
        second = m.complete("시스템", [{"role": "user", "text": "할 일"}, first,
                                     {"role": "tool", "results": [{"id": "call0", "name": "today", "content": "2026-11-29"}]}], [])
        self.assertEqual(second["text"], "끝")
        args, kw = self.calls[1]
        self.assertEqual(args[args.index("--resume") + 1], "S1")
        self.assertNotIn("할 일", kw["input"])
        self.assertIn("2026-11-29", kw["input"])

    def test_error_is_retried_then_raised(self):
        m = self.model([{"is_error": True, "result": "한도 초과"}] * 3)
        with self.assertRaises(RuntimeError) as e:
            m.complete("s", [{"role": "user", "text": "x"}], [])
        self.assertIn("한도 초과", str(e.exception))
        self.assertEqual(len(self.calls), 3)


if __name__ == "__main__":
    unittest.main()
