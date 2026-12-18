"""Shared setup for every test: do not read this PC's real ChatGPT login, saved conversations, work journal, local project list (~/.config/rudinex/),
home, or .env connection settings. No OS window is opened either."""

import pytest

from rudinex import chatgpt, conversation, evaluator, folders, mcp, mcp_servers, memory


@pytest.fixture(autouse=True)
def no_real_chatgpt_login(request, tmp_path_factory, monkeypatch):
    monkeypatch.setattr(chatgpt, "STORE", tmp_path_factory.mktemp("chatgpt") / "chatgpt.json")
    monkeypatch.setattr(conversation, "DIR", tmp_path_factory.mktemp("conversations") / "conversations")
    home = folders.real(tmp_path_factory.mktemp("home"))
    monkeypatch.setattr(folders, "HOME", home)
    monkeypatch.setattr(folders, "STORE", home / ".config" / "rudinex" / "folders.json")
    monkeypatch.setattr(mcp_servers, "STORE", home / ".config" / "rudinex" / "mcp.json")  # do not read or run real servers
    monkeypatch.setattr(memory, "PATH", home / ".config" / "rudinex" / "MEMORY.md")  # do not read or write the real work journal
    monkeypatch.setattr(memory, "_known", None)
    monkeypatch.setattr(evaluator, "PATH", home / ".config" / "rudinex" / "evaluator.json")  # do not read the real check commands
    monkeypatch.setattr(mcp, "RUN_DIR", home / ".config" / "rudinex" / "mcp", raising=False)
    if request.module.__name__.rpartition(".")[2] != "test_folders":  # test_folders swaps out the process launch instead and checks it
        monkeypatch.setattr(folders, "pick", lambda: None)
    monkeypatch.setenv("RUDINEX_OPENAI_AUTH", "")  # remember it first (so that even if saving a setting writes to os.environ, it is cleared after the test)
    monkeypatch.delenv("RUDINEX_OPENAI_AUTH")
    monkeypatch.setenv("RUDINEX_LANG", "")  # same here. Tests run in Japanese unless a language is given
    monkeypatch.delenv("RUDINEX_LANG")
