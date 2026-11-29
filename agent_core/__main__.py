"""명령줄 실행. 시스템_수정본/ 폴더에서:

  python3 -m agent_core start 2027 [키=값 ...]     연도 시작 (담당자 입력값)
  python3 -m agent_core advance 2027               게이트 · 막힘까지 진행
  python3 -m agent_core approve 2027 --by 이름 [--note 메모]    게이트 승인
  python3 -m agent_core override 2027 --by 이름 [--note 메모]   재작업 상한 초과 단계를 담당자 결정으로 넘김
  python3 -m agent_core input 2027 키=값 ...       입력값 추가 (예: 운영결과=<파일 경로>)
  python3 -m agent_core status 2027                진행상태 보기
  python3 -m agent_core check 2027                 산출물 코드 검증
  python3 -m agent_core ask "질문"                 지침 질문에 답하기
  python3 -m agent_core agent <이름> "<할 일>"     에이전트 하나 실행
  python3 -m agent_core eval [--limit N]           평가 세트 실행
"""
import argparse
import datetime
import sys

from . import checks, evals
from .agents import run_agent
from .models import get_model
from .pipeline import NotAllowed, Pipeline
from .runtime import build, load_env


def log(msg):
    print("%s %s" % (datetime.datetime.now().strftime("%H:%M:%S"), msg), flush=True)


def pairs(items):
    return dict(i.split("=", 1) for i in items)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="agent_core", description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("command", choices=["start", "advance", "approve", "override", "input", "status", "check",
                                        "ask", "agent", "eval"])
    ap.add_argument("args", nargs="*")
    ap.add_argument("--by", default="")
    ap.add_argument("--note", default="")
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args(argv)
    load_env()
    ws, agents, facts = build()
    needs_model = a.command in ("advance", "ask", "agent", "eval")
    model = get_model() if needs_model else None

    if a.command == "ask":
        print(run_agent(agents["answerer"], a.args[0], model, ws)["reply"])
        return 0
    if a.command == "agent":
        result = run_agent(agents[a.args[0]], a.args[1], model, ws)
        for s in result["steps"]:
            print("[도구] %s %s" % (s["tool"], s["args"]))
        print("\n== 답 ==\n" + result["reply"])
        return 0 if result["finished"] else 1
    if a.command == "eval":
        report = evals.run(agents["answerer"], model, ws, limit=a.limit, log=log)
        print("\n정답 %d / %d" % (report["passed"], report["total"]))
        return 0 if report["passed"] == report["total"] else 1

    p = Pipeline(a.args[0], model, ws, agents, facts, log=log)
    if not p.state and a.command != "start":
        print("아직 시작하지 않은 연도입니다. 먼저: python3 -m agent_core start %s" % a.args[0])
        return 2
    try:
        if a.command == "start":
            p.start(pairs(a.args[1:]))
        elif a.command == "input":
            p.set_inputs(**pairs(a.args[1:]))
        elif a.command == "advance":
            log("상태: " + p.advance())
        elif a.command == "approve":
            log("승인 기록: " + p.approve(a.by, a.note))
        elif a.command == "override":
            log("결정 기록: " + p.override(a.by, a.note))
        elif a.command == "check":
            files = sorted({f for st in p.state["stages"].values() for f in st["files"]})
            issues = checks.check_files(ws, files, facts)
            for i in issues:
                print("[%s] %s — %s" % (i["severity"], i["file"], i["problem"]))
            print("파일 %d개, 문제 %d건" % (len(files), len(issues)))
            return 0
    except NotAllowed as e:
        print("할 수 없습니다: %s" % e)
        return 2
    print(p.render())
    return 0


if __name__ == "__main__":
    sys.exit(main())
