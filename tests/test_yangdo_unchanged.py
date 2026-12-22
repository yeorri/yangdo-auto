"""양도세 동작이 그대로인지 확인하는 시험 — v1.1.7에서도, 새 코드에서도 똑같이 통과해야 한다.

실행:  python -m unittest discover -s tests -v
다른 버전을 시험하려면 환경변수 YD_ROOT에 그 폴더를 준다(기본은 이 저장소).
브라우저·홈택스 없이 돈다. ⚠ 공개 저장소다 — 이름·번호는 전부 지어낸 것만 쓴다.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = os.environ.get("YD_ROOT") or str(Path(__file__).resolve().parent.parent)
sys.path.insert(0, ROOT)

from automation import ersfile, filed, hometax as H, pipeline as P  # noqa: E402
from automation import rowpick as R  # noqa: E402
from automation.phases.base import Inputs, PhaseResult  # noqa: E402

RRN = "9001011234567"          # 지어낸 번호
ALL = ["hometax_filing", "wetax_filing", "hometax_attach", "hometax_docs",
       "wetax_docs", "hometax_napbu", "wetax_napbu"]


def yangdo_01(name="홍길동", rrn=RRN, code="C116300") -> bytes:
    return (f"01{code}{rrn}202612{name}".ljust(300) + "\r\n"
            + f"02{code}0000000000".ljust(300) + "\r\n").encode("cp949")


def wetax_y13(name="홍길동", rrn=RRN) -> bytes:
    return ("01AGENT  세무대리인".ljust(200) + "\r\n"
            + f"02AAAAAAA{rrn}{name}".ljust(200) + "\r\n").encode("cp949")


class Session:
    ctx = None

    def __init__(self):
        self.asked = []

    async def ensure(self, sites, mode, emit, stop=None):
        self.asked.append(tuple(sites))
        return {}


def run_batch(jobs, fail=()):
    """가짜 단계로 run_batch를 돌린다. 반환: (호출 순서, 로그인 확인 사이트, done 이벤트)."""
    calls, done = [], []
    mods = []
    for m in P.ALL_PHASES:
        async def run(ctx, inp, emit, stop_check=None, _m=m):
            calls.append((inp.name_label, _m.KEY))
            return PhaseResult(_m.KEY, _m.LABEL, ok=(inp.name_label, _m.KEY) not in fail)
        mods.append(types.SimpleNamespace(KEY=m.KEY, LABEL=m.LABEL, SITE=m.SITE, run=run))

    def emit(kind, **kw):
        if kind == "done":
            done.append(kw.get("stopped", ""))
    s = Session()
    with mock.patch.object(P, "ALL_PHASES", mods), \
            mock.patch.object(filed, "remember"), \
            mock.patch.object(filed, "recall", return_value=""):
        asyncio.run(P.run_batch(s, jobs, emit))
    return calls, s.asked, done


class 변환파일(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.d = Path(self.t.name)

    def tearDown(self):
        self.t.cleanup()

    def test_홈택스_파일(self):
        p = self.d / "양도_홍길동_부동산_202611_C116300.01"
        p.write_bytes(yangdo_01())
        o = ersfile.parse_convert_file(p)
        self.assertEqual((o["name"], o["rrn"], o["report_ym"], o["ok"]),
                         ("홍길동", RRN, "202612", True))

    def test_목록은_홈택스와_위택스를_한_줄로_묶는다(self):
        (self.d / "양도_홍길동_부동산_202611_C116300.01").write_bytes(yangdo_01())
        (self.d / "지방소득세_홍길동_부동산_202611_C116300.Y13").write_bytes(wetax_y13())
        rows = ersfile.scan_folder(self.d)
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual((r["name"], r["rrn"], r["trade_ym"], r["asset"]),
                         ("홍길동", RRN, "202611", "부동산"))
        self.assertTrue(r["hometax"].endswith(".01") and r["wetax"].endswith(".Y13"))

    def test_양도월이_다르면_두_줄(self):
        for ym in ("202610", "202611"):
            (self.d / f"양도_홍길동_부동산_{ym}_C116300.01").write_bytes(yangdo_01())
        self.assertEqual(len(ersfile.scan_folder(self.d)), 2)

    def test_모르는_양도_서식코드도_예전처럼_읽는다(self):
        """확정신고 등 코드가 다른 양도 파일을 막으면 안 된다."""
        p = self.d / "양도_홍길동_주식_202611_C999999.01"
        p.write_bytes(yangdo_01(code="C999999"))
        self.assertTrue(ersfile.parse_convert_file(p)["ok"])
        self.assertEqual(len(ersfile.scan_folder(self.d)), 1)


class 실행순서(unittest.TestCase):
    def test_한_명(self):
        calls, asked, done = run_batch([(Inputs(name_label="가"), ALL)])
        self.assertEqual([k for _n, k in calls], ALL)
        self.assertEqual(asked, [("홈택스", "위택스")])
        self.assertEqual(done, [""])

    def test_두_명이면_위택스_납부서는_마지막에_몰아서(self):
        calls, asked, _ = run_batch([(Inputs(name_label="가"), ALL), (Inputs(name_label="나"), ALL)])
        self.assertEqual(calls, [("가", k) for k in ALL[:-1]] + [("나", k) for k in ALL[:-1]]
                         + [("가", ALL[-1]), ("나", ALL[-1])])
        self.assertEqual(asked, [("홈택스", "위택스")] * 2 + [("위택스",)] * 2)

    def test_신고가_실패하면_전체를_멈추고_앞사람_납부서만_뽑는다(self):
        calls, _, done = run_batch(
            [(Inputs(name_label=n), ALL) for n in "가나다"], fail={("나", "hometax_filing")})
        self.assertEqual(calls, [("가", k) for k in ALL[:-1]]
                         + [("나", "hometax_filing"), ("가", "wetax_napbu")])
        self.assertEqual(done, ["filing"])

    def test_출력이_실패해도_계속한다(self):
        calls, _, _ = run_batch([(Inputs(name_label="가"), ALL)], fail={("가", "hometax_docs")})
        self.assertEqual([k for _n, k in calls], ALL)


class 홈택스화면(unittest.TestCase):
    def test_메뉴는_신고납부_양도소득세(self):
        seen = []

        async def sub(page, parent, child, log=print, attempts=5):
            seen.append((parent, child))
            return True
        page = mock.MagicMock()
        page.wait_for_timeout = mock.AsyncMock()
        page.get_by_text.return_value.first.click = mock.AsyncMock()
        quiet = lambda *_a: None
        with mock.patch.object(H, "_open_and_click_submenu", sub), \
                mock.patch.object(H, "reset_to_home", mock.AsyncMock()), \
                mock.patch.object(H, "_click_task_link", mock.AsyncMock(return_value=True)):
            for f in (H.navigate_to_file_convert, H.navigate_to_attach, H.navigate_to_inquiry):
                self.assertTrue(asyncio.run(f(page, quiet)))
        self.assertEqual(seen, [("신고/납부", "양도소득세")] * 3)

    def test_납부서_파일명(self):
        page = mock.MagicMock()
        page.bring_to_front = page.wait_for_timeout = mock.AsyncMock()
        page.evaluate = mock.AsyncMock(return_value=["2027-01-31"])
        loc = page.locator.return_value
        loc.count = mock.AsyncMock(return_value=1)
        loc.first.click = mock.AsyncMock()
        page.get_by_text.return_value.last.click = mock.AsyncMock()
        win = mock.MagicMock()
        win.wait_for_timeout = win.close = mock.AsyncMock()
        ctx = mock.MagicMock(pages=[])
        ctx.expect_page.side_effect = RuntimeError("새 창 없음")
        with mock.patch.object(R, "mark", mock.AsyncMock(return_value="ok")), \
                mock.patch.object(H, "wait_page", mock.AsyncMock(return_value=win)), \
                mock.patch.object(H, "_clipreport_scope", mock.AsyncMock(return_value=object())), \
                mock.patch.object(H, "_clipreport_print", mock.AsyncMock(return_value=True)):
            out = asyncio.run(H.print_napbu(ctx, page, "x", label="홍길동", include_name=True,
                                            log=lambda *_a: None, receipt_no="1"))
        self.assertEqual(out["saved"], ["[납부서]홍길동_양도소득세_27.01.31.pdf"])


class 병합(unittest.TestCase):
    def merge(self, ht, wt, **kw):
        got, logs = [], []
        res = [PhaseResult("hometax_docs", "", ok=True, outputs=ht)]
        if wt is not None:
            res.append(PhaseResult("wetax_docs", "", ok=True, outputs=wt))

        def fake(src, out, log):
            got.append(([Path(s).name for s in src], Path(out).name))
            return False
        with mock.patch.object(P.pdf_save, "merge_pdfs", fake):
            P._merge_documents(res, Inputs(output_dir="x", **kw), logs.append)
        return got, logs

    def test_접수증_신고서_지방세_순서(self):
        got, _ = self.merge(["[접수증]a.pdf", "[신고서]b.pdf"], ["[신고서]c.pdf"])
        self.assertEqual(got, [(["[접수증]a.pdf", "[신고서]b.pdf", "[신고서]c.pdf"],
                                "[접수증&신고서].pdf")])

    def test_지방세가_없으면_병합하지_않는다(self):
        got, logs = self.merge(["[접수증]a.pdf", "[신고서]b.pdf"], None)
        self.assertEqual(got, [])
        self.assertTrue(any("지방세 신고서" in x for x in logs))

    def test_신고서가_0건이면_병합하지_않는다(self):
        got, _ = self.merge(["[접수증]a.pdf"], ["[신고서]c.pdf"])
        self.assertEqual(got, [])


if __name__ == "__main__":
    unittest.main()
