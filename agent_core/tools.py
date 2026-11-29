"""에이전트가 쓰는 도구와 경로 규칙.

경로는 md 정의와 같이 `순환형축제에이전트/` 폴더를 기준으로 쓴다 (`지침/…`, `../세부지침안/…`).
저장소 밖은 읽지 못한다. 쓰기는 `../대사투/…`만 되고 실제로는 작업공간에 저장된다(원본 보존).
`../대사투/…`를 읽을 때는 작업공간에 있으면 그것을, 없으면 원본을 읽는다.
"""
import ast
import datetime
import fnmatch
import operator
import os
import threading
import unicodedata

OUT_DIR = "대사투"
TEXT_EXTS = (".md", ".csv", ".txt", ".json", ".yaml", ".yml", ".html", ".js", ".py")
MAX_READ = 60000
WEEKDAYS = "월화수목금토일"


def nfc(s):
    return unicodedata.normalize("NFC", s)


def _glob(pattern):
    """glob과 같지만 파일 이름을 NFC로 맞춰 비교한다.
    macOS는 한글 파일명을 자모 분리형으로 저장해, 표준 glob은 한글 패턴을 찾지 못한다."""
    def expand(base, parts):
        if not parts:
            return [base]
        head, rest = parts[0], parts[1:]
        if head == "**":
            out = expand(base, rest)
            for name in _names(base):
                if os.path.isdir(os.path.join(base, name)):
                    out += expand(os.path.join(base, name), parts)
            return out
        if any(ch in head for ch in "*?["):
            names = [n for n in _names(base) if fnmatch.fnmatchcase(n, head)]
        else:
            names = [head] if os.path.lexists(os.path.join(base, head)) else []
        return [p for n in names for p in expand(os.path.join(base, n), rest)]

    parts = nfc(pattern).split(os.sep)
    return expand(os.sep, [p for p in parts if p])


def _names(folder):
    try:
        return sorted(nfc(n) for n in os.listdir(folder))
    except (NotADirectoryError, FileNotFoundError, PermissionError):
        return []


class Workspace:
    def __init__(self, repo, agent_dir, out_root, override_root=None):
        self.repo = nfc(os.path.realpath(repo))
        self.agent_dir = nfc(os.path.realpath(agent_dir))
        self.out_root = nfc(os.path.abspath(out_root))
        # 원본을 고치지 않고 바꿔 읽힐 파일을 두는 곳 (저장소와 같은 폴더 구조). 예: 자동 생성한 버전 색인
        self.override_root = nfc(os.path.abspath(override_root)) if override_root else None
        # 쓸 때마다 불리는 함수 (저장소 기준 경로, 내용). 서버 디스크가 지워지는 환경에서 DB에 사본을 두는 데 쓴다
        self.on_write = None

    def _locate(self, path):
        """(저장소 기준 상대경로, 원본 경로, 작업공간 경로 또는 None)"""
        full = os.path.normpath(os.path.join(self.agent_dir, nfc(path)))
        rel = os.path.relpath(full, self.repo)
        if rel.startswith(".."):
            raise ValueError("저장소 밖 경로는 쓸 수 없습니다: %s" % path)
        if os.path.exists(full):  # 링크를 따라가도 저장소 안이어야 한다
            real = nfc(os.path.realpath(full))
            if real != self.repo and not real.startswith(self.repo + os.sep):
                raise ValueError("저장소 밖을 가리키는 링크입니다: %s" % path)
        parts = rel.split(os.sep)
        overlay = os.path.join(self.out_root, *parts) if parts[0] == OUT_DIR else None
        return rel, full, overlay

    def _shown(self, rel):
        """모델에게 보여 줄 경로 (에이전트 폴더 기준)"""
        return nfc(os.path.relpath(os.path.join(self.repo, rel), self.agent_dir))

    def _readable(self, path):
        """읽을 실제 경로. 작업공간 → 덮어쓰기 → 원본 순서로 찾는다."""
        rel, full, overlay = self._locate(path)
        if overlay and os.path.exists(overlay):
            return overlay
        if self.override_root and os.path.exists(os.path.join(self.override_root, rel)):
            return os.path.join(self.override_root, rel)
        return full

    def exists(self, path):
        try:
            return os.path.exists(self._readable(path))
        except ValueError:
            return False

    # ---- 도구 ----

    def read_file_full(self, path):
        """코드가 쓰는 읽기. 길이 제한이 없고, 없으면 오류를 낸다."""
        with open(self._readable(path), encoding="utf-8") as f:
            return f.read()

    def read_file(self, path):
        p = self._readable(path)
        if os.path.isdir(p):
            return "폴더입니다. find_files로 안의 파일을 찾으세요: %s" % path
        if not os.path.exists(p):
            return "파일이 없습니다: %s" % path
        text = self.read_file_full(path)
        if len(text) > MAX_READ:
            return text[:MAX_READ] + "\n\n(파일이 길어 앞 %d자만 보여 줍니다. search_text로 필요한 부분을 찾으세요.)" % MAX_READ
        return text

    def _walk(self, pattern):
        """패턴에 맞는 (보여 줄 경로, 실제 경로). 작업공간 쪽 파일이 원본보다 우선한다."""
        rel, full, overlay = self._locate(pattern)
        found = {}
        override = os.path.join(self.override_root, rel) if self.override_root else None
        for base, root in ((full, self.repo), (override, self.override_root), (overlay, self.out_root)):
            if not base:
                continue
            for p in _glob(base):
                found[self._shown(os.path.relpath(nfc(p), root))] = p
        return sorted(found.items())

    def find_files(self, pattern):
        hits = [shown + ("/" if os.path.isdir(p) else "") for shown, p in self._walk(pattern)]
        if not hits:
            return "맞는 파일이 없습니다: %s" % pattern
        return "\n".join(hits[:200]) + ("\n(200개까지만 표시)" if len(hits) > 200 else "")

    def search_text(self, query, path):
        files = []
        for shown, p in self._walk(path):
            if os.path.isdir(p):
                files += self._walk(os.path.join(path, "**", "*"))
            else:
                files.append((shown, p))
        out = []
        for shown, p in dict(files).items():
            if os.path.isdir(p) or not p.lower().endswith(TEXT_EXTS):
                continue
            try:
                with open(p, encoding="utf-8") as f:
                    for n, line in enumerate(f, 1):
                        if query in line:
                            out.append("%s:%d: %s" % (shown, n, line.strip()[:200]))
                            if len(out) >= 50:
                                return "\n".join(out) + "\n(50줄까지만 표시)"
            except (UnicodeDecodeError, OSError):
                continue
        return "\n".join(out) if out else "'%s'을(를) 찾지 못했습니다: %s" % (query, path)

    def _writable(self, path):
        rel, full, overlay = self._locate(path)
        if not overlay:
            raise ValueError("쓰기는 ../%s/ 아래에만 할 수 있습니다: %s" % (OUT_DIR, path))
        return overlay

    def write_file(self, path, content):
        p = self._writable(path)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = "%s.%d.tmp" % (p, threading.get_ident())      # 다 쓴 뒤 바꿔치기해서, 읽는 쪽이 반쯤 쓴 파일을 보지 않게 한다
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(content)
        os.replace(tmp, p)
        if self.on_write:
            self.on_write(self._locate(path)[0].replace(os.sep, "/"), content)
        return "저장했습니다: %s (%d자)" % (path, len(content))

    def restore(self, files):
        """{저장소 기준 경로: 내용} 을 작업공간 디스크에 되살린다 (DB 사본 → 디스크). on_write 는 부르지 않는다."""
        for key, content in files.items():
            parts = nfc(key).split("/")
            if parts[0] != OUT_DIR or ".." in parts:
                continue
            p = os.path.join(self.out_root, *parts)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                f.write(content)

    def edit_file(self, path, old, new):
        text = self.read_file(path) if os.path.exists(self._readable(path)) else None
        if text is None:
            return "파일이 없습니다: %s" % path
        if text.count(old) != 1:
            return "바꿀 문장이 파일에 %d번 있습니다. 정확히 한 번 나오는 문장을 주세요." % text.count(old)
        return self.write_file(path, text.replace(old, new))

    def funcs(self):
        return {"read_file": self.read_file, "find_files": self.find_files, "search_text": self.search_text,
                "write_file": self.write_file, "edit_file": self.edit_file,
                "calculate": calculate, "today": today}


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.USub: operator.neg, ast.UAdd: operator.pos}


