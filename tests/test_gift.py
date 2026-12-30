"""증여세 시험 — 파일 읽기, 증여자별 구분, 없는 단계, 제출 직전 안전장치, 화면 칸.

⚠ 공개 저장소다 — 이름·번호는 전부 지어낸 것만 쓴다.
"""
from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path

import test_gui
import test_inherit as TI
import test_screens
from test_yangdo_unchanged import ALL, run_batch, yangdo_01

from playwright.async_api import async_playwright

from automation import ersfile, hometax as H, taxtypes as T
from automation.phases.base import Inputs

DONEE, DONOR, DONOR2 = "9001011234567", "6001011234567", "4001011234567"      # 지어낸 번호
FNAME = "증여_이수증(이증여)_20261215.01"


def gift_01(donor="이증여", donor_no=DONOR, code="G101500") -> bytes:
    """실제 파일과 같은 위치에 지어낸 값을 넣은 증여 파일."""
    def rec(kind, size, *cells, code=code):
        b = bytearray(b" " * size)
        b[0:9] = (kind + code).encode()
        for pos, val in cells:
            v = val.encode("cp949")
            b[pos:pos + len(v)] = v
        return bytes(b)
    return b"\r\n".join([
        rec("01", 200, (9, DONEE), (58, "박대리")),
        rec("02", 600, (9, DONEE), (22, "이수증"), (254, donor_no), (267, donor), (381, "20261215")),
        rec("03", 550), rec("05", 600, code="G101600")]) + b"\r\n"


