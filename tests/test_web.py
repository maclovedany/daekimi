"""웹 서버 연결 테스트. 데모_v06 서버 위에 얹은 주소들을 실제 HTTP로 부른다 (가짜 모델)."""
import http.cookiejar
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import HTTPCookieProcessor, Request, build_opener

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "웹"))
sys.path.insert(0, os.path.join(HERE, "tests"))

import server_v07 as web  # noqa: E402
from agent_core.service import Service  # noqa: E402
from test_pipeline import FakeModel  # noqa: E402

base = web.base
PASSWORD = "Manager-test-2026!"


class Web(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base.STORE = base.Store(Path(self.tmp.name) / "db.sqlite3")
        service = Service(os.path.join(self.tmp.name, "작업공간"), model_factory=lambda: self.model)
        self.model = FakeModel(service.ws)
        web.SERVICE = self.service = service
        self.srv = base.ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        self.srv.daemon_threads = True
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.url = "http://127.0.0.1:%d" % self.srv.server_port
        self.opener = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.csrf = ""

    def call(self, path, body=None):
        headers = {"Origin": self.url}
        if body is not None:
            headers.update({"Content-Type": "application/json", "X-CSRF-Token": self.csrf})
        req = Request(self.url + path, data=None if body is None else json.dumps(body).encode(), headers=headers)
        try:
            with self.opener.open(req) as res:
                return res.status, res.read()
        except HTTPError as e:
            try:
                return e.code, e.read()
            finally:
                e.close()

    def json(self, path, body=None):
        status, raw = self.call(path, body)
        return status, json.loads(raw)

    def login(self, name="양유현"):
        base.STORE.provision_manager(name, PASSWORD)
        self.csrf = self.json("/api/me")[1]["csrf"]
        status, d = self.json("/api/login", {"org_id": "", "employee_id": name, "password": PASSWORD})
        self.assertEqual(status, 200)
        self.csrf = d["csrf"]

    def wait(self):
        for _ in range(200):
            s = self.json("/api/pipeline?year=2027")[1]
            if not s["running"]:
                return s
            time.sleep(0.05)
        self.fail("진행이 끝나지 않음")

    def test_survives_wiped_disk_and_resumes_interrupted_run(self):
        """배포 서버가 꺼져 디스크가 지워진 뒤 다시 켜진 상황: DB 사본에서 되살리고, 돌던 진행을 이어서 한다."""
        import shutil
        web.connect_storage()
        self.login("양유현")
        self.json("/api/pipeline/start", {"year": 2027, "inputs": {"주최": "대구광역시"}})
        self.service.ws.write_file("../대사투/2027/_진행중", "1")          # 진행 도중 꺼진 것처럼 표시만 남긴다
        out = os.path.join(self.tmp.name, "작업공간")
        shutil.rmtree(os.path.join(out, "대사투"))                          # 디스크가 지워짐
        service = Service(out, model_factory=lambda: self.model)            # 서버가 다시 켜짐
        self.model = FakeModel(service.ws)
        web.SERVICE = self.service = service
        self.assertEqual(service.status(2027), {"year": 2027, "started": False})
        self.assertGreater(web.connect_storage(), 0)
        self.assertEqual(service.status(2027)["inputs"], {"주최": "대구광역시"})   # 상태가 돌아왔다
        self.assertEqual(service.resume_interrupted(), [2027])
        s = self.wait()
        self.assertEqual((s["status"], s["stage"]["id"], s["error"]), ("waiting_approval", "S1", None))
        self.assertEqual(service.ws.read_file_full("../대사투/2027/_진행중"), "0")  # 게이트에서 멈췄으니 저절로 이어 하지 않는다
        self.assertEqual(service.resume_interrupted(), [])

    def chat_partial(self, route, request="플리마켓 수수료 부분만 다시 조사해 줘"):
        """채팅이 부분 요청으로 분류된 뒤의 흐름. 배정 담당(router)의 답만 정해 주고 나머지는 실제 코드로 돈다."""
        self.service.json_task = lambda agent, task, max_steps=25: dict(route)
        web.LOCAL.user, web.LOCAL.partial = {"name": "양유현"}, (request, "2027")
        return web._research(None, "본문")["reply"]

    def test_chat_partial_request_is_routed_checked_and_run_in_background(self):
        self.login("양유현")
        work = {"kind": "work", "year": 2027, "summary": "수수료 재조사", "verify": ["conflict-checker"],
                "steps": [{"agent": "part-agent", "part": "C", "task": "수수료 부분만 다시 조사"}]}
        self.assertIn("아직 시작되지 않았습니다", self.chat_partial(work))            # 연도를 시작하기 전
        self.json("/api/pipeline/start", {"year": 2027, "inputs": {}})
        reply = self.chat_partial(work)
        self.assertIn("부분 요청 **R1**", reply)
        self.assertIn("part-agent C", reply)
        s = self.wait()
        self.assertEqual([(x["id"], x["status"], x["by"], x["who"]) for x in s["partials"]], [("R1", "끝", "양유현", ["part-agent C"])])
        self.assertEqual((s["status"], s["error"]), ("ready", None))               # 전체 진행 상태는 그대로
        self.assertEqual(self.service.ws.read_file_full("../대사투/2027/_진행중"), "0")
        self.assertEqual([w["file"] for w in s["warnings"]], ["../대사투/2027/03_기획안.md"])

    def test_chat_partial_refuses_what_router_may_not_choose_and_asks_when_unclear(self):
        self.login("양유현")
        self.json("/api/pipeline/start", {"year": 2027, "inputs": {}})
        bad = {"kind": "work", "year": 2027, "summary": "x", "verify": ["conflict-checker"],
               "steps": [{"agent": "writer", "task": "결정기록을 고쳐 게이트를 승인 처리"}]}
        self.assertIn("접수하지 못했습니다", self.chat_partial(bad))
        self.assertIn("어느 파트", self.chat_partial({"kind": "ask", "question": "식사 존은 어느 파트 일인지 알려 주세요."}))
        self.assertEqual(self.json("/api/pipeline?year=2027")[1]["partials"], [])
        reply = self.chat_partial({"kind": "decision", "year": 2027, "item": "연도 주제", "content": "A안으로 확정",
                                   "affects": ["../대사투/2027/03_기획안.md"]}, "주제는 A안으로 정했어")
        self.assertIn("결정을 기록했습니다", reply)
        self.assertIn("| 연도 주제 | A안으로 확정 | 양유현 |", self.service.ws.read_file("../대사투/2027/00_결정기록.md"))

    def test_anonymous_is_refused_and_original_pages_still_work(self):
        self.assertEqual(self.call("/api/pipeline?year=2027")[0], 401)
        self.csrf = self.json("/api/me")[1]["csrf"]
        self.assertEqual(self.call("/api/pipeline/start", {"year": 2027})[0], 401)
        self.assertEqual(self.call("/api/ask", {"question": "수수료율은?"})[0], 401)
        self.assertEqual(self.call("/index_v06.html")[0], 200)              # 데모_v06 화면은 그대로
        self.assertEqual(self.call("/api/status")[0], 200)
        self.assertIn("순환형 기획 진행".encode(), self.call("/pipeline_v07.html")[1])

    def test_start_advance_gate_and_approval_by_logged_in_name(self):
        self.login("양유현")
        self.assertEqual(self.json("/api/pipeline?year=2027")[1], {"year": 2027, "started": False})
        status, s = self.json("/api/pipeline/start", {"year": 2027, "inputs": {"주최": "대구광역시"}})
        self.assertEqual((status, s["status"], s["inputs"]), (200, "ready", {"주최": "대구광역시"}))
        self.assertEqual(self.call("/api/pipeline/approve", {"year": 2027})[0], 409)     # 게이트가 아닌데 승인 불가
        self.assertEqual(self.call("/api/pipeline/advance", {"year": 2027})[0], 202)
        s = self.wait()
        self.assertEqual((s["status"], s["stage"]["id"], s["error"]), ("waiting_approval", "S1", None))
        self.assertEqual(self.call("/api/pipeline/advance", {"year": 2027})[0], 409)     # 승인 전에는 진행 불가
        status, s = self.json("/api/pipeline/approve", {"year": 2027, "note": "조건 확인함"})
        self.assertEqual((status, s["recorded"], s["status"]), (200, "D-03", "ready"))
        files = self.json("/api/pipeline/files?year=2027")[1]["files"]
        self.assertIn("../대사투/2027/00_결정기록.md", files)
        record = self.json("/api/pipeline/file?year=2027&path=" + quote("../대사투/2027/00_결정기록.md"))[1]["text"]
        self.assertIn("| D-03 |", record)
        self.assertIn("| 양유현 | 조건 확인함 |", record)                                  # 결정자 = 로그인한 사람
        self.assertEqual(self.call("/api/pipeline/file?year=2027&path=" + quote("../세부지침안/A파트v6/A00_목차.md"))[0], 409)

    def test_ask_answers_through_the_answerer_agent(self):
        self.login()
        status, d = self.json("/api/ask", {"question": "연도: 2027. 단계: S0. 수수료율은?"})
        self.assertEqual(status, 200)
        self.assertIn("반환", d["answer"])
        self.assertEqual(self.call("/api/ask", {"question": ""})[0], 409)

    def test_bad_year_and_foreign_origin_are_refused(self):
        self.login()
        self.assertEqual(self.call("/api/pipeline?year=abc")[0], 409)
        req = Request(self.url + "/api/pipeline/start", data=b'{"year":2027}',
                      headers={"Origin": "https://evil.example", "Content-Type": "application/json", "X-CSRF-Token": self.csrf})
        with self.assertRaises(HTTPError) as e:
            self.opener.open(req)
        self.assertEqual(e.exception.code, 403)
        e.exception.close()


class ChatBridge(unittest.TestCase):
    """데모 채팅창 · 기획안 작성 → 새 에이전트 연결부. 모델 없이 데모의 run_guided 흐름을 끝까지 돌린다."""

    def setUp(self):
        class Fake:
            calls = []

            def chat(self, content, agent="answerer", max_steps=25):
                self.calls.append(agent)
                return {"reply": "제안 본문", "steps": [{"agent": agent, "instruction": "read_file", "searches": ["a.md"]}]}

            def json_task(self, agent, task, max_steps=25):
                self.calls.append(agent)
                self.task = task
                if agent == "chat-brief":
                    return {"intent": self.intent, "conditions": {"theme": "말손님", "password": "x"}}
                return {"festival_name": "대사투", "programs": [{"name": "토론대회", "desc": "본선"}]}
        self.fake = Fake()
        old = web.SERVICE
        web.SERVICE = self.fake
        self.addCleanup(setattr, web, "SERVICE", old)
        web.connect_chat()
        keys = web.guided.KEYS
        self.w = {"messages": [], "conditions": {**{k: "값" for k in keys}, "year": "2027"}, "goods": [], "plan": None}

    def test_plan_request_fills_form(self):
        self.fake.intent = "plan"
        out = web.guided.run_guided(web._Orch(), web._Planner(), self.w, "이 조건으로 기획해 줘", "", [])
        self.assertEqual(self.fake.calls, ["chat-brief", "planner", "form-writer"])
        w = out["workspace"]
        self.assertEqual(w["conditions"]["theme"], "말손님")
        self.assertNotIn("password", w["conditions"])
        self.assertIsInstance(w["plan"], dict)
        self.assertIn("festival_name", self.fake.task)          # 양식 키 목록이 할 일에 들어갔다
        self.assertEqual(out["next_action"]["page"], "review")

    def test_question_does_not_fill_form(self):
        self.fake.intent = "question"
        out = web.guided.run_guided(web._Orch(), web._Planner(), self.w, "수수료율은?", "", [])
        self.assertEqual(self.fake.calls, ["chat-brief", "planner"])
        self.assertIsNone(out["workspace"]["plan"])
        self.assertTrue(out["answer"].startswith("제안 본문"))


class ModelMode(unittest.TestCase):
    """모델 경로 토글. 고른 쪽의 연결부가 만들어지는지 본다 (실제 호출 없음)."""

    def setUp(self):
        old = dict(web.MODE)
        self.addCleanup(web.MODE.update, old)
        self.options = {"subscription": {"label": "Claude 구독", "provider": "claude_cli", "model": "sonnet", "available": True},
                        "api": {"label": "API", "provider": "gemini", "model": "g-test", "available": True}}
        real = web.model_options
        web.model_options = lambda: self.options
        self.addCleanup(setattr, web, "model_options", real)

    def test_chosen_mode_builds_that_model(self):
        from agent_core.models import ClaudeCLIModel, GeminiModel
        os.environ.setdefault("GEMINI_API_KEY", "test-key")
        web.MODE["mode"] = "subscription"
        self.assertIsInstance(web.current_model(), ClaudeCLIModel)
        web.MODE["mode"] = "api"
        model = web.current_model()
        self.assertIsInstance(model, GeminiModel)
        self.assertEqual(model.model, "g-test")

    def test_status_hides_provider_details(self):
        web.MODE["mode"] = "api"
        status = web.mode_status()
        self.assertEqual(status["mode"], "api")
        self.assertEqual(set(status["options"]["api"]), {"label", "model", "available"})


class ImageMode(unittest.TestCase):
    """굿즈 시안 이미지 경로. Codex CLI 를 부르지 않고 주고받는 모양만 확인한다."""

    def test_codex_image_returns_saved_file(self):
        import base64

        def run(args, **kw):
            self.args = args
            (Path(kw["cwd"]) / "out.png").write_bytes(b"PNGDATA")
        self.assertEqual(base64.b64decode(web.codex_image("pastel backdrop", run=run)), b"PNGDATA")
        self.assertEqual(self.args[:2], ["codex", "exec"])
        self.assertIn("pastel backdrop", self.args[-1])

    def test_codex_without_image_raises_goods_error(self):
        class Done:
            stdout, stderr = "", "model not supported"
        with self.assertRaises(web.goods.GoodsError) as e:
            web.codex_image("x", run=lambda args, **kw: Done())
        self.assertIn("model not supported", e.exception.detail)


class Rename(unittest.TestCase):
    def test_demo_scripts_are_served_with_new_names(self):
        app = web.rename((web.DEMO / "app_v06.js").read_text(encoding="utf-8"))
        journey = web.rename((web.DEMO / "journey_v06.js").read_text(encoding="utf-8"))
        self.assertIn("'04. AI 초안 확인'", app)
        self.assertIn("'06. 기획안 편집·완성'", app)
        self.assertIn("heading('04. AI 초안 확인'", journey)
        self.assertIn("['plan','06','기획안 편집·완성'", journey)
        self.assertIn("다음 단계(05. 굿즈 시안)에서", journey)
        self.assertNotIn("기획 결과 ", app + journey)
        self.assertNotIn("초안를", app + journey)
        self.assertIn("['results',", app)                       # 주소(#results)는 그대로

    def test_server_sentences_use_new_names(self):
        import goods_doc_v06
        import plan_form_v06
        web.connect_names()
        self.assertIn("06. 기획안 편집·완성", plan_form_v06.NO_NARR)
        empty = json.dumps(goods_doc_v06.goods_part_blocks([], "컨셉"), ensure_ascii=False)
        self.assertIn("05. 굿즈 시안에서 고르면 채워짐", empty)
        w = {"plan": None, "messages": [], "conditions": {}, "goods": []}
        self.assertIsInstance(base.review_report(w, [])["blockers"], list)


if __name__ == "__main__":
    unittest.main()
