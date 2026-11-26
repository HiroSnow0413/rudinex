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


POSE = "document.querySelector('{sel}').dataset.pose === '{pose}'"


@check
def check_think(r: Room):
    r.open()
    r.emit("thinking", model="gemini-3.8-flash")
    r.until(POSE.format(sel="#robot", pose="think"), 1.0, "考え中のポーズにならない")
    r.shot()


@check
def check_tool(r: Room):
    r.open()
    r.emit("tool_start", name="list_files", args={})
    r.until("document.querySelector('#toolbox').dataset.open === '1'", 1.0, "道具箱が開かない")
    r.until(POSE.format(sel="#robot", pose="tool"), 1.0, "道具を持つポーズにならない")
    r.shot()
    r.emit("tool_end", name="list_files", result="a.txt")
    r.emit("usage", step=1, model="m", input=1, cached=0, output=1, thoughts=0, cost_usd=0.0, cost_jpy=0.0)
    r.until(POSE.format(sel="#robot", pose="idle") + " && document.querySelector('#toolbox').dataset.open === '0'", 3.0, "道具のあと待機に戻らない")


@check
def check_done(r: Room):
    r.open()
    r.emit("done", text="できました")
    r.emit("idle")
    r.until(POSE.format(sel="#robot", pose="done"), 1.0, "完了のポーズにならない")
    r.shot()
    r.until(POSE.format(sel="#robot", pose="idle"), 3.0, "完了のあと待機に戻らない")


@check
def check_sub(r: Room):
    r.open()
    r.emit("sub_start", agent="sub", task="調べて")
    r.until(POSE.format(sel="#sub", pose="work"), 1.0, "同僚が起きない")
    r.shot()
    r.emit("sub_end", agent="sub", result="報告です")
    r.until(POSE.format(sel="#sub", pose="sleep"), 3.0, "同僚が寝ない")


@check
def check_blocked(r: Room):
    r.open()
    r.emit("sandbox_blocked", path="../.env")
    r.until("document.querySelector('#guard').classList.contains('shake')", 1.0, "柵が揺れない")
    r.shot()


@check
def check_burst(r: Room):
    r.open()
    r.page.evaluate("""window.__said = [];
        new MutationObserver(() => document.querySelectorAll('.bubble').forEach((b) => window.__said.push(b.textContent)))
          .observe(document.querySelector('#stage'), { subtree: true, childList: true, characterData: true });""")
    for i in range(10):
        r.emit("tool_start", name="read_file", args={"path": f"f{i}.txt"})
        r.emit("tool_end", name="read_file", result="x")
        time.sleep(0.005)
    r.until(POSE.format(sel="#robot", pose="idle"), 3.0, "道具が続いたあと、3秒たっても待機に戻らない")
    said = r.page.evaluate("window.__said")
    assert any("×" in t for t in said), f"同じ道具がまとまっていない: {sorted(set(said))[:5]}"


@check
def check_stop_mid(r: Room):
    r.open()
    for name in ("list_files", "read_file", "write_file"):
        r.emit("tool_start", name=name, args={})
    r.until(POSE.format(sel="#robot", pose="tool"), 1.0, "停止の前に、道具を持つポーズになっていない")
    r.emit("stopped")
    r.emit("idle")
    r.until(POSE.format(sel="#robot", pose="idle") + " && document.querySelector('#toolbox').dataset.open === '0'", 2.0, "停止しても待機に戻らない")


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
