"""Read a method-A login (ADC) without using cryptography (for PCs where Windows app control blocked the cryptography DLL)."""

import json
import sys

import pytest
from google.auth import exceptions

from rudinex import adc, brain
from rudinex.brain import _explain

SECRET = "1//refresh-secret"


@pytest.fixture
def login(tmp_path, monkeypatch):
    """Place an ADC as a person logs in, and swap out the request to Google."""
    path = tmp_path / "application_default_credentials.json"
    path.write_text(json.dumps({
        "type": "authorized_user", "client_id": "cid", "client_secret": "csecret",
        "refresh_token": SECRET, "quota_project_id": "quota-p",
    }), encoding="utf-8")
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(path))
    sent = []
    answer = {"value": (200, {"access_token": "ya29.first", "expires_in": 3600})}
    monkeypatch.setattr(adc, "_post_form", lambda url, form: sent.append((url, form)) or answer["value"])
    return {"path": path, "sent": sent, "answer": answer}


def vertex(monkeypatch, project="p"):
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "true")
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    if project:
        monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", project)
    else:
        monkeypatch.delenv("GOOGLE_CLOUD_PROJECT", raising=False)
    monkeypatch.setenv("GOOGLE_CLOUD_LOCATION", "global")
    monkeypatch.setattr(brain, "_client", None)


def test_blocked_is_true_when_cryptography_cannot_be_loaded(monkeypatch):
    assert adc.blocked() is False
    monkeypatch.setitem(sys.modules, "google.auth.crypt", None)  # importing it would raise ImportError
    assert adc.blocked() is True


def test_vertex_uses_own_login_when_blocked(monkeypatch, login):
    vertex(monkeypatch)
    monkeypatch.setattr(adc, "blocked", lambda: True)
    made = []
    monkeypatch.setattr(brain.genai, "Client", lambda **kw: made.append(kw))
    brain._get_client()
    cred = made[0]["credentials"]
    assert isinstance(cred, adc.Credentials)
    assert made[0]["project"] == "p" and cred.quota_project_id == "quota-p"
    assert cred.token == "ya29.first"
    url, form = login["sent"][0]
    assert url == adc.TOKEN_URL
    assert form == {"grant_type": "refresh_token", "client_id": "cid", "client_secret": "csecret", "refresh_token": SECRET}


def test_vertex_leaves_login_to_google_auth_when_not_blocked(monkeypatch, login):
    vertex(monkeypatch)
    made = []
    monkeypatch.setattr(brain.genai, "Client", lambda **kw: made.append(kw))
    brain._get_client()
    assert "credentials" not in made[0] and login["sent"] == []


def test_the_real_sdk_takes_the_token_without_refreshing_by_itself(monkeypatch, login):
    # when expired, the SDK loads google.auth.transport.requests, but that also loads cryptography, so it gets blocked. We refresh the token ourselves
    vertex(monkeypatch)
    monkeypatch.setattr(adc, "blocked", lambda: True)
    monkeypatch.setitem(sys.modules, "google.auth.transport.requests", None)
    client = brain._get_client()
    assert client._api_client._access_token() == "ya29.first"


def test_token_is_renewed_shortly_before_it_expires(monkeypatch, login):
    now = {"t": 1000.0}
    monkeypatch.setattr(adc.time, "time", lambda: now["t"])
    cred = adc.Credentials()
    assert cred.token == "ya29.first" and cred.token == "ya29.first"
    assert len(login["sent"]) == 1
    login["answer"]["value"] = (200, {"access_token": "ya29.second", "expires_in": 3600})
    now["t"] += 3600 - adc.EARLY
    assert cred.token == "ya29.second" and len(login["sent"]) == 2
    assert cred.expired is False and cred.valid is True


def test_no_project_uses_the_quota_project_of_the_login(monkeypatch, login):
    vertex(monkeypatch, project=None)
    monkeypatch.setattr(adc, "blocked", lambda: True)
    made = []
    monkeypatch.setattr(brain.genai, "Client", lambda **kw: made.append(kw))
    brain._get_client()
    assert made[0]["project"] == "quota-p"


def test_no_project_anywhere_asks_for_google_cloud_project(monkeypatch, login):
    data = json.loads(login["path"].read_text(encoding="utf-8"))
    del data["quota_project_id"]
    login["path"].write_text(json.dumps(data), encoding="utf-8")
    vertex(monkeypatch, project=None)
    monkeypatch.setattr(adc, "blocked", lambda: True)
    with pytest.raises(ValueError) as e:
        brain._get_client()
    assert "プロジェクト ID" in _explain(e.value)


def test_missing_login_says_to_log_in(monkeypatch, tmp_path):
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(tmp_path / "none.json"))
    with pytest.raises(exceptions.DefaultCredentialsError) as e:
        adc.Credentials()
    assert "gcloud auth application-default login" in _explain(e.value)


def test_service_account_key_is_explained(monkeypatch, login):
    login["path"].write_text(json.dumps({"type": "service_account", "private_key": "-----BEGIN"}), encoding="utf-8")
    with pytest.raises(adc.AdcError) as e:
        adc.Credentials()
    msg = _explain(e.value)
    assert "gcloud auth application-default login" in msg and "API キー" in msg and "BEGIN" not in msg


@pytest.mark.parametrize("answer, expected", [
    ((400, {"error": "invalid_grant", "error_description": SECRET}), "期限が切れています"),
    ((200, {"expires_in": 3600}), "期限が切れています"),
    ((0, {}), "インターネット"),
])
def test_refresh_failures_are_explained_without_the_secret(monkeypatch, login, answer, expected):
    login["answer"]["value"] = answer
    cred = adc.Credentials()
    with pytest.raises(Exception) as e:
        cred.token
    msg = _explain(e.value)
    assert expected in msg and SECRET not in msg and SECRET not in str(e.value)


def test_explain_blocked_dll():
    e = ImportError("DLL load failed while importing _cffi_backend: アプリケーション制御ポリシーによってこのファイルがブロックされました。",
                    name="_cffi_backend")
    msg = _explain(e)
    assert "Windows" in msg and "_cffi_backend" in msg and "API キー" in msg


def english(text: str) -> bool:
    from rudinex import lang
    return bool(text) and lang.JAPANESE.search(text) is None


def test_adc_messages_in_english(monkeypatch, login):
    monkeypatch.setenv("RUDINEX_LANG", "en")
    login["path"].write_text(json.dumps({"type": "service_account", "private_key": "-----BEGIN"}), encoding="utf-8")
    with pytest.raises(adc.AdcError) as e:
        adc.Credentials()
    assert english(_explain(e.value)) and "gcloud auth application-default login" in _explain(e.value)


@pytest.mark.parametrize("answer", [(400, {"error": "invalid_grant", "error_description": SECRET}), (0, {})])
def test_adc_refresh_failures_in_english(monkeypatch, login, answer):
    cred = adc.Credentials()
    monkeypatch.setenv("RUDINEX_LANG", "en")
    login["answer"]["value"] = answer
    with pytest.raises(Exception) as e:
        cred.token
    msg = _explain(e.value)
    assert english(msg) and english(str(e.value)) and SECRET not in msg
