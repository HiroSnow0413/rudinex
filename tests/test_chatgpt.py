"""Tests for the ChatGPT login parts. Set up a fake auth.openai.com and API to check (never connects to the real ones)."""

import base64
import hashlib
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, urlparse

import pytest

from rudinex import chatgpt, safety

ISS = "https://auth.openai.com"
CLIENT = "oaiapp_" + "x" * 25  # made up
FULL = chatgpt.SCOPE


def jwt(claims: dict) -> str:
    part = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()  # noqa: E731
    return f"{part({'alg': 'RS256'})}.{part(claims)}.c2lnbmF0dXJl"


def tokens(nonce="n", n=1, scope=FULL, aud=CLIENT, iss=ISS, exp=None):
    return {
        "access_token": f"at-{n}-" + "a" * 20, "refresh_token": f"rt.refresh-{n}-" + "r" * 20,
        "id_token": jwt({"iss": iss, "aud": [aud], "exp": exp or time.time() + 3600, "nonce": nonce, "email": "student@example.com"}),
        "scope": scope, "expires_in": 3600, "earliest_refresh_at": int(time.time()) + 3240, "token_type": "Bearer",
    }


MODELS = {"models": [{"slug": "gpt-6.2-sol", "display_name": "GPT-6.2-Sol", "visibility": "list"},
                     {"slug": "gpt-reserve", "display_name": "GPT-Reserve", "visibility": "hide"},
                     {"slug": "gpt-6-luna", "display_name": "GPT-6-Luna", "visibility": "list"}]}


class Fake:
    """A fake auth and API. It remembers what arrives and returns the reply set for each path."""

    def __init__(self):
        self.calls: list[dict] = []
        self.replies: dict[str, tuple] = {}
        self.delay = 0.0
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def _answer(self, form):
                fake.calls.append({"method": self.command, "path": self.path, "form": form, "headers": dict(self.headers)})
                time.sleep(fake.delay)
                status, body = fake.replies.get(self.path, (404, {}))
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self):
                data = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
                self._answer(dict(parse_qsl(data)))

            def do_GET(self):
                self._answer(None)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def reply(self, path, status, body):
        self.replies[path] = (status, body)

    def sent(self, path):
        return [c for c in self.calls if c["path"] == path]


TOKEN = "/api/accounts/oauth/token"
REVOKE = "/api/accounts/oauth/revoke"


@pytest.fixture
def fake(tmp_path, monkeypatch):
    f = Fake()
    monkeypatch.setattr(chatgpt, "AUTH_BASE", f.url)
    monkeypatch.setattr(chatgpt, "API_BASE", f.url)
    monkeypatch.setattr(chatgpt, "STORE", tmp_path / "cfg" / "rudinex" / "chatgpt.json")
    monkeypatch.setattr(chatgpt, "_pending", None)
    f.reply("/models", 200, MODELS)
    yield f
    f.server.shutdown()
    f.server.server_close()


def begin(port=8765) -> dict:
    return dict(parse_qsl(urlparse(chatgpt.start_login(port)).query))


def back(q, **over) -> dict:
    return {"state": q["state"], "code": "code-1", "client_id": CLIENT, "iss": ISS, "scope": FULL, **over}


def logged_in(fake, **over):
    """Run one login through (prepare the fake reply, then hand over the redirect)."""
    q = begin()
    fake.reply(TOKEN, 200, tokens(q["nonce"], **over))
    return chatgpt.finish_login(back(q))


def write_store(data: dict):
    chatgpt.STORE.parent.mkdir(parents=True, exist_ok=True)
    chatgpt.STORE.write_text(json.dumps(data))


def saved() -> dict:
    return json.loads(chatgpt.STORE.read_text())


# ── Starting the login ──


def test_start_login_first_time(fake):
    url = chatgpt.start_login(8765)
    assert url.startswith(fake.url + "/api/accounts/authorize?")
    q = dict(parse_qsl(urlparse(url).query))
    assert q["response_type"] == "code" and q["client_id"] == "dynamic_agent_client" and q["agent_name_hint"] == "Rudinex"
    assert q["redirect_uri"] == "http://127.0.0.1:8765/auth/callback"
    assert q["scope"] == FULL and q["resource"] == chatgpt.RESOURCE and q["code_challenge_method"] == "S256"
    assert q["state"] and q["nonce"] and q["code_challenge"] and q["ext_agent_host_id"].startswith("urn:uuid:")
    assert "prompt" not in q
    assert saved()["host_id"] == q["ext_agent_host_id"]


