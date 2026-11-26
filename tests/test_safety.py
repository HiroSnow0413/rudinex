import threading
import time

import pytest

from rudinex.safety import Approvals, SandboxError, make_diff, resolve_in_workspace


def wait_until(cond, timeout=2.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return
        time.sleep(0.01)
    raise AssertionError("条件が満たされないまま時間切れ")


def test_inside_ok(tmp_path):
    assert resolve_in_workspace(tmp_path, "a/b.txt") == (tmp_path / "a/b.txt").resolve()


@pytest.mark.parametrize("bad", ["../x", "/etc/passwd", "a/../../x"])
def test_outside_rejected(tmp_path, bad):
    with pytest.raises(SandboxError):
        resolve_in_workspace(tmp_path, bad)


def test_symlink_escape_rejected(tmp_path):
    (tmp_path / "link").symlink_to(tmp_path.parent)
    with pytest.raises(SandboxError):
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
