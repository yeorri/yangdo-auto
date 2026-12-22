"""화면 시험 — 창을 숨긴 채 띄워 단계 칸·필수 입력·실행 목록을 본다. 브라우저는 열지 않는다.

⚠ 공개 저장소다 — 이름·번호는 전부 지어낸 것만 쓴다.
"""
from __future__ import annotations

import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

from test_inherit import FNAME, HEIR, HT, inherit_01
from test_yangdo_unchanged import ALL, RRN, wetax_y13, yangdo_01

import gui
from automation import ersfile

FILING = ("hometax_filing", "wetax_filing")


class 화면(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.d = Path(self.t.name)
        (self.d / FNAME).write_bytes(inherit_01())
        (self.d / "양도_홍길동_부동산_202611_C116300.01").write_bytes(yangdo_01())
        (self.d / "지방소득세_홍길동_부동산_202611_C116300.Y13").write_bytes(wetax_y13())
        self.rows = {r["tax"]: r for r in ersfile.scan_folder(self.d)}
        for target, name, kw in ((gui.updater, "check_async", {}),
                                 (gui.browser_setup, "browsers_ready", {"return_value": True}),
                                 (gui, "load_settings", {"return_value": {}}),
                                 (gui, "save_settings", {}),
                                 (gui.filed, "when", {"return_value": ""})):
            p = mock.patch.object(target, name, **kw)
            p.start()
            self.addCleanup(p.stop)
        self.root = tk.Tk()
        self.root.withdraw()
        self.a = gui.App(self.root)
        self.root.update()

    def tearDown(self):
        for job in self.root.tk.splitlist(self.root.tk.call("after", "info")):
            self.root.after_cancel(job)
        self.root.destroy()
        self.t.cleanup()

    def cells(self, i, keys=ALL):
        return [self.a._cells[(k, i)].status for k in keys]

    def on(self, i):
        return [k for k in ALL if self.a._cell_vars[(k, i)].get()]

    def jobs(self):
        """[시작]을 눌렀을 때 실행기로 넘어가는 (성명, 세목, 단계) 목록."""
        got = []

        async def fake(session, jobs, emit, stop_check=None):
            got.extend((inp.name_label, inp.tax, keys) for inp, keys in jobs)

        def run_now(coro, _loop):
            try:
                coro.send(None)
            except StopIteration:
                pass
            return mock.MagicMock()
        self.a.session, self.a.session_loop = mock.MagicMock(), mock.MagicMock()
        with mock.patch.object(gui, "run_batch", fake), \
                mock.patch.object(self.a, "_ensure_session"), \
                mock.patch.object(gui.asyncio, "run_coroutine_threadsafe", run_now), \
                mock.patch.object(gui, "messagebox"):
            self.a._start()
        self.a._set_busy(False)
        return got

    def test_섞어_고르면_상속은_없는_단계가_잠긴다(self):
        self.a._on_people_picked([self.rows["inherit"], self.rows["yangdo"]], "")
        self.assertEqual(self.on(0), HT)
        self.assertEqual(self.on(1), ALL)
        self.assertEqual(self.cells(0), ["idle", "na", "idle", "idle", "na", "idle", "na"])
        self.assertEqual(self.jobs(), [("김가상", "inherit", HT), ("홍길동", "yangdo", ALL)])

    def test_상속만_고르면_위택스_입력을_요구하지_않는다(self):
        self.a._on_people_picked([self.rows["inherit"]], "")
        self.assertEqual(self.a._missing(), ["김가상: 부속서류 폴더", "김가상: PDF 저장 폴더"])
        self.a.people[0]["attach"].set(str(self.d))
        self.a.people[0]["outdir"].set(str(self.d))
        self.assertEqual(self.a._missing(), [])

    def test_양도만_고르면_필요한_입력은_예전과_같다(self):
        self.a._on_people_picked([self.rows["yangdo"]], "")
        self.assertEqual(self.a._missing(), ["홍길동: 부속서류 폴더", "홍길동: PDF 저장 폴더"])
        self.a.people[0]["wetax"].set("")
        self.assertIn("홍길동: 위택스 변환파일", self.a._missing())

    def test_줄_전체를_켜도_잠긴_칸은_켜지지_않는다(self):
        self.a._on_people_picked([self.rows["inherit"], self.rows["yangdo"]], "")
        for _ in range(2):
            for k in ALL:
                self.a._toggle_row(k)
        self.assertEqual((self.on(0), self.on(1)), (HT, ALL))
        self.a._cells[("wetax_filing", 0)]._click(None)
        self.assertEqual(self.on(0), HT)

    def test_찾기로_파일을_바꾸면_세목이_따라간다(self):
        pv = self.a.people[0]
        pv["name"].set("홍길동")
        pv["wetax"].set("x.Y13")
        pv["hometax"].set(self.rows["inherit"]["hometax"])
        self.root.update()
        self.assertEqual((pv["tax"].get(), pv["wetax"].get(), self.on(0)), ("inherit", "", HT))
        pv["hometax"].set(self.rows["yangdo"]["hometax"])
        self.root.update()
        self.assertEqual((pv["tax"].get(), self.on(0)), ("yangdo", ALL))

    def test_지원하지_않는_파일이면_시작할_수_없다(self):
        g = self.d / "증여_이증여_20260816_X000000.01"
        g.write_bytes(inherit_01("G999999"))
        self.a.people[0]["hometax"].set(str(g))
        self.assertTrue(any("지원하지 않는" in m for m in self.a._missing()))

    def test_끝난_사람을_지워도_다음_사람_신고가_빠지지_않는다(self):
        for first, second in (("inherit", "yangdo"), ("yangdo", "inherit")):
            self.a._clear_people()
            self.a._on_people_picked([self.rows[first], self.rows[second]], "")
            for k in FILING:
                if self.a._cell_vars[(k, 0)].get():
                    self.a._set_phase(k, "ok", 0)
            self.a._remove_person(0)
            self.assertEqual(self.on(0), ALL if second == "yangdo" else HT)
            self.assertNotIn("ok", self.cells(0))

    def test_앞사람을_지워도_뒷사람의_결과는_남는다(self):
        self.a._on_people_picked([self.rows["inherit"], self.rows["yangdo"]], "")
        self.a._set_phase("hometax_filing", "ok", 1)
        self.a._remove_person(0)
        self.assertEqual(self.cells(0, ["hometax_filing"]), ["ok"])
        self.assertNotIn("hometax_filing", self.on(0))

    def test_빈칸에_직접_입력한_양도가_상속_칸을_물려받지_않는다(self):
        self.a.people.append(self.a._new_person(self.rows["inherit"]))
        self.a._render_people()
        self.a.people[0]["name"].set("홍길동")
        self.assertEqual((self.on(0), self.on(1)), (ALL, HT))

    def test_아무도_없을_때_꺼_둔_칸은_첫_사람에게_이어진다(self):
        self.a._toggle_row("wetax_napbu")
        self.a._on_people_picked([self.rows["yangdo"]], "")
        self.assertEqual(self.on(0), ALL[:-1])

    def test_선택창에_양도와_상속이_함께_나온다(self):
        w = gui.PersonPicker(self.root, str(self.d), lambda *_a: None)
        self.root.update()

        def texts(x):
            out = [x.cget("text")] if isinstance(x, tk.Label) else []
            return out + [s for c in x.winfo_children() for s in texts(c)]
        shown = texts(w)
        w.destroy()
        for s in ("양도", "상속", "홍길동", "김가상"):
            self.assertIn(s, shown)


if __name__ == "__main__":
    unittest.main()
