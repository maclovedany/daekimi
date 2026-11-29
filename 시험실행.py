"""시험 실행: 한 연도를 처음부터 끝까지 돌린다. 게이트와 막힘을 '시험 실행(자동)' 이름으로 넘긴다.

실제 운영에서는 쓰지 않는다. 게이트 승인과 상한 초과 결정은 담당자가 해야 한다.
사용: python3 시험실행.py <연도> [키=값 ...]
"""
import datetime
import sys
import time

from agent_core.models import get_model
from agent_core.pipeline import Pipeline
from agent_core.runtime import build, load_env

WHO = "시험 실행(자동)"
NOTE = "끝까지 도는지 확인하는 시험. 실제 담당자 결정이 아님"


def log(msg):
    print("%s %s" % (datetime.datetime.now().strftime("%H:%M:%S"), msg), flush=True)


def main(year, inputs):
    load_env()
    ws, agents, facts = build()
    p = Pipeline(year, get_model(), ws, agents, facts, log=log)
    if not p.state:
        p.start(inputs)
    elif inputs:
        p.set_inputs(**inputs)
    failures = 0
    while True:
        try:
            status = p.advance()
        except RuntimeError as e:          # 모델 호출 실패 등. 끝난 일은 저장돼 있으니 이어서 다시 한다
            failures += 1
            log("오류 (%d번째): %s" % (failures, e))
            if failures >= 5:
                return 1
            time.sleep(30)
            continue
        if status == "waiting_approval":
            log("게이트 %s 시험 승인: %s" % (p.current()["id"], p.approve(WHO, NOTE)))
        elif status == "blocked":
            sid = p.current()["id"]
            log("%s 재작업 상한 초과 → 시험 진행: %s" % (sid, p.override(WHO, NOTE)))
        else:
            log("끝: " + status)
            return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], dict(a.split("=", 1) for a in sys.argv[2:])))
