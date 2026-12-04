"""Logging in to ChatGPT: the login and token parts for running the brain (OpenAI models) within the ChatGPT monthly plan.

This uses OpenAI's "Sign in with ChatGPT" allowance for open-source apps that run locally (no application or review is needed).

[The login flow] OAuth 2.0 "authorization code flow" plus PKCE (pronounced "pixie")
  (1) When the person presses [Continue with ChatGPT], the browser opens the auth.openai.com login and consent screen.
     At this point Rudinex makes a secret phrase (code_verifier), keeps it locally, and sends only its hash (code_challenge).
  (2) When the login finishes, the browser comes back to http://127.0.0.1:<port>/auth/callback, with a claim ticket (code).
  (3) Rudinex sends the ticket and the secret phrase to auth.openai.com and exchanges them for tokens.
     Only the Rudinex that started the login in (1) knows the secret phrase. Even if someone peeks at the ticket, nobody else can use it.
  (4) The access token (what is shown when calling the AI) expires in one hour. Shortly before it expires, it is renewed with the refresh token.

[What the terms (Sign in with ChatGPT Terms) require]
  - Register under the name Rudinex (do not pass as another app).
  - Keep the tokens only on this PC (~/.config/rudinex/chatgpt.json, readable only by the owner). Never show them on the screen, in .env, in logs or in git.
  - Do not create an entry point through which other tools can call ChatGPT via Rudinex.
"""

import base64
import hashlib
import hmac
import http.client
import json
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from rudinex import safety, store
from rudinex.lang import t

AUTH_BASE = "https://auth.openai.com"  # Where the login goes
ISSUER = "https://auth.openai.com"  # Who issued the token (iss of the ID token)
API_BASE = "https://api.openai.com/v1"  # Where to fetch the model list
RESOURCE = "https://api.openai.com/v1"  # Where the token is used
SCOPE = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
PLAN_SCOPE = "chatgpt.tokens.use.direct"  # With this, the AI may be called on the ChatGPT plan
USAGE_URL = "https://chatgpt.com/settings/usage"  # The ChatGPT usage screen (Manage usage)
STORE = Path.home() / ".config" / "rudinex" / "chatgpt.json"  # Not kept in Rudinex's folder (it may be inside Dropbox)
FIRST_CLIENT = "dynamic_agent_client"  # The name used for the very first login. After logging in, a client_id for Rudinex (oaiapp_...) arrives
LOGIN_TTL = 600  # The limit (seconds) from starting the login until the return
REFRESH_MARGIN = 300  # How many seconds before expiry to start renewing
TOKENS = ("access_token", "refresh_token", "id_token")
KEEP = ("client_id", "host_id")  # What is kept even after logout (so the next login does not register again as a new Rudinex)

# Texts shown on the screen (Japanese, English). Reading one like chatgpt.EXPIRED gives the text in the current language (see __getattr__ below)
TEXTS = {
    "NOT_LOGGED_IN": ("ChatGPT にログインしていません。［設定］で Continue with ChatGPT を押すか、API キーのつなぎ方に切り替えてください。",
                      "You are not logged in to ChatGPT. Press Continue with ChatGPT in [Settings], or switch to the API key connection."),
    "NO_PLAN": ("ChatGPT のプランの利用が許可されていません。［設定］で Continue with ChatGPT を押して、許可してください。",
                "Use of your ChatGPT plan is not allowed. Press Continue with ChatGPT in [Settings] and allow it."),
    "EXPIRED": ("ChatGPT のログインが切れました。［設定］で Continue with ChatGPT を押して、ログインし直してください。",
                "Your ChatGPT login has expired. Press Continue with ChatGPT in [Settings] and log in again."),
    "UNREACHABLE": ("ChatGPT のサーバーにつながりません。インターネットにつながっているかを確かめて、もう一度送ってください。",
                    "Cannot reach the ChatGPT server. Check your internet connection and send it again."),
    "LOGGED_IN": ("ChatGPT にログインしました。このタブを閉じて、Rudinex の画面に戻ってください。",
                  "You are logged in to ChatGPT. Close this tab and go back to the Rudinex screen."),
    "LOGGED_IN_NO_PLAN": ("ChatGPT にログインしましたが、プランの利用が許可されていません。"
                          "Rudinex の画面から、もう一度 Continue with ChatGPT を押して、許可してください。",
                          "You are logged in to ChatGPT, but use of your plan is not allowed. "
                          "On the Rudinex screen, press Continue with ChatGPT again and allow it."),
    "NOT_OURS": ("このログインは Rudinex が始めたものではないか、もう使われました。"
                 "Rudinex の画面から、もう一度 Continue with ChatGPT を押してください。",
                 "This login was not started by Rudinex, or it has already been used. "
                 "On the Rudinex screen, press Continue with ChatGPT again."),
    "TIMED_OUT": ("時間が切れました。Rudinex の画面から、もう一度 Continue with ChatGPT を押してください。",
                  "Time ran out. On the Rudinex screen, press Continue with ChatGPT again."),
    "DENIED": ("ログインをやめました。", "The login was cancelled."),
    "UNVERIFIED": ("ChatGPT からの返事を確かめられませんでした。もう一度ログインしてください。",
                   "The reply from ChatGPT could not be verified. Log in again."),
}


