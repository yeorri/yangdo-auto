"""변환파일을 홈택스에 올려 [파일검증하기]까지만 돌린다 — 제출하지 않는다(auto_submit=False).

실제 앱 코드(hometax_filing)를 그대로 쓰므로, 새 세목·새 화면에서 메뉴·업로드·검증 읽기가
맞는지 제출 없이 확인할 때 쓴다. 세목은 파일 내용으로 정한다. 로그인은 사람이 직접 한다.

실행:  python tools/run_verify_only.py "C:\\ERSDATA\\....01"
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from playwright.async_api import async_playwright

from automation import browser as B, taxtypes
from automation.phases import hometax_filing
from automation.phases.base import Inputs


async def wait_login(page, timeout: int = 600) -> bool:
    """[로그아웃] **버튼**이 보일 때까지. 로그인 화면 안내문에도 '로그아웃'이 있어 본문 글자로는 못 본다."""
    for _ in range(timeout // 2):
        try:
            btn = page.get_by_text("로그아웃", exact=True)
            for i in range(await btn.count()):
                if await btn.nth(i).is_visible():
                    return True
        except Exception:
            pass
        await asyncio.sleep(2)
    return False


async def main(path: str):
    tax = taxtypes.detect(path) if Path(path).is_file() else None
    if tax is None:
        print("[!] 변환파일이 없거나 지원하지 않는 세목입니다.")
        return
    async with async_playwright() as pw:
        ctx = await B.launch(pw)
        await B.setup_context(ctx, [])
        page = (await B.open_homepages(ctx, ["홈택스"]))["홈택스"]
        print(f"[i] {tax.label} — 열린 창에서 홈택스에 로그인해 주세요(최대 10분).")
        if not await wait_login(page):
            print("[!] 로그인이 확인되지 않아 끝냅니다.")
        else:
            res = await hometax_filing.run(
                ctx, Inputs(tax=tax.key, hometax_convert_file=path, auto_submit=False),
                lambda kind, **kw: print(kw.get("text", "")) if kind == "log" else None)
            print(f"[결과] {'성공' if res.ok else '실패'} — {res.reason} (제출하지 않음)")
            print("[i] 60초 뒤 창을 닫습니다.")
            await asyncio.sleep(60)
        await ctx.close()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    asyncio.run(main(sys.argv[1]))
