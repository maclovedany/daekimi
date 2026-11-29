"""세부지침안 버전 색인을 폴더에서 자동으로 만든다.

원본 `순환형축제에이전트/지침/세부지침안_버전.md` 는 손으로 고치는 표라 실제 폴더보다 뒤처진다.
여기서 만든 표를 덮어쓰기 층에 두면 에이전트는 원본 대신 이것을 읽는다.
"""
import os
import re

from .tools import nfc

NAMES = {"P": "공통 기본 정보", "A": "사투리 콘텐츠", "B": "10미 · 7구", "C": "소상공인 플리마켓", "D": "굿즈",
         "E": "부대 프로그램", "F": "홍보", "G": "관광 연계", "H": "운영", "I": "성과",
         "J": "사투리 사전 · 검수", "K": "웹", "Y": "지도 (원본)"}
REL = os.path.join("순환형축제에이전트", "지침", "세부지침안_버전.md")


def _latest(folder, pattern):
    """pattern(숫자 하나를 잡는 정규식)에 맞는 하위 폴더 중 숫자가 가장 큰 것"""
    best = None
    for name in os.listdir(folder):
        m = re.fullmatch(pattern, nfc(name))
        if m and os.path.isdir(os.path.join(folder, name)) and (best is None or int(m.group(1)) > best[0]):
            best = (int(m.group(1)), nfc(name))
    return best[1] if best else None


def _toc(folder):
    names = sorted(nfc(n) for n in os.listdir(folder) if "목차" in nfc(n) and n.endswith(".md"))
    return names[0] if names else None


def find_parts(repo):
    """{파트 글자: (레포 기준 폴더, 목차 파일들)} — 폴더가 없으면 None"""
    base = os.path.join(repo, "세부지침안")
    parts = {}
    p = _latest(os.path.join(base, "P파트"), r"P세부지침안V(\d+)") if os.path.isdir(os.path.join(base, "P파트")) else None
    parts["P"] = ("세부지침안/P파트/%s" % p, [_toc(os.path.join(base, "P파트", p))]) if p else None
    for letter in "ABCDEFGHIJK":
        d = _latest(base, r"%s파트v(\d+)" % letter)
        parts[letter] = ("세부지침안/%s" % d, [_toc(os.path.join(base, d))]) if d else None
    y = os.path.join(base, "Y.지도")
    parts["Y"] = ("세부지침안/Y.지도", ["Y_축제전체_지도.md", "Y_메인구역_지도.md"]) if os.path.isdir(y) else None
    return parts


def render(parts):
    rows = []
    for letter, found in parts.items():
        if found and all(found[1]):
            rows.append("| %s | %s | `%s/` | %s | 있음 |" % (
                letter, NAMES[letter], found[0], ", ".join("`%s`" % t for t in found[1])))
        else:
            rows.append("| %s | %s | — | — | 없음 |" % (letter, NAMES[letter]))
    return """# 세부지침안 버전 색인

> 에이전트는 파트 지침을 읽을 때 **이 표에서 폴더를 찾는다.** 경로를 외워 쓰지 않는다.
> 이 표는 `세부지침안/` 폴더를 읽어 **자동으로 만든 것**이다 (글자별로 숫자가 가장 큰 폴더).

| 파트 | 이름 | 현재 폴더 (레포 맨 위 기준) | 목차 파일 | 상태 |
|---|---|---|---|---|
%s

## 찾는 규칙

1. 에이전트 폴더(`순환형축제에이전트/`) 안에서 실행하므로 위 경로 앞에 `../`를 붙인다.
2. 상태가 **없음**인 파트는 지침을 지어내지 않는다. 기본 지침v2와 P0만으로 할 수 있는 범위를 하고, 나머지는 `질문 필요`로 돌려준다.
3. 목차 파일을 먼저 읽고, 필요한 장 파일만 연다. 통합본 · 묶음본은 전체를 훑을 때만 쓴다.
""" % "\n".join(rows)


def write(repo, override_root):
    path = os.path.join(override_root, REL)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(render(find_parts(repo)))
    return path
