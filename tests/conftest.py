"""すべてのテストの共通の準備：この PC の本物の ChatGPT のログイン、保存した会話、業務日誌、手元のプロジェクトの一覧（~/.config/rudinex/）、
ホーム、.env のつなぎ方を読まない。OS の窓も開かない。"""

import pytest

from rudinex import chatgpt, conversation, folders, mcp, mcp_servers, memory


@pytest.fixture(autouse=True)
def no_real_chatgpt_login(request, tmp_path_factory, monkeypatch):
    monkeypatch.setattr(chatgpt, "STORE", tmp_path_factory.mktemp("chatgpt") / "chatgpt.json")
    monkeypatch.setattr(conversation, "DIR", tmp_path_factory.mktemp("conversations") / "conversations")
    home = folders.real(tmp_path_factory.mktemp("home"))
    monkeypatch.setattr(folders, "HOME", home)
    monkeypatch.setattr(folders, "STORE", home / ".config" / "rudinex" / "folders.json")
    monkeypatch.setattr(mcp_servers, "STORE", home / ".config" / "rudinex" / "mcp.json")  # 本物のサーバーを読まない・動かさない
    monkeypatch.setattr(memory, "PATH", home / ".config" / "rudinex" / "MEMORY.md")  # 本物の業務日誌を読まない・書かない
    monkeypatch.setattr(memory, "_known", None)
    monkeypatch.setattr(mcp, "RUN_DIR", home / ".config" / "rudinex" / "mcp", raising=False)
    if request.module.__name__.rpartition(".")[2] != "test_folders":  # test_folders は、プロセスの起動のほうを差し替えて調べる
        monkeypatch.setattr(folders, "pick", lambda: None)
    monkeypatch.setenv("RUDINEX_OPENAI_AUTH", "")  # 先に覚えさせる（設定の保存が os.environ に書いても、テストのあとで消えるように）
    monkeypatch.delenv("RUDINEX_OPENAI_AUTH")
    monkeypatch.setenv("RUDINEX_LANG", "")  # 同じく。テストは、言語を指定しなければ日本語で動く
    monkeypatch.delenv("RUDINEX_LANG")
