"""Read the login info (ADC) for the Google Cloud method (log in to Google Cloud) without using cryptography.

Windows Smart App Control, or an administrator's settings on a work or school PC, can block the cryptography
parts (the _cffi_backend DLL). google-auth also loads cryptography when it loads its login parts, so when it is blocked,
the Google Cloud method cannot be used. Only in that case, we read the file left by "gcloud auth application-default login" ourselves
and get an access token with the standard urllib. Only the form where a person logged in (authorized_user) is handled.
A service account key needs cryptography to sign, so it is not handled.

The refresh token (refresh_token) is a secret, so we do not keep it in memory, and never show it on screen or in logs. We read it from the file each time we use it.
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
EARLY = 300  # renew 5 minutes before it expires (so it does not expire in the middle of a request)
LOGIN = ("ターミナルで「gcloud auth application-default login」を実行してログインするか、画面の右上の［設定］で API キー方式に切り替えてください。",
         "Log in by running \"gcloud auth application-default login\" in the terminal, or switch to the API key connection in [Settings] at the top right.")


class AdcError(Exception):
    """This form of login info cannot be used. The message is guidance that can be shown on screen as is."""


def blocked() -> bool:
    """Whether cryptography cannot be loaded (if it cannot, google-auth's login parts cannot be used)."""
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
    """When token is read, renew it ourselves if it is close to expiring.

    When the token expires, the SDK tries to renew it through google.auth.transport.requests, but that also loads cryptography, so it can be blocked.
    So we do not use expired (we have no expiry), and renew when token is read.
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
            raise exceptions.RefreshError(t(f"アクセストークンをもらえませんでした（{status}）", f"Could not get an access token ({status})"))  # do not show the body of the reply
        self._token = token
        self._until = time.time() + (seconds if type(seconds) is int and seconds > 0 else 3600)