def test_start_login_again_uses_saved_client(fake):
    write_store({"client_id": CLIENT, "host_id": "urn:uuid:1"})
    q = begin()
    assert q["client_id"] == CLIENT and "agent_name_hint" not in q and q["ext_agent_host_id"] == "urn:uuid:1"
    assert "prompt" not in q
    write_store({"client_id": CLIENT, "host_id": "urn:uuid:1", **tokens(scope="openid email")})
    assert begin()["prompt"] == "consent"  # after the plan is declined, show the consent screen again


# ── Redirect ──


def test_finish_login_saves_tokens_and_models(fake):
    q = begin(8766)
    fake.reply(TOKEN, 200, tokens(q["nonce"]))
    result = chatgpt.finish_login(back(q))
    assert result["ok"] and result["plan"] and result["account"] == "st…@example.com"
    form = fake.sent(TOKEN)[0]["form"]
    assert form["grant_type"] == "authorization_code" and form["code"] == "code-1" and form["client_id"] == CLIENT
    assert form["redirect_uri"] == "http://127.0.0.1:8766/auth/callback" and form["resource"] == chatgpt.RESOURCE
    challenge = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=").decode()
    assert challenge == q["code_challenge"]
    data = saved()
    assert data["client_id"] == CLIENT and data["access_token"].startswith("at-1") and data["expires_at"] > time.time() + 3000
    assert data["models"] == [{"slug": "gpt-6.2-sol", "display_name": "GPT-6.2-Sol"}, {"slug": "gpt-6-luna", "display_name": "GPT-6-Luna"}]
    assert fake.sent("/models")[0]["headers"]["Authorization"] == "Bearer " + data["access_token"]
    assert chatgpt.STORE.stat().st_mode & 0o777 == 0o600 and chatgpt.STORE.parent.stat().st_mode & 0o777 == 0o700
    assert {data["access_token"], data["refresh_token"], data["id_token"]} <= safety.SECRET_VALUES


def test_finish_login_rejects_bad_state_without_forgetting(fake):
    q = begin()
    result = chatgpt.finish_login(back(q, state="other"))
    assert not result["ok"] and "Rudinex が始めたものではない" in result["message"]
    assert not fake.sent(TOKEN) and "access_token" not in saved()
    fake.reply(TOKEN, 200, tokens(q["nonce"]))
    assert chatgpt.finish_login(back(q))["ok"]  # a real redirect still goes through


def test_finish_login_twice(fake):
    q = begin()
    fake.reply(TOKEN, 200, tokens(q["nonce"]))
    assert chatgpt.finish_login(back(q))["ok"]
    first = saved()["access_token"]
    again = chatgpt.finish_login(back(q))
    assert not again["ok"] and "もう使われました" in again["message"]
    assert saved()["access_token"] == first and len(fake.sent(TOKEN)) == 1


def test_finish_login_timeout(fake):
    q = begin()
    chatgpt._pending["started"] -= chatgpt.LOGIN_TTL + 1
    result = chatgpt.finish_login(back(q))
    assert not result["ok"] and "時間が切れました" in result["message"] and not fake.sent(TOKEN)


def test_finish_login_denied(fake):
    q = begin()
    result = chatgpt.finish_login({"state": q["state"], "error": "access_denied"})
    assert result == {"ok": False, "plan": False, "account": None, "message": "ログインをやめました。"}
    assert not fake.sent(TOKEN)
    q = begin()
    assert "ログインできませんでした（server_error）" in chatgpt.finish_login({"state": q["state"], "error": "server_error"})["message"]


@pytest.mark.parametrize("bad", [{"iss": "https://evil.example"}, {"nonce": "other"}, {"aud": "oaiapp_other"}, {"exp": 1}])
def test_finish_login_checks_id_token(fake, bad):
    q = begin()
    if "iss" in bad:
        fake.reply(TOKEN, 200, tokens(q["nonce"]))
        result = chatgpt.finish_login(back(q, iss=bad["iss"]))
    else:
        fake.reply(TOKEN, 200, tokens(**{"nonce": q["nonce"], **bad}))
        result = chatgpt.finish_login(back(q))
    assert not result["ok"] and "確かめられませんでした" in result["message"]
    assert "access_token" not in saved()


def test_finish_login_token_exchange_fails(fake):
    q = begin()
    fake.reply(TOKEN, 400, {"error": "invalid_grant"})
    result = chatgpt.finish_login(back(q))
    assert not result["ok"] and "トークンを受け取れませんでした（400）" in result["message"]


