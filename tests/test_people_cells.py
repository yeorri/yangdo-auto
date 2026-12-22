"""단계 칸이 사람을 따라가는지, 상속·증여 파일이 양도 신고에 섞이지 않는지 (v1.1.8).

실행:  python -m unittest discover -s tests
창을 숨긴 채 띄우고 브라우저는 열지 않는다. ⚠ 공개 저장소다 — 이름·번호는 전부 지어낸 것만 쓴다.
"""
from __future__ import annotations

import asyncio
import sys
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import gui  # noqa: E402
from automation import browser as B, ersfile  # noqa: E402
from automation.phases import ALL_PHASES, hometax_filing  # noqa: E402
from automation.phases.base import Inputs  # noqa: E402

ALL = [m.KEY for m in ALL_PHASES]
F = "hometax_filing"


def rec(code: str, name: str = "홍길동") -> bytes:
    return (f"01{code}9001011234567202612{name}".ljust(300) + "\r\n").encode("cp949")


class 단계칸(unittest.TestCase):
    def setUp(self):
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

    def pick(self, *names):
        self.a._on_people_picked([dict(name=n, rrn=f"900101123456{i}", hometax=f"{n}.01", wetax=f"{n}.Y13")
                                  for i, n in enumerate(names)], "")

    def on(self, i):
        return [k for k in ALL if self.a._cell_vars[(k, i)].get()]

    def st(self, i, key=F):
        return self.a._cells[(key, i)].status

    def start(self):
        """[시작]을 누르고 실행기로 넘어간 (성명, 단계)를 돌려준다. 실행 중 상태로 남는다."""
        got = []

        async def fake(session, jobs, emit, stop_check=None):
            got.extend((inp.name_label, keys) for inp, keys in jobs)

        def run_now(coro, _loop):
            try:
                coro.send(None)
            except StopIteration:
                pass
            return mock.MagicMock()
        self.a.session, self.a.session_loop = mock.MagicMock(), mock.MagicMock()
        with mock.patch.object(gui, "run_batch", fake), mock.patch.object(self.a, "_ensure_session"), \
                mock.patch.object(gui.asyncio, "run_coroutine_threadsafe", run_now), \
                mock.patch.object(gui, "messagebox"):
            self.a._start()
        return got

    def test_끝난_사람을_지워도_다음_사람_신고가_빠지지_않는다(self):
        self.pick("가", "나")
        for k in ALL:
            self.a._set_phase(k, "ok", 0)
        self.a._remove_person(0)
        self.assertEqual((self.on(0), self.st(0)), (ALL, "idle"))
        self.assertEqual(self.start(), [("나", ALL)])

    def test_앞사람을_지워도_뒷사람의_결과와_꺼_둔_칸은_남는다(self):
        self.pick("가", "나")
        self.a._set_phase(F, "ok", 1)
        self.a._cells[("wetax_napbu", 1)]._click(None)
        self.a._remove_person(0)
        self.assertEqual((self.st(0), self.on(0)), ("ok", ALL[1:-1]))

    def test_사람을_추가해도_앞사람_결과는_남는다(self):
        self.pick("가")
        self.a._set_phase(F, "ok", 0)
        self.a.people.append(self.a._new_person(dict(name="나", rrn="1", hometax="나.01", wetax="나.Y13")))
        self.a._render_people()
        self.assertEqual((self.st(0), self.st(1), self.on(1)), ("ok", "idle", ALL))

    def test_앞의_빈칸에_입력하면_칸이_새로_생기고_뒷사람_결과는_그대로(self):
        self.a.people.append(self.a._new_person(dict(name="나", rrn="1", hometax="나.01", wetax="나.Y13")))
        self.a._render_people()
        self.a._set_phase(F, "ok", 0)
        self.a.people[0]["name"].set("가")
        self.assertEqual((self.st(0), self.on(0)), ("idle", ALL))
        self.assertEqual(self.st(1), "ok")

    def test_실행_중에_앞사람을_지워도_결과가_제_사람에게_간다(self):
        self.pick("가", "나", "다")
        self.start()
        self.a._remove_person(0)                 # 실행기는 계속 처음 순서(나=1, 다=2)로 알려 온다
        self.a._set_phase(F, "ok", 1)
        self.a._set_phase(F, "run", 2)
        self.a._set_phase(F, "ok", 0)            # 지운 사람 — 표시할 칸이 없다
        self.assertEqual((self.st(0), self.st(1)), ("ok", "run"))

    def test_아무도_없을_때_꺼_둔_칸은_첫_사람에게_이어진다(self):
        self.a._toggle_row("wetax_napbu")
        self.pick("가")
        self.assertEqual(self.on(0), ALL[:-1])

    def test_모두_지우면_칸이_처음_상태로_돌아온다(self):
        self.pick("가")
        self.a._set_phase(F, "ok", 0)
        self.a._clear_people()
        self.assertEqual((self.st(0), self.on(0)), ("idle", ALL))


class 다른세목(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.d = Path(self.t.name)
        self.addCleanup(self.t.cleanup)

    def put(self, name, code):
        p = self.d / name
        p.write_bytes(rec(code))
        return p

    def test_상속_증여_파일은_목록에_없다(self):
        self.put("양도_홍길동_부동산_202611_C116300.01", "C116300")
        self.put("상속_김가상_20260816_G101000.01", "G101000")
        self.put("증여_이증여_20260816_X000000.01", "X000000")      # 이름으로 안다
        self.put("이름바꿈.01", "G101000")                          # 내용으로 안다
        self.assertEqual([Path(r["hometax"]).name for r in ersfile.scan_folder(self.d)],
                         ["양도_홍길동_부동산_202611_C116300.01"])

    def test_코드를_모르는_양도_파일은_그대로_나온다(self):
        self.put("양도_홍길동_주식_202611_C999999.01", "C999999")
        self.put("이름바꿈.01", "C999999")
        self.assertFalse(any(ersfile.is_other_tax(p) for p in self.d.iterdir()))
        self.assertTrue(ersfile.scan_folder(self.d))

    def test_찾기로_직접_골라도_신고하지_않는다(self):
        p = self.put("상속_김가상_20260816_G101000.01", "G101000")
        with mock.patch.object(B, "find_page") as page:
            res = asyncio.run(hometax_filing.run(None, Inputs(hometax_convert_file=str(p)),
                                                 lambda *a, **k: None))
        self.assertFalse(res.ok)
        page.assert_not_called()


if __name__ == "__main__":
    unittest.main()
