"""Phase 공통 타입 — 입력 묶음과 결과.

각 phase는 독립 모듈(KEY/LABEL/run)로 개발하고, 동일한 Inputs/PhaseResult를 공유한다.
phase 내부 세부 단계는 단정짓지 않는다(라이브 화면 보며 단계별로 채움).
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Inputs:
    """실행 전에 GUI에서 한 번에 받아두는 입력. phase가 필요한 것만 골라 쓴다."""
    name_label: str = "납세자"          # 파일명/로그용 라벨
    tax: str = "yangdo"                 # 세목(taxtypes.TaxType.key) — 양도 / 상속 / 증여
    wetax_convert_file: str = ""        # 위택스 지방세 변환파일
    hometax_convert_file: str = ""      # 홈택스 양도세 변환파일
    seller_rrn: str = ""                # 조회용 주민등록번호 — 양도인 / 상속은 대표상속인 / 증여는 수증자
    attach_folder: str = ""             # 부속서류 폴더 (안의 파일 전부 첨부)
    # 부속서류 '수정' — 이미 제출된 건이면 기존 제출분을 지우고 다시 낸다.
    # ⚠ 되돌릴 수 없으므로 기본 꺼짐. 꺼진 상태에서 이미 제출된 건을 만나면 지우지 않고
    #   '수정을 켜라'고 안내하며 중단한다(모르고 지우는 사고 방지).
    replace_attachments: bool = False
    output_dir: str = ""                # PDF 저장 경로
    output_mode: str = "pdf"            # "pdf"(저장) | "print"(출력)
    auto_submit: bool = True            # 파일변환신고 제출까지 자동 여부
    disclose_personal_info: bool = True # 서류 출력 시 개인정보 공개 여부(디폴트 공개)
    include_name: bool = False          # 서류 파일명에 성명 포함(공동명의 등)
    # 접수증+신고서들 PDF 병합([접수증&신고서]). 병합에 성공하면 개별 파일은 자동으로
    # '병합전파일' 하위 폴더로 옮긴다(지우지 않음) — 별도 옵션 없음. 병합을 끄면 개별 파일은
    # 본 폴더에 그대로 남는다.
    merge_docs: bool = False
    napbu_wait_sec: int = 60            # 위택스 납부서 출력 전 가상계좌 생성 대기(초)
    # 대기 중 사용자 개입용 콜백(GUI가 주입). 가상계좌는 PDF 문서 안 값이라 프로그램이
    # 생성 여부를 알 수 없어, 눈으로 확인한 사용자가 즉시 진행/연장을 지시한다.
    napbu_skip_check: object = None      # () -> bool  : True면 남은 대기를 건너뜀
    napbu_extend_check: object = None    # () -> int   : 반환한 초만큼 대기 연장
    # ── 실행 중 파이프라인이 채우는 값(사용자 입력 아님) — '어느 신고건의 행인가' ──
    # 같은 사람의 신고건이 조회 화면에 여러 줄 뜰 수 있어, 위치(첫 행 등)로 고르면 안 된다.
    # 홈택스: 접수번호가 적힌 행. 신고 직후 접수증에서 읽거나 신고 기록(filed.py)에서 찾는다.
    hometax_receipt_no: str = ""
    # 홈택스: 이번 실행에서 방금 신고했는가 — 접수번호를 못 읽었을 때 '접수일시가 가장 늦은 행'.
    hometax_filed_now: bool = False
    # 위택스(목록에 접수번호가 없다): 이번 실행에서 신고했으면 같은 이름 '신고완료' 행 중
    # 위에서 몇 번째인지(0부터, 목록은 최근 신고가 위). 신고 안 했으면 None →
    # 그 이름 행이 하나일 때만 진행하고 여럿이면 멈춘다.
    wetax_pick: object = None
    # 위택스: 변환파일 이름에서 읽은 양도연월 'YYYYMM'(부동산일 때만) — 납부기한으로 줄을 추린다.
    wetax_trade_ym: str = ""


@dataclass
class PhaseResult:
    key: str
    label: str
    ok: bool = False
    receipt_no: str = ""
    outputs: list[str] = field(default_factory=list)   # 저장된 PDF 경로 등
    # 할 일이 없어 건너뜀(차손이라 납부서가 없는 경우 등). ok=True와 함께 쓴다 — 칸은 '완료'가
    # 되지만 로그엔 '성공'이 아니라 '건너뜀'으로 찍는다(뽑은 게 없는데 '성공'은 오해를 부른다).
    skipped: bool = False
    reason: str = ""
