"""すべてのテストの共通の準備：この PC の本物の ChatGPT のログイン（~/.config/rudinex/）と、.env のつなぎ方を読まない。"""

import pytest

from rudinex import chatgpt


@pytest.fixture(autouse=True)
def no_real_chatgpt_login(tmp_path_factory, monkeypatch):
    monkeypatch.setattr(chatgpt, "STORE", tmp_path_factory.mktemp("chatgpt") / "chatgpt.json")
    monkeypatch.setenv("RUDINEX_OPENAI_AUTH", "")  # 先に覚えさせる（設定の保存が os.environ に書いても、テストのあとで消えるように）
    monkeypatch.delenv("RUDINEX_OPENAI_AUTH")
