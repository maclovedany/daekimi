"""코드로 하는 검증. 계산으로 확정할 수 있는 것은 모델에게 맡기지 않는다.

문제 하나: {"file", "problem", "severity": 상|중|하, "kind"}
  links    깨진 링크 (중)
  sums     표의 합계 행이 세부 합과 다름 (상)
  facts    확정값과 다른 값 (상)
  headings 양식의 장 제목이 빠짐 (중)
"""
import json
import os
import re
import urllib.parse

from .tools import nfc

LINK = re.compile(r"\]\(([^)\s]+)\)")
TOTAL = re.compile(r"^(합계|총계|총액|계)$")
NUMBER = re.compile(r"-?\d[\d,]*(\.\d+)?")


def load_facts(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)["facts"]


def check_links(ws, shown, text):
    out = []
    for m in LINK.finditer(text):
        link = urllib.parse.unquote(m.group(1)).split("#")[0]
        if not link or "://" in link or link.startswith("mailto:"):
            continue
        target = os.path.normpath(os.path.join(os.path.dirname(shown), link))
        if not ws.exists(target):
            out.append({"file": shown, "kind": "links", "severity": "중",
                        "problem": "링크가 가리키는 파일이 없음: %s" % m.group(1)})
    return out


def _tables(text):
    """연속된 | 줄을 표 하나로 묶어 칸 목록으로 돌려준다. 구분선(|---|)은 뺀다."""
    table = []
    for line in text.split("\n") + [""]:
        s = line.strip()
        if s.startswith("|"):
            cells = [c.strip() for c in s.strip("|").split("|")]
            if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells):
                table.append(cells)
        elif table:
            yield table
            table = []


def _num(cell):
    s = re.sub(r"[*\s원]", "", cell)
    return float(s.replace(",", "")) if NUMBER.fullmatch(s) else None


def check_sums(shown, text):
    out = []
    for table in _tables(text):
        body = table[1:]
        names = [re.sub(r"[*\s]", "", r[0]) for r in body]
        if len(body) < 3 or not TOTAL.match(names[-1]) or sum(bool(TOTAL.match(n)) for n in names) != 1:
            continue
        if any("소계" in n for n in names):
            continue
        width = min(len(r) for r in body)
        for col in range(1, width):
            total, parts = _num(body[-1][col]), [_num(r[col]) for r in body[:-1]]
            if total is None or None in parts:
                continue
            if abs(sum(parts) - total) > 0.5:
                out.append({"file": shown, "kind": "sums", "severity": "상",
                            "problem": "표 '%s' 열의 합계 %s 이(가) 세부 합 %s 과(와) 다름"
                                       % (table[0][col], body[-1][col], format(sum(parts), ",.10g"))})
    return out


def _norm(value):
    return re.sub(r"\s|최소|최대", "", value)


def check_facts(shown, text, facts):
    out = []
    for n, line in enumerate(text.split("\n"), 1):
        if "→" in line:      # 변경 이력을 적은 줄은 옛 값이 들어 있어 건너뛴다
            continue
        for f in facts:
            for m in re.finditer(f["pattern"], line):
                if _norm(m.group(1)) != _norm(f["value"]):
                    out.append({"file": shown, "kind": "facts", "severity": "상",
                                "problem": "%d번째 줄: %s 이(가) %s (으)로 적힘. 확정값은 %s (원본 %s)"
                                           % (n, f["label"], m.group(1), f["value"], f["source"])})
    return out


def _headings(text):
    return [re.sub(r"\s+", " ", l.lstrip("#").split(" (")[0]).strip()
            for l in text.split("\n") if l.startswith("## ")]


def check_headings(shown, text, template_text):
    have = _headings(text)
    return [{"file": shown, "kind": "headings", "severity": "중", "problem": "양식의 장이 빠짐: ## %s" % h}
            for h in _headings(template_text) if not any(x.startswith(h) for x in have)]


TEMPLATES = {"01_기획조건표.md": "양식/01_기획조건표.md", "03_기획안.md": "양식/03_기획안.md",
             "04_운영결과.md": "양식/04_운영결과.md", "05_차년도과제.md": "양식/05_차년도과제.md"}


def check_files(ws, files, facts, headings=True):
    """산출물 파일들을 검사해 문제 목록을 돌려준다. files는 에이전트 폴더 기준 경로."""
    issues = []
    for shown in sorted(set(nfc(f) for f in files)):
        if not shown.endswith(".md"):
            continue
        if not ws.exists(shown):
            issues.append({"file": shown, "kind": "links", "severity": "상", "problem": "결과 파일이 실제로 없음"})
            continue
        text = ws.read_file_full(shown)
        issues += check_links(ws, shown, text) + check_sums(shown, text) + check_facts(shown, text, facts)
        template = TEMPLATES.get(os.path.basename(shown))
        if headings and template:
            issues += check_headings(shown, text, ws.read_file_full(template))
    return issues
