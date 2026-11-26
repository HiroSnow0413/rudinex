"""部屋の画面を確かめるスクリプト（開発用）。

Rudinex のサーバーをこのプロセスの中で立て、知らせ（SSE）を直接流して、
ブラウザ（Playwright）で画面の状態を調べます。本物の AI は呼びません。

  uv run --with playwright==1.61.0 python dev/check_room.py            すべての確認
  uv run --with playwright==1.61.0 python dev/check_room.py static     名前を指定

スクリーンショットは dev/out/ に保存します（git の管理外）。
"""

import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

from playwright.sync_api import sync_playwright

from rudinex.server import make_server

OUT = Path(__file__).parent / "out"
TOKEN = "check"
CHECKS = {}


def check(fn):
    CHECKS[fn.__name__.removeprefix("check_")] = fn
    return fn


class Room:
    """1つの確認で使う、サーバーとブラウザのページ。"""

    def __init__(self, browser, name: str, width: int = 1440):
        self.name = name
        self.tmp = tempfile.TemporaryDirectory()
        self.server = make_server(0, Path(self.tmp.name), TOKEN)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.session = self.server.session
        self.page = browser.new_page(viewport={"width": width, "height": 900})
        self.errors: list[str] = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.on("console", lambda m: self.errors.append(m.text) if m.type == "error" else None)

    def open(self) -> None:
        self.page.goto(f"http://127.0.0.1:{self.server.server_address[1]}/?token={TOKEN}")
        self.page.wait_for_function("document.querySelector('#loop-label') !== null")
        end = time.time() + 5
        while not self.session.subscribers and time.time() < end:  # 画面が知らせを受け取れるようになるまで待つ
            time.sleep(0.05)
        self.page.wait_for_timeout(300)

    def emit(self, event: str, agent: str = "main", **data) -> None:
        self.session.emit(event, {"agent": agent, **data})

    def until(self, js: str, timeout: float = 3.0, why: str = "") -> None:
        """JS の式が true になるまで待つ。ならなければ失敗。"""
        try:
            self.page.wait_for_function(js, timeout=timeout * 1000)
        except Exception:
            raise AssertionError(why or f"{timeout} 秒以内に満たされない: {js}") from None

    def attr(self, selector: str, name: str) -> str | None:
        """要素がなければ待たずに None を返す。"""
        return self.page.evaluate("([s, n]) => document.querySelector(s)?.getAttribute(n) ?? null", [selector, name])

    def shot(self, suffix: str = "") -> None:
        OUT.mkdir(exist_ok=True)
        self.page.screenshot(path=str(OUT / f"{self.name}{suffix}.png"))

    def close(self) -> None:
        self.page.close()
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()


# ── 確認 ────────────────────────────────────────────────


@check
def check_static(r: Room):
    r.open()
    assert r.attr("#robot", "data-pose") == "idle", "ロボットが待機のポーズで出ていない"
    broken = r.page.evaluate("[...document.querySelectorAll('#stage img')].filter(i => !i.complete || i.naturalWidth === 0).map(i => i.src)")
    assert not broken, f"読み込めない画像: {broken}"
    framed = r.page.evaluate("""[...document.querySelectorAll('.part')].filter(b => {
        const s = getComputedStyle(b);
        return s.borderStyle !== 'none' && parseFloat(s.borderTopWidth) > 0 && s.borderTopColor !== 'rgba(0, 0, 0, 0)';
    }).length""")
    assert framed == 0, f"枠線が見える部品が {framed} 個ある"
    r.shot()


# ── 実行 ────────────────────────────────────────────────


def main(names: list[str]) -> int:
    names = names or list(CHECKS)
    failed = 0
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for name in names:
            r = Room(browser, name)
            try:
                CHECKS[name](r)
                assert not r.errors, f"画面のエラー: {r.errors}"
                print("OK", name)
            except Exception as e:
                failed += 1
                r.shot("-NG")
                print(f"NG {name}: {e}" if isinstance(e, AssertionError) else f"NG {name}: {traceback.format_exc()}")
            finally:
                r.close()
        browser.close()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
