"""상속세 시험 — 파일 읽기, 없는 단계, 제출 직전 안전장치.

⚠ 공개 저장소다 — 이름·번호는 전부 지어낸 것만 쓴다.
"""
from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_yangdo_unchanged import ALL, RRN, run_batch, yangdo_01

from automation import ersfile, hometax as H, pipeline as P, taxtypes as T
from automation import browser as B, rowpick as R
from automation.phases import hometax_filing
from automation.phases.base import Inputs, PhaseResult

HEIR = "8505052345678"         # 지어낸 번호
DEAD = "4001011234567"
HT = ["hometax_filing", "hometax_attach", "hometax_docs", "hometax_napbu"]
FNAME = "상속_김가상_20260816_G101000.01"


def inherit_01(code="G101000") -> bytes:
    """실제 파일과 같은 위치에 지어낸 값을 넣은 상속 파일."""
    def rec(kind, size, *cells):
        b = bytearray(b" " * size)
        b[0:9] = (kind + code).encode()
        for pos, val in cells:
            v = val.encode("cp949")
            b[pos:pos + len(v)] = v
        return bytes(b)
    return b"\r\n".join([
        rec("01", 200, (9, HEIR), (22, "123456"), (58, "박대리")),
        rec("02", 700, (9, "김상속"), (39, HEIR), (209, "김가상"), (239, DEAD), (369, "20260816")),
        rec("03", 700)]) + b"\r\n"


