"""데모_v06 서버에 순환형 기획 에이전트를 붙인 서버.

데모_v06 폴더는 고치지 않는다. 그 서버를 그대로 불러와 주소 몇 개만 더한다.
로그인 · 승인된 사용자 확인 · CSRF · 접속 주소 검사는 데모_v06 것을 그대로 쓴다.

실행: python3 웹/server_v07.py --port 8003      (시스템_수정본/ 에서)
화면: http://localhost:8003/pipeline_v07.html    (먼저 /index_v06.html 에서 로그인)

더한 주소 (모두 승인된 사용자만):
  GET  /api/pipeline?year=2027            진행 상태
  GET  /api/pipeline/files?year=2027      산출물 목록
  GET  /api/pipeline/file?year=&path=     산출물 내용
  POST /api/pipeline/start    {year, inputs}
  POST /api/pipeline/advance  {year}       뒤에서 진행 시작
  POST /api/pipeline/approve  {year, note} 게이트 승인 — 결정자는 로그인한 사람 이름으로 기록
  POST /api/pipeline/override {year, note} 재작업 상한 초과 단계를 담당자 결정으로 넘김
  POST /api/ask               {question}   지침 질문
  GET  /api/model-mode                     지금 쓰는 모델 경로 (Claude 구독 / API)
  POST /api/model-mode        {mode}       모델 경로 바꾸기 — 서버 전체에 적용, 서버를 다시 켜면 처음 값으로
  POST /api/model-mode        {image_mode} 굿즈 시안 이미지 경로 바꾸기 (GPT 구독 / API)
"""
import ast
import json
import base64
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent                                   # 시스템_수정본/
DEMO = ROOT.parent / "대사투!페스티벌 데모 시안" / "데모_v06"
sys.path.insert(0, str(DEMO / "backend"))
sys.path.insert(0, str(ROOT))

import server_v06 as base  # noqa: E402
import guided_agent_v06 as guided  # noqa: E402
import goods_v06 as goods  # noqa: E402
from agent_core.pipeline import NotAllowed  # noqa: E402
from agent_core.models import get_model  # noqa: E402
from agent_core.runtime import load_env, read_env  # noqa: E402
from agent_core.service import Service  # noqa: E402

SERVICE = None
PAGE = "/pipeline_v07.html"


# ── 모델 경로 고르기: Claude 구독(이 컴퓨터의 Claude Code 로그인) 또는 API(.env 의 설정) ──
MODE = {"mode": ""}


def model_options():
    api, local = read_env(str(ROOT / ".env")), read_env(str(ROOT / ".env.local"))
    sub_model = local.get("AGENT_MODEL") if local.get("AGENT_PROVIDER") == "claude_cli" else ""
    return {
        "subscription": {"label": "Claude 구독", "provider": "claude_cli", "model": sub_model or "sonnet",
                         "available": bool(shutil.which("claude"))},
        "api": {"label": "API", "provider": api.get("AGENT_PROVIDER", ""), "model": api.get("AGENT_MODEL", ""),
                "available": api.get("AGENT_PROVIDER") in ("gemini", "openai") and bool(api.get("AGENT_MODEL"))},
    }


def image_options():
    return {
        "subscription": {"label": "GPT 구독", "model": os.environ.get("CODEX_IMAGE_MODEL", ""),
                         "available": bool(shutil.which("codex"))},
        "api": {"label": "API", "model": "Cloudflare", "available": bool(os.getenv("CF_ACCOUNT_ID") and os.getenv("CF_API_TOKEN"))},
    }


def mode_status():
    options, images = model_options(), image_options()
    if not MODE["mode"]:        # 처음 값은 환경변수(.env.local → .env)가 가리키는 쪽
        MODE["mode"] = "subscription" if os.environ.get("AGENT_PROVIDER") == "claude_cli" else "api"
    if not MODE.get("image"):   # 시안 이미지는 쓸 수 있는 쪽, 둘 다 되면 구독
        MODE["image"] = "subscription" if images["subscription"]["available"] else "api"
    public = lambda group: {k: {f: v[f] for f in ("label", "model", "available")} for k, v in group.items()}
    return {"mode": MODE["mode"], "options": public(options), "image_mode": MODE["image"], "image_options": public(images)}


