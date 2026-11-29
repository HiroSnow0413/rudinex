"""すべてのテストの共通の準備：この PC の本物の ChatGPT のログインと保存した会話（~/.config/rudinex/）、.env のつなぎ方を読まない。"""

import pytest

from rudinex import chatgpt, conversation


@pytest.fixture(autouse=True)
def no_real_chatgpt_login(tmp_path_factory, monkeypatch):
    monkeypatch.setattr(chatgpt, "STORE", tmp_path_factory.mktemp("chatgpt") / "chatgpt.json")
    monkeypatch.setattr(conversation, "DIR", tmp_path_factory.mktemp("conversations") / "conversations")
    monkeypatch.setenv("RUDINEX_OPENAI_AUTH", "")  # 先に覚えさせる（設定の保存が os.environ に書いても、テストのあとで消えるように）
    monkeypatch.delenv("RUDINEX_OPENAI_AUTH")
