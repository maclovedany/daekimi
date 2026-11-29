"""웹 서버가 쓰는 창구. 오래 걸리는 진행(advance)은 뒤에서 돌리고, 화면은 상태를 물어 본다."""
import json
import threading

from .agents import run_agent
from .models import get_model
from .pipeline import NotAllowed, Pipeline
from .runtime import build
from .stages import STAGES


class Service:
    def __init__(self, out_root=None, model_factory=get_model):
        self.ws, self.agents, self.facts = build(out_root)
        self.model_factory = model_factory
        self.lock = threading.Lock()
        self.threads, self.errors, self.logs = {}, {}, {}

    def _year(self, year):
        try:
            year = int(year)
        except (TypeError, ValueError):
            raise NotAllowed("연도를 숫자로 적어 주세요.")
        if not 2000 <= year <= 2100:
            raise NotAllowed("연도가 범위를 벗어났습니다.")
        return year

    def _pipeline(self, year, with_model=False):
        year = self._year(year)
        log = self.logs.setdefault(year, [])
        return Pipeline(year, self.model_factory() if with_model else None, self.ws, self.agents, self.facts,
                        log=lambda m: log.append(m))

    def running(self, year):
        t = self.threads.get(self._year(year))
        return bool(t and t.is_alive())

    def _idle(self, year):
        if self.running(year):
            raise NotAllowed("지금 진행 중입니다. 끝난 뒤에 다시 시도해 주세요.")

    def status(self, year):
        p = self._pipeline(year)
        if not p.state:
            return {"year": p.year, "started": False}
        s, stage = p.state, p.current()
        rows = []
        for g in STAGES:
            st = s["stages"].get(g["id"], {})
            left = st.get("left") or st.get("blocked") or []
            rows.append({"id": g["id"], "title": g["title"], "gate": g["gate"], "status": st.get("status", "대기"),
                         "rework": st.get("rework", 0), "approval": st.get("approval"), "override": st.get("override"),
                         "issues": left, "files": st.get("files", [])})
        return {"year": p.year, "started": True, "status": s["status"], "running": self.running(year),
                "stage": {"id": stage["id"], "title": stage["title"], "gate": stage["gate"]} if stage else None,
                "stages": rows, "questions": s["questions"], "inputs": s["inputs"],
                "partials": [{"id": x["id"], "date": x["date"], "request": x["request"], "by": x["by"], "status": x["status"],
                              "who": [t["label"].rsplit(" (", 1)[0] for g in x["stage"]["work"] for t in g],
                              "verify": [v["label"] for v in x["stage"]["verify"][0]],
                              "rework": s["stages"].get(x["id"], {}).get("rework", 0),
                              "issues": s["stages"].get(x["id"], {}).get("blocked") or s["stages"].get(x["id"], {}).get("left") or []}
                             for x in s.get("partials", [])],
                "warnings": [{"file": w["file"], "reason": w["line"][4:]} for w in s.get("warnings", [])],
                "error": self.errors.get(p.year), "log": self.logs.get(p.year, [])[-40:]}

    def start(self, year, inputs):
        self._idle(year)
        self._pipeline(year).start({str(k)[:40]: str(v)[:500] for k, v in (inputs or {}).items()})
        return self.status(year)

    def _launch(self, p, mark, job):
        """뒤에서 일을 돌린다. 도는 동안 `_진행중` 표시를 남겨, 서버가 꺼졌다 켜지면 이어서 하게 한다."""
        self.errors.pop(p.year, None)
        marker = "../대사투/%d/_진행중" % p.year
        self.ws.write_file(marker, mark)    # "1" = 전체 진행, "R" = 부분 요청만

        def work():
            try:
                p.run_partials()            # 접수된 부분 요청이 있으면 먼저 끝낸다
                job()
            except Exception as e:          # 끝난 일은 저장돼 있다. 다시 진행하면 이어서 한다
                self.errors[p.year] = str(e)
            self.ws.write_file(marker, "0")   # 게이트 · 막힘 · 끝 · 오류로 멈췄다. 저절로 이어 하지 않는다
        t = self.threads[p.year] = threading.Thread(target=work, daemon=True)
        t.start()

    def advance(self, year):
        """뒤에서 진행을 시작한다. 게이트 · 막힘 · 끝에서 멈춘다."""
        with self.lock:
            self._idle(year)
            p = self._pipeline(year, with_model=True)
            if not p.state:
                raise NotAllowed("먼저 연도를 시작합니다.")
            if p.state["status"] != "ready":
                raise NotAllowed({"waiting_approval": "게이트 승인을 기다리고 있습니다.",
                                  "blocked": "재작업 상한을 넘어 멈췄습니다. 담당자 결정이 필요합니다.",
                                  "done": "모든 단계가 끝났습니다."}[p.state["status"]])
            self._launch(p, "1", p.advance)
        return self.status(year)

    def partial(self, year, request, by):
        """채팅으로 들어온 부분 요청. 배정 담당(router)이 고른 것을 코드가 검사한 뒤에만 실행한다.
        돌려주는 것: {"kind": "work"|"decision"|"ask", …} — 채팅 답을 만들 재료."""
        request = str(request).strip()
        route = self.json_task("router", "개최 연도(담당자 조건표 기준): %s\n담당자 요청:\n%s" % (year, request))
        kind = route.get("kind")
        if kind == "ask":
            return {"kind": "ask", "question": str(route.get("question", ""))[:500]}
        if kind not in ("work", "decision"):
            raise NotAllowed("배정 결과를 이해하지 못했습니다.")
        with self.lock:
            self._idle(route.get("year", year))
            p = self._pipeline(route.get("year", year), with_model=True)
            if not p.state:
                raise NotAllowed("%d년 순환형 기획이 아직 시작되지 않았습니다. 순환형 기획 화면에서 먼저 시작해 주세요." % p.year)
            if kind == "decision":
                number, files = p.decide(route.get("item", ""), route.get("content", ""), by,
                                         "채팅 요청: " + request[:200], route.get("affects") or [])
                return {"kind": "decision", "year": p.year, "number": number, "item": str(route.get("item", "")),
                        "content": str(route.get("content", "")), "warned": files}
            pid = p.add_partial(request, by, route.get("summary"), route.get("steps"), route.get("verify"))
            entry = p.state["partials"][-1]
            self._launch(p, "R", lambda: None)
        return {"kind": "work", "year": p.year, "id": pid, "summary": entry["summary"],
                "who": [t["label"].rsplit(" (", 1)[0] for g in entry["stage"]["work"] for t in g],
                "verify": [v["label"] for v in entry["stage"]["verify"][0]]}

    def resume_interrupted(self):
        """서버가 진행 도중 꺼졌던 연도를 찾아 이어서 진행한다. 이어 한 연도 목록을 돌려준다."""
        resumed = []
        listing = self.ws.find_files("../대사투/*/_진행중")
        for path in ([] if listing.startswith("맞는 파일이 없습니다") else listing.split("\n")):
            mark = self.ws.read_file_full(path).strip() if path.endswith("_진행중") else ""
            if mark not in ("1", "R"):
                continue
            year = int(path.split("/")[-2])
            try:
                if mark == "1":
                    self.advance(year)
                else:                           # 부분 요청만 돌던 중이었다
                    with self.lock:
                        self._idle(year)
                        self._launch(self._pipeline(year, with_model=True), "R", lambda: None)
                resumed.append(year)
            except NotAllowed:                  # 이미 게이트 · 끝 상태면 표시만 지운다
                self.ws.write_file(path, "0")
        return resumed

    def approve(self, year, by, note=""):
        self._idle(year)
        number = self._pipeline(year).approve(by, note)
        return dict(self.status(year), recorded=number)

    def override(self, year, by, note=""):
        self._idle(year)
        number = self._pipeline(year).override(by, note)
        return dict(self.status(year), recorded=number)

    def files(self, year):
        year = self._year(year)
        listing = self.ws.find_files("../대사투/%d/**/*.md" % year)
        return [] if listing.startswith("맞는 파일이 없습니다") else [l for l in listing.split("\n") if l.endswith(".md")]

    def read(self, year, path):
        year = self._year(year)
        if path not in self.files(year):
            raise NotAllowed("그 연도의 산출물이 아닙니다.")
        return self.ws.read_file_full(path)

    def chat(self, content, agent="answerer", max_steps=25):
        """데모 채팅창이 넘긴 내용(조건 · 이전 대화 · 최신 요청)에 에이전트가 답한다."""
        result = run_agent(self.agents[agent], content, self.model_factory(), self.ws, max_steps=max_steps)
        if not result["finished"]:
            raise RuntimeError("%s 가 답을 끝내지 못했습니다." % agent)
        return {"reply": result["reply"],
                "steps": [{"agent": agent, "instruction": s["tool"], "searches": [str(v) for v in s["args"].values()]}
                          for s in result["steps"]]}

    def json_task(self, agent, task, max_steps=25):
        """답이 JSON 객체 하나인 에이전트를 돌려 dict 로 돌려준다."""
        text = self.chat(task, agent, max_steps)["reply"]
        a, b = text.find("{"), text.rfind("}")
        if a < 0 or b < a:
            raise RuntimeError("%s 가 JSON 을 돌려주지 않았습니다." % agent)
        data = json.loads(text[a:b + 1])
        if not isinstance(data, dict):
            raise RuntimeError("%s 의 답이 JSON 객체가 아닙니다." % agent)
        return data

    def ask(self, question):
        question = str(question).strip()
        if not 1 <= len(question) <= 2000:
            raise NotAllowed("질문을 1~2,000자로 적어 주세요.")
        result = run_agent(self.agents["answerer"], question, self.model_factory(), self.ws, max_steps=20)
        return {"answer": result["reply"], "steps": [{"tool": s["tool"], "args": s["args"]} for s in result["steps"]]}
