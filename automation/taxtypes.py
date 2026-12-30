"""세목 표 — 양도·상속·증여에서 **서로 다른 값**을 여기 한 곳에 모은다.

홈택스의 신고 화면은 세목이 달라도 같은 부품이다(2026-12-22 화면 확인: 파일변환 화면
UTERNAAZ0Z11, 신고내역 조회 UTERNAAZ0Z31, 부속서류 제출 UTERNAAZ0Z41). 그래서 동작은
hometax.py의 것을 그대로 쓰고, 메뉴 문구·화면 제목·없는 단계·파일명처럼 다른 것만 표로 둔다.
새 세목은 여기에 한 칸을 더하는 것으로 시작한다.

⚠ 양도 칸의 값은 검증된 v1.1.7 동작 그대로다. 안전장치(title·check_file)는 상속에만 켜 둔다 —
  양도에 켜려면 양도 실제 화면에서 먼저 확인할 것.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

WETAX_PHASES = frozenset({"wetax_filing", "wetax_docs", "wetax_napbu"})


@dataclass(frozen=True)
class TaxType:
    key: str
    short: str                  # 화면 배지·목록
    label: str                  # 납부서 파일명·로그 ('양도소득세')
    form_code: str              # 변환파일 첫 레코드 [2:9]
    menu: str                   # 홈택스 신고/납부 아래 메뉴 문구
    person: str                 # 조회에 쓰는 주민번호의 주인
    note: str = ""              # 성명 아래에 적는 설명. {other} = 상대방(대표상속인·증여자) 이름
    title: str = ""             # 화면 제목(h2). 비어 있으면 대조하지 않는다
    row_word: str = ""          # 접수번호를 모를 때, 조회 줄에 이 글자가 있어야 이 세목 건으로 본다
    check_file: bool = False    # 제출 전에 '검증된 파일 이름 = 올린 파일'을 확인하는가
    whole_report_list: bool = False  # 신고서 목록을 이름으로 고르지 않고 전부 뽑는다
    napbu_expected: bool = False  # 납부서 [보기]를 눌렀는데 목록이 비면 '건너뜀'이 아니라 실패로 본다
    submit_confirms: tuple = ("제출",)   # [전자파일 제출하기] 뒤에 차례로 뜨는 확인 창의 문구
    na_phases: frozenset = frozenset()       # 이 세목에 없는 단계 → 칸이 '해당 없음'
    pending_phases: frozenset = frozenset()  # 아직 만들지 않은 단계 → 칸이 '준비 중'

    def runs(self, phase_key: str) -> bool:
        return phase_key not in self.na_phases and phase_key not in self.pending_phases

    @property
    def has_wetax(self) -> bool:
        return not (WETAX_PHASES & self.na_phases)


YANGDO = TaxType(key="yangdo", short="양도", label="양도소득세", form_code="C116300",
                 menu="양도소득세", person="양도인")

INHERIT = TaxType(
    key="inherit", short="상속", label="상속세", form_code="G101000",
    menu="상속세", person="대표상속인", note="피상속인 · 번호는 대표상속인{other}", title="상속세 신고",
    row_word="상속", check_file=True, napbu_expected=True,
    whole_report_list=True,             # '금융재산 상속공제 신고서'처럼 계산서·명세서가 아닌 서식이 있다
    # 2026-12-22 실제 제출로 확인: 양도와 달리 확인 창이 하나 더 뜬다. 안 누르면 접수되지 않는다.
    submit_confirms=("정상 변환된 신고서를 제출", "신고서를 제출하시겠습니까"),
    na_phases=WETAX_PHASES)             # 상속세에는 지방소득세가 없다

# 증여세는 상속세와 같은 틀(같은 화면 부품, 지방세 없음). 성명과 번호는 모두 수증자(납세자)다.
GIFT = replace(INHERIT, key="gift", short="증여", label="증여세", form_code="G101500",
               menu="증여세", person="수증자", note="수증자 · 증여자{other}", title="증여세 신고",
               row_word="증여")

ALL = (YANGDO, INHERIT, GIFT)
_BY_KEY = {t.key: t for t in ALL}
_BY_CODE = {t.form_code: t for t in ALL}


def get(key: str) -> TaxType:
    return _BY_KEY[key or "yangdo"]


def detect(path) -> TaxType | None:
    """변환파일의 세목. 모르는 상속·증여 계열이면 None.

    파일 **내용**의 첫 레코드('01' + 서식코드 7자리)로 정한다 — 파일 이름은 바뀔 수 있다.
    ⚠ 코드를 모르는 파일은 예전처럼 양도로 본다. 양도 확정신고 등은 C116300이 아닐 수 있어,
      막으면 지금 되는 신고가 안 되게 된다. 'G'로 시작하는 코드만 상속·증여 계열로 보고
      아는 것(G101000 상속, G101500 증여)이 아니면 막는다.
    """
    try:
        with open(path, "rb") as f:
            head = f.read(9).decode("ascii", errors="replace")
    except OSError:
        head = ""
    code = head[2:9] if head[:2] == "01" else ""
    if code in _BY_CODE:
        return _BY_CODE[code]
    if code.startswith("G") or Path(path).name.startswith(("상속_", "증여_")):
        return None
    return YANGDO
