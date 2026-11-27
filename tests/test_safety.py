"""安全装置のテスト。pytest でも、素の python（python tests/test_safety.py）でも動きます。"""

import threading
import time
from contextlib import contextmanager

from rudinex.safety import Approvals, SandboxError, make_diff, resolve_in_workspace


def wait_until(cond, timeout=2.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return
        time.sleep(0.01)
    raise AssertionError("条件が満たされないまま時間切れ")


@contextmanager
def raises(error):
    """pytest.raises の代わり（pytest がなくても動くように）。"""
    try:
        yield
    except error:
        return
    raise AssertionError(f"{error.__name__} が起きませんでした")


def test_inside_ok(tmp_path):
    assert resolve_in_workspace(tmp_path, "a/b.txt") == (tmp_path / "a/b.txt").resolve()


def test_outside_rejected(tmp_path):
    for bad in ["../x", "/etc/passwd", "a/../../x"]:
        with raises(SandboxError):
            resolve_in_workspace(tmp_path, bad)


def test_symlink_escape_rejected(tmp_path):
    (tmp_path / "link").symlink_to(tmp_path.parent)
    with raises(SandboxError):
        resolve_in_workspace(tmp_path, "link/x")


def test_diff_shows_change():
    d = make_diff("a.txt", "hello\n", "world\n")
    assert "-hello" in d and "+world" in d


def test_approvals_answer_and_cancel():
    events = []
    ap = Approvals(lambda name, data: events.append(data))

    t = threading.Thread(target=lambda: events.append(ap.ask("main", "run_command", {"command": "ls"})))
    t.start()
    wait_until(lambda: len(events) == 1)
    assert events[0]["agent"] == "main" and events[0]["kind"] == "run_command"
    ap.answer(events[0]["id"], True)
    t.join(2)
    assert events[-1] is True

    t = threading.Thread(target=lambda: events.append(ap.ask("sub", "write_file", {})))
    t.start()
    wait_until(lambda: len(ap.pending()) == 1)
    ap.cancel_all()
    t.join(2)
    assert events[-1] is False and ap.pending() == []


def test_ask_after_stop_does_not_wait():
    # 停止のすぐ後に始まった承認は、待たずに「拒否」で返す
    events = []
    stop = threading.Event()
    stop.set()
    ap = Approvals(lambda name, data: events.append(data), stop)
    result = []
    t = threading.Thread(target=lambda: result.append(ap.ask("main", "run_command", {"command": "ls"})), daemon=True)
    t.start()
    t.join(2)
    assert result == [False] and events == [] and ap.pending() == []


def test_allow_all_approves_waiting_and_later_requests():
    # 全て許可：待っている承認も、このあとの承認も、人を待たずに許可する。何を許可したかは画面に知らせる
    events = []
    ap = Approvals(lambda name, data: events.append((name, data)))
    result = []
    t = threading.Thread(target=lambda: result.append(ap.ask("main", "run_command", {"command": "ls"})), daemon=True)
    t.start()
    wait_until(lambda: len(ap.pending()) == 1)
    ap.allow_all(True)
    t.join(2)
    assert result == [True] and ap.all_allowed
    assert ap.ask("sub", "write_file", {"path": "a.txt"}) is True
    assert events[-1][0] == "auto_approved" and events[-1][1]["agent"] == "sub" and events[-1][1]["detail"] == {"path": "a.txt"}
    ap.allow_all(False)  # やめたあとは、また人を待つ
    t = threading.Thread(target=lambda: result.append(ap.ask("main", "run_command", {"command": "pwd"})), daemon=True)
    t.start()
    wait_until(lambda: len(ap.pending()) == 1)
    ap.cancel_all()
    t.join(2)
    assert result[-1] is False


if __name__ == "__main__":  # 素の python で実行したとき：test_ で始まる関数を順に動かす
    import inspect
    import tempfile
    from pathlib import Path

    for name, test in list(globals().items()):
        if name.startswith("test_"):
            with tempfile.TemporaryDirectory() as tmp:
                test(*([Path(tmp)] if "tmp_path" in inspect.signature(test).parameters else []))
            print("OK", name)
    print("すべて通りました")