# ── 굿즈 시안 이미지: GPT 구독(이 컴퓨터의 Codex CLI 로그인) 또는 API(데모의 Cloudflare 설정) ──
def codex_image(prompt, run=subprocess.run):
    """Codex CLI 의 이미지 생성 도구로 그림 한 장을 만들어 base64 로 돌려준다."""
    root = ROOT / "작업공간" / "_codex_img"
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as work:
        args = ["codex", "exec", "-s", "workspace-write", "--skip-git-repo-check", "-C", work]
        if os.environ.get("CODEX_IMAGE_MODEL"):
            args += ["-m", os.environ["CODEX_IMAGE_MODEL"]]
        task = ("Use your built-in image generation tool to create exactly one image and save it as out.png in the "
                "current directory. Do not draw it with code. Do nothing else, then reply DONE.\nImage prompt: " + prompt)
        try:
            done = run(args + [task], capture_output=True, text=True, timeout=300, cwd=work, stdin=subprocess.DEVNULL)
        except (subprocess.TimeoutExpired, OSError) as e:
            err = goods.GoodsError("GPT 구독으로 시안 이미지를 만들지 못했습니다. 잠시 후 다시 시도해 주세요.")
            err.detail = "codex %s" % type(e).__name__
            raise err
        images = sorted((p for p in Path(work).rglob("*") if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp")),
                        key=lambda p: p.stat().st_mtime)
        if not images:
            err = goods.GoodsError("GPT 구독으로 시안 이미지를 만들지 못했습니다. Codex CLI 로그인 · 버전 · 이용 한도를 확인해 주세요.")
            err.detail = "codex 이미지 없음: " + (done.stdout + done.stderr)[-300:]
            raise err
        return base64.b64encode(images[-1].read_bytes()).decode()


def connect_images():
    api_image = goods.generate_image
    goods.generate_image = lambda prompt: codex_image(prompt) if mode_status()["image_mode"] == "subscription" else api_image(prompt)
    goods.configured = lambda: image_options()[mode_status()["image_mode"]]["available"]


def current_model():
    chosen = model_options()[mode_status()["mode"]]
    return get_model({**os.environ, "AGENT_PROVIDER": chosen["provider"], "AGENT_MODEL": chosen["model"]})


# ── 산출물 사본을 DB에 두기 ─────────────────────────────────────────
# 순환형 기획의 상태 · 산출물은 디스크(작업공간/)에 쓴다. 배포 서버는 재시작하면 디스크가 지워지므로
# 쓸 때마다 DB(로컬은 SQLite, 배포는 Supabase)에 사본을 두고, 서버가 켜질 때 디스크로 되살린다.
def connect_storage():
    """DB 사본을 디스크로 되살리고, 이후의 쓰기를 DB에 따라 쓰게 한다. 되살린 파일 수를 돌려준다."""
    with base.STORE.db() as db:                              # Supabase 에서는 배포/supabase_pipeline_files.sql 로 미리 만든다
        db.execute("CREATE TABLE IF NOT EXISTS pipeline_files(path TEXT PRIMARY KEY,content TEXT NOT NULL,updated_at INTEGER NOT NULL)")
    with base.STORE.db() as db:
        saved = {r["path"]: r["content"] for r in db.execute("SELECT path,content FROM pipeline_files").fetchall()}
    SERVICE.ws.restore(saved)

    def mirror(path, content):
        with base.STORE.db() as db:
            db.execute("INSERT INTO pipeline_files(path,content,updated_at) VALUES(?,?,?) "
                       "ON CONFLICT(path) DO UPDATE SET content=excluded.content,updated_at=excluded.updated_at",
                       (path, content, int(time.time())))
    SERVICE.ws.on_write = mirror
    return len(saved)


# ── 화면 이름 정리 (흐름은 그대로) ──────────────────────────────────
# 04 는 AI 가 만든 것을 훑어보는 화면, 06 은 제출할 문서로 고치는 화면이다. 이름이 비슷해 헷갈려서 바꿔 부른다.
RENAMES = [
    ("기획 결과물", "\x00"),                                 # '기획 결과물' 은 그대로 둔다
    ("'04','기획 결과 생성'", "'04','AI 초안 확인'"),
    ("04. 기획 결과", "04. AI 초안 확인"),
    ("기획 결과를", "AI 초안을"),
    ("기획 결과", "AI 초안"),
    ("\x00", "기획 결과물"),
    ("'06. 기획안 작성", "'06. 기획안 편집·완성"),
    ("'06','기획안 작성'", "'06','기획안 편집·완성'"),
    ("p('8개 항목의 고정 양식 · 내용은 언제든 수정할 수 있습니다.','hint')",
     "p('8개 항목의 고정 양식 · 내용은 언제든 수정할 수 있습니다. 「11. 굿즈 운영 계획」은 다음 단계(05. 굿즈 시안)에서 "
     "시안을 고르면 채워집니다.','hint')"),
]


def rename(text):
    for old, new in RENAMES:
        text = text.replace(old, new)
    return text


# 데모 서버가 만드는 안내 문장 속 옛 이름. 담당자가 쓴 글은 건드리지 않도록 정해진 문장만 바꾼다.
SERVER_RENAMES = [
    ("06. 기획안 작성", "06. 기획안 편집·완성"),
    ("06 기획안 작성", "06 기획안 편집·완성"),
    ("선택한 시안 없음", "선택한 시안 없음 (05. 굿즈 시안에서 고르면 채워짐)"),
]


def _deep(value, pairs):
    if isinstance(value, str):
        for old, new in pairs:
            value = value.replace(old, new)
        return value
    if isinstance(value, list):
        return [_deep(v, pairs) for v in value]
    if isinstance(value, dict):
        return {k: _deep(v, pairs) for k, v in value.items()}
    return value


def connect_names():
    import goods_doc_v06
    import plan_form_v06
    import plan_schema_v06
    plan_form_v06.NO_NARR = _deep(plan_form_v06.NO_NARR, SERVER_RENAMES)
    report, parts, summary = base.review_report, goods_doc_v06.goods_part_blocks, plan_schema_v06.summary_model

    def review_report(*a, **k):                              # 최종 검토의 막는 사유 문장
        out = report(*a, **k)
        out["blockers"] = _deep(out["blockers"], SERVER_RENAMES[:2])
        return out

    def goods_part_blocks(designs, *a, **k):                 # 문서 11장: 시안을 안 골랐을 때만
        out = parts(designs, *a, **k)
        return out if designs else _deep(out, SERVER_RENAMES[2:])

    def summary_model(fields, goods):                        # 요약본 굿즈 표: 시안을 안 골랐을 때만
        out = summary(fields, goods)
        return out if goods else _deep(out, SERVER_RENAMES[2:])
    base.review_report, goods_doc_v06.goods_part_blocks, plan_schema_v06.summary_model = review_report, goods_part_blocks, summary_model


class Handler(base.Handler):
    server_version = "Daesatu/7"

    def _member(self):
        session, u = self.identity()
        base.STORE.require_access(u)
        return u

    def get(self):
        parts = urlsplit(self.path)
        p, q = unquote(parts.path), {k: v[0] for k, v in parse_qs(parts.query).items()}
        if p == PAGE:
            raw = (HERE / "pipeline_v07.html").read_bytes()
            self.headers_base(200, "text/html; charset=utf-8", len(raw))
            return self.wfile.write(raw)
        if p in ("/app_v06.js", "/journey_v06.js", "/model_toggle_v07.js"):
            raw = b""
            if p != "/model_toggle_v07.js":                  # 데모 화면 글자는 이름만 바꿔서 보낸다
                raw = rename((DEMO / p[1:]).read_text(encoding="utf-8")).encode("utf-8")
            if p != "/journey_v06.js":                       # 데모 화면에도 토글이 뜨도록 뒤에 붙인다
                raw += b"\n" + (HERE / "model_toggle_v07.js").read_bytes()
            self.headers_base(200, "text/javascript; charset=utf-8", len(raw))
            return self.wfile.write(raw)
        if p == "/api/model-mode":
            return self.output(mode_status())
        if not p.startswith("/api/pipeline"):
            return super().get()
        self._member()
        try:
            if p == "/api/pipeline":
                return self.output(SERVICE.status(q.get("year")))
            if p == "/api/pipeline/files":
                return self.output({"files": SERVICE.files(q.get("year"))})
            if p == "/api/pipeline/file":
                return self.output({"path": q.get("path", ""), "text": SERVICE.read(q.get("year"), q.get("path", ""))})
        except NotAllowed as e:
            raise base.Error(str(e), 409)
        raise base.Error("요청한 기능을 찾지 못했습니다.", 404)

    def post(self, p, b, u):
        LOCAL.user, LOCAL.partial = u or {}, None
        if not (p.startswith("/api/pipeline/") or p in ("/api/ask", "/api/model-mode")):
            return super().post(p, b, u)
        base.STORE.require_access(u)
        if p == "/api/model-mode":
            key, options = ("image", image_options()) if "image_mode" in b else ("mode", model_options())
            choice = b.get("image_mode" if key == "image" else "mode")
            option = options.get(choice)
            if not option or not option["available"]:
                raise base.Error("이 서버에서는 그 방식을 쓸 수 없습니다.", 400)
            MODE[key] = choice
            base.STORE.event(u["id"], "model_mode", detail="%s=%s" % (key, choice))
            return self.output(mode_status())
        year, note = b.get("year"), str(b.get("note", ""))[:500]
        try:
            if p == "/api/ask":
                base.STORE.limit("ai:" + str(u["id"]), 30, 3600)
                return self.output(SERVICE.ask(b.get("question", "")))
            if p == "/api/pipeline/start":
                inputs = b.get("inputs") if isinstance(b.get("inputs"), dict) else {}
                return self.output(SERVICE.start(year, inputs))
            if p == "/api/pipeline/advance":
                base.STORE.limit("ai:" + str(u["id"]), 30, 3600)
                return self.output(SERVICE.advance(year), 202)
            if p in ("/api/pipeline/approve", "/api/pipeline/override"):
                action = p.rsplit("/", 1)[1]
                result = getattr(SERVICE, action)(year, u["name"], note)      # 결정자 = 로그인한 사람
                base.STORE.event(u["id"], "pipeline_" + action, detail="%s %s" % (year, result["recorded"]))
                return self.output(result)
        except NotAllowed as e:
            raise base.Error(str(e), 409)
        raise base.Error("요청한 기능을 찾을 수 없습니다.", 404)


# ── 데모_v06 채팅창 · 기획안 작성을 새 에이전트에 연결 ─────────────────
# 데모 서버는 ai_modules() 가 주는 orch · planner 와 guided_agent_v06 의 두 함수로 모델을 부른다.
# 그 네 군데만 바꿔 끼워 Gemini SDK · Supabase 없이 agent_core 가 답하게 한다. 데모 파일은 고치지 않는다.
# 조건 병합 · 양식 정리 · 다음 행동 안내 같은 나머지 흐름은 데모 코드(run_guided)를 그대로 쓴다.
def _form_keys():
    """양식 키 목록은 데모의 plan_agent.py 에 있다. 그 파일은 Gemini SDK 를 불러오므로 글로 읽어 KEYS 만 꺼낸다."""
    tree = ast.parse((DEMO / "ai_v06" / "plan_agent.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "KEYS":
            return ast.literal_eval(node.value)
    raise RuntimeError("plan_agent.py 에서 KEYS 를 찾지 못했습니다.")


class _Orch:
    def handle_message(self, content):                      # 기획 모드가 아닌 단순 질문
        return SERVICE.chat(content)


class _Planner:
    def write_plan(self, transcript, selections=""):
        lines = ["%s: %s" % ("담당자" if m.get("role") == "user" else "대키미", str(m.get("text", ""))[:600])
                 for m in transcript[-40:] if str(m.get("text", "")).strip()]
        task = ("## 대화 기록\n" + "\n".join(lines) + "\n\n## 담당자가 고른 선택\n" + selections +
                "\n\n## 채울 JSON 키와 뜻\n" + json.dumps(_form_keys(), ensure_ascii=False, indent=1) +
                "\n\n위 내용으로 기획안 JSON 을 작성한다.")
        return SERVICE.json_task("form-writer", task)


LOCAL = threading.local()       # 요청 하나를 처리하는 동안: 로그인한 사람, 부분 요청 여부


def _brief(orch, w, question, file_context):
    task = ("기존 조건: " + json.dumps(w["conditions"], ensure_ascii=False) +
            "\n이전 대화: " + json.dumps(w["messages"][-12:], ensure_ascii=False)[:20000] +
            "\n첨부 참고: " + file_context[:60000] + "\n최신 요청: " + question)
    data = SERVICE.json_task("chat-brief", task)
    if data.get("intent") not in ("plan", "question", "partial") or not isinstance(data.get("conditions"), dict):
        raise ValueError("invalid brief")
    # 부분 요청은 데모 흐름에서는 '질문'처럼 다루고(양식을 다시 채우지 않는다), 답을 만드는 자리에서 배정한다
    LOCAL.partial = (question, w["conditions"].get("year")) if data["intent"] == "partial" else None
    if LOCAL.partial:
        return {"intent": "question", "conditions": {}}
    return {"intent": data["intent"], "conditions": {k: v[:200] for k, v in data["conditions"].items()
                                                     if k in guided.KEYS and isinstance(v, str) and v.strip()}}


def _research(orch, content, has_files=False):
    partial, LOCAL.partial = getattr(LOCAL, "partial", None), None
    if not partial:
        return SERVICE.chat(content, "planner")
    request, year = partial
    try:
        r = SERVICE.partial(year, request, getattr(LOCAL, "user", {}).get("name", ""))
    except NotAllowed as e:
        return {"reply": "부분 요청을 접수하지 못했습니다: %s" % e, "steps": []}
    if r["kind"] == "ask":
        return {"reply": "어느 파트 일인지 정하지 못해 맡기지 않았습니다.\n\n" + r["question"], "steps": []}
    if r["kind"] == "decision":
        reply = ("결정을 기록했습니다: **%s** %s — %s (결정자: 로그인한 이름, %d년 00_결정기록)\n\n" % (
                     r["number"], r["item"], r["content"], r["year"]) +
                 ("다시 봐야 할 파일 맨 위에 ⚠ 갱신 경고를 달았습니다:\n" + "\n".join("- " + f.split("/", 3)[-1] for f in r["warned"])
                  if r["warned"] else "⚠ 를 단 파일은 없습니다.") +
                 "\n\n본문은 고치지 않았습니다. 고치려면 해당 부분을 다시 해 달라고 요청해 주세요.")
        return {"reply": reply, "steps": [{"agent": "router", "instruction": "결정 기록", "searches": [r["number"]]}]}
    reply = ("부분 요청 **%s** 을 접수해 실행을 시작했습니다 (%d년).\n\n- 요청: %s\n- 맡긴 에이전트: %s\n- 검증: %s\n\n"
             "작업 → 검증 → 필요하면 재작업(최대 2회) 순서로 뒤에서 진행합니다. 몇 분 걸립니다. "
             "진행과 결과는 순환형 기획 화면(%s)의 「부분 요청」에서 볼 수 있고, 끝난 뒤 이 채팅에서 \"%s 결과 알려줘\"라고 물어도 됩니다. "
             "이 결과로 다시 봐야 할 파일에는 ⚠ 갱신 경고가 붙습니다." % (
                 r["id"], r["year"], r["summary"], " → ".join(r["who"]), ", ".join(r["verify"]), PAGE, r["id"]))
    return {"reply": reply, "steps": [{"agent": "router", "instruction": "배정", "searches": r["who"] + r["verify"]}]}


def connect_chat():
    base.ai_modules = lambda: (_Orch(), _Planner(), None)
    base.answer_with_files = lambda orch, content: orch.handle_message(content)
    guided.extract_brief, guided.research_answer = _brief, _research
    run_guided = guided.run_guided

    def renamed(*args):                                      # 채팅의 '다음 행동' 안내도 같은 이름으로
        out = run_guided(*args)
        for holder in (out["next_action"], out["workspace"]["agent"]["next"]):
            holder["label"], holder["description"] = rename(holder["label"]), rename(holder["description"])
        return out
    base.run_guided = renamed


def main():
    global SERVICE
    load_env()
    SERVICE = Service(model_factory=current_model)
    connect_chat()
    connect_images()
    connect_names()
    base.Handler = Handler          # 데모 서버의 main 이 이 Handler 로 서버를 띄운다
    if "--port" not in sys.argv and not os.getenv("PORT"):
        sys.argv += ["--port", "8003"]
    print("순환형 기획 화면: " + PAGE, flush=True)
    serve = base.ThreadingHTTPServer.serve_forever

    def serve_after_restore(server, *a, **k):                # 데모 main 이 저장소(STORE)를 연 뒤, 요청을 받기 직전
        restored = connect_storage()
        resumed = SERVICE.resume_interrupted()
        print("산출물 사본 %d개 되살림%s" % (restored, " · 이어서 진행: %s" % resumed if resumed else ""), flush=True)
        return serve(server, *a, **k)
    base.ThreadingHTTPServer.serve_forever = serve_after_restore
    base.main()


if __name__ == "__main__":
    main()