def test_finish_login_without_plan_scope(fake):
    result = logged_in(fake, scope="openid profile email offline_access")
    assert result["ok"] and not result["plan"] and "許可されていません" in result["message"]
    assert not fake.sent("/models") and chatgpt.status() == {"logged_in": True, "plan": False, "account": "st…@example.com"}


# ── State ──


def test_status_reads_spike_file(fake):
    write_store({"client_id": CLIENT, "host_id": "urn:uuid:1", "access_token": "at-x" * 4, "refresh_token": "rt.x" * 4,
                 "id_token": tokens()["id_token"], "scope": FULL, "expires_at": time.time() + 3600})
    assert chatgpt.status() == {"logged_in": True, "plan": True, "account": "st…@example.com"}
    assert chatgpt.models() == []


@pytest.mark.parametrize("raw", ["{broken", "", "[]"])
def test_status_tolerates_broken_file(fake, raw):
    chatgpt.STORE.parent.mkdir(parents=True, exist_ok=True)
    chatgpt.STORE.write_text(raw)
    assert chatgpt.status() == {"logged_in": False, "plan": False, "account": None}
    assert chatgpt.models() == []


def test_models_after_login(fake):
    logged_in(fake)
    assert chatgpt.models() == ["gpt-6.2-sol", "gpt-6-luna"]


# ── Refreshing the token ──


def test_access_token_fresh_and_refresh(fake):
    logged_in(fake)
    assert chatgpt.access_token().startswith("at-1") and not fake.sent(TOKEN)[1:]  # still fresh: do not send
    data = saved()
    data.update(expires_at=time.time() + 100, earliest_refresh_at=time.time() - 1)
    write_store(data)
    fake.reply(TOKEN, 200, tokens(n=2))
    assert chatgpt.access_token().startswith("at-2")
    form = fake.sent(TOKEN)[-1]["form"]
    assert form == {"grant_type": "refresh_token", "refresh_token": data["refresh_token"], "client_id": CLIENT, "resource": chatgpt.RESOURCE}
    assert saved()["refresh_token"].startswith("rt.refresh-2") and saved()["expires_at"] > time.time() + 3000


def test_refresh_waits_for_earliest(fake):
    logged_in(fake)
    data = saved()
    data.update(expires_at=time.time() + 100, earliest_refresh_at=time.time() + 50)  # a time when it must not be refreshed yet
    write_store(data)
    assert chatgpt.access_token().startswith("at-1") and len(fake.sent(TOKEN)) == 1


