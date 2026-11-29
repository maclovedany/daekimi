"""상태 기계. 단계 순서 · 단계 검증 · 재작업 상한 · 게이트 승인을 코드가 강제한다.

상태는 `대사투/<연도>/_상태.json` 에 저장되고(작업공간), 사람이 읽는 `00_진행상태.md` 는 거기서 만들어 낸다.
advance() 는 게이트나 막힘을 만날 때까지 단계를 진행한다. 중간에 끊겨도 끝난 일은 다시 하지 않는다.
"""
import datetime
import json
import re
from concurrent.futures import ThreadPoolExecutor

from . import checks
from .agents import run_agent
from .stages import STAGES

MAX_REWORK = 2
PARALLEL = 4
# 부분 요청에서 부를 수 있는 것 (`지침/라우팅표.md`)
PARTIAL_AGENTS = ("part-agent", "flow-designer", "researcher")
PARTS = "ABCDEFGHIJKY"
VERIFIERS = ("evidence-auditor", "conflict-checker", "duplicate-finder", "format-checker", "ethics-reviewer", "reviewer")
WARN = "> ⚠ "
RESULT_FILE = re.compile(r"\.\./대사투/[^\s`'\"()<>|]+?\.md")
VERDICT = re.compile(r"판정\s*[:：]\s*\**\s*(불통과|통과)")


class NotAllowed(Exception):
    """지금 상태에서 할 수 없는 일 (승인 없이 진행 등)"""


def parse_return(reply):
    """작업 에이전트 반환에서 상태 · 결과 파일 · 질문을 뽑는다."""
    def field(name):
        m = re.search(r"-\s*%s\s*[:：]\s*(.*)" % name, reply)
        return m.group(1).strip() if m else ""
    question = field("질문")
    affects = field("영향 파트")
    return {"status": field("상태") or "형식 없음",
            "files": sorted(set(RESULT_FILE.findall(reply))),
            "affects": "" if affects in ("없음", "없음.") else affects,
            "question": "" if question in ("", "없음", "없음.") else question}


def parse_review(reply):
    """검증 에이전트 반환에서 판정과 문제 표를 뽑는다. 판정을 못 찾으면 verdict는 None."""
    m = VERDICT.search(reply)
    issues = []
    for line in reply.split("\n"):
        cells = [c.strip().strip("*") for c in line.strip().strip("|").split("|")]
        for i, c in enumerate(cells):
            if c in ("상", "중", "하") and i >= 2:
                issues.append({"file": cells[i - 2], "problem": cells[i - 1], "severity": c,
                               "fixer": cells[i + 1] if i + 1 < len(cells) else "",
                               "how": cells[i + 2] if i + 2 < len(cells) else ""})
                break
    return {"verdict": m.group(1) if m else None, "issues": issues}


def issue_table(issues):
    rows = ["| # | 위치(파일·장) | 문제 | 심각도 | 고칠 방향 |", "|---|---|---|---|---|"]
    rows += ["| %d | %s | %s | %s | %s |" % (n, i.get("file", ""), i["problem"], i["severity"], i.get("how", ""))
             for n, i in enumerate(issues, 1)]
    return "\n".join(rows)


