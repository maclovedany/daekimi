"""로컬 웹 화면에 로그인할 담당자 계정을 만든다 (이 컴퓨터의 계정 DB에만 저장).

  python3 웹/make_account.py 홍길동        (시스템_수정본/ 에서. 이름은 한글 2~10자, 비밀번호는 8자 이상)

로그인 화면에서 기관 선택 없이 이름과 비밀번호를 넣으면 된다. 같은 이름으로 다시 실행하면 비밀번호를 바꾼다.
"""
import getpass
import sys
from pathlib import Path

DEMO = Path(__file__).resolve().parents[2] / "대사투!페스티벌 데모 시안" / "데모_v06"
sys.path.insert(0, str(DEMO / "backend"))

from auth_v06 import Error, Store  # noqa: E402


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    password = getpass.getpass("비밀번호: ")
    if password != getpass.getpass("비밀번호 확인: "):
        sys.exit("두 비밀번호가 다릅니다.")
    try:
        user = Store(DEMO / ".runtime" / "accounts.sqlite3").provision_manager(sys.argv[1], password, "담당자")
    except Error as e:
        sys.exit("만들지 못했습니다: %s" % e)
    print("계정을 만들었습니다: %s" % user["name"])


if __name__ == "__main__":
    main()
