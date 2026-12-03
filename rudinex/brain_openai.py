"""頭脳（OpenAI）：OpenAI の Responses API で AI を呼ぶ部分。

Gemini（brain.py）と同じ形の返事 {text, tool_calls, raw, usage, finish_reason} を返すので、
制御ループ（agent.py）は、どちらの会社のモデルかを知らずに動けます。

ここでは SDK を使わず、標準ライブラリで JSON を送り、JSON を受け取ります。
「AI を呼ぶ」とは、台本と履歴と道具の説明書を JSON にして送ることだと、コードで読めるようにするためです。
ローカル LLM（Ollama、LM Studio）も同じ形の API を持っているので、将来は BASE_URL を変えれば届きます。

鍵は2つから選べます（brain.openai_auth）。
  API キー：OpenAI のサイトで作ったキー。使った分だけ料金がかかる。
  ChatGPT：ChatGPT にログインして受け取ったトークン（chatgpt.py）。月額プランの枠で動く。
           このときは OpenAI の決まりで、返事をストリーム（少しずつ届く形）で受け取り、道具を1つの束（namespace）に包んで渡す。
"""

import http.client
import json
import os
import urllib.error
import urllib.request

from rudinex import brain, chatgpt
from rudinex.lang import t

BASE_URL = "https://api.openai.com/v1"  # つなぎ先
NAMESPACE = "rudinex"  # ChatGPT のプランで動かすとき、道具を包む束の名前
USAGE_LINK = {"text": "Manage usage", "url": chatgpt.USAGE_URL}  # ChatGPT の使用量の画面


# ── 履歴の変換 ──────────────────────────────────────────


def to_input(history: list[dict], model: str, via: str = "api_key") -> list[dict]:
    """Rudinex の履歴を、Responses API の input（項目のリスト）に変換する。

    OpenAI の返事は、同じモデルに同じつなぎ方（via）で送るときだけ、そのまま送り返す
    （AI が考えた中身＝暗号化された推論を、続けて使わせるため。別の鍵では読めないかもしれない）。
    それ以外（Gemini の返事、別のモデルやつなぎ方の返事）は、文章と道具の呼び出しから作り直す。
    """
    items: list[dict] = []
    waiting: list[str] = []  # 名前（call_id）を付けた呼び出しのうち、まだ結果が来ていないもの
    count = 0
    for item in history:
        if item["role"] == "user":
            items.append({"role": "user", "content": item["text"]})
        elif item["role"] == "assistant":
            raw = item.get("raw")
            if isinstance(raw, dict) and raw.get("model") == model and raw.get("via", "api_key") == via:
                items.extend(raw["output"])
                continue
            if item["text"]:
                items.append({"role": "assistant", "content": item["text"]})
            for c in item["tool_calls"]:
                call_id = c.get("id")
                if not call_id:  # Gemini の呼び出しには名前がないことがある。結果と同じ順で名前を付ける
                    count += 1
                    call_id = f"call_{count}"
                    waiting.append(call_id)
                call = {"type": "function_call", "call_id": call_id, "name": c["name"],
                        "arguments": json.dumps(c["args"], ensure_ascii=False)}
                if via == "chatgpt":  # 道具を束に包んで渡しているので、呼び出しにも束の名前を付ける
                    call["namespace"] = NAMESPACE
                items.append(call)
        else:  # tool
            call_id = item.get("id") or (waiting.pop(0) if waiting else "")
            items.append({"type": "function_call_output", "call_id": call_id, "output": item["result"]})
    return items


# ── 呼び出し ────────────────────────────────────────────

NAMESPACE_DESCRIPTION = "Rudinex の道具"  # AI に渡す道具の説明書の一部（英語対応の 3 で扱う）


def _explain(status: int, detail: str) -> str:
    """HTTP の失敗を、画面に出す日本語の案内に変える。"""
    if status == 401:
        return t("OpenAI の API キーが正しくありません（401）。画面の右上の［設定］で、OpenAI API キーを入れ直してください。",
                 "The OpenAI API key is not valid (401). Enter the OpenAI API key again in [Settings] at the top right.")
    if status == 429:
        return t("OpenAI の利用の上限に達したか、残高が足りません（429）。OpenAI のサイトで、使用量と支払いを確かめてください。",
                 "You have reached the OpenAI usage limit, or your balance is too low (429). Check usage and billing on the OpenAI site.")
    if status == 404:
        return t(f"モデルが見つかりません（404）。画面の上の「モデル」か、サブエージェントのモデルを、ほかのものにしてください。{detail}",
                 f"Model not found (404). Choose another model under \"Model\" at the top of the screen, or another model for the sub-agent. {detail}")
    if status >= 500:
        return t(f"OpenAI の側で問題が起きています（{status}）。少し待ってから、もう一度送ってください。{detail}",
                 f"OpenAI has a problem on its side ({status}). Wait a moment and send it again. {detail}")
    return t(f"OpenAI の呼び出しに失敗しました（{status}）。{detail}", f"The OpenAI call failed ({status}). {detail}")


