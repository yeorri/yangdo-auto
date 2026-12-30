"""홈택스 화면을 흉내 낸 HTML에서 납부서·신고서 목록을 제대로 읽는지 — Chromium을 숨겨서 띄운다.

구조는 2026-12-22 상속세 실제 화면을 본떴다. ⚠ 공개 저장소다 — 이름·번호는 전부 지어낸 것만 쓴다.
"""
from __future__ import annotations

import unittest

import test_yangdo_unchanged  # noqa: F401  (저장소 경로 설정)
from playwright.sync_api import sync_playwright

from automation import hometax as H

INQUIRY = """<div class="w2window">신고내역 조회 <table><tr><td>2026-12-22 15:00:00</td>
  <td><a>222-2026-2-222222222222</a></td><td><button>보기</button></td><td><button>보기</button></td></tr></table></div>"""
ROWS = "".join(f"<tr><td>2026년8월</td><td>1,000</td><td>{d}</td><td><button>보기</button></td></tr>"
               for d in ("2027-03-02", "2027-05-03"))
INHERIT_NAPBU = f'{INQUIRY}<div class="w2window">납부서 목록 <table>{ROWS}</table></div>'
YANGDO_NAPBU = f"""{INQUIRY}<div class="w2window">납부서 목록 <table><tr><td>2027-01-31</td>
  <td><img alt="납부서" width="20" height="20"></td></tr></table></div>"""
NAMES = ["상속세과세표준신고 및 자진납부계산서", "배우자 상속공제 명세서", "금융재산 상속공제 신고서"]
REPORTS = ("<ul><li>상속세 신고서 미리보기 하신 후 인쇄하실 수 있습니다.</li></ul>신고서 목록<ul>"
           + "".join(f"<li><a>{n}</a></li>" for n in NAMES) + "</ul>")


class 화면읽기(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw = sync_playwright().start()
        try:
            cls.b = cls.pw.chromium.launch(headless=True, channel="chromium")
        except Exception as e:  # noqa: BLE001
            cls.pw.stop()
            raise unittest.SkipTest(f"Chromium을 띄울 수 없음: {str(e)[:80]}")
        cls.page = cls.b.new_page()

    @classmethod
    def tearDownClass(cls):
        cls.b.close()
        cls.pw.stop()

    def read(self, html, js):
        self.page.set_content(html)
        return self.page.evaluate(js)

    def marked(self):
        return self.page.evaluate("""() => [...document.querySelectorAll('[data-yd-nap]')].map(e =>
            e.tagName + (e.closest('.w2window').innerText.includes('납부서 목록') ? ':목록' : ':조회'))""")

    def test_상속_납부서는_목록_창의_보기_버튼만_쓴다(self):
        self.assertEqual(self.read(INHERIT_NAPBU, H._NAPBU_LIST_JS), ["2027-03-02", "2027-05-03"])
        self.assertEqual(self.marked(), ["BUTTON:목록"] * 2)

    def test_양도_납부서는_예전처럼_아이콘을_쓴다(self):
        self.assertEqual(self.read(YANGDO_NAPBU, H._NAPBU_LIST_JS), ["2027-01-31"])
        self.assertEqual(self.marked(), ["IMG:목록"])

    def test_납부서가_없으면_뒤에_깔린_조회_창의_보기를_집지_않는다(self):
        self.assertEqual(self.read(INQUIRY + '<div class="w2window">납부서 목록</div>', H._NAPBU_LIST_JS), [])

    def test_상속_신고서는_이름과_상관없이_목록_전체를_뽑는다(self):
        self.assertEqual(self.read(REPORTS, H._REPORT_WHOLE_LIST_JS), NAMES)

    def test_증여_신고서는_긴_이름도_빠지지_않는다(self):
        names = ["증여세과세표준신고 및 자진납부계산서 (기본세율 적용 증여재산 신고용 )", "증여재산평가 및 과세가액 명세서"]
        html = "신고서 목록<ul>" + "".join(f"<li><a>{n}</a></li>" for n in names) + "</ul>"
        self.assertEqual(self.read(html, H._REPORT_WHOLE_LIST_JS), names)

    def test_양도_신고서_조건은_그대로다(self):
        self.assertEqual(self.read(REPORTS, H._REPORT_LIST_JS), NAMES[:2])


if __name__ == "__main__":
    unittest.main()
