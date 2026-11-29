"""md 에이전트 정의(.claude/agents/*.md)를 읽어 우리 실행 기반에서 돌린다."""
import os

from . import loop
from .tools import SPECS, nfc

# md 정의에 적힌 Claude Code 도구 이름 → 우리 도구
TOOL_MAP = {
    "Read": ["read_file"], "Glob": ["find_files"], "Grep": ["search_text"],
    "Write": ["write_file"], "Edit": ["edit_file"],
    "Bash": ["calculate", "today"],       # 임의 명령 실행은 허용하지 않는다
    "WebSearch": [], "WebFetch": [],      # 아직 없음
}

ADAPTER = """

---
## 실행 환경 안내 (이 안내가 위 지침의 도구 이름보다 우선한다)
- 쓸 수 있는 도구: {tools}
- 지침의 Read는 read_file, Glob은 find_files, Grep은 search_text, Write는 write_file, Edit는 edit_file이다.
- Bash는 없다. 합계 계산은 calculate, 날짜·요일·D-day는 today를 쓴다.
- 경로는 모두 `순환형축제에이전트/` 폴더 기준 상대경로로 쓴다 (예: `지침/반환형식.md`, `../세부지침안/…`).
- 쓰기는 `../대사투/` 아래에만 된다.{missing}
- 담당자에게 직접 묻지 않는다. 일이 끝나면 `지침/반환형식.md` 형식으로 답한다.
"""


def parse(text):
    """머리말(--- 사이의 key: value)과 본문을 나눈다."""
    lines = text.split("\n")
    if lines[0].strip() != "---":
        raise ValueError("머리말이 없습니다.")
    end = lines.index("---", 1)
    meta = dict(l.split(":", 1) for l in lines[1:end] if ":" in l)
    meta = {k.strip(): v.strip() for k, v in meta.items()}
    return meta, "\n".join(lines[end + 1:]).strip()


def load_agents(agents_dir):
    """{이름: {"name", "description", "tools": 우리 도구 이름들, "missing": 대응 없는 원래 도구, "prompt"}}"""
    agents = {}
    for fn in sorted(os.listdir(agents_dir)):
        if not fn.endswith(".md"):
            continue
        with open(os.path.join(agents_dir, fn), encoding="utf-8") as f:
            meta, body = parse(f.read())
        original = [t.strip() for t in meta.get("tools", "").split(",") if t.strip()]
        unknown = [t for t in original if t not in TOOL_MAP]
        if unknown:
            raise ValueError("%s: 대응표에 없는 도구 %s" % (fn, unknown))
        tools = [name for t in original for name in TOOL_MAP[t]]
        agents[nfc(meta["name"])] = {
            "name": nfc(meta["name"]), "description": meta.get("description", ""),
            "tools": tools, "missing": [t for t in original if not TOOL_MAP[t]], "prompt": body}
    return agents


def system_prompt(agent):
    missing = ""
    if agent["missing"]:
        missing = "\n- %s은(는) 이 환경에 없다. 웹 조사가 필요하면 하지 말고 '질문'에 적어 돌려준다." % ", ".join(agent["missing"])
    return agent["prompt"] + ADAPTER.format(tools=", ".join(agent["tools"]), missing=missing)


def run_agent(agent, task, model, workspace, max_steps=30):
    funcs = workspace.funcs()
    return loop.run(model, system_prompt(agent), task,
                    [SPECS[t] for t in agent["tools"]], {t: funcs[t] for t in agent["tools"]}, max_steps)