def _post(path: str, body: dict, key: str) -> dict:
    request = urllib.request.Request(
        BASE_URL + path,
        data=json.dumps(body, ensure_ascii=False).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=brain.TIMEOUT_SECONDS) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as e:
        try:  # エラーの本文は JSON とは限らない（HTML のエラーページなど）
            detail = json.loads(e.read())["error"]["message"] or ""
        except (ValueError, KeyError, TypeError, OSError, http.client.HTTPException):
            detail = ""
        raise brain.BrainError(_explain(e.code, str(detail).replace(key, "…"))) from e
    except http.client.HTTPException as e:  # 返事の本文が途中で切れた（IncompleteRead など）
        raise brain.BrainError(t("OpenAI からの返事が途中で切れました。インターネットにつながっているかを確かめて、もう一度送ってください。",
                                 "The reply from OpenAI was cut off. Check your internet connection and send it again.")) from e
    except (urllib.error.URLError, OSError) as e:
        raise _unreachable(e) from e
    except ValueError as e:  # 200 なのに JSON でない
        raise brain.BrainError(t("OpenAI から、読めない返事が届きました。もう一度送ってください。",
                                 "OpenAI sent a reply that could not be read. Send it again.")) from e


def _unreachable(e: OSError) -> brain.BrainError:
    """時間切れか、つながらないときの案内。"""
    if isinstance(e, TimeoutError) or isinstance(getattr(e, "reason", None), TimeoutError):
        return brain.BrainError(
            t(f"AI から {brain.TIMEOUT_SECONDS} 秒たっても返事がありませんでした。インターネットにつながっているかを確かめて、もう一度送ってください。",
              f"No reply from the AI after {brain.TIMEOUT_SECONDS} seconds. Check your internet connection and send it again.")
        )
    return brain.BrainError(t("AI のサーバーにつながりません。インターネットにつながっているかを確かめて、もう一度送ってください。",
                              "Cannot reach the AI server. Check your internet connection and send it again."))


# ── ChatGPT のプランで呼ぶ（ストリーム） ─────────────────

CUT = ("ChatGPT からの返事が途中で切れました。インターネットにつながっているかを確かめて、もう一度送ってください。",
       "The reply from ChatGPT was cut off. Check your internet connection and send it again.")


def _plan_error(status: int | None, error: dict, token: str) -> brain.BrainError:
    """ChatGPT のプランの失敗を、画面に出す日本語の案内に変える（OpenAI の文書「Errors and recovery」の表のとおり）。"""
    code, message = error.get("code"), str(error.get("message") or "")
    if code == "subscription_sharing_usage_limit_exceeded":
        return brain.BrainError(
            t("ChatGPT のプランの利用の上限に達しました。いつ戻るかは ChatGPT の使用量の画面で確かめてください。"
              "急ぐときは［設定］で API キーのつなぎ方に切り替えられます。",
              "You have reached the usage limit of your ChatGPT plan. Check when it resets on the ChatGPT usage page. "
              "If you are in a hurry, switch to the API key connection in [Settings]."), link=USAGE_LINK)
    if code == "subscription_sharing_user_not_eligible":
        text = t(f"このアカウントのプランでは、ほかのアプリから ChatGPT を使えません（OpenAI の説明：{message}）。",
                 f"This account's plan does not allow using ChatGPT from other apps (OpenAI says: {message}).")
        return brain.BrainError(text.replace(token, "…"), link=USAGE_LINK)
    if code == "subscription_sharing_usage_unavailable":
        return brain.BrainError(t("ChatGPT のプランの確認が一時的にできません。少し待ってから、もう一度送ってください。",
                                  "Your ChatGPT plan cannot be checked right now. Wait a moment and send it again."))
    if code == "subscription_sharing_unsupported_capability":
        return brain.BrainError(t(f"Rudinex が、ChatGPT のプランでは使えない項目（{error.get('param')}）を送りました。Rudinex の不具合です。",
                                  f"Rudinex sent a field the ChatGPT plan does not support ({error.get('param')}). This is a bug in Rudinex."))
    text = t(f"ChatGPT の呼び出しに失敗しました（{status}）。{message}", f"The ChatGPT call failed ({status}). {message}") if status else t(f"ChatGPT が途中で失敗しました：{message}",
                                                                                                                             f"ChatGPT failed partway: {message}")
    return brain.BrainError(text.replace(token, "…"))


