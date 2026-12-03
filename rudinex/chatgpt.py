"""ChatGPT にログイン：ChatGPT の月額プランの枠で頭脳（OpenAI のモデル）を動かすための、ログインとトークンの部品。

OpenAI の「Sign in with ChatGPT」の、オープンソースで手元で動くアプリ向けの枠を使います（申請も審査も要りません）。

【ログインの流れ】OAuth 2.0 の「認可コードフロー」に PKCE（ピクシー）を足したもの
  ① 人が［Continue with ChatGPT］を押すと、ブラウザで auth.openai.com のログインと同意の画面が開く。
     Rudinex は、このとき合言葉（code_verifier）を作って手元に残し、そのハッシュ（code_challenge）だけを送る。
  ② ログインが終わると、ブラウザが http://127.0.0.1:<ポート>/auth/callback に戻ってくる。引換券（code）付き。
  ③ Rudinex は、引換券と合言葉を auth.openai.com に送り、トークンと引き換える。
     合言葉を知っているのは、①でログインを始めた Rudinex だけ。引換券を盗み見られても、ほかの人は使えない。
  ④ アクセストークン（AI を呼ぶときに見せるもの）は1時間で切れる。切れる少し前に、リフレッシュトークンで新しくする。

【規約（Sign in with ChatGPT Terms）で守ること】
  ・Rudinex という名前で登録する（ほかのアプリを名乗らない）。
  ・トークンはこの PC の中だけに置く（~/.config/rudinex/chatgpt.json、本人だけが読める）。画面、.env、ログ、git に出さない。
  ・ほかのツールが Rudinex を通して ChatGPT を呼べる窓口を作らない。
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

AUTH_BASE = "https://auth.openai.com"  # ログインの行き先
ISSUER = "https://auth.openai.com"  # トークンを出した人（ID トークンの iss）
API_BASE = "https://api.openai.com/v1"  # モデルの一覧を取りにいく先
RESOURCE = "https://api.openai.com/v1"  # トークンを使う先
SCOPE = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
PLAN_SCOPE = "chatgpt.tokens.use.direct"  # これがあれば、ChatGPT のプランで AI を呼んでよい
USAGE_URL = "https://chatgpt.com/settings/usage"  # ChatGPT の使用量の画面（Manage usage）
STORE = Path.home() / ".config" / "rudinex" / "chatgpt.json"  # Rudinex のフォルダ（Dropbox の中かもしれない）には置かない
FIRST_CLIENT = "dynamic_agent_client"  # 初めてのログインで使う名前。ログインすると Rudinex 用の client_id（oaiapp_…）が届く
LOGIN_TTL = 600  # ログインを始めてから、戻ってくるまでの上限（秒）
REFRESH_MARGIN = 300  # 期限の何秒前から更新するか
TOKENS = ("access_token", "refresh_token", "id_token")
KEEP = ("client_id", "host_id")  # ログアウトしても残すもの（次のログインで、同じ Rudinex として登録し直さないため）

# 画面に出す文（日本語, English）。chatgpt.EXPIRED のように読むと、そのときの言語の文になる（下の __getattr__）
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
    """ログインやトークンの更新ができないとき。メッセージは画面にそのまま出せる日本語の案内。"""


_pending: dict | None = None  # 始めたログイン（1つだけ覚える）
_lock = threading.RLock()  # トークンの更新とファイルの書き換えを1つずつ（サブエージェントも同時に AI を呼ぶため）


# ── 保存 ────────────────────────────────────────────────


def load() -> dict:
    """保存したログイン情報。ない、壊れているときは {}。"""
    try:
        data = json.loads(STORE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    _hide(data)
    return data


def save(data: dict) -> None:
    """本人だけが読める形で書く（store.py）。"""
    store.write(STORE, data)
    _hide(data)


def _hide(data: dict) -> None:
    """トークンを柵に教える（道具の結果に出てきたら伏せる）。"""
    safety.SECRET_VALUES.update(v for k in TOKENS if isinstance(v := data.get(k), str))


def _claims(id_token: str) -> dict:
    """ID トークン（JWT）の中身。

    署名は確かめない。ID トークンは Rudinex が auth.openai.com から TLS で直接受け取るので、
    OpenID Connect Core 1.0 の 3.1.3.7 の6番目（トークンエンドポイントから直接受け取ったときは、署名の代わりに TLS の確認でよい）に当たる。
    ID トークンは、画面に出すメールアドレスにしか使わない。ChatGPT のプランを使ってよいかは scope で決める。
    """
    try:
        part = id_token.split(".")[1]
        data = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (AttributeError, IndexError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _mask(email) -> str | None:
    """メールアドレスの頭の2文字と @ 以降だけ（授業でプロジェクターに映すため）。"""
    if not isinstance(email, str) or not email:
        return None
    return email[:2] + "…" + (email[email.index("@"):] if "@" in email else "")


def _has_plan(data: dict) -> bool:
    return PLAN_SCOPE in str(data.get("scope") or "").split()


def status() -> dict:
    """画面に出すログインの状態。トークンは入れない。"""
    data = load()
    logged_in = bool(data.get("access_token"))
    return {"logged_in": logged_in, "plan": logged_in and _has_plan(data),
            "account": _mask(_claims(data.get("id_token") or "").get("email")) if logged_in else None}


def models() -> list[str]:
    """ログインのときに取った、このアカウントで使えるモデル。"""
    saved = load().get("models")
    return [m["slug"] for m in saved if isinstance(m, dict) and isinstance(m.get("slug"), str)] if isinstance(saved, list) else []


# ── 通信 ────────────────────────────────────────────────


def _json(raw: bytes) -> dict:
    try:
        body = json.loads(raw or b"{}")
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _open(request: urllib.request.Request, timeout: float = 30) -> tuple[int, dict]:
    """送って (HTTP の番号, JSON) を返す。つながらないときは (0, {})。"""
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
    """このアカウントで使えるモデル（一覧に出すもの）。取れなければ []（画面は決まった一覧を使う）。"""
    request = urllib.request.Request(f"{API_BASE}/models", headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"})
    _, body = _open(request)
    return [{"slug": m["slug"], "display_name": m.get("display_name") or m["slug"]} for m in body.get("models") or []
            if isinstance(m, dict) and m.get("visibility") == "list" and isinstance(m.get("slug"), str)]


def _token_fields(token: dict) -> dict:
    """トークンの返事から、保存するものを取り出す。"""
    try:
        life = int(token.get("expires_in") or 3600)
    except (TypeError, ValueError):
        life = 3600  # 読めない期限は、決まりの1時間とみなす
    return {
        **{k: token[k] for k in TOKENS if isinstance(token.get(k), str)},
        "scope": token.get("scope") or "",
        "expires_at": time.time() + life,
        "earliest_refresh_at": token.get("earliest_refresh_at"),  # この時刻（秒）より前は、切れていない限り更新しない
    }


# ── ログイン ────────────────────────────────────────────


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def start_login(port: int) -> str:
    """ログインを始める（①）。ブラウザで開く URL を返す。"""
    global _pending
    with _lock:
        data = load()
        if not data.get("host_id"):  # この PC の名前（中身に意味のない乱数）。初めてのログインの前に作って残す
            data["host_id"] = f"urn:uuid:{uuid.uuid4()}"
            save(data)
    client = data.get("client_id") or FIRST_CLIENT
    verifier = secrets.token_urlsafe(48)  # 合言葉。手元にだけ残す
    redirect = f"http://127.0.0.1:{port}/auth/callback"  # localhost ではなく 127.0.0.1（OpenAI の決まり）
    params = {
        "response_type": "code", "client_id": client, "ext_agent_host_id": data["host_id"], "redirect_uri": redirect,
        "scope": SCOPE, "resource": RESOURCE, "state": secrets.token_urlsafe(24), "nonce": secrets.token_urlsafe(24),
        "code_challenge": _b64url(hashlib.sha256(verifier.encode()).digest()), "code_challenge_method": "S256",
    }
    if client == FIRST_CLIENT:
        params["agent_name_hint"] = "Rudinex"  # 初めての登録で名乗る名前
    if data.get("access_token") and not _has_plan(data):
        params["prompt"] = "consent"  # プランの利用を断ったあとは、同意の画面をもう一度出す
    _pending = {"state": params["state"], "nonce": params["nonce"], "verifier": verifier, "redirect_uri": redirect,
                "client_id": client, "started": time.time()}
    return f"{AUTH_BASE}/api/accounts/authorize?" + urllib.parse.urlencode(params)


def finish_login(query: dict[str, str]) -> dict:
    """ブラウザが戻ってきたとき（②③）。{"ok", "plan", "account", "message"} を返す（例外は出さない）。"""
    global _pending

    def fail(message: str) -> dict:
        return {"ok": False, "plan": False, "account": None, "message": message}

    pending = _pending
    # state は、ログインを始めたときに作った乱数。合わない戻りは、ほかのページが作った偽物かもしれない。
    # 始めたログインは消さない（偽物の戻りで、本物のログインを止められないように）
    if pending is None or not hmac.compare_digest(str(query.get("state") or "").encode(), pending["state"].encode()):
        return fail(text("NOT_OURS"))
    _pending = None  # 合った戻りは1回で使い切る
    if time.time() - pending["started"] > LOGIN_TTL:
        return fail(text("TIMED_OUT"))
    if query.get("error"):
        return fail(text("DENIED") if query["error"] == "access_denied" else t(f"ログインできませんでした（{query['error']}）。",
                                                                               f"Could not log in ({query['error']})."))
    if query.get("iss", ISSUER) != ISSUER or not query.get("code"):
        return fail(text("UNVERIFIED"))
    client = query.get("client_id") or pending["client_id"]  # 初めての登録なら、Rudinex 用の client_id が付いてくる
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


# ── トークン ────────────────────────────────────────────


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
    """AI を呼ぶときに見せるトークン（④ 期限が近ければ新しくする）。使えなければ ChatGPTError。"""
    # ponytail: ファイルのロックはない（OS ごとに書き方が違う）。同じ PC で2つの Rudinex がほぼ同時に更新したときだけ、
    # ログインし直しが要る。困るようになったら、fcntl（macOS、Linux）と msvcrt（Windows）でロックする
    with _lock:
        data = load()  # 毎回読み直す（ほかの Rudinex が更新していれば、その新しいトークンを使う）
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
        if status_code not in (400, 401):  # 断られたのではない（混んでいる、止められた、など）。ログインは消さない
            raise ChatGPTError(t(f"ChatGPT のログインの更新が一時的にできません（{status_code}）。少し待ってから、もう一度送ってください。",
                                 f"The ChatGPT login cannot be renewed right now ({status_code}). Wait a moment and send it again."))
        newer = load()  # 断られた（refresh_token_reused など）。ほかの Rudinex が先に更新していれば、それを使う
        if newer.get("access_token") and newer.get("refresh_token") not in (None, sent):
            return newer["access_token"]
        _forget(newer)
        raise ChatGPTError(text("EXPIRED"))


def _forget(data: dict) -> None:
    save({k: data[k] for k in KEEP if k in data})


def forget_tokens() -> None:
    """トークンを消す（client_id と host_id は残す）。ログインが切れたとき。"""
    with _lock:
        _forget(load())


def logout() -> None:
    """OpenAI にリフレッシュトークンの取り消しを頼んでから、トークンを消す（取り消しに失敗しても消す）。"""
    data = load()
    if data.get("refresh_token"):
        _post_form(f"{AUTH_BASE}/api/accounts/oauth/revoke", {"token": data["refresh_token"], "client_id": data.get("client_id") or ""},
                   timeout=10)
    forget_tokens()
