"""Script that starts, stops and restarts Rudinex in the background (for development; macOS and Linux).

  uv run python dev/serve.py start     start it (also opens the browser)
  uv run python dev/serve.py stop      stop it
  uv run python dev/serve.py restart   stop it, then start it again (after changing code)
  uv run python dev/serve.py status    show whether it is running, and the screen URL

The port is RUDINEX_PORT in .env (8765 if absent). The log is dev/out/server.log, the PID is dev/out/server.pid.
One started by typing uv run rudinex in a terminal cannot be stopped by this script (press Ctrl+C in that terminal).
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
    """The PID of the Rudinex this script started. None if it is not running."""
    try:
        pid = int(PID_FILE.read_text())
    except (FileNotFoundError, ValueError):
        return None
    # PIDs get reused, so check that the process with that number really is Rudinex (so another program is not stopped)
    command = subprocess.run(["ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True).stdout
    return pid if "-m rudinex" in command else None


def port_in_use() -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", PORT)) == 0


def screen_url() -> str | None:
    """Find the screen URL (with ?token=) in the log."""
    found = re.search(r"画面: (\S+)", LOG_FILE.read_text(encoding="utf-8")) if LOG_FILE.exists() else None
    return found.group(1) if found else None


def open_log():
    """Empty the log and open it. It holds the screen passphrase (?token=), so only the owner can read it."""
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
            start_new_session=True,  # so it keeps running after this script ends
            env={**os.environ, "PYTHONUNBUFFERED": "1"},  # so print shows in the log right away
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
    os.killpg(pid, signal.SIGINT)  # the same way of stopping as Ctrl+C
    for _ in range(50):
        if subprocess.run(["ps", "-p", str(pid)], capture_output=True).returncode != 0:
            break
        time.sleep(0.1)
    else:
        os.killpg(pid, signal.SIGKILL)  # if it has not stopped after 5 seconds, force it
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
