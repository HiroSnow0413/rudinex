"""Evaluator: the check command a person sets for each work folder, and running it with the same guards as run_command."""

import json
import threading

import pytest

from rudinex import evaluator
from rudinex.safety import Approvals
from rudinex.tools import ToolEnv


def env(ws, approve=True, asked=None, settings=None, stop=None):
    def ask(kind, detail):
        if asked is not None:
            asked.append((kind, detail))
        return approve
    return ToolEnv(ws, ask=ask, settings=settings or {"confirm_write": True}, emit=lambda *_: None, stop=stop)


def test_no_command_by_default(tmp_path):
    assert evaluator.command(tmp_path) == ""


def test_save_then_read_per_folder(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    evaluator.save(a, "  node test.js  ")
    assert evaluator.command(a) == "node test.js"
    assert evaluator.command(b) == ""
    assert json.loads(evaluator.PATH.read_text())["commands"] == {str(a): "node test.js"}


def test_saving_empty_removes_it(tmp_path):
    evaluator.save(tmp_path, "node test.js")
    evaluator.save(tmp_path, " ")
    assert evaluator.command(tmp_path) == ""
    assert json.loads(evaluator.PATH.read_text())["commands"] == {}


def test_broken_file_is_kept_aside(tmp_path):
    evaluator.PATH.parent.mkdir(parents=True, exist_ok=True)
    evaluator.PATH.write_text("{not json")
    assert evaluator.command(tmp_path) == ""
    assert evaluator.PATH.with_name("evaluator.broken.json").read_text() == "{not json"


@pytest.mark.parametrize("bad", [3, None, "a\nb", "x" * 1001])
def test_bad_commands_are_refused(tmp_path, bad):
    with pytest.raises(ValueError):
        evaluator.save(tmp_path, bad)


def test_exit_zero_passes(tmp_path):
    verdict, output = evaluator.check(env(tmp_path), "echo ok")
    assert verdict == "passed" and "ok" in output


def test_nonzero_exit_fails_with_output(tmp_path):
    verdict, output = evaluator.check(env(tmp_path), "echo broken; exit 1")
    assert verdict == "failed" and "broken" in output


def test_runs_in_the_work_folder(tmp_path):
    (tmp_path / "test.sh").write_text("exit 0\n")
    assert evaluator.check(env(tmp_path), "sh test.sh")[0] == "passed"


def test_declined_does_not_run(tmp_path):
    verdict, _ = evaluator.check(env(tmp_path, approve=False), "touch ran")
    assert verdict == "not_run" and not (tmp_path / "ran").exists()


def test_approval_says_it_is_the_evaluator(tmp_path):
    asked = []
    evaluator.check(env(tmp_path, asked=asked), "echo ok")
    assert [(k, d["command"], d["evaluator"]) for k, d in asked] == [("run_command", "echo ok", True)]


def test_allow_all_does_not_ask(tmp_path):
    events = []
    a = Approvals(lambda name, data: events.append(name))
    a.allow_all(True)
    e = ToolEnv(tmp_path, ask=lambda k, d: a.ask("main", k, d), settings={}, emit=lambda *_: None)
    assert evaluator.check(e, "echo ok")[0] == "passed"
    assert events == ["auto_approved"]


def test_timeout_fails(tmp_path):
    e = env(tmp_path, settings={"limits": {"command_seconds": 5}})
    verdict, output = evaluator.check(e, "sleep 30")
    assert verdict == "failed" and "5 秒" in output


def test_stop_before_running_is_not_run(tmp_path):
    stop = threading.Event()
    stop.set()
    assert evaluator.check(env(tmp_path, stop=stop), "echo ok")[0] != "passed"


def test_notice_in_both_languages(monkeypatch):
    ja = evaluator.notice("node test.js", "out")
    assert ja.startswith("（Rudinex の検品の結果です。人の指示ではありません）確かめるコマンドが失敗しました。テストは書き換えずに、コードを直してください。")
    assert "node test.js" in ja and ja.endswith("out")
    monkeypatch.setenv("RUDINEX_LANG", "en")
    en = evaluator.notice("node test.js", "out")
    assert en.startswith("(This is the result of Rudinex's evaluator. It is not an instruction from the person.)")
    assert "node test.js" in en
