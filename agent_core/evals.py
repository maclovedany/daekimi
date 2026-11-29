"""평가 세트 실행. 답이 정해진 질문을 answerer 에이전트에게 묻고 채점한다.

질문 파일(평가/질문.json)의 항목:
  {"q": 질문, "expect": [문구 또는 [문구, 문구…]], "source": 근거 파일, "evidence": 근거 파일에 있는 문구}
expect 의 문구는 모두 답에 있어야 하고, 목록으로 묶인 것은 그중 하나만 있으면 된다.
"""
import datetime
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor

from .agents import run_agent

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
QUESTIONS = os.path.join(HERE, "평가", "질문.json")


def load(path=QUESTIONS):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _norm(s):
    return re.sub(r"[\s,*`]", "", s).lower().replace("x", "×")


def grade(item, reply):
    """빠진 기대 문구 목록. 비어 있으면 정답."""
    text = _norm(reply)
    missing = []
    for want in item["expect"]:
        options = want if isinstance(want, list) else [want]
        if not any(_norm(o) in text for o in options):
            missing.append(" / ".join(options))
    return missing


def run(agent, model, ws, limit=0, log=print, questions=None):
    items = (questions or load())[:limit or None]

    def one(item):
        try:
            result = run_agent(agent, item["q"], model, ws, max_steps=20)
            reply, steps = result["reply"], len(result["steps"])
        except Exception as e:
            reply, steps = "오류: %s" % e, 0
        missing = grade(item, reply)
        log("%s %s" % ("O" if not missing else "X", item["q"]))
        return {"q": item["q"], "passed": not missing, "missing": missing, "steps": steps, "reply": reply}

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(one, items))
    report = {"at": datetime.datetime.now().isoformat(timespec="seconds"), "model": getattr(model, "model", ""),
              "total": len(results), "passed": sum(r["passed"] for r in results), "results": results}
    out = os.path.join(ws.out_root, "평가")
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "결과.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    return report
