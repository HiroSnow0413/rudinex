# dev/ (for development)

`serve.py` starts, stops and restarts Rudinex in the background (macOS and Linux). Use it to restart after changing the code.

```bash
uv run python dev/serve.py start     # start (also opens the browser)
uv run python dev/serve.py stop      # stop
uv run python dev/serve.py restart   # stop, then start again
uv run python dev/serve.py status    # whether it is running, and the screen's URL
```

The port is `RUDINEX_PORT` in `.env` (8765 if not set). The log goes to `dev/out/server.log`. This script cannot stop a Rudinex started by typing `uv run rudinex` in a terminal. Press Ctrl+C in that terminal.

`check_room.py` checks the room's screen. It runs the Rudinex server in the same process, sends fake notices and inspects the screen in a browser (it does not call a real AI).

```bash
uv run --with playwright==1.61.0 python dev/check_room.py          # all checks
uv run --with playwright==1.61.0 python dev/check_room.py static   # by name
```

The first time, install the browser with `uv run --with playwright==1.61.0 playwright install chromium`. Screenshots are saved in `dev/out/` (not managed by git).