def calculate(expression):
    """사칙연산만 계산한다. 코드 실행은 하지 않는다."""
    def ev(n):
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in _OPS:
            return _OPS[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.UnaryOp) and type(n.op) in _OPS:
            return _OPS[type(n.op)](ev(n.operand))
        raise ValueError("숫자와 + - * / // % ( ) 만 쓸 수 있습니다.")
    value = ev(ast.parse(expression.replace(",", ""), mode="eval").body)
    return "%s = %s" % (expression, value)


def today(target=""):
    """오늘 날짜와 요일. target(YYYY-MM-DD)을 주면 그 날짜의 요일과 남은 날 수도 알려 준다."""
    now = datetime.date.today()
    out = "오늘: %s (%s)" % (now.isoformat(), WEEKDAYS[now.weekday()])
    if target:
        d = datetime.date.fromisoformat(target)
        out += "\n%s (%s), 오늘부터 %+d일" % (d.isoformat(), WEEKDAYS[d.weekday()], (d - now).days)
    return out


def _spec(name, description, props, required):
    return {"name": name, "description": description,
            "parameters": {"type": "object", "properties": props, "required": required}}


_S = {"type": "string"}
SPECS = {
    "read_file": _spec("read_file", "파일 내용을 읽는다. 경로는 순환형축제에이전트/ 폴더 기준 상대경로.",
                       {"path": _S}, ["path"]),
    "find_files": _spec("find_files", "패턴에 맞는 파일·폴더 목록. 예: '../세부지침안/A파트*/*.md', '지침/*'. **는 하위 폴더 전체.",
                        {"pattern": _S}, ["pattern"]),
    "search_text": _spec("search_text", "파일이나 폴더 안에서 문구가 들어간 줄을 찾는다(경로:줄번호).",
                         {"query": _S, "path": _S}, ["query", "path"]),
    "write_file": _spec("write_file", "파일을 새로 쓰거나 덮어쓴다. ../대사투/ 아래에만 쓸 수 있다.",
                        {"path": _S, "content": _S}, ["path", "content"]),
    "edit_file": _spec("edit_file", "파일에서 정확히 한 번 나오는 문장 old를 new로 바꾼다. ../대사투/ 아래에만.",
                       {"path": _S, "old": _S, "new": _S}, ["path", "old", "new"]),
    "calculate": _spec("calculate", "사칙연산을 계산한다. 합계 검산에 쓴다. 예: '1200000+350000*3'.",
                       {"expression": _S}, ["expression"]),
    "today": _spec("today", "오늘 날짜와 요일. target에 YYYY-MM-DD를 주면 그 날짜의 요일과 남은 날 수(D-day).",
                   {"target": _S}, []),
}