class 파일(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.d = Path(self.t.name)
        (self.d / FNAME).write_bytes(gift_01())

    def tearDown(self):
        self.t.cleanup()

    def test_수증자의_이름과_번호를_읽는다(self):
        o = ersfile.parse_convert_file(self.d / FNAME)
        self.assertEqual((o["name"], o["rrn"], o["donor"], o["gift_ymd"], o["ok"]),
                         ("이수증", DONEE, "이증여", "20261215", True))

    def test_세목은_이름이_아니라_내용으로_안다(self):
        p = self.d / "이름바꿈.01"
        p.write_bytes(gift_01())
        self.assertIs(T.detect(p), T.GIFT)

    def test_세_세목이_각자_목록에_나온다(self):
        (self.d / TI.FNAME).write_bytes(TI.inherit_01())
        (self.d / "양도_홍길동_부동산_202611_C116300.01").write_bytes(yangdo_01())
        rows = {r["tax"]: r for r in ersfile.scan_folder(self.d)}
        self.assertEqual(set(rows), {"yangdo", "inherit", "gift"})
        g = rows["gift"]
        self.assertEqual((g["name"], g["trade_ym"], g["other"], g["wetax"]), ("이수증", "20261215", "이증여", ""))
        self.assertEqual((rows["inherit"]["other"], rows["yangdo"]["other"]), ("김상속", ""))

    def test_같은_날_증여자가_둘이면_신고도_둘이다(self):
        (self.d / "증여_이수증(이조부)_20261215.01").write_bytes(gift_01("이조부", DONOR2))
        rows = ersfile.scan_folder(self.d)
        self.assertEqual(sorted(r["other"] for r in rows), ["이조부", "이증여"])
        self.assertTrue(all(r["hometax"] for r in rows))


class 실행(unittest.TestCase):
    def test_증여는_위택스_단계를_돌지_않는다(self):
        calls, asked, _ = run_batch([(Inputs(name_label="증", tax="gift"), ALL)])
        self.assertEqual([k for _n, k in calls], TI.HT)
        self.assertEqual(asked, [("홈택스",)])


class 안전장치(unittest.TestCase):
    def test_증여_파일은_증여로만_신고한다(self):
        run = TI.제출전().run_filing
        self.assertEqual(run(gift_01(), "gift"), (True, 1))
        for content, tax in ((gift_01(), "inherit"), (gift_01(), "yangdo"),
                             (TI.inherit_01(), "gift"), (yangdo_01(), "gift")):
            self.assertEqual(run(content, tax), (False, 0))
        self.assertEqual(run(gift_01(), "gift", confirmed=False), (False, 0))

    def test_증여_줄만_고른다(self):
        t = TI.신고건고르기()
        gift = ("333-2026-2-333333333333", "2026-12-30 14:00:00", "증여세 정기신고")
        self.assertEqual(t.pick([t.YD, t.IH], "증여"), "")
        self.assertEqual(t.pick([t.YD, t.IH, gift], "증여"), gift[0])

    def test_파일_이름_대조(self):
        self.assertTrue(H.same_convert_file("증여_이수증(이증여)_20261215 (2).01", FNAME))
        self.assertTrue(H.same_convert_file(FNAME, FNAME))
        self.assertFalse(H.same_convert_file("증여_이수증(이조부)_20261215.01", FNAME))


class 한장짜리납부서(unittest.TestCase):
    """납부서가 한 장이면 목록 없이 바로 열린다(2026-12-30 실제 화면) — Chromium을 숨겨서 본다."""

    BILL = " ".join("영수증서(납세자용) 세목명 증여세 10,000 납부기한 2027년 03월 31일")

    def look(self, bodies, main="", tax=T.GIFT):
        """본 화면 + 출력 창들을 띄우고 (납부기한, 고른 창의 글, 정리한 뒤 남은 창 수)."""
        def serve(body):
            return lambda route: route.fulfill(content_type="text/html; charset=utf-8", body=f"<body>{body}</body>")

        async def go():
            async with async_playwright() as pw:
                try:
                    b = await pw.chromium.launch(headless=True, channel="chromium")
                except Exception as e:  # noqa: BLE001
                    raise unittest.SkipTest(f"Chromium을 띄울 수 없음: {str(e)[:80]}")
                ctx = await b.new_context()
                page = await ctx.new_page()
                await page.set_content(main or "<p>증여세 신고</p>")
                for i, body in enumerate(bodies):
                    url = f"https://report.test/{i}/clipreport.do"
                    await ctx.route(url, serve(body))
                    await (await ctx.new_page()).goto(url)
                dues, win = await H._napbu_list_or_direct(ctx, page, tax, timeout=1)
                picked = (await win.inner_text("body")).replace(" ", "") if win else ""
                await H._close_reports(ctx)
                left = len(ctx.pages)
                await b.close()
                return dues, picked, left
        return asyncio.run(go())

    def test_바로_열린_납부서를_찾는다(self):
        dues, picked, left = self.look(["증여세 신고서 접수증 납부기한 2027년 01월 01일", self.BILL])
        self.assertEqual(dues, ["2027-03-31"])
        self.assertTrue(picked.startswith("영수증서"))
        self.assertEqual(left, 1, "남은 출력 창은 모두 닫힌다")

    def test_다른_세목의_납부서는_쓰지_않는다(self):
        self.assertEqual(self.look([self.BILL], tax=T.INHERIT)[:2], ([], ""))

    def test_목록이_있으면_목록을_쓴다(self):
        self.assertEqual(self.look([self.BILL], main=test_screens.INHERIT_NAPBU)[:2],
                         (["2027-03-02", "2027-05-03"], ""))

    def test_양도는_예전_방식_그대로다(self):
        self.assertFalse(T.YANGDO.napbu_expected)
        self.assertTrue(T.GIFT.napbu_expected and T.INHERIT.napbu_expected)


class 증여화면(test_gui.화면):
    """화면 시험의 준비를 그대로 쓰고, 물려받은 시험은 여기서 다시 돌리지 않는다."""

    def test_증여를_고르면_위택스가_잠기고_수증자를_적어_준다(self):
        (self.d / FNAME).write_bytes(gift_01())
        row = next(r for r in ersfile.scan_folder(self.d) if r["tax"] == "gift")
        self.a._on_people_picked([row, self.rows["inherit"], self.rows["yangdo"]], "")
        self.assertEqual(self.cells(0), ["idle", "na", "idle", "idle", "na", "idle", "na"])
        self.assertEqual([self.a._tax_note(p) for p in self.a.people],
                         ["수증자 · 증여자 이증여", "피상속인 · 번호는 대표상속인 김상속", ""])
        self.assertEqual(self.jobs(), [("이수증", "gift", TI.HT), ("김가상", "inherit", TI.HT),
                                       ("홍길동", "yangdo", ALL)])

    def test_찾기로_증여_파일을_고르면_세목이_따라간다(self):
        (self.d / FNAME).write_bytes(gift_01())
        pv = self.a.people[0]
        pv["hometax"].set(str(self.d / FNAME))
        self.root.update()
        self.assertEqual((pv["tax"].get(), pv["other"].get(), self.on(0)), ("gift", "이증여", TI.HT))


for _n in dir(test_gui.화면):
    if _n.startswith("test_"):
        setattr(증여화면, _n, None)


def load_tests(loader, _tests, _pattern):
    mine = (파일, 실행, 안전장치, 한장짜리납부서, 증여화면)
    return unittest.TestSuite(loader.loadTestsFromTestCase(c) for c in mine)


if __name__ == "__main__":
    unittest.main()
