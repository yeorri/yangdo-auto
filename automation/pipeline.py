"""파이프라인 — 브라우저 세션 유지 + 선택한 phase들을 순서대로 실행.

브라우저는 BrowserSession으로 GUI 수명 동안 유지된다: 첫 실행에서 launch+로그인하고,
실행이 끝나도 닫지 않아 다음 건을 재로그인 없이 이어서 처리할 수 있다.
출력·부속서류 단계는 실패해도 다음 단계로 계속 간다(결과만 기록, 나중에 그 단계만 재실행).
단 **신고 단계(①홈택스·②위택스)가 실패하면 그 즉시 전체를 멈춘다**(FILING_KEYS).
(ingunbi_auto에서 검증된 세션 패턴)
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Callable

from playwright.async_api import async_playwright

from . import browser as B
from . import ersfile
from . import filed
from . import pdf_save
from . import taxtypes
from .phases import ALL_PHASES, PHASE_BY_KEY
from .phases.base import Inputs, PhaseResult

Emit = Callable[..., None]

SITE_SUB = {"홈택스": "hometax.go.kr", "위택스": "wetax.go.kr"}

# 신고 단계 — 하나라도 실패하면 그 자리에서 전체 실행을 멈춘다(남은 단계·다음 신고인·
# 위택스 납부서 몰아치기 모두). 예전엔 실패한 신고에 딸린 단계만 건너뛰었는데(DEPENDS_ON),
# 그러면 홈택스가 내용검증 오류로 실패해도 위택스가 성공했다면 ⑤⑦ 위택스 출력과 다음
# 신고인이 계속 돌았다(2026-10-28 실사용). 신고가 반쪽인 채로 출력물이 쌓이는 것보다, 멈추고
# 고친 뒤 이어서 돌리는 게 맞다 — 남은 칸은 체크된 채로 남아 [시작]을 다시 누르면 이어진다.
# 신고 단계를 아예 안 켠 실행(이미 신고됨, 출력만)은 해당 없음.
FILING_KEYS = ("hometax_filing", "wetax_filing")   # 실행 순서와 같게(멤버십만 씀)
# 여는 순서: 홈택스 먼저 → 위택스 나중(새 탭이 맨 앞 = 위택스부터 로그인 유도)
OPEN_ORDER = {"홈택스": 0, "위택스": 1}


def _merge_documents(results: list[PhaseResult], inp: Inputs, log) -> None:
    """접수증 → 홈택스 양도세 신고서들(저장 순서) → 지방세 신고서 순으로 병합.

    파일명: [접수증&신고서]{이름}.pdf (이름은 include_name일 때만).
    개별 파일은 지우지 않는다 — 병합에 성공하면 '병합전파일' 하위 폴더로 옮긴다.
    """
    def outputs_of(key: str) -> list[str]:
        for r in results:
            if r.key == key:
                return r.outputs or []
        return []

    ht = outputs_of("hometax_docs")    # [접수증].., [신고서]..
    wt = outputs_of("wetax_docs")      # [신고서]..지방세
    receipt = [f for f in ht if f.startswith("[접수증]")]
    ht_reports = [f for f in ht if f.startswith("[신고서]")]   # 저장 순서 유지
    wt_reports = [f for f in wt if f.startswith("[신고서]")]   # 지방세 신고서
    ordered = receipt + ht_reports + wt_reports
    if len(ordered) < 2:
        log(f"[i] 병합 대상 부족({len(ordered)}개) — 병합 생략")
        return
    # ⚠ 일부만 성공한 상태로 병합하면 서류가 빠진 병합본이 만들어진다(예전엔 개별 원본까지
    #   지워 되돌릴 수 없었다 — 지금은 지우지 않고 옮긴다) → 완전할 때만 병합.
    #   '완전' = 접수증 + 양도세 신고서 1건 이상 + 지방세 신고서 1건 이상, **이번 실행에서** 모두.
    #   단계 성공 여부만 보면 안 된다: 2026-10-22에 신고서 0건이 '성공'으로 보고돼
    #   접수증+지방세만 병합되고 원본이 지워졌다. 파일 자체가 있는지를 직접 센다.
    #   (④만 다시 돌리는 경우도 지방세가 없어 병합하지 않는다 — 기존 병합본을 덮지 않게.)
    #   상속세는 지방세가 없으므로 접수증 + 홈택스 신고서만 본다.
    tax = taxtypes.get(inp.tax)
    missing = []
    if not receipt:
        missing.append("접수증")
    if not ht_reports:
        missing.append("양도세 신고서" if tax is taxtypes.YANGDO else f"{tax.label} 신고서")
    if tax.has_wetax and not wt_reports:
        missing.append("지방세 신고서")
    for key, label in (("hometax_docs", "홈택스 접수증·신고서"), ("wetax_docs", "위택스 신고서")):
        res = next((r for r in results if r.key == key), None)
        if res is not None and not res.ok:
            missing.append(f"{label} 실패")
    if missing:
        log(f"[!] 병합 생략 — 서류가 완전하지 않음 ({', '.join(missing)}). "
            f"개별 파일은 그대로 두었습니다.")
        return
    out_dir = Path(inp.output_dir) if inp.output_dir else (Path.home() / "Downloads")
    src = [str(out_dir / f) for f in ordered]
    out_name = pdf_save.doc_name("접수증&신고서", [], inp.include_name, inp.name_label)
    log(f"[i] 병합 순서: {' + '.join(ordered)} → {out_name}")
    if not pdf_save.merge_pdfs(src, out_dir / out_name, log):
        return
    # 병합에 성공하면 개별 파일은 항상 하위 폴더로 옮긴다(별도 옵션 없음 — 병합을 켰다는 건
    # 본 폴더엔 병합본을 보겠다는 뜻이고, 개별 파일은 대조용으로 곁에 있으면 된다).
    # 납부서는 병합에 안 들어가 대상 아님.
    # ⚠ 예전엔 지웠다(옵션). 병합이 맞게 됐다는 전제 위의 삭제라, 그 전제가 틀리면(2026-10-22
    #   신고서 0건 사고) 되돌릴 방법이 없었다. 옮겨두면 본 폴더는 깔끔하고, 병합본이 이상할 때
    #   바로 대조할 수 있고, 잃는 것이 없다.
    _archive_sources(src, out_dir, log)


MERGED_SRC_DIR = "병합전파일"


def _archive_sources(src: list[str], out_dir: Path, log) -> None:
    """병합에 쓴 개별 접수증·신고서를 out_dir/병합전파일/ 로 옮긴다(삭제하지 않음).

    재실행하면 같은 이름을 덮어쓴다. 이전 것을 뷰어로 열어둬 덮지 못하면 시각을 붙여 옮긴다.
    """
    from datetime import datetime
    arch = out_dir / MERGED_SRC_DIR
    try:
        arch.mkdir(exist_ok=True)
    except Exception as e:  # noqa: BLE001
        log(f"[!] '{MERGED_SRC_DIR}' 폴더를 만들지 못함 — 개별 파일은 그대로 둠 ({str(e)[:40]})")
        return
    moved = 0
    for s in src:
        p = Path(s)
        dst = arch / p.name
        try:
            p.replace(dst)
        except PermissionError:
            dst = arch / f"{p.stem}_{datetime.now():%H%M%S}{p.suffix}"
            try:
                p.replace(dst)
                log(f"    기존 파일이 열려 있어 새 이름으로 이동: {dst.name}")
            except Exception as e:  # noqa: BLE001
                log(f"[!] 이동 실패(본 폴더에 그대로 둠): {p.name} ({str(e)[:40]})")
                continue
        except Exception as e:  # noqa: BLE001
            log(f"[!] 이동 실패(본 폴더에 그대로 둠): {p.name} ({str(e)[:40]})")
            continue
        moved += 1
    log(f"[i] 병합에 쓴 개별 파일 {moved}개 → '{MERGED_SRC_DIR}' 폴더로 이동(병합본과 대조용)")


def ordered_selected(selected_keys: list[str]):
    """선택된 key를 기본 순서(ALL_PHASES)대로 정렬해 phase 모듈 리스트 반환."""
    sel = set(selected_keys)
    return [p for p in ALL_PHASES if p.KEY in sel]


async def wait_logins(site_pages: dict, emit: Emit,
                      stop_check: Callable[[], bool] | None = None,
                      timeout: int = 600) -> bool:
    """필요한 사이트가 '전부' 로그인될 때까지 대기(2초 polling, '로그아웃' 텍스트 감지).

    이미 로그인된 사이트(세션 유지)는 첫 폴링에서 즉시 통과한다.
    하나라도 로그인 전이면 phase를 시작하지 않는다. 모두 완료 시 True.
    """
    def log(m):
        emit("log", text=m)

    pending = dict(site_pages)  # 사이트명 -> Page
    if not pending:
        return True
    emit("status", text="로그인 확인 중…")
    loop = asyncio.get_event_loop()
    deadline = loop.time() + timeout
    notified = False
    while pending and loop.time() < deadline:
        if stop_check and stop_check():
            log("[i] 로그인 대기 중단됨.")
            return False
        for site, page in list(pending.items()):
            try:
                body = await page.locator("body").inner_text(timeout=2500)
            except Exception:
                body = ""
            if "로그아웃" in body:
                del pending[site]
                log(f"[v] {site} 로그인 확인")
        if not pending:
            log("[v] 모든 사이트 로그인 완료 — 자동 진행 시작")
            emit("status", text="실행 중…")
            return True
        if not notified:
            log(f"[i] 로그인 대기 — {', '.join(pending)} 에 각각 로그인하세요. "
                f"(최대 {timeout // 60}분, 자동 감지)")
            notified = True
        await asyncio.sleep(2)
    log(f"[!] 로그인 미완료: {', '.join(pending)} — 시작하지 않습니다.")
    return False


class BrowserSession:
    """GUI 수명 동안 유지되는 브라우저 세션.

    - ensure(): (필요 시) launch + 필요한 사이트 탭 확보 + 로그인 대기
    - 실행 사이에 브라우저를 닫지 않아 재로그인이 필요 없다
    - 서류 처리 모드(pdf/print)가 바뀌면 프린터 sticky 재설정을 위해 재시작
    """

    def __init__(self):
        self.pw = None
        self.ctx = None
        self.dialog_msgs: list = []
        self.output_mode: str | None = None

    def _alive(self) -> bool:
        if self.ctx is None:
            return False
        try:
            return bool(self.ctx.pages)  # 사용자가 창을 닫았으면 False/예외
        except Exception:
            return False

    async def ensure(self, sites_needed: list[str], output_mode: str, emit: Emit,
                     stop_check: Callable[[], bool] | None = None) -> dict | None:
        """브라우저·탭·로그인 준비. 성공 시 {사이트명: Page}, 실패/중단 시 None."""
        def log(m):
            emit("log", text=m)

        if self._alive() and self.output_mode != output_mode:
            log("[i] 서류 처리 모드 변경 감지 — 프린터 설정을 위해 브라우저를 재시작합니다.")
            await self.close()

        if not self._alive():
            # 브라우저 시작 구간은 취소(즉시 중단)로부터 보호 — 도중에 끊기면
            # 브라우저 프로세스가 고아로 남아 프로필 잠금이 걸릴 수 있다.
            await asyncio.shield(self._startup(output_mode, log))

        # 필요한 사이트 탭 확보 — 이미 열려 있으면 재사용(로그인 유지)
        pages: dict = {}
        to_open: list[str] = []
        for site in sorted(sites_needed, key=lambda s: OPEN_ORDER.get(s, 99)):
            p = B.find_page(self.ctx, SITE_SUB.get(site, site))
            if p is None:
                to_open.append(site)
            else:
                pages[site] = p
        if to_open:
            opened = await B.open_homepages(self.ctx, to_open, log=log)
            pages.update(opened)

        if not await wait_logins(pages, emit, stop_check):
            return None
        return pages

    async def _startup(self, output_mode: str, log) -> None:
        """브라우저 실행 — 잔재 정리 + sticky 프린터 설정 + launch."""
        await self.close()
        # 인쇄 대상(sticky)은 launch 전에만 적용 가능 — 모드에 맞게 설정
        if output_mode == "pdf":
            B.ensure_pdf_sticky_settings()
        else:
            prn = B.default_printer_name()
            if prn:
                B.ensure_sticky_printer(prn)
                log(f"[i] 인쇄 대상: 기본 프린터 '{prn}'")
            else:
                log("[!] 기본 프린터 조회 실패 — 이전 인쇄 대상이 그대로 사용될 수 있음")
        try:
            self.pw = await async_playwright().start()
            self.ctx = await B.launch(self.pw)
        except FileNotFoundError as e:
            # ⚠ 프로그램 폴더에서 브라우저 구동 부품(_internal\playwright\driver\node.exe)이
            #   사라지면 여기서 '[WinError 2] 지정된 파일을 찾을 수 없습니다'만 뜬다(2026-10-22,
            #   OneDrive 안에 둔 설치본에서 1,617개 중 node.exe 하나만 빠져 있었음).
            #   원인을 알 수 없는 문구라 사용자가 손쓸 수 없다 → 할 일을 알려준다.
            #   미리 검사하지 않고 실제로 실패했을 때만 바꾼다 — 사전 검사가 오판하면
            #   멀쩡한 PC에서도 프로그램이 안 켜진다.
            raise RuntimeError(
                "브라우저 구동 부품이 프로그램 폴더에 없습니다. 받은 zip을 새 폴더에 다시 "
                "풀어서 실행해 주세요. OneDrive·바탕화면처럼 동기화되는 폴더 밖"
                "(예: C:\\YangdoAuto)에 두는 것을 권장합니다. "
                f"(원래 오류: {e})") from e
        await B.setup_context(self.ctx, self.dialog_msgs)
        self.output_mode = output_mode
        log("[i] Chromium 실행됨.")

    async def close(self):
        try:
            if self.ctx:
                await self.ctx.close()
        except Exception:
            pass
        try:
            if self.pw:
                await self.pw.stop()
        except Exception:
            pass
        self.ctx = None
        self.pw = None
        self.output_mode = None


def wetax_pick_for(inp: Inputs, wetax_filed: list) -> int | None:
    """위택스 신고내역에서 이 신고건이 같은 이름 행 중 위에서 몇 번째인가(0부터).

    위택스 목록엔 접수번호가 없고 최근 신고가 위에 온다. 그래서 '이번 실행에서 신고한 순서'로
    센다: 내 신고 뒤에 같은 이름으로 신고된 건수만큼 아래로 밀려 있다.
      · ⑤는 내 신고 직후에 돌므로 뒤에 신고된 게 없어 0(맨 위).
      · 몰아서 하는 ⑦은 같은 이름으로 N건을 신고했고 내가 k번째면 N−k (맨 먼저 신고한 건이 가장 아래).
    이번 실행에서 신고하지 않았으면 None — 호출측이 '행이 하나일 때만 진행'으로 처리한다.
    """
    pos = next((i for i, x in enumerate(wetax_filed) if x is inp), None)
    if pos is None:
        return None
    # 납부기한(양도월)으로 줄을 먼저 추리므로, 순서는 '같은 이름·같은 양도월'끼리만 센다.
    key = (inp.name_label, trade_ym_of(inp))
    return sum(1 for x in wetax_filed[pos + 1:] if (x.name_label, trade_ym_of(x)) == key)


def trade_ym_of(inp: Inputs) -> str:
    """변환파일 이름의 양도연월 'YYYYMM'. 부동산 예정신고 파일일 때만(납부기한 계산이 그 경우만 맞다)."""
    for path in (inp.wetax_convert_file, inp.hometax_convert_file):
        if not path:
            continue
        fn = ersfile.parse_filename(path)
        if fn.get("trade_ym") and "부동산" in (fn.get("asset") or ""):
            return fn["trade_ym"]
    return ""


def _prepare_row_keys(mod, inp: Inputs, wetax_filed: list, log) -> None:
    """단계 실행 직전 — '어느 신고건의 행인가'를 Inputs에 채운다(각 단계가 그 행만 고르도록)."""
    if mod.KEY in ("hometax_attach", "hometax_docs", "hometax_napbu"):
        if not inp.hometax_receipt_no and not inp.hometax_filed_now:
            rc = filed.recall(inp.hometax_convert_file)
            if rc:
                inp.hometax_receipt_no = rc
                log(f"[i] (홈택스) 신고 기록에서 접수번호 확인: {rc}")
    elif mod.KEY in ("wetax_docs", "wetax_napbu"):
        inp.wetax_pick = wetax_pick_for(inp, wetax_filed)
        inp.wetax_trade_ym = trade_ym_of(inp)


async def run_phases(session: BrowserSession, selected_keys: list[str], inp: Inputs,
                     emit: Emit, stop_check: Callable[[], bool] | None = None,
                     wetax_filed: list | None = None) -> list[PhaseResult]:
    """세션 브라우저에서 선택 phase들을 실행. 끝나도 브라우저는 유지.

    wetax_filed: 이번 실행(배치)에서 위택스 신고에 성공한 Inputs를 신고 순서대로 담는 목록.
                 여러 신고인에 걸쳐 공유해야 하므로 run_batch가 넘겨준다.
    """
    if wetax_filed is None:
        wetax_filed = []
    def log(msg: str):
        emit("log", text=msg)

    phases = ordered_selected(selected_keys)
    if not phases:
        log("[!] 실행할 phase가 없습니다.")
        emit("done", results=[])
        return []

    if inp.output_dir:
        Path(inp.output_dir).mkdir(parents=True, exist_ok=True)

    sites_needed: list[str] = []
    for mod in phases:
        s = getattr(mod, "SITE", None)
        if s and s not in sites_needed:
            sites_needed.append(s)

    results: list[PhaseResult] = []
    pages = await session.ensure(sites_needed, inp.output_mode, emit, stop_check)
    if pages is None:
        emit("done", results=results)
        return results

    # 병합은 신고서류 출력(④홈택스 접수증·신고서, ⑤위택스 신고서)만 필요 → 마지막 신고서류
    # phase 직후에 수행(납부서 출력 ⑥⑦ 대기/중단과 무관하게 병합이 끝나 있도록).
    docs_keys = [p.KEY for p in phases if p.KEY in ("hometax_docs", "wetax_docs")]
    last_docs_key = docs_keys[-1] if docs_keys else None
    merged = False

    ctx = session.ctx
    for mod in phases:
        if stop_check and stop_check():
            log("[i] 중단됨.")
            break
        emit("phase", key=mod.KEY, status="run")
        log(f"[i] ===== {mod.LABEL} 시작 =====")
        _prepare_row_keys(mod, inp, wetax_filed, log)
        try:
            res = await mod.run(ctx, inp, emit, stop_check=stop_check)
        except asyncio.CancelledError:
            raise   # 즉시 중단 — 취소는 위로 전파 (브라우저는 세션이 유지)
        except Exception as e:  # noqa: BLE001
            res = PhaseResult(mod.KEY, mod.LABEL, ok=False, reason=f"예외: {e}")
            log(f"[!] {mod.LABEL} 예외: {e}")
        results.append(res)
        # 방금 신고한 건의 접수번호를 뒤 단계가 알아냈으면(접수증 화면에서 못 읽은 경우) 그것도 기록.
        if inp.hometax_filed_now and inp.hometax_receipt_no:
            filed.remember(inp.hometax_convert_file, inp.hometax_receipt_no)
        # 신고에 성공하면 그 신고건을 가리킬 열쇠를 남긴다 — 뒤 단계가 이 행만 고른다.
        if res.ok and mod.KEY == "hometax_filing" and inp.auto_submit:
            inp.hometax_filed_now = True
            inp.hometax_receipt_no = res.receipt_no or ""
            filed.remember(inp.hometax_convert_file, res.receipt_no)
        elif res.ok and mod.KEY == "wetax_filing" and inp.auto_submit:
            wetax_filed.append(inp)
            filed.remember(inp.wetax_convert_file)      # 접수번호는 없지만 '신고했다'는 기록
        emit("phase", key=mod.KEY, status="ok" if res.ok else "fail")
        tail = (f" / 접수 {res.receipt_no}" if res.receipt_no else "") + \
               (f" / {res.reason}" if res.reason else "")
        # ⚠ 실패도 예전엔 '[v]'로 찍혀 로그창에서 초록색으로 보였다 — 실패는 '[!]'(빨강).
        verdict = "실패" if not res.ok else ("건너뜀" if res.skipped else "성공")
        log(f"{'[!]' if not res.ok else ('[i]' if res.skipped else '[v]')} {mod.LABEL}: {verdict}{tail}")

        if not res.ok and mod.KEY in FILING_KEYS:
            _log_filing_stop(results, res, phases, log)
            emit("status", text="신고 오류로 중단 — 로그를 확인하세요")
            break

        # 마지막 신고서류 phase 직후 병합(납부서 phase 전에). 순서: 접수증→홈택스 신고서들→지방세 신고서.
        if not merged and mod.KEY == last_docs_key and inp.merge_docs \
                and inp.output_mode == "pdf":
            _merge_documents(results, inp, log)
            merged = True

    if not filing_failed(results):
        log("[i] 전체 단계 종료 — 브라우저는 유지됩니다. 다음 건을 입력하고 다시 시작하세요.")
    emit("done", results=results)
    return results


def filing_failed(results: list[PhaseResult]) -> bool:
    """이번 실행에서 신고 단계(①②)가 실패했는가 — 그러면 전체를 멈춘다."""
    return any(r.key in FILING_KEYS and not r.ok for r in results)


def _log_filing_stop(results: list[PhaseResult], failed: PhaseResult, phases, log) -> None:
    """신고 실패로 멈출 때 — 무엇이 실패했고, 무엇이 이미 제출됐고, 무엇을 하면 되는지."""
    log("[!] ■■■ 신고 단계 실패 — 여기서 전체 실행을 멈춥니다 ■■■")
    log(f"[!] 실패: {failed.label} — {failed.reason or '사유 미상'}")
    done = [r.label for r in results if r.key in FILING_KEYS and r.ok]
    if done:
        # 홈택스를 먼저 하므로 흔한 경우(양도세 오류)엔 여기 올 일이 없다. ②위택스가 실패하면
        # 양도세만 접수된 반쪽 상태라 알려준다.
        log(f"[!] ⚠ {', '.join(done)}은(는) 이미 제출됐습니다. 오류를 고쳐 금액이 바뀌면 "
            f"그쪽도 다시 신고해야 합니다(완료된 칸은 체크가 풀려 있으니 직접 켜야 함).")
    keys = [m.KEY for m in phases]
    rest = [m.LABEL for m in phases[keys.index(failed.key) + 1:]]
    if rest:
        log(f"[i] 진행하지 않은 단계: {', '.join(rest)}")
    log("[i] 오류를 고쳐 변환파일을 다시 만든 뒤 [시작]을 누르면, 체크가 남아 있는 칸부터 이어서 진행합니다.")


def _person_emit(emit: Emit, idx: int) -> Emit:
    """사람 인덱스를 붙여 전달하는 emit 래퍼. run_phases가 내는 'done'은 삼킨다
    (배치 전체가 끝났을 때 한 번만 done을 보내야 하므로)."""
    def e(kind, **kw):
        if kind == "done":
            return
        emit(kind, person=idx, **kw)
    return e


async def run_batch(session: BrowserSession, jobs: list[tuple], emit: Emit,
                    stop_check: Callable[[], bool] | None = None) -> list:
    """여러 신고인을 순차 실행. 출력·부속서류 실패는 다음 사람으로 계속 진행.

    jobs: [(Inputs, [phase_key, ...]), ...] — 신고인마다 실행할 단계가 다를 수 있다
          (완료된 단계는 GUI가 빼고 넘겨 실패분만 재시도되게 함).
    ⑦ 위택스 납부서(가상계좌 대기)는 **전원 나머지 단계를 끝낸 뒤 마지막에 몰아서** 한다.
    앞사람 가상계좌가 뒷사람 처리 중에 이미 생성돼 대기 시간이 거의 사라진다.
    ⚠ 누구든 **신고 단계(①②)가 실패하면 그 사람의 남은 단계와 다음 신고인은 진행하지 않는다.**
      공동명의는 같은 자료로 만든 변환파일이라 같은 오류가 날 가능성이 크고, 고친 뒤
      [시작]을 다시 누르면 남은 칸부터 이어진다. 단 **앞서 신고가 끝난 사람들의 ⑦은 마저 뽑는다.**
    """
    def log(m: str):
        emit("log", text=m)

    # 그 세목에 없는 단계는 여기서도 뺀다(GUI가 이미 빼지만, 상속 건이 위택스로 가는 일은 없어야 한다).
    jobs = [(inp, [k for k in keys if taxtypes.get(inp.tax).runs(k)]) for inp, keys in jobs]
    if not jobs:
        log("[!] 실행할 신고인이 없습니다.")
        emit("done", results=[])
        return []

    last_key = "wetax_napbu"
    defer_napbu = len(jobs) > 1 and any(last_key in keys for _inp, keys in jobs)

    # 세목이 섞이면 사람마다 필요한 사이트가 다르다. 사람 차례마다 확인하면 상속 건을 다 하고
    # 양도 차례에 가서야 위택스 로그인을 기다리며 멈춘다 → 시작할 때 한꺼번에 확인한다.
    if len({inp.tax for inp, _keys in jobs}) > 1:
        used = {k for _inp, keys in jobs for k in keys}
        sites = list(dict.fromkeys(m.SITE for m in ALL_PHASES if m.KEY in used))
        if sites and await session.ensure(sites, jobs[0][0].output_mode, emit, stop_check) is None:
            emit("done", results=[])
            return []

    out: list = [[] for _ in jobs]
    stopped = False          # 신고 실패로 전체 중단했는가
    stop_idx = len(jobs)     # 신고가 실패한 신고인 위치(그 앞사람들은 정상 완료)
    wetax_filed: list = []   # 이번 실행에서 위택스 신고에 성공한 Inputs — 신고 순서대로
    for idx, (inp, keys) in enumerate(jobs):
        if stop_check and stop_check():
            log("[i] 중단됨.")
            break
        main_keys = [k for k in keys if k != last_key] if defer_napbu else list(keys)
        who = inp.name_label or f"{idx + 1}번"
        if not main_keys:
            continue
        log(f"[i] ########## {who} ({idx + 1}/{len(jobs)}) ##########")
        emit("person", index=idx, status="run")
        try:
            res = await run_phases(session, main_keys, inp, _person_emit(emit, idx), stop_check,
                                   wetax_filed=wetax_filed)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log(f"[!] {who} 예외: {e}")
            res = []
        out[idx] = res
        ok = bool(res) and all(r.ok for r in res)
        emit("person", index=idx, status="ok" if ok else "fail")
        if filing_failed(res):
            stopped, stop_idx = True, idx
            later = [j[0].name_label or f"{i + 1}번" for i, j in enumerate(jobs) if i > idx]
            if later:
                log(f"[i] 진행하지 않은 신고인: {', '.join(later)}")
            break

    # 미뤄둔 위택스 납부서 — 몰아서.
    # ⚠ 신고 실패로 멈췄어도 **그 앞사람들의 ⑦은 마저 뽑는다.** 앞사람은 신고가 정상이라
    #   뽑아도 위험이 없고, 지금 안 뽑으면 다음 실행에선 '이번에 신고하지 않은 건'이 되어
    #   같은 이름 행이 여럿일 때 어느 행인지 알 수 없어 멈추게 된다(신고 순서 계산은 같은
    #   실행 안에서만 성립). 실패한 사람과 그 뒤는 뽑지 않는다.
    todo = [i for i, (_inp, keys) in enumerate(jobs) if last_key in keys and i < stop_idx]
    if defer_napbu and todo and not (stop_check and stop_check()):
        if stopped:
            log("[i] 신고 오류로 멈췄지만, 앞서 신고가 끝난 신고인의 위택스 납부서는 마저 출력합니다 "
                "(기다리지 않으려면 [중단]).")
        log("[i] ########## 위택스 납부서 (전원) ##########")
        for idx, (inp, keys) in enumerate(jobs):
            if stop_check and stop_check():
                log("[i] 중단됨.")
                break
            if idx not in todo:
                continue
            who = inp.name_label or f"{idx + 1}번"
            log(f"[i] ----- {who} 위택스 납부서 -----")
            try:
                res = await run_phases(session, [last_key], inp, _person_emit(emit, idx), stop_check,
                                       wetax_filed=wetax_filed)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                log(f"[!] {who} 위택스 납부서 예외: {e}")
                res = []
            out[idx].extend(res)

    if stopped:
        log("[!] 신고 오류로 중단 — 브라우저는 유지됩니다. 오류를 고친 뒤 [시작]을 다시 누르세요.")
    else:
        log("[i] 전체 신고인 종료 — 브라우저는 유지됩니다.")
    emit("done", results=out, stopped="filing" if stopped else "")
    return out


async def run_pipeline(selected_keys: list[str], inp: Inputs, emit: Emit,
                       stop_check: Callable[[], bool] | None = None) -> list[PhaseResult]:
    """1회성 실행(브라우저 종료까지) — 세션을 쓰지 않는 호출용 호환 래퍼."""
    session = BrowserSession()
    try:
        return await run_phases(session, selected_keys, inp, emit, stop_check)
    finally:
        await session.close()
