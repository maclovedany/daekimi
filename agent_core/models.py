"""모델 연결부. 모델 호출은 이 파일에만 있다.

공통 메시지 형식:
  {"role": "user", "text": str}
  {"role": "assistant", "text": str, "tool_calls": [{"id", "name", "args"}], "raw": 회사별 원본}
  {"role": "tool", "results": [{"id", "name", "content"}]}
도구 명세: {"name", "description", "parameters": JSON Schema}
모델 객체는 complete(system, messages, tools) -> assistant 메시지 하나를 돌려준다.
"""
import json
import os
import subprocess
import time
import urllib.error
import urllib.request

RETRY_STATUS = (429, 500, 502, 503, 504)


def _post(url, headers, body, timeout=300, tries=6, sleep=time.sleep):
    """POST 하고 JSON을 돌려준다. 요청 한도 초과·서버 오류는 간격을 늘려 가며 다시 시도한다."""
    data = json.dumps(body).encode("utf-8")
    for attempt in range(tries):
        req = urllib.request.Request(
            url, data=data, headers={"Content-Type": "application/json", **headers}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as res:
                return json.loads(res.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:500]
            if e.code not in RETRY_STATUS or attempt == tries - 1:
                raise RuntimeError("모델 호출 실패 (HTTP %d): %s" % (e.code, detail)) from None
        except OSError as e:      # 연결 끊김 · 시간 초과 · 주소 찾기 실패 (URLError, ConnectionResetError, TimeoutError 모두 OSError)
            if attempt == tries - 1:
                raise RuntimeError("모델 호출 실패: %s" % e) from None
        sleep(min(60, 5 * 2 ** attempt))


# ---- Gemini ----

def to_gemini(system, messages, tools):
    contents = []
    for m in messages:
        if m["role"] == "user":
            contents.append({"role": "user", "parts": [{"text": m["text"]}]})
        elif m["role"] == "assistant":
            # 모델이 준 원본을 그대로 돌려보낸다 (도구 호출에 딸린 서명 등을 잃지 않으려고)
            contents.append(m.get("raw") or {"role": "model", "parts": [{"text": m["text"]}]})
        else:
            contents.append({"role": "user", "parts": [
                {"functionResponse": {"name": r["name"], "response": {"result": r["content"]}}}
                for r in m["results"]]})
    body = {"systemInstruction": {"parts": [{"text": system}]}, "contents": contents,
            "generationConfig": {"temperature": 0}}
    if tools:
        body["tools"] = [{"functionDeclarations": tools}]
    return body


def from_gemini(data):
    candidates = data.get("candidates") or []
    if not candidates:
        raise RuntimeError("모델이 답을 주지 않았습니다: %s" % json.dumps(data, ensure_ascii=False)[:500])
    content = candidates[0].get("content") or {"role": "model", "parts": []}
    parts = content.get("parts") or []
    text = "".join(p["text"] for p in parts if "text" in p and not p.get("thought"))
    calls = [{"id": "call%d" % i, "name": p["functionCall"]["name"], "args": p["functionCall"].get("args") or {}}
             for i, p in enumerate(parts) if "functionCall" in p]
    return {"role": "assistant", "text": text, "tool_calls": calls, "raw": content}


class GeminiModel:
    def __init__(self, api_key, model):
        self.api_key, self.model = api_key, model

    def complete(self, system, messages, tools):
        url = "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent" % self.model
        return from_gemini(_post(url, {"x-goog-api-key": self.api_key}, to_gemini(system, messages, tools)))


# ---- OpenAI 호환 (같은 방식을 쓰는 다른 회사·자체 서버 모델 포함) ----

def to_openai(model, system, messages, tools):
    out = [{"role": "system", "content": system}]
    for m in messages:
        if m["role"] == "user":
            out.append({"role": "user", "content": m["text"]})
        elif m["role"] == "assistant":
            a = {"role": "assistant", "content": m["text"] or None}
            if m.get("tool_calls"):
                a["tool_calls"] = [{"id": c["id"], "type": "function", "function": {
                    "name": c["name"], "arguments": json.dumps(c["args"], ensure_ascii=False)}}
                    for c in m["tool_calls"]]
            out.append(a)
        else:
            out += [{"role": "tool", "tool_call_id": r["id"], "content": r["content"]} for r in m["results"]]
    body = {"model": model, "messages": out, "temperature": 0}
    if tools:
        body["tools"] = [{"type": "function", "function": t} for t in tools]
    return body


def from_openai(data):
    msg = data["choices"][0]["message"]
    calls = [{"id": c["id"], "name": c["function"]["name"],
              "args": json.loads(c["function"].get("arguments") or "{}")}
             for c in msg.get("tool_calls") or []]
    return {"role": "assistant", "text": msg.get("content") or "", "tool_calls": calls}


class OpenAICompatModel:
    def __init__(self, api_key, model, base_url="https://api.openai.com/v1"):
        self.api_key, self.model, self.base_url = api_key, model, base_url.rstrip("/")

    def complete(self, system, messages, tools):
        data = _post(self.base_url + "/chat/completions", {"Authorization": "Bearer " + self.api_key},
                     to_openai(self.model, system, messages, tools))
        return from_openai(data)


# ---- Claude CLI (로컬 시험용: API 키 대신 이 컴퓨터의 Claude 구독 로그인을 쓴다) ----
# `claude -p` 를 글만 주고받는 모델로 부른다. Claude Code 의 내장 도구 · 설정 · MCP 는 모두 끈다.
# 도구 호출은 정해진 JSON 모양으로 받아 우리 반복 실행(loop.py)이 그대로 처리한다.

CLI_SCHEMA = {"type": "object", "required": ["text", "tool_calls"], "properties": {
    "text": {"type": "string"},
    "tool_calls": {"type": "array", "items": {"type": "object", "required": ["name", "args"], "properties": {
        "name": {"type": "string"}, "args": {"type": "object"}}}}}}
CLI_PROTOCOL = """

## 도구 쓰는 법 (실행 환경 안내)
답은 항상 {"text": 문자열, "tool_calls": [{"name": 도구 이름, "args": {인자}}]} 모양이다.
- 도구가 필요하면 tool_calls 에 적고 text 는 비운다. 한 번에 여러 개를 불러도 된다. 결과는 다음 메시지로 온다.
- 일이 끝났으면 tool_calls 를 빈 배열로 두고 text 에 최종 답을 적는다.
- 아래 목록에 없는 도구는 없다.
쓸 수 있는 도구:
"""


def cli_text(messages):
    """새로 보낼 메시지들을 글 하나로 만든다."""
    out = []
    for m in messages:
        if m["role"] == "user":
            out.append(m["text"])
        elif m["role"] == "assistant":
            out.append("[앞선 내 답] " + json.dumps({"text": m["text"], "tool_calls": [
                {"name": c["name"], "args": c["args"]} for c in m.get("tool_calls") or []]}, ensure_ascii=False))
        else:
            out += ["[도구 결과: %s]\n%s" % (r["name"], r["content"]) for r in m["results"]]
    return "\n\n".join(out)


class ClaudeCLIModel:
    def __init__(self, model, workdir, command="claude", run=subprocess.run, sleep=time.sleep):
        self.model, self.workdir, self.command, self._run, self._sleep = model, workdir, command, run, sleep
        os.makedirs(workdir, exist_ok=True)

    def complete(self, system, messages, tools):
        # 같은 대화의 다음 차례면 CLI 세션을 이어서 새 메시지만 보낸다 (앞부분을 매번 다시 보내지 않는다).
        last = max((i for i, m in enumerate(messages) if (m.get("raw") or {}).get("claude_session")), default=None)
        session = messages[last]["raw"]["claude_session"] if last is not None else None
        prompt = cli_text(messages if session is None else messages[last + 1:])
        args = [self.command, "-p", "--tools", "", "--strict-mcp-config", "--setting-sources", "",
                "--disable-slash-commands", "--output-format", "json", "--json-schema", json.dumps(CLI_SCHEMA),
                "--model", self.model]
        if session:
            args += ["--resume", session]
        else:
            args += ["--system-prompt", system + CLI_PROTOCOL + json.dumps(tools or [], ensure_ascii=False, indent=1)]
        env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "CLAUDECODE")}  # 구독 로그인만 쓴다
        for attempt in range(3):
            try:
                done = self._run(args, input=prompt, capture_output=True, text=True, timeout=900, cwd=self.workdir, env=env)
                data = json.loads(done.stdout)
                out = data.get("structured_output")
                if not data.get("is_error") and isinstance(out, dict):
                    calls = [{"id": "call%d" % i, "name": c["name"], "args": c.get("args") or {}}
                             for i, c in enumerate(out.get("tool_calls") or [])]
                    return {"role": "assistant", "text": out.get("text") or "", "tool_calls": calls,
                            "raw": {"claude_session": data["session_id"]}}
                error = str(data.get("result"))[:500]
            except (subprocess.TimeoutExpired, ValueError, OSError) as e:
                error = "%s: %s" % (type(e).__name__, str(e)[:300])
            if attempt < 2:
                self._sleep(10 * (attempt + 1))
        raise RuntimeError("Claude CLI 호출 실패: %s" % error)


def get_model(env=None):
    """환경변수로 모델을 고른다. AGENT_PROVIDER=gemini|openai|claude_cli, AGENT_MODEL=<모델 이름>."""
    env = os.environ if env is None else env
    provider, model = env.get("AGENT_PROVIDER", ""), env.get("AGENT_MODEL", "")
    if not model:
        raise RuntimeError("AGENT_MODEL 환경변수에 모델 이름을 넣어 주세요.")
    if provider == "gemini":
        return GeminiModel(env["GEMINI_API_KEY"], model)
    if provider == "openai":
        return OpenAICompatModel(env["OPENAI_API_KEY"], model,
                                 env.get("OPENAI_BASE_URL", "https://api.openai.com/v1"))
    if provider == "claude_cli":
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        return ClaudeCLIModel(model, os.path.join(here, "작업공간", "_claude_cli"))
    raise RuntimeError("AGENT_PROVIDER는 gemini, openai, claude_cli 중 하나여야 합니다. 지금 값: %r" % provider)