class 파일(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.d = Path(self.t.name)
        (self.d / FNAME).write_bytes(inherit_01())

    def tearDown(self):
        self.t.cleanup()

    def test_피상속인_이름과_대표상속인_번호를_읽는다(self):
        o = ersfile.parse_convert_file(self.d / FNAME)
        self.assertEqual((o["name"], o["heir"], o["rrn"], o["death_ymd"], o["ok"]),
                         ("김가상", "김상속", HEIR, "20260816", True))

    def test_세목은_이름이_아니라_내용으로_안다(self):
        p = self.d / "이름바꿈.01"
        p.write_bytes(inherit_01())
        self.assertIs(T.detect(p), T.INHERIT)
        q = self.d / "상속_처럼보임.01"
        q.write_bytes(yangdo_01())
        self.assertIs(T.detect(q), T.YANGDO)

    def test_목록에_양도와_섞여_각자_세목으로_나온다(self):
        (self.d / "양도_홍길동_부동산_202611_C116300.01").write_bytes(yangdo_01())
        rows = {r["tax"]: r for r in ersfile.scan_folder(self.d)}
        self.assertEqual(set(rows), {"yangdo", "inherit"})
        self.assertEqual((rows["inherit"]["name"], rows["inherit"]["trade_ym"], rows["inherit"]["wetax"]),
                         ("김가상", "20260816", ""))

    def test_같은_사람의_양도와_상속은_합쳐지지_않는다(self):
        (self.d / "양도_김상속_부동산_202608_C116300.01").write_bytes(yangdo_01("김상속", HEIR))
        self.assertEqual(len(ersfile.scan_folder(self.d)), 2)

    def test_모르는_상속_증여_계열_파일은_목록에_없다(self):
        (self.d / "증여_이증여_20260816_X000000.01").write_bytes(inherit_01("G999999"))
        self.assertEqual([r["tax"] for r in ersfile.scan_folder(self.d)], ["inherit"])


class 실행(unittest.TestCase):
    def test_상속은_위택스_단계를_돌지_않는다(self):
        calls, asked, _ = run_batch([(Inputs(name_label="상", tax="inherit"), ALL)])
        self.assertEqual([k for _n, k in calls], HT)
        self.assertEqual(asked, [("홈택스",)])

    def test_섞이면_시작할_때_필요한_사이트를_모두_확인한다(self):
        calls, asked, _ = run_batch([(Inputs(name_label="상", tax="inherit"), ALL),
                                     (Inputs(name_label="양"), ALL)])
        self.assertEqual(asked[0], ("홈택스", "위택스"))
        self.assertEqual(calls, [("상", k) for k in HT] + [("양", k) for k in ALL])

    def test_상속_신고가_실패하면_다음_양도도_멈춘다(self):
        calls, _, done = run_batch([(Inputs(name_label="상", tax="inherit"), ALL),
                                    (Inputs(name_label="양"), ALL)], fail={("상", "hometax_filing")})
        self.assertEqual((calls, done), ([("상", "hometax_filing")], ["filing"]))

    def test_병합은_지방세_없이도_된다(self):
        got = []
        with mock.patch.object(P.pdf_save, "merge_pdfs", lambda s, o, log: got.append(len(s))):
            P._merge_documents([PhaseResult("hometax_docs", "", ok=True,
                                            outputs=["[접수증]a.pdf", "[신고서]b.pdf"])],
                               Inputs(output_dir="x", tax="inherit"), lambda *_a: None)
        self.assertEqual(got, [2])


class 파일이름대조(unittest.TestCase):
    def test_홈택스가_붙인_번호는_떼고_본다(self):
        self.assertTrue(H.same_convert_file("상속_김가상_20260816_G101000 (3).01", "C:/x/" + FNAME))
        self.assertTrue(H.same_convert_file(FNAME, FNAME))
        self.assertFalse(H.same_convert_file("상속_이다름_20260816_G101000.01", FNAME))
        self.assertFalse(H.same_convert_file("", FNAME))

    DONE = "[내용검증하기]가 완료 되었습니다."

    def confirm(self, shown, before, body=DONE):
        page = mock.MagicMock()
        page.evaluate = mock.AsyncMock(return_value=shown)
        page.locator.return_value.inner_text = mock.AsyncMock(return_value=body)
        page.wait_for_timeout = mock.AsyncMock()
        return asyncio.run(H.confirm_verified_file(page, FNAME, before, lambda *_a: None, timeout=0))

    def test_방금_검증한_결과만_통과한다(self):
        two, three = FNAME.replace(".01", " (2).01"), FNAME.replace(".01", " (3).01")
        self.assertTrue(self.confirm(three, two))
        self.assertTrue(self.confirm(FNAME, ""))
        self.assertFalse(self.confirm(two, two), "예전 결과가 그대로 남은 경우")
        self.assertFalse(self.confirm("상속_이다름_20260101_G101000.01", ""), "다른 파일의 결과")
        self.assertFalse(self.confirm(three, two, "검증 중입니다 " + self.DONE), "아직 도는 중")
        self.assertFalse(self.confirm(three, two, ""), "완료 문구 없음")


class 신고건고르기(unittest.TestCase):
    """접수번호를 모를 때 남의(다른 세목의) 줄을 집지 않아야 한다."""

    def pick(self, rows, word, receipt="", now=False):
        rs = [{"receipt": r, "when": w, "text": t, "labels": []} for r, w, t in rows]
        with mock.patch.object(R, "wait_rows", mock.AsyncMock(return_value=rs)):
            return asyncio.run(R.resolve(None, receipt, now, lambda *_a: None, must_have=word))

    YD = ("111-2026-2-111111111111", "2026-12-22 15:00:00", "양도소득세 예정신고")
    IH = ("222-2026-2-222222222222", "2026-12-22 14:00:00", "상속세 정기신고")

    def test_상속은_양도_줄_하나만_있으면_멈춘다(self):
        self.assertEqual(self.pick([self.YD], "상속"), "")
        self.assertEqual(self.pick([self.YD], "상속", now=True), "")

    def test_상속은_상속_줄을_고른다(self):
        self.assertEqual(self.pick([self.YD, self.IH], "상속"), self.IH[0])
        self.assertEqual(self.pick([self.YD, self.IH], "상속", now=True), self.IH[0])

    def test_접수번호를_알면_그_줄(self):
        self.assertEqual(self.pick([self.YD, self.IH], "상속", self.IH[0]), self.IH[0])
        self.assertEqual(self.pick([self.YD], "상속", self.IH[0]), "")

    def test_양도는_예전과_같다(self):
        self.assertEqual(self.pick([self.YD], ""), self.YD[0])
        self.assertEqual(self.pick([self.YD, self.IH], ""), "")
        self.assertEqual(self.pick([self.YD, self.IH], "", now=True), self.YD[0])


class 제출확인창(unittest.TestCase):
    """[전자파일 제출하기] 뒤의 확인 창과 접수증 판정."""

    def submit(self, tax, receipt_text):
        clicked = []

        async def confirm(page, must_contain, log=print, timeout=4.0):
            clicked.append(must_contain)
            return True
        win = mock.MagicMock(is_visible=mock.AsyncMock(return_value=True),
                             inner_text=mock.AsyncMock(return_value=receipt_text))
        page = mock.MagicMock()
        page.wait_for_timeout = mock.AsyncMock()
        page.get_by_text.return_value.first.click = mock.AsyncMock()
        page.locator.return_value.inner_text = mock.AsyncMock(return_value="")
        frame = mock.MagicMock()
        frame.locator.return_value.count = mock.AsyncMock(return_value=1)
        frame.locator.return_value.nth.return_value = win
        page.frames = [frame]
        with mock.patch.object(H, "_click_modal_confirm", confirm):
            ok = asyncio.run(H.submit_filing(page, lambda *_a: None, tax))
        return ok, clicked

    FILLED = "상속세 신고서 접수증(파일변환) 정상건수 1건 222-2026-2-222222222222"

    def test_상속은_확인_창_두_개를_차례로_누른다(self):
        self.assertEqual(self.submit(T.INHERIT, self.FILLED),
                         (True, ["정상 변환된 신고서를 제출", "신고서를 제출하시겠습니까"]))

    def test_상속은_접수번호가_없는_빈_접수증을_성공으로_보지_않는다(self):
        self.assertFalse(self.submit(T.INHERIT, "신고서 접수증 (파일변환) 총 신고건수 0건")[0])

    def test_양도는_예전과_같다(self):
        self.assertEqual(self.submit(T.YANGDO, "신고서 접수증 (파일변환)"), (True, ["제출"]))


class 제출전(unittest.TestCase):
    """신고 단계가 제출까지 가면 안 되는 경우 — submit_filing이 불리지 않아야 한다."""

    def run_filing(self, content, tax, confirmed=True, error=False, auto=True):
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / FNAME
            f.write_bytes(content)
            submit = mock.AsyncMock(return_value=True)
            page = mock.MagicMock()
            page.bring_to_front = mock.AsyncMock()
            A = mock.AsyncMock
            with mock.patch.object(B, "find_page", return_value=page), mock.patch.multiple(
                    H, navigate_to_file_convert=A(return_value=True), handle_prev_record_modal=A(),
                    inject_convert_file=A(return_value=True), verify_and_wait=A(return_value="완료"),
                    verified_file_name=A(return_value=""), confirm_verified_file=A(return_value=confirmed),
                    content_check_error=A(return_value=error), check_and_save_warnings=A(return_value=0),
                    submit_filing=submit), mock.patch.object(
                    hometax_filing.R, "read_from_modals", A(return_value="1")):
                res = asyncio.run(hometax_filing.run(
                    None, Inputs(hometax_convert_file=str(f), tax=tax, auto_submit=auto), lambda *a, **k: None))
            return res.ok, submit.await_count

    def test_정상이면_한_번_제출한다(self):
        self.assertEqual(self.run_filing(inherit_01(), "inherit"), (True, 1))
        self.assertEqual(self.run_filing(yangdo_01(), "yangdo"), (True, 1))

    def test_세목이_다른_파일은_제출하지_않는다(self):
        self.assertEqual(self.run_filing(inherit_01(), "yangdo"), (False, 0))
        self.assertEqual(self.run_filing(yangdo_01(), "inherit"), (False, 0))

    def test_방금_올린_파일의_결과가_아니면_제출하지_않는다(self):
        self.assertEqual(self.run_filing(inherit_01(), "inherit", confirmed=False), (False, 0))

    def test_검증만_모드는_제출하지_않는다(self):
        self.assertEqual(self.run_filing(inherit_01(), "inherit", auto=False), (True, 0))

    def test_내용검증_오류면_제출하지_않는다(self):
        self.assertEqual(self.run_filing(inherit_01(), "inherit", error=True), (False, 0))


if __name__ == "__main__":
    unittest.main()
