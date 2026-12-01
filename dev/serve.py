"""Rudinex を裏で起動・停止・起動し直しするスクリプト（開発用。macOS と Linux）。

  uv run python dev/serve.py start     起動する（ブラウザも開く）
  uv run python dev/serve.py stop      止める
  uv run python dev/serve.py restart   止めてから起動し直す（コードを変えたあとに）
  uv run python dev/serve.py status    動いているかと、画面の URL を出す

ポートは .env の RUDINEX_PORT（なければ 8765）。ログは dev/out/server.log、PID は dev/out/server.pid。
ターミナルで uv run rudinex と打って起動したものは、このスクリプトでは止められません（そのターミナルで Ctrl+C）。
"""

import os
import re
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "dev" / "out"
PID_FILE = OUT / "server.pid"
LOG_FILE = OUT / "server.log"
PORT = int(os.getenv("RUDINEX_PORT") or dotenv_values(ROOT / ".env").get("RUDINEX_PORT") or 8765)


def running_pid() -> int | None:
    """このスクリプトで起動した Rudinex の PID。動いていなければ None。"""
    try:
        pid = int(PID_FILE.read_text())
    except (FileNotFoundError, ValueError):
        return None
    # PID は使い回されるので、その番号のプロセスが本当に Rudinex かを確かめる（別のプログラムを止めないため）
    command = subprocess.run(["ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True).stdout
    return pid if "-m rudinex" in command else None


def port_in_use() -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", PORT)) == 0


def screen_url() -> str | None:
    """ログから、画面の URL（?token= 付き）を探す。"""
    found = re.search(r"画面: (\S+)", LOG_FILE.read_text(encoding="utf-8")) if LOG_FILE.exists() else None
    return found.group(1) if found else None


def open_log():
    """ログを空にして開く。画面の合言葉（?token=）が入るので、自分だけが読めるようにする。"""
    log = LOG_FILE.open("w", encoding="utf-8")
    LOG_FILE.chmod(0o600)
    return log


def start() -> None:
    if pid := running_pid():
        print(f"もう動いています（PID {pid}）。画面: {screen_url()}")
        return
    if port_in_use():
        sys.exit(f"ポート {PORT} はほかのプログラムが使っています。ターミナルで起動した Rudinex なら、そのターミナルで Ctrl+C を押してください。")
    OUT.mkdir(exist_ok=True)
    with open_log() as log:
        proc = subprocess.Popen(
            [sys.executable, "-m", "rudinex", "--port", str(PORT)],
            cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            start_new_session=True,  # このスクリプトが終わっても、動き続けるように
            env={**os.environ, "PYTHONUNBUFFERED": "1"},  # print がすぐログに出るように
        )
    PID_FILE.write_text(str(proc.pid))
    end = time.time() + 20
    while time.time() < end:
        if proc.poll() is not None:
            PID_FILE.unlink(missing_ok=True)
            sys.exit("起動できませんでした。\n" + LOG_FILE.read_text(encoding="utf-8"))
        if url := screen_url():
            print(f"起動しました（PID {proc.pid}）。画面: {url}")
            return
        time.sleep(0.2)
    sys.exit(f"20 秒たっても起動の知らせがありません。ログを見てください: {LOG_FILE}")


def stop() -> None:
    pid = running_pid()
    PID_FILE.unlink(missing_ok=True)
    if pid is None:
        note = f"ポート {PORT} は使われています。ターミナルで起動したなら、そのターミナルで Ctrl+C を押してください。" if port_in_use() else ""
        print("このスクリプトで起動した Rudinex は動いていません。" + note)
        return
    os.killpg(pid, signal.SIGINT)  # Ctrl+C と同じ止め方
    for _ in range(50):
        if subprocess.run(["ps", "-p", str(pid)], capture_output=True).returncode != 0:
            break
        time.sleep(0.1)
    else:
        os.killpg(pid, signal.SIGKILL)  # 5 秒たっても止まらなければ、強く止める
    print(f"止めました（PID {pid}）。")


def status() -> None:
    if pid := running_pid():
        print(f"動いています（PID {pid}、ポート {PORT}）。画面: {screen_url()}")
    else:
        print(f"このスクリプトで起動した Rudinex は動いていません（ポート {PORT} は{'使われています' if port_in_use() else '空いています'}）。")


COMMANDS = {"start": start, "stop": stop, "restart": lambda: (stop(), start()), "status": status}

if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in COMMANDS:
        sys.exit(__doc__)
    COMMANDS[sys.argv[1]]()