def _stream(path: str, body: dict, token: str) -> dict:
    """ストリームで送り、届いた知らせを1行ずつ読む。終わりの知らせ（response.completed など）の response を返す。

    文字は少しずつ届くが、Rudinex は返事がそろってから画面に出す（Gemini や API キーのときと同じ）。
    """
    request = urllib.request.Request(BASE_URL + path, data=json.dumps(body, ensure_ascii=False).encode(), headers={
        "Authorization": f"Bearer {token}", "Content-Type": "application/json", "Accept": "text/event-stream"})
    try:
        with urllib.request.urlopen(request, timeout=brain.TIMEOUT_SECONDS) as response:
            for line in response:  # 知らせは「event: 名前」と「data: JSON」の行で届く。data の type で見分ける
                if not line.startswith(b"data:"):
                    continue
                try:
                    event = json.loads(line[5:])
                except ValueError:
                    continue
                kind = event.get("type") if isinstance(event, dict) else None
                if kind in ("response.completed", "response.incomplete"):
                    return event.get("response") or {}
                if kind == "response.failed":
                    raise _plan_error(None, (event.get("response") or {}).get("error") or {}, token)
                if kind == "error":
                    raise _plan_error(None, event["error"] if isinstance(event.get("error"), dict) else event, token)
    except urllib.error.HTTPError as e:  # ストリームが始まる前に断られた
        try:
            data = json.loads(e.read())
        except (ValueError, OSError, http.client.HTTPException):
            data = {}
        data = data if isinstance(data, dict) else {}
        if e.code == 401:  # トークンが使えない（ChatGPT の設定で接続を切られた、など）
            chatgpt.forget_tokens()
            raise brain.BrainError(chatgpt.EXPIRED) from e
        if isinstance(data.get("detail"), str):
            raise brain.BrainError(t(f"ChatGPT からの返事（{e.code}）：{data['detail']}",
                                     f"Reply from ChatGPT ({e.code}): {data['detail']}").replace(token, "…")) from e
        raise _plan_error(e.code, data.get("error") if isinstance(data.get("error"), dict) else {}, token) from e
    except http.client.HTTPException as e:
        raise brain.BrainError(t(*CUT)) from e
    except (urllib.error.URLError, OSError) as e:
        raise _unreachable(e) from e
    raise brain.BrainError(t(*CUT))  # 終わりの知らせが来ないまま閉じた


def call_openai(system: list[dict], history: list[dict], tools: list[dict], model: str) -> dict:
    """AI に台本（system）と履歴を送り、返事を受け取る（返り値は brain.call_model と同じ形）。

    ChatGPT のプランで動いたときは、返り値に "plan": True が付く（料金を数えないため）。
    """
    via = brain.openai_auth()
    if via == "chatgpt":
        try:
            key = chatgpt.access_token()
        except chatgpt.ChatGPTError as e:
            raise brain.BrainError(str(e)) from e
    else:
        key = os.getenv("OPENAI_API_KEY")
        if not key:
            raise brain.BrainError(t("OpenAI の API キーがありません。画面の右上の［設定］で、OpenAI API キーを入れてください。",
                                     "There is no OpenAI API key. Enter an OpenAI API key in [Settings] at the top right."))
    functions = [{"type": "function", **t} for t in tools]  # 道具の説明書。Gemini と同じ JSON Schema をそのまま渡せる
    if via == "chatgpt" and functions:
        functions = [{"type": "namespace", "name": NAMESPACE, "description": NAMESPACE_DESCRIPTION, "tools": functions}]
    body = {
        "model": model,
        "instructions": "\n\n".join(s["text"] for s in system),
        "input": to_input(history, model, via),
        **({"tools": functions} if functions else {}),
        "store": False,  # 会話を OpenAI 側に残さない
        "include": ["reasoning.encrypted_content"],  # 代わりに、AI が考えた中身を受け取り、次の手番で送り返す
    }
    data = _stream("/responses", {**body, "stream": True}, key) if via == "chatgpt" else _post("/responses", body, key)

    output = data.get("output") or []
    texts, tool_calls = [], []
    for item in output:
        if item.get("type") == "message":
            for part in item.get("content") or []:
                texts.append(part.get("text") or part.get("refusal") or "")
        elif item.get("type") == "function_call":
            try:
                args = json.loads(item.get("arguments") or "{}")
            except ValueError:
                args = {}  # 読めない引数は空にする（道具が「引数が足りません」と返し、AI が言い直せる）
            tool_calls.append({"name": item.get("name", ""), "args": args if isinstance(args, dict) else {}, "id": item.get("call_id")})

    u = data.get("usage") or {}
    details = u.get("input_tokens_details") or {}
    thoughts = (u.get("output_tokens_details") or {}).get("reasoning_tokens") or 0
    usage = {
        "input": u.get("input_tokens") or 0,
        "cached": details.get("cached_tokens") or 0,  # キャッシュから読んだ分（安い）
        "written": details.get("cache_write_tokens") or 0,  # キャッシュに書き込んだ分（高い）。読んだ分とは重ならない
        "output": (u.get("output_tokens") or 0) - thoughts,  # OpenAI の出力は思考を含むので、分けて数える
        "thoughts": thoughts,
    }
    status = data.get("status")
    reason = (data.get("incomplete_details") or {}).get("reason")
    finish_reason = None if status in (None, "completed") else status + (t(f"（{reason}）", f" ({reason})") if reason else "")
    result = {"text": "".join(texts), "tool_calls": tool_calls, "raw": {"model": model, "via": via, "output": output},
              "usage": usage, "finish_reason": finish_reason}
    return {**result, "plan": True} if via == "chatgpt" else result