class Pipeline:
    def __init__(self, year, model, ws, agents, facts, log=print):
        self.year, self.model, self.ws, self.agents, self.facts, self.log = int(year), model, ws, agents, facts, log
        self.dir = "../대사투/%d" % self.year
        self.state_path = self.dir + "/_상태.json"
        self.state = json.loads(ws.read_file_full(self.state_path)) if ws.exists(self.state_path) else None

    # ---- 상태 ----

    def start(self, inputs=None):
        if self.state:
            raise NotAllowed("%d년은 이미 시작했습니다. 지금 단계: %s" % (self.year, self.current()["id"]))
        self.state = {"year": self.year, "inputs": inputs or {}, "index": 0, "status": "ready",
                      "stages": {}, "tasks": {}, "questions": [], "runs": 0}
        if not self.ws.exists(self.dir + "/00_결정기록.md"):
            self.ws.write_file(self.dir + "/00_결정기록.md",
                               self.ws.read_file_full("양식/00_결정기록.md").replace("<연도>", str(self.year)))
        # 원본 폴더에 구버전 에이전트가 만든 초안(01~03)이 있어도 이어받지 않는다. 그 뒤 바뀐 지침과 어긋나기 때문이다.
        # 빈 양식으로 가려 두고 새로 쓴다. 담당자 결정(00_결정기록의 D-번호)만 이어받는다.
        for name in ("01_기획조건표", "02_조사보고서", "03_기획안"):
            self.ws.write_file("%s/%s.md" % (self.dir, name),
                               self.ws.read_file_full("양식/%s.md" % name).replace("<연도>", str(self.year)))
        self.save()

    def current(self):
        i = self.state["index"]
        return STAGES[i] if i < len(STAGES) else None

    def _st(self, sid):
        return self.state["stages"].setdefault(sid, {
            "status": "대기", "done": [], "files": [], "rework": 0, "verified": False,
            "left": [], "blocked": [], "approval": None, "override": None})

    def save(self):
        # 파일에서 경고 줄이 지워졌으면(그 파일을 다시 썼으면) 목록에서도 뺀다
        self.state["warnings"] = [w for w in self.state.get("warnings", [])
                                  if self.ws.exists(w["file"]) and w["line"] in self.ws.read_file_full(w["file"])]
        self.ws.write_file(self.state_path, json.dumps(self.state, ensure_ascii=False, indent=1))
        self.ws.write_file(self.dir + "/00_진행상태.md", self.render())

    def set_inputs(self, **inputs):
        self.state["inputs"].update(inputs)
        self.save()

    # ---- 실행 ----

    def _fill(self, text):
        inputs = self.state["inputs"]
        shown = "; ".join("%s = %s" % kv for kv in inputs.items() if kv[0] != "운영결과") or "없음 (모두 미입력)"
        return (text.replace("{year}", str(self.year)).replace("{prev}", str(self.year - 1))
                .replace("{inputs}", shown).replace("{results}", inputs.get("운영결과", "받지 못함")))

    def _run(self, sid, label, agent, task):
        """에이전트 하나를 돌리고 답을 실행기록에 남긴다."""
        self.log("[%s] %s 시작" % (sid, label))
        result = run_agent(self.agents[agent], task, self.model, self.ws, max_steps=60)
        self.state["runs"] += 1
        n = self.state["runs"]
        self.ws.write_file("%s/실행기록/%03d_%s_%s.md" % (self.dir, n, sid, label.replace(" ", "_")),
                           "# %s · %s\n\n## 할 일\n%s\n\n## 도구 호출 %d번\n%s\n\n## 답\n%s\n" % (
                               sid, label, task, len(result["steps"]),
                               "\n".join("- %s %s" % (s["tool"], json.dumps(s["args"], ensure_ascii=False)[:200])
                                         for s in result["steps"]), result["reply"]))
        self.log("[%s] %s 끝 (도구 %d번%s)" % (sid, label, len(result["steps"]), "" if result["finished"] else ", 미완료"))
        return result["reply"]

    def _parallel(self, jobs):
        """jobs: [(이름, 함수)] → {이름: 결과}. 하나라도 실패하면 끝난 것은 살리고 오류를 올린다."""
        with ThreadPoolExecutor(max_workers=PARALLEL) as pool:
            futures = [(name, pool.submit(fn)) for name, fn in jobs]
        out, errors = {}, []
        for name, f in futures:
            if f.exception():
                errors.append("%s: %s" % (name, f.exception()))
            else:
                out[name] = f.result()
        return out, errors

    def _work(self, stage, st, tasks):
        """일들을 동시에 돌린다. 일에 "note"(재작업 안내)가 있으면 할 일 뒤에 붙인다."""
        head = "연도: %d. 단계: %s.\n" % (self.year, stage["id"])
        jobs = [(t["label"], (lambda t=t: self._run(stage["id"], t["label"], t["agent"],
                                                    head + self._fill(t["task"]) + t.get("note", "")))) for t in tasks]
        replies, errors = self._parallel(jobs)
        for t in tasks:
            if t["label"] not in replies:
                continue
            r = parse_return(replies[t["label"]])
            self.state["tasks"][t["label"]] = {"agent": t["agent"], "task": t["task"], "stage": stage["id"]}
            st["files"] = sorted(set(st["files"]) | set(r["files"]))
            st.setdefault("owners", {}).update({f: t["label"] for f in r["files"]})
            if t["label"] not in st["done"]:
                st["done"].append(t["label"])
            if r["question"]:
                self.state["questions"].append({"stage": stage["id"], "agent": t["label"], "question": r["question"]})
            if r["affects"]:
                st.setdefault("affects", []).append(r["affects"])
        self.save()
        if errors:
            raise RuntimeError("단계 %s 에서 실패한 일: %s" % (stage["id"], " / ".join(errors)))

    def _files(self, stage, st):
        if stage.get("scope") != "all":
            return st["files"]
        return sorted({f for s in self.state["stages"].values() for f in s["files"] if "/검토/" not in f})

    def _owner(self, path):
        """그 파일을 마지막으로 쓴 일의 이름"""
        owner = ""
        for stage in STAGES:
            owner = self.state["stages"].get(stage["id"], {}).get("owners", {}).get(path, owner)
        return owner

    def _verify(self, stage, st):
        files = self._files(stage, st)
        issues = [dict(i, fixer=self._owner(i["file"]), by="코드 검증") for i in checks.check_files(self.ws, files, self.facts)]
        listing = "\n".join("- " + f for f in files) or "- (결과 파일 없음)"
        links = [i for i in issues if i.get("kind") == "links"]
        listing += ("\n코드가 이미 한 검사: 위 파일의 md 링크 대상 존재 여부 (없는 것 %d건%s). 링크를 하나씩 다시 확인하지 않는다. "
                    "`실행기록/` 폴더는 읽지 않는다." % (len(links), "".join("\n  - %s: %s" % (i["file"], i["problem"]) for i in links)))
        for group in stage["verify"]:
            def job(v):
                task = ("연도: %d. 단계: %s 단계 검증.\n검사 대상 파일:\n%s\n%s\n"
                        "검토 결과 파일 이름의 <단계>는 %s 로 쓴다. `지침/반환형식.md` 검증 에이전트 형식으로 반환한다."
                        % (self.year, stage["id"], listing, self._fill(v["task"]), stage["id"]))
                review = parse_review(self._run(stage["id"], "검증 " + v["label"], v["agent"], task))
                if review["verdict"] is None:   # 형식을 안 지켰으면 한 번 더 시킨다
                    review = parse_review(self._run(stage["id"], "검증 " + v["label"], v["agent"], task +
                                                    "\n앞선 답에 `- 판정: 통과` 또는 `- 판정: 불통과` 줄이 없었다. 형식을 지켜 다시 답한다."))
                if review["verdict"] is None:
                    raise RuntimeError("%s 가 판정을 돌려주지 않았습니다." % v["label"])
                return review
            reviews, errors = self._parallel([(v["label"], (lambda v=v: job(v))) for v in group])
            if errors:
                self.save()
                raise RuntimeError("단계 %s 검증 실패: %s" % (stage["id"], " / ".join(errors)))
            for label, review in reviews.items():
                found = [dict(i, by=label) for i in review["issues"]]
                if review["verdict"] == "불통과" and not any(i["severity"] == "상" for i in found):
                    found.append({"file": "", "problem": "%s 가 불통과로 판정했으나 심각도 상인 항목을 표에 적지 않음" % label,
                                  "severity": "상", "fixer": "", "how": "검토 결과 파일 참고", "by": label})
                issues += found
        return issues

    def _rework(self, stage, st, issues):
        """문제를 만든 에이전트만 검토 결과표와 함께 다시 부른다."""
        by_label, known_labels = {}, self.state["tasks"]
        for i in issues:
            fixer = re.sub(r"[`*]", "", i.get("fixer", "")).replace("오케스트레이터", "writer")
            own = [t["label"] for g in stage["work"] for t in g]
            if stage.get("partial"):    # 부분 요청: 그 요청에서 일한 에이전트만 다시 부른다 (이름 뒤 " (R1)" 은 떼고 견준다)
                targets = [l for l in own if l.rsplit(" (", 1)[0] in fixer]
            else:
                targets = [l for l in known_labels if l in fixer]
            if not targets:     # 누가 고칠지 모르면 이 단계에서 일한 에이전트 모두
                targets = own
            for target in targets:
                by_label.setdefault(target, []).append(i)
        if not by_label:
            return False
        tasks = []
        for label, found in by_label.items():
            known = self.state["tasks"][label]
            note = ("\n\n## 재작업 (%d회째)\n단계 검증에서 아래 문제가 나왔다. 지적된 부분만 고치고 나머지는 그대로 둔다. "
                    "이미 쓴 결과 파일을 고쳐 쓴다.\n%s" % (st["rework"], issue_table(found)))
            tasks.append({"agent": known["agent"], "label": label, "task": known["task"], "note": note})
        self.log("[%s] 재작업 %d회째: %s" % (stage["id"], st["rework"], ", ".join(by_label)))
        self._work(stage, st, tasks)
        return True

    def _run_stage(self, stage):
        st = self._st(stage["id"])
        if st["verified"]:
            return
        st["status"] = "진행"
        for group in stage["work"]:
            todo = [t for t in group if t["label"] not in st["done"]]
            if todo:
                self._work(stage, st, todo)
        fixed_mid = st.get("fixed_mid", False)
        if st.get("pending"):           # 재작업 도중 끊겼다. 검증으로 넘어가지 않고 그 재작업부터 다시 한다
            self._rework(stage, st, st["pending"])
            st["pending"] = None
            self.save()
        while True:
            st["status"] = "검증 중"
            issues = self._verify(stage, st)
            high = [i for i in issues if i["severity"] == "상"]
            mid = [i for i in issues if i["severity"] == "중"]
            if not high and (not mid or fixed_mid):
                st["left"], st["verified"] = issues, True
                self.save()
                return
            if st["rework"] < MAX_REWORK:
                st["rework"] += 1
                fixed_mid = st["fixed_mid"] = True
                st["pending"] = high + mid
                self.save()
                done = self._rework(stage, st, high + mid)
                st["pending"] = None
                self.save()
                if done:
                    continue
            st["status"], st["blocked"] = "막힘", issues    # 상한을 넘었거나 고칠 에이전트가 없다
            self.state["status"] = "blocked"
            self.save()
            return

    def advance(self):
        """게이트 · 막힘 · 끝을 만날 때까지 진행한다. 지금 상태를 돌려준다."""
        if not self.state:
            raise NotAllowed("먼저 start 로 연도를 시작합니다.")
        while self.state["status"] == "ready":
            stage = self.current()
            if stage is None:
                self.state["status"] = "done"
                break
            for earlier in STAGES[:self.state["index"]]:      # 지나온 게이트는 모두 승인돼 있어야 한다
                if earlier["gate"] and not self._st(earlier["id"])["approval"]:
                    raise NotAllowed("게이트 %s 승인이 없습니다." % earlier["id"])
            self.log("== %s ==" % stage["title"])
            self._run_stage(stage)
            st = self._st(stage["id"])
            if self.state["status"] == "blocked":
                break
            if stage["gate"]:
                st["status"] = "확인 대기"
                self.state["status"] = "waiting_approval"
            else:
                st["status"] = "통과"
                self.state["index"] += 1
        self.save()
        return self.state["status"]

    # ---- 부분 요청 (`지침/라우팅표.md`) ----

    def add_partial(self, request, by, summary, steps, verify):
        """부분 요청을 접수한다. 누구를 부를지는 밖(배정 담당)에서 정해 오고, 여기서는 허용되는 것인지만 본다."""
        if not by or not by.strip():
            raise NotAllowed("요청한 사람을 알 수 없습니다.")
        if not isinstance(steps, list) or not 1 <= len(steps) <= 3:
            raise NotAllowed("부를 에이전트는 1~3개여야 합니다.")
        if not isinstance(verify, list) or not 1 <= len(verify) <= 2 or any(v not in VERIFIERS for v in verify):
            raise NotAllowed("검증 에이전트가 올바르지 않습니다: %s" % verify)
        pid = "R%d" % (len(self.state.setdefault("partials", [])) + 1)
        work = []
        for step in steps:
            agent, part = str(step.get("agent", "")), str(step.get("part") or "").upper()
            todo = str(step.get("task", "")).strip()[:1000]
            if agent not in PARTIAL_AGENTS or not todo or (agent == "part-agent" and (len(part) != 1 or part not in PARTS)):
                raise NotAllowed("부를 수 없는 에이전트이거나 할 일이 비었습니다: %s %s" % (agent, part))
            name = "part-agent %s" % part if agent == "part-agent" else agent
            work.append([{"agent": agent, "label": "%s (%s)" % (name, pid), "task": (
                ("파트 %s. " % part if agent == "part-agent" else "") + "부분 요청: " + todo +
                " 이미 있는 결과 파일이 있으면 그 파일을 고쳐 쓰고, 요청과 무관한 부분은 그대로 둔다.")}])
        summary = str(summary or request).replace("\n", " ").replace("|", "/")[:80]
        stage = {"id": pid, "title": "부분 요청 %s: %s" % (pid, summary), "gate": None, "partial": True,
                 "work": work, "verify": [[{"agent": v, "label": v, "task": ""} for v in verify]]}
        self.state["partials"].append({"id": pid, "request": str(request)[:500], "by": by.strip(), "summary": summary,
                                       "date": datetime.date.today().isoformat(), "status": "진행", "stage": stage})
        self.save()
        return pid

    def run_partials(self):
        """접수된 부분 요청을 실행한다: 작업 → 단계 검증 → 재작업(최대 2회) → 영향받는 파일에 ⚠."""
        for p in self.state.get("partials", []):
            if p["status"] != "진행":
                continue
            before = self.state["status"]
            self.log("== %s ==" % p["stage"]["title"])
            self._run_stage(p["stage"])
            st = self._st(p["id"])
            self.state["status"] = before          # 부분 요청이 막혀도 전체 진행을 막지 않는다
            p["status"] = "남은 지적 있음" if st["status"] == "막힘" else "끝"
            if st["status"] != "막힘":
                st["status"] = "통과"
            changed = [f for f in st["files"] if "/검토/" not in f]
            self.warn(self._affected(changed, " ".join(st.get("affects", []))),
                      "부분 요청 %s(%s) 이후 갱신 필요 — 바뀐 파일: %s" % (
                          p["id"], p["summary"], ", ".join(f.split("/", 3)[-1] for f in changed) or "없음"))
            self.save()

    def _outputs(self):
        listing = self.ws.find_files(self.dir + "/**/*.md")
        return [f for f in listing.split("\n") if f.endswith(".md") and "/검토/" not in f and "/실행기록/" not in f
                and not f.rsplit("/", 1)[-1].startswith("00_")]

    def _affected(self, changed, affects):
        """바뀐 파일과 에이전트가 적은 '영향 파트'로, 다시 봐야 할 파일을 고른다. 넉넉하게 고른다."""
        outputs = self._outputs()
        letters = set(re.findall(r"(?<![A-Za-z])([A-KY])(?![A-Za-z])", affects))
        hit = {f for f in outputs if "/03_파트/" in f and f.rsplit("/", 1)[-1][:1] in letters}
        if any("/03_파트/" in f or f.endswith("/02_조사보고서.md") for f in changed):    # 파트 · 조사가 바뀌면 통합본도
            hit |= {f for f in outputs if f.endswith("/03_기획안.md")}
        return sorted(hit - set(changed))

    def warn(self, files, reason):
        """파일 맨 위에 갱신 경고 줄을 달고 목록에 올린다. 본문은 고치지 않는다."""
        line = "%s%s %s" % (WARN, datetime.date.today().isoformat(), reason.replace("\n", " "))
        for f in files:
            self.ws.write_file(f, line + "\n\n" + self.ws.read_file_full(f))
            self.state.setdefault("warnings", []).append({"file": f, "line": line})
        return line

    def decide(self, item, content, by, note="", affects=()):
        """담당자가 알려 온 결정을 00_결정기록에 남기고, 영향받는 파일에 ⚠ 를 단다. (라우팅표 '결정 변경')"""
        number = self.record_decision(str(item)[:60].replace("|", "/"), str(content)[:300], by, note)
        files = [f for f in self._outputs() if f in set(affects)]
        self.warn(files, "결정 %s(%s) 이후 갱신 필요" % (number, str(item)[:40]))
        self.save()
        return number, files

    # ---- 사람이 하는 일 ----

    def record_decision(self, item, content, by, note=""):
        """00_결정기록에 새 D-번호 줄을 추가하고 번호를 돌려준다."""
        if not by or not by.strip():
            raise NotAllowed("결정자를 적어야 합니다. 결정자를 추측해 적지 않습니다.")
        path = self.dir + "/00_결정기록.md"
        lines = self.ws.read_file_full(path).split("\n")
        visible = "\n".join(lines).split("<!--")[0]
        number = "D-%02d" % (max([int(n) for n in re.findall(r"\|\s*D-(\d+)\s*\|", visible)] or [0]) + 1)
        row = "| %s | %s | %s | %s | %s | %s | 유효 |" % (
            number, datetime.date.today().isoformat(), item, content.replace("|", "/"), by, note.replace("|", "/"))
        head = next(i for i, l in enumerate(lines) if l.startswith("| 번호"))
        end = head
        while end + 1 < len(lines) and lines[end + 1].startswith("|"):
            end += 1
        lines.insert(end + 1, row)
        self.ws.write_file(path, "\n".join(lines))
        return number

    def approve(self, by, note=""):
        stage = self.current()
        if self.state["status"] != "waiting_approval":
            raise NotAllowed("승인을 기다리는 게이트가 없습니다. 지금 상태: %s" % self.state["status"])
        st = self._st(stage["id"])
        st["approval"] = self.record_decision("게이트 %s %s" % (stage["id"], stage["gate"]), "승인", by, note)
        st["status"] = "승인"
        self.state["index"] += 1
        self.state["status"] = "ready"
        self.save()
        return st["approval"]

    def override(self, by, note=""):
        """재작업 상한을 넘겨 막힌 단계를, 남은 문제를 안은 채 담당자 결정으로 넘긴다."""
        stage = self.current()
        if self.state["status"] != "blocked":
            raise NotAllowed("막힌 단계가 없습니다.")
        st = self._st(stage["id"])
        st["override"] = self.record_decision(
            "%s 재작업 상한 초과" % stage["id"], "남은 문제 %d건을 안고 진행" % len(st["blocked"]), by, note)
        st["left"], st["verified"] = st["blocked"], True
        self.state["status"] = "ready"
        self.save()
        return st["override"]

    # ---- 사람이 읽는 진행상태 ----

    def render(self):
        s = self.state
        stage = self.current()
        names = {"ready": "진행 중", "waiting_approval": "담당자 확인 대기", "blocked": "막힘 (재작업 상한 초과)", "done": "끝"}
        out = ["# %d 대구 사투리 축제 — 00 진행상태" % self.year, "",
               "> 상태 기계가 자동으로 쓴다. 손으로 고치지 않는다 (원본은 `_상태.json`).", "",
               "## 1. 지금 위치", "- 현재 단계: %s" % (stage["title"] if stage else "모든 단계 끝"),
               "- 상태: %s" % names[s["status"]], "- 마지막 갱신: %s" % datetime.date.today().isoformat(), "",
               "## 2. 단계표", "| 단계 | 상태 | 산출물 | 남은 지적 (상/중/하) | 재작업 횟수 (최대 %d) | 승인 (D-번호) |" % MAX_REWORK,
               "|---|---|---|---|---|---|"]
        for g in STAGES:
            st = s["stages"].get(g["id"], {})
            left = st.get("left") or st.get("blocked") or []
            count = "/".join(str(sum(i["severity"] == v for i in left)) for v in "상중하")
            approval = st.get("approval") or ("" if g["gate"] else "—")
            if st.get("override"):
                approval += " (상한 초과 진행 %s)" % st["override"]
            out.append("| %s%s | %s | %s | %s | %d | %s |" % (
                g["title"], " ✅" if g["gate"] else "", st.get("status", "대기"),
                "<br>".join(f.split("/", 3)[-1] for f in st.get("files", [])), count, st.get("rework", 0), approval))
        out += ["", "- ✅ 단계는 승인 칸에 00_결정기록 D-번호가 있어야 다음 단계가 열린다.", "",
                "## 3. 담당자에게 물을 것 (모아 둔 질문)", "| # | 질문 | 물어본 에이전트 | 단계 |", "|---|---|---|---|"]
        out += ["| %d | %s | %s | %s |" % (n, q["question"].replace("|", "/"), q["agent"], q["stage"])
                for n, q in enumerate(s["questions"], 1)]
        out += ["", "## 4. 남은 지적 · 막힘"]
        for g in STAGES:
            st = s["stages"].get(g["id"], {})
            for i in (st.get("blocked") or []) + [x for x in st.get("left") or [] if x not in (st.get("blocked") or [])]:
                out.append("- [%s · %s · %s] %s %s" % (g["id"], i["severity"], i.get("by", ""), i.get("file", ""), i["problem"]))
        out += ["", "## 5. 부분 요청", "| 번호 | 날짜 | 요청 | 요청한 사람 | 부른 에이전트 → 검증 | 상태 | 재작업 |", "|---|---|---|---|---|---|---|"]
        for p in s.get("partials", []):
            st = s["stages"].get(p["id"], {})
            who = " → ".join(t["label"].rsplit(" (", 1)[0] for g in p["stage"]["work"] for t in g)
            out.append("| %s | %s | %s | %s | %s → %s | %s | %d |" % (
                p["id"], p["date"], p["request"].replace("|", "/").replace("\n", " ")[:120], p["by"], who,
                ", ".join(v["label"] for v in p["stage"]["verify"][0]), p["status"], st.get("rework", 0)))
            out += ["- [%s · %s · %s] %s %s" % (p["id"], i["severity"], i.get("by", ""), i.get("file", ""), i["problem"])
                    for i in (st.get("blocked") or st.get("left") or [])]
        out += ["", "## 6. ⚠ 갱신이 필요한 파일"]
        out += ["- %s — %s" % (w["file"].split("/", 3)[-1], w["line"][len(WARN):]) for w in s.get("warnings", [])]
        return "\n".join(out) + "\n"
