"""方式A（Google Cloud にログイン）のログイン情報（ADC）を、cryptography を使わずに読む。

Windows のスマート アプリ コントロールや、会社や学校の PC の管理者の設定が、cryptography の部品（_cffi_backend の DLL）を
止めることがある。google-auth は、ログインの部品を読むときに cryptography も読むので、止められると方式A が使えない。
そのときだけ、「gcloud auth application-default login」が残したファイルを自分で読み、
標準の urllib でアクセストークンをもらう。扱うのは、人がログインした形（authorized_user）だけ。
サービスアカウントの鍵は、署名に cryptography が要るので扱えない。

更新用のトークン（refresh_token）は秘密なので、覚えておかず、画面にもログにも出さない。使うたびにファイルから読む。
"""

import json
import os
import threading
import time
from pathlib import Path

from google.auth import _cloud_sdk, credentials, exceptions

from rudinex.chatgpt import _post_form
from rudinex.lang import t

TOKEN_URL = "https://oauth2.googleapis.com/token"
EARLY = 300  # 切れる5分前に新しくする（送っている途中で切れないように）
LOGIN = ("ターミナルで「gcloud auth application-default login」を実行してログインするか、画面の右上の［設定］で API キー方式に切り替えてください。",
         "Log in by running \"gcloud auth application-default login\" in the terminal, or switch to the API key connection in [Settings] at the top right.")


class AdcError(Exception):
    """この形のログイン情報は使えない。メッセージは画面にそのまま出せる日本語の案内。"""


def blocked() -> bool:
    """cryptography が読めないか（読めないと、google-auth のログインの部品が使えない）。"""
    try:
        import google.auth.crypt  # noqa: F401
    except ImportError:
        return True
    return False


def _load() -> dict:
    path = Path(os.getenv("GOOGLE_APPLICATION_CREDENTIALS") or _cloud_sdk.get_application_default_credentials_path())
    try:
        info = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise exceptions.DefaultCredentialsError(t("ADC のファイルがありません", "There is no ADC file")) from None
    except (OSError, ValueError):
        raise exceptions.DefaultCredentialsError(t("ADC のファイルが読めません", "Cannot read the ADC file")) from None
    if not isinstance(info, dict) or info.get("type") != "authorized_user":
        raise AdcError(
            t("この PC では、Windows のセキュリティ機能が、ログインの署名に使う部品（cryptography）を止めているため、"
              "サービスアカウントの鍵などは使えません。",
              "On this PC, a Windows security feature blocks the part used to sign logins (cryptography), "
              "so service account keys and similar cannot be used. ") + t(*LOGIN)
        )
    if not all(isinstance(info.get(k), str) for k in ("client_id", "client_secret", "refresh_token")):
        raise exceptions.DefaultCredentialsError(t("ADC のファイルの形が違います", "The ADC file has the wrong shape"))
    return info


class Credentials(credentials.Credentials):
    """token を読まれたときに、期限が近ければ自分で新しくする。

    SDK は期限が切れると google.auth.transport.requests で新しくしようとするが、それも cryptography を読むので止められる。
    そのため expired は使わず（expiry を持たない）、token の読み出しで新しくする。
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._until = 0.0
        super().__init__()
        self._quota_project_id = _load().get("quota_project_id")

    @property
    def token(self):
        with self._lock:
            if time.time() >= self._until - EARLY:
                self._fetch()
            return self._token

    @token.setter
    def token(self, value):
        self._token = value

    def refresh(self, request):
        with self._lock:
            self._fetch()

    def _fetch(self) -> None:
        info = _load()
        status, body = _post_form(TOKEN_URL, {
            "grant_type": "refresh_token", "client_id": info["client_id"],
            "client_secret": info["client_secret"], "refresh_token": info["refresh_token"],
        })
        if status == 0:
            raise exceptions.TransportError(t("Google のログインのサーバーにつながりません", "Cannot reach the Google login server"))
        token, seconds = body.get("access_token"), body.get("expires_in", 3600)
        if status != 200 or not isinstance(token, str) or not token:
            raise exceptions.RefreshError(t(f"アクセストークンをもらえませんでした（{status}）", f"Could not get an access token ({status})"))  # 返事の本文は出さない
        self._token = token
        self._until = time.time() + (seconds if type(seconds) is int and seconds > 0 else 3600)