def text(name: str) -> str:
    return t(*TEXTS[name])


def __getattr__(name: str) -> str:
    if name in TEXTS:
        return text(name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


class ChatGPTError(Exception):
    """Raised when logging in or renewing the token fails. The message is guidance that can be shown on the screen as it is."""


_pending: dict | None = None  # The login that was started (only one is remembered)
_lock = threading.RLock()  # Do token renewal and file rewriting one at a time (sub-agents call the AI at the same time too)


# ── Saving ────────────────────────────────────────────────


def load() -> dict:
    """The saved login information. {} if there is none or it is broken."""
    try:
        data = json.loads(STORE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    _hide(data)
    return data


def save(data: dict) -> None:
    """Write it so that only the owner can read it (store.py)."""
    store.write(STORE, data)
    _hide(data)


def _hide(data: dict) -> None:
    """Tell the guard about the tokens (they are redacted if they show up in a tool result)."""
    safety.SECRET_VALUES.update(v for k in TOKENS if isinstance(v := data.get(k), str))


def _claims(id_token: str) -> dict:
    """The contents of the ID token (JWT).

    The signature is not verified. Rudinex receives the ID token directly from auth.openai.com over TLS,
    which falls under item 6 of 3.1.3.7 in OpenID Connect Core 1.0 (when received directly from the token endpoint, the TLS check may stand in for the signature).
    The ID token is used only for the email address shown on the screen. Whether the ChatGPT plan may be used is decided by scope.
    """
    try:
        part = id_token.split(".")[1]
        data = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (AttributeError, IndexError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _mask(email) -> str | None:
    """Only the first 2 characters of the email address and the part from @ on (because it may be shown on a projector in class)."""
    if not isinstance(email, str) or not email:
        return None
    return email[:2] + "…" + (email[email.index("@"):] if "@" in email else "")


def _has_plan(data: dict) -> bool:
    return PLAN_SCOPE in str(data.get("scope") or "").split()


def status() -> dict:
    """The login state to show on the screen. Tokens are not included."""
    data = load()
    logged_in = bool(data.get("access_token"))
    return {"logged_in": logged_in, "plan": logged_in and _has_plan(data),
            "account": _mask(_claims(data.get("id_token") or "").get("email")) if logged_in else None}


def models() -> list[str]:
    """The models this account can use, fetched at login."""
    saved = load().get("models")
    return [m["slug"] for m in saved if isinstance(m, dict) and isinstance(m.get("slug"), str)] if isinstance(saved, list) else []


# ── Communication ────────────────────────────────────────────────


def _json(raw: bytes) -> dict:
    try:
        body = json.loads(raw or b"{}")
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _open(request: urllib.request.Request, timeout: float = 30) -> tuple[int, dict]:
    """Send, and return (HTTP status code, JSON). (0, {}) if it cannot connect."""
    try:
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.status, _json(response.read())
        except urllib.error.HTTPError as e:
            return e.code, _json(e.read())
    except (urllib.error.URLError, OSError, http.client.HTTPException):
        return 0, {}


def _post_form(url: str, form: dict, timeout: float = 30) -> tuple[int, dict]:
    request = urllib.request.Request(url, data=urllib.parse.urlencode(form).encode(), headers={
        "Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"})
    return _open(request, timeout)


def _fetch_models(access_token: str) -> list[dict]:
    """The models this account can use (those to show in the list). [] if they cannot be fetched (the screen then uses the fixed list)."""
    request = urllib.request.Request(f"{API_BASE}/models", headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"})
    _, body = _open(request)
    return [{"slug": m["slug"], "display_name": m.get("display_name") or m["slug"]} for m in body.get("models") or []
            if isinstance(m, dict) and m.get("visibility") == "list" and isinstance(m.get("slug"), str)]


def _token_fields(token: dict) -> dict:
    """Pick out what to save from the token reply."""
    try:
        life = int(token.get("expires_in") or 3600)
    except (TypeError, ValueError):
        life = 3600  # Treat an unreadable expiry as the standard one hour
    return {
        **{k: token[k] for k in TOKENS if isinstance(token.get(k), str)},
        "scope": token.get("scope") or "",
        "expires_at": time.time() + life,
        "earliest_refresh_at": token.get("earliest_refresh_at"),  # Before this time (seconds), do not renew unless it has expired
    }


# ── Login ────────────────────────────────────────────


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def start_login(port: int) -> str:
    """Start the login (1). Return the URL to open in the browser."""
    global _pending
    with _lock:
        data = load()
        if not data.get("host_id"):  # This PC's name (a random value with no meaning). Made and kept before the first login
            data["host_id"] = f"urn:uuid:{uuid.uuid4()}"
            save(data)
    client = data.get("client_id") or FIRST_CLIENT
    verifier = secrets.token_urlsafe(48)  # The secret phrase. Kept only locally
    redirect = f"http://127.0.0.1:{port}/auth/callback"  # 127.0.0.1, not localhost (an OpenAI rule)
    params = {
        "response_type": "code", "client_id": client, "ext_agent_host_id": data["host_id"], "redirect_uri": redirect,
        "scope": SCOPE, "resource": RESOURCE, "state": secrets.token_urlsafe(24), "nonce": secrets.token_urlsafe(24),
        "code_challenge": _b64url(hashlib.sha256(verifier.encode()).digest()), "code_challenge_method": "S256",
    }
    if client == FIRST_CLIENT:
        params["agent_name_hint"] = "Rudinex"  # The name given at the first registration
    if data.get("access_token") and not _has_plan(data):
        params["prompt"] = "consent"  # After the plan use was declined, show the consent screen again
    _pending = {"state": params["state"], "nonce": params["nonce"], "verifier": verifier, "redirect_uri": redirect,
                "client_id": client, "started": time.time()}
    return f"{AUTH_BASE}/api/accounts/authorize?" + urllib.parse.urlencode(params)


def finish_login(query: dict[str, str]) -> dict:
    """When the browser comes back (2, 3). Return {"ok", "plan", "account", "message"} (raises no exception)."""
    global _pending

    def fail(message: str) -> dict:
        return {"ok": False, "plan": False, "account": None, "message": message}

    pending = _pending
    # state is a random value made when the login started. A return that does not match may be a fake made by another page.
    # Do not discard the login that was started (so a fake return cannot stop the real login)
    if pending is None or not hmac.compare_digest(str(query.get("state") or "").encode(), pending["state"].encode()):
        return fail(text("NOT_OURS"))
    _pending = None  # A matching return is used up after one use
    if time.time() - pending["started"] > LOGIN_TTL:
        return fail(text("TIMED_OUT"))
    if query.get("error"):
        return fail(text("DENIED") if query["error"] == "access_denied" else t(f"ログインできませんでした（{query['error']}）。",
                                                                               f"Could not log in ({query['error']})."))
    if query.get("iss", ISSUER) != ISSUER or not query.get("code"):
        return fail(text("UNVERIFIED"))
    client = query.get("client_id") or pending["client_id"]  # At the first registration, a client_id for Rudinex comes along
    status_code, token = _post_form(f"{AUTH_BASE}/api/accounts/oauth/token", {
        "grant_type": "authorization_code", "code": query["code"], "client_id": client,
        "code_verifier": pending["verifier"], "redirect_uri": pending["redirect_uri"], "resource": RESOURCE,
    })
    if status_code == 0:
        return fail(t("ChatGPT のサーバーにつながりませんでした。インターネットにつながっているかを確かめて、もう一度ログインしてください。",
                      "Could not reach the ChatGPT server. Check your internet connection and log in again."))
    if status_code != 200 or not isinstance(token.get("access_token"), str):
        return fail(t(f"トークンを受け取れませんでした（{status_code}）。もう一度ログインしてください。",
                      f"Could not receive the token ({status_code}). Log in again."))
    claims = _claims(token.get("id_token") or "")
    audience = claims.get("aud") if isinstance(claims.get("aud"), list) else [claims.get("aud")]
    expires = claims.get("exp")
    if (claims.get("iss") != ISSUER or client not in audience or not isinstance(expires, (int, float))
            or expires < time.time() or claims.get("nonce") != pending["nonce"]):
        return fail(text("UNVERIFIED"))
    fields = _token_fields(token)
    plan = _has_plan(fields)
    try:
        with _lock:
            data = {k: v for k, v in load().items() if k in KEEP}
            data.update(client_id=client, **fields)
            if plan:
                data["models"] = _fetch_models(fields["access_token"])
            save(data)
    except OSError:
        return fail(t("ログイン情報を保存できませんでした。~/.config/rudinex/ に書き込めるかを確かめて、もう一度ログインしてください。",
                      "Could not save the login. Check that ~/.config/rudinex/ is writable, then log in again."))
    return {"ok": True, "plan": plan, "account": _mask(claims.get("email")), "message": text("LOGGED_IN") if plan else text("LOGGED_IN_NO_PLAN")}


# ── Tokens ────────────────────────────────────────────


def _needs_refresh(data: dict) -> bool:
    now = time.time()
    try:
        expires = float(data.get("expires_at") or 0)
    except (TypeError, ValueError):
        expires = 0.0
    if now >= expires:
        return True
    if now < expires - REFRESH_MARGIN:
        return False
    earliest = data.get("earliest_refresh_at")
    return not isinstance(earliest, (int, float)) or now >= earliest


def access_token() -> str:
    """The token shown when calling the AI ((4) renewed if the expiry is near). ChatGPTError if it cannot be used."""
    # ponytail: there is no file lock (it is written differently on each OS). Only when two Rudinex on the same PC renew at almost the same time
    # is a new login needed. If that becomes a problem, lock with fcntl (macOS, Linux) and msvcrt (Windows)
    with _lock:
        data = load()  # Reread every time (if another Rudinex has renewed it, use its new token)
        if not data.get("access_token"):
            raise ChatGPTError(text("NOT_LOGGED_IN"))
        if not _has_plan(data):
            raise ChatGPTError(text("NO_PLAN"))
        if not _needs_refresh(data):
            return data["access_token"]
        sent = data.get("refresh_token")
        status_code, token = _post_form(f"{AUTH_BASE}/api/accounts/oauth/token", {
            "grant_type": "refresh_token", "refresh_token": sent or "", "client_id": data.get("client_id") or "", "resource": RESOURCE,
        })
        if status_code == 200 and isinstance(token.get("access_token"), str):
            data.update(_token_fields({**token, "scope": token.get("scope") or data.get("scope")}))
            save(data)
            return data["access_token"]
        if status_code == 0:
            raise ChatGPTError(text("UNREACHABLE"))
        if status_code not in (400, 401):  # It was not a refusal (busy, blocked, and so on). Do not erase the login
            raise ChatGPTError(t(f"ChatGPT のログインの更新が一時的にできません（{status_code}）。少し待ってから、もう一度送ってください。",
                                 f"The ChatGPT login cannot be renewed right now ({status_code}). Wait a moment and send it again."))
        newer = load()  # Refused (refresh_token_reused and so on). If another Rudinex renewed first, use that
        if newer.get("access_token") and newer.get("refresh_token") not in (None, sent):
            return newer["access_token"]
        _forget(newer)
        raise ChatGPTError(text("EXPIRED"))


def _forget(data: dict) -> None:
    save({k: data[k] for k in KEEP if k in data})


def forget_tokens() -> None:
    """Erase the tokens (client_id and host_id are kept). For when the login has expired."""
    with _lock:
        _forget(load())


def logout() -> None:
    """Ask OpenAI to revoke the refresh token, then erase the tokens (erase them even if the revoke fails)."""
    data = load()
    if data.get("refresh_token"):
        _post_form(f"{AUTH_BASE}/api/accounts/oauth/revoke", {"token": data["refresh_token"], "client_id": data.get("client_id") or ""},
                   timeout=10)
    forget_tokens()