def test_access_token_refreshes_once_for_two_threads(fake):
    logged_in(fake)
    data = saved()
    data.update(expires_at=time.time() - 1)
    write_store(data)
    fake.reply(TOKEN, 200, tokens(n=2))
    fake.delay = 0.3
    got = []
    threads = [threading.Thread(target=lambda: got.append(chatgpt.access_token())) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(fake.sent(TOKEN)) == 2  # one exchange for the login and one refresh
    assert got == [got[0], got[0]] and got[0].startswith("at-2")


def test_refresh_picks_up_other_process(fake, monkeypatch):
    logged_in(fake)
    data = saved()
    write_store({**data, "access_token": "at-other-" + "o" * 20, "expires_at": time.time() + 3600})  # another process refreshed it
    assert chatgpt.access_token().startswith("at-other") and len(fake.sent(TOKEN)) == 1

    # the refresh is refused with refresh_token_reused, and the file now holds a new token -> use that
    write_store({**data, "expires_at": time.time() - 1})

    def other_process_wrote(*_):
        write_store({**data, "access_token": "at-third-" + "t" * 20, "refresh_token": "rt.third-" + "t" * 20,
                     "expires_at": time.time() + 3600})
    fake.reply(TOKEN, 400, {"error": "refresh_token_reused"})
    original = chatgpt._post_form

    def post(url, form):
        result = original(url, form)
        other_process_wrote()
        return result
    monkeypatch.setattr(chatgpt, "_post_form", post)
    assert chatgpt.access_token().startswith("at-third")


def test_refresh_reused_without_newer_file_forgets(fake):
    logged_in(fake)
    data = saved()
    write_store({**data, "expires_at": time.time() - 1})
    fake.reply(TOKEN, 400, {"error": "refresh_token_reused"})
    with pytest.raises(chatgpt.ChatGPTError, match="ログインが切れました"):
        chatgpt.access_token()
    after = saved()
    assert "access_token" not in after and "refresh_token" not in after and "models" not in after
    assert after["client_id"] == CLIENT and after["host_id"]


def test_refresh_invalid_grant_forgets(fake):
    logged_in(fake)
    write_store({**saved(), "expires_at": time.time() - 1})
    fake.reply(TOKEN, 400, {"error": "invalid_grant"})
    with pytest.raises(chatgpt.ChatGPTError) as e:
        chatgpt.access_token()
    assert str(e.value) == chatgpt.EXPIRED and "access_token" not in saved()


def test_refresh_unreachable_keeps_tokens(fake, monkeypatch):
    logged_in(fake)
    write_store({**saved(), "expires_at": time.time() - 1})
    monkeypatch.setattr(chatgpt, "AUTH_BASE", "http://127.0.0.1:9")
    with pytest.raises(chatgpt.ChatGPTError, match="つながりません"):
        chatgpt.access_token()
    assert saved()["access_token"].startswith("at-1")


def test_access_token_without_login(fake):
    with pytest.raises(chatgpt.ChatGPTError) as e:
        chatgpt.access_token()
    assert str(e.value) == chatgpt.NOT_LOGGED_IN
    logged_in(fake, scope="openid email")
    with pytest.raises(chatgpt.ChatGPTError) as e:
        chatgpt.access_token()
    assert str(e.value) == chatgpt.NO_PLAN


# ── Logout ──


def test_logout_revokes_and_keeps_client(fake):
    logged_in(fake)
    refresh = saved()["refresh_token"]
    fake.reply(REVOKE, 500, {})
    chatgpt.logout()
    assert fake.sent(REVOKE)[0]["form"]["token"] == refresh
    after = saved()
    assert set(after) == {"client_id", "host_id"} and chatgpt.status()["logged_in"] is False


@pytest.mark.parametrize("status", [429, 408, 403])
def test_refresh_other_failure_keeps_login(fake, status):
    # on failures other than a refusal, such as being busy or blocked, do not delete the login
    logged_in(fake)
    write_store({**saved(), "expires_at": time.time() - 1})
    fake.reply(TOKEN, status, {"error": {"code": "rate_limit_exceeded"}})
    with pytest.raises(chatgpt.ChatGPTError, match="一時的"):
        chatgpt.access_token()
    assert saved()["access_token"].startswith("at-1")


def test_finish_login_never_raises(fake, monkeypatch):
    q = begin()
    fake.reply(TOKEN, 200, {**tokens(q["nonce"]), "expires_in": "3600s"})  # an expiry that is not a number
    assert chatgpt.finish_login(back(q))["ok"] and saved()["expires_at"] > time.time() + 3000
    q = begin()
    fake.reply(TOKEN, 200, tokens(q["nonce"]))

    def read_only(data):
        raise PermissionError("read-only")
    monkeypatch.setattr(chatgpt, "save", read_only)
    result = chatgpt.finish_login(back(q))
    assert result["ok"] is False and "保存できませんでした" in result["message"]


def test_models_tolerates_bad_shape(fake):
    write_store({"models": 5})
    assert chatgpt.models() == []
    write_store({"models": [5, {"slug": 3}, {"slug": "gpt-6-luna"}]})
    assert chatgpt.models() == ["gpt-6-luna"]


def english(text: str) -> bool:
    from rudinex import lang
    return bool(text) and lang.JAPANESE.search(text) is None


def test_chatgpt_messages_in_english(fake, monkeypatch):
    monkeypatch.setenv("RUDINEX_LANG", "en")
    with pytest.raises(chatgpt.ChatGPTError) as e:
        chatgpt.access_token()
    assert english(str(e.value)) and str(e.value) == chatgpt.NOT_LOGGED_IN
    q = begin()
    assert english(chatgpt.finish_login({"state": q["state"], "error": "access_denied"})["message"])
    q = begin()
    assert english(chatgpt.finish_login({"state": q["state"], "error": "server_error"})["message"])
    assert english(chatgpt.finish_login({"state": "not-ours", "code": "c"})["message"])
    for name in ("NOT_LOGGED_IN", "NO_PLAN", "EXPIRED", "UNREACHABLE", "LOGGED_IN", "LOGGED_IN_NO_PLAN", "NOT_OURS",
                 "TIMED_OUT", "DENIED", "UNVERIFIED"):
        assert english(getattr(chatgpt, name)), name
    monkeypatch.setenv("RUDINEX_LANG", "ja")
    assert chatgpt.DENIED == "ログインをやめました。"
