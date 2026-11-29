"""단계 표. `순환형축제에이전트/지침/호출순서.md` 를 데이터로 옮긴 것이다.

work / verify 는 "묶음의 목록"이다. 묶음은 차례로 돌고, 한 묶음 안의 일은 동시에 돈다.
gate 가 있는 단계는 검증을 통과한 뒤 담당자 승인이 있어야 다음 단계가 열린다.
할 일 문장의 {year} {prev} {inputs} {results} 는 실행할 때 채운다.
"""


def T(agent, task, label=None):
    return {"agent": agent, "label": label or agent, "task": task}


def P(letter, todo):
    return T("part-agent", "파트 %s. %s" % (letter, todo), "part-agent %s" % letter)


def V(agent, extra=""):
    return {"agent": agent, "label": agent, "task": extra}


STAGES = [
    {"id": "S1", "title": "S0~S1 준비 (직전 결과 읽기 · 조건 정의)", "gate": "조건 확정",
     "work": [
         [T("retro-reader", "S0 직전 결과 읽기. 직전 연도는 {prev}년이다.")],
         [T("writer", "S1 조건 정리(M-2). `양식/01_기획조건표.md` 양식으로 `../대사투/{year}/01_기획조건표.md` 를 완성한다. "
                      "retro-reader가 6장을 써 두었으면 그 내용은 그대로 두고 나머지 장을 채운다. "
                      "고정 조건은 P0-1~P0-4 원본에서, 결정된 값은 00_결정기록에서 가져와 출처를 `확정 D-번호`로 적는다. "
                      "아래 담당자 입력값에 없는 입력값은 \"미입력\"으로 두고 7장 담당자 확인 필요에 올린다.\n"
                      "담당자 입력값: {inputs}")]],
     "verify": [[V("evidence-auditor"), V("format-checker")]]},

    {"id": "S2", "title": "S2 자료 조사", "gate": None,
     "work": [[
         T("researcher", "S2 자료 조사(M-3). 02_조사보고서를 쓴다."),
         P("F", "S2: F-6 트렌드 조사."),
         P("G", "S2: G-1 연계 자원 목록."),
         P("J", "S2: J-1 사투리 사전에서 올해 쓸 표현 후보 정리.")]],
     "verify": [[V("evidence-auditor")]]},

    {"id": "S3", "title": "S3 문제 정의", "gate": None,
     "work": [[T("strategist", "문제 정의(S3). 02_조사보고서 5장을 쓴다.")]],
     "verify": [[V("evidence-auditor")]]},

    {"id": "S4", "title": "S4 연도 주제 · 전략", "gate": "연도 주제",
     "work": [[T("strategist", "연도 주제(S4). 후보 3개와 추천 1개를 같은 표로 비교한다. "
                               "00_결정기록에 연도 주제 결정이 이미 있으면 그 결정을 따르고, 비교표는 결정의 근거 확인용으로 쓴다.")]],
     "verify": [[V("ethics-reviewer")]]},

    {"id": "S5", "title": "S5 아이디어 발굴", "gate": None,
     "work": [[P("A", "S5: 채택 전 아이디어 후보 (사투리 콘텐츠)."),
               P("E", "S5: 채택 전 아이디어 후보 (부대 프로그램, E-1 소속 판정 포함).")]],
     "verify": [[V("ethics-reviewer")]]},

    {"id": "S6", "title": "S6 타당성 평가", "gate": "아이디어 채택",
     "work": [[T("idea-scorer", "S5~S6 아이디어 취합 · 타당성 평가(M-5). part-agent A · E가 낸 후보를 모아 채점한다.")]],
     "verify": [[V("idea-scorer", "재계산 비교다. 첫 평가표를 보지 않고 같은 입력으로 다시 채점해 "
                                  "`../대사투/{year}/검토/S6_재계산.md` 에 쓰고, 첫 순위와 같은지 비교한다. "
                                  "결과는 `지침/반환형식.md` 의 **검증 에이전트 형식**(판정: 통과|불통과, 문제 표)으로 반환한다. "
                                  "순위가 다르면 불통과이고 심각도는 상, 고칠 에이전트는 idea-scorer 로 적는다.")]]},

    {"id": "S7", "title": "S7 파트 기획", "gate": None,
     "work": [
         [P(x, "S7: 채택 아이템의 파트 기획.") for x in "ABCDEFG"],
         [T("part-agent", "파트 J. S7: A · F 문구 검수 (J-3 절차). 고칠 문구와 이유를 표로.", "part-agent J"),
          T("part-agent", "파트 G. S7: E-5 제안 이어받기 (축제장 밖 연계). 기존 G 파일에 이어서 쓴다.", "part-agent G 연계")]],
     "verify": [[V("duplicate-finder"), V("format-checker"), V("ethics-reviewer")]]},

    {"id": "S8", "title": "S8 운영 계획", "gate": None,
     "work": [
         [T("flow-designer", "S8 동선 · 스탬프 찍는 지점(M-6).")],
         [P("H", "S8: 예산 3안 · 인력 · 일정 · 안전 · 스탬프 운영."), P("K", "S8: 웹 기능 명세.")]],
     "verify": [[V("conflict-checker")]]},

    {"id": "S9", "title": "S9 KPI 설정", "gate": None,
     "work": [[P("I", "S9: KPI · 측정 준비표.")]],
     "verify": [[V("conflict-checker", "측정 준비 시점이 01 8장 연간 추진 일정 안에 있는지도 본다.")]]},

    {"id": "S10V", "title": "S10 전체 검증", "gate": None, "scope": "all",
     "work": [],
     "verify": [
         [V("conflict-checker"), V("duplicate-finder"), V("format-checker"), V("evidence-auditor"), V("ethics-reviewer")],
         [V("reviewer")]]},

    {"id": "S10", "title": "S10 기획안 통합", "gate": "기획안 승인",
     "work": [[T("writer", "S10 기획안 통합(M-7). `양식/03_기획안.md` 양식으로 `../대사투/{year}/03_기획안.md` 를 통합한다. "
                           "이미 있는 5장(연도 주제 · 전략)과 6-1(평가표)은 그대로 두고, `../대사투/{year}/03_파트/` 의 파트 파일과 "
                           "02_조사보고서, `../대사투/{year}/검토/` 의 S10 검토 결과로 나머지 장을 채운다. "
                           "16장 미확정 사항에는 지침 없는 파트, 미입력 값, 남은 검토 지적을 모두 적는다.")]],
     "verify": []},

    {"id": "S11", "title": "S11 결과 판정", "gate": "판정",
     "work": [
         [P("I", "S11: 결과 정리 · 판정. 운영 결과 자료: {results}. 받지 못한 지표는 \"측정 안 됨\"으로 둔다.")],
         [T("writer", "S11 저장. part-agent I의 결과로 `양식/04_운영결과.md` 양식의 `../대사투/{year}/04_운영결과.md` 와 "
                      "`양식/05_차년도과제.md` 양식의 `../대사투/{year}/05_차년도과제.md` 를 쓴다. "
                      "04 5장의 집행 실적을 `../대사투/공통/단가표.md` 2장에 {year}년 행으로 추가한다 (업체명 없이, 3장 갱신 이력 한 줄). "
                      "1장 단가는 바꾸지 않는다. 운영 결과 자료: {results}")]],
     "verify": [[V("evidence-auditor")]]},
]

GATES = [s["id"] for s in STAGES if s["gate"]]
