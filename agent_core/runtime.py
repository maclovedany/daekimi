"""실행에 필요한 것들을 한 번에 준비한다 (경로, 에이전트 정의, 확정값, 작업공간)."""
import os

from . import checks, index
from .agents import load_agents
from .tools import Workspace

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # 시스템_수정본/
REPO = os.path.dirname(HERE)
AGENT_DIR = os.path.join(REPO, "순환형축제에이전트")
DEFS = os.path.join(HERE, "정의")


def read_env(path):
    """KEY=값 줄을 dict 로 읽는다. 파일이 없으면 빈 dict."""
    out = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    key, value = line.split("=", 1)
                    out[key.strip()] = value.strip().strip("\"'")
    return out


def load_env(path=None):
    """.env.local → .env 순서로 환경변수에 올린다. 먼저 정해진 값은 바꾸지 않는다.
    (.env.local 은 이 컴퓨터에서만 쓰는 설정. 예: 로컬 시험은 Claude 구독으로)"""
    for path in ([path] if path else [os.path.join(HERE, ".env.local"), os.path.join(HERE, ".env")]):
        for key, value in read_env(path).items():
            os.environ.setdefault(key, value)


def build(out_root=None):
    """(작업공간, 에이전트 정의, 확정값). 버전 색인을 폴더에서 새로 만들어 덮어쓰기 층에 둔다."""
    out_root = out_root or os.path.join(HERE, "작업공간")
    override = os.path.join(out_root, "_덮어쓰기")
    index.write(REPO, override)
    ws = Workspace(REPO, AGENT_DIR, out_root, override)
    agents = load_agents(os.path.join(AGENT_DIR, ".claude", "agents"))
    agents.update(load_agents(DEFS))                      # writer, answerer
    return ws, agents, checks.load_facts(os.path.join(DEFS, "확정값.json"))
