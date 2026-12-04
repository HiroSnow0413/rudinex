"""The brain (OpenAI): the part that calls the AI through the OpenAI Responses API.

It returns a reply in the same shape as Gemini (brain.py), {text, tool_calls, raw, usage, finish_reason},
so the control loop (agent.py) can run without knowing which provider's model it is.

Here no SDK is used: it sends JSON and receives JSON with the standard library.
This is so the code shows that "calling the AI" means sending the system prompt, the history and the tool descriptions as JSON.
Local LLMs (Ollama, LM Studio) have an API of the same shape, so in the future changing BASE_URL would reach them.

There are two keys to choose from (brain.openai_auth).
  API key: a key created on the OpenAI site. You pay for what you use.
  ChatGPT: a token received by logging in to ChatGPT (chatgpt.py). Runs within the monthly plan.
           In this case, by OpenAI's rules, the reply is received as a stream (arriving bit by bit), and the tools are wrapped into one bundle (namespace) when passed.
"""

import http.client
import json
import os
import urllib.error
import urllib.request

from rudinex import brain, chatgpt
from rudinex.lang import t

BASE_URL = "https://api.openai.com/v1"  # Where to connect
NAMESPACE = "rudinex"  # The name of the bundle that wraps the tools when running on a ChatGPT plan
USAGE_LINK = {"text": "Manage usage", "url": chatgpt.USAGE_URL}  # The ChatGPT usage screen


# ── Converting the history ──────────────────────────────────────────


def to_input(history: list[dict], model: str, via: str = "api_key") -> list[dict]:
    """Convert Rudinex's history into the Responses API input (a list of items).

    An OpenAI reply is sent back as it is only when it goes to the same model over the same connection (via)
    (so the AI can keep using what it thought, the encrypted reasoning; another key might not be able to read it).
    Everything else (Gemini replies, replies from another model or connection) is rebuilt from the text and the tool calls.
    """
    items: list[dict] = []
    waiting: list[str] = []  # Calls we gave a name (call_id) that have not had a result yet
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
                if not call_id:  # A Gemini call may have no name. Name them in the same order as the results
                    count += 1
                    call_id = f"call_{count}"
                    waiting.append(call_id)
                call = {"type": "function_call", "call_id": call_id, "name": c["name"],
                        "arguments": json.dumps(c["args"], ensure_ascii=False)}
                if via == "chatgpt":  # The tools are passed wrapped in a bundle, so the call gets the bundle name too
                    call["namespace"] = NAMESPACE
                items.append(call)
        else:  # tool
            call_id = item.get("id") or (waiting.pop(0) if waiting else "")
            items.append({"type": "function_call_output", "call_id": call_id, "output": item["result"]})
    return items


# ── Calling ────────────────────────────────────────────

NAMESPACE_DESCRIPTION = "Rudinex の道具"  # Part of the tool descriptions handed to the AI (handled in part 3 of the English support)


def _explain(status: int, detail: str) -> str:
    """Turn an HTTP failure into guidance to show on the screen."""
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
        try:  # The error body is not always JSON (for example an HTML error page)
            detail = json.loads(e.read())["error"]["message"] or ""
        except (ValueError, KeyError, TypeError, OSError, http.client.HTTPException):
            detail = ""
        raise brain.BrainError(_explain(e.code, str(detail).replace(key, "…"))) from e
    except http.client.HTTPException as e:  # The reply body was cut off midway (IncompleteRead and so on)
        raise brain.BrainError(t("OpenAI からの返事が途中で切れました。インターネットにつながっているかを確かめて、もう一度送ってください。",
                                 "The reply from OpenAI was cut off. Check your internet connection and send it again.")) from e
    except (urllib.error.URLError, OSError) as e:
        raise _unreachable(e) from e
    except ValueError as e:  # A 200 that is not JSON
        raise brain.BrainError(t("OpenAI から、読めない返事が届きました。もう一度送ってください。",
                                 "OpenAI sent a reply that could not be read. Send it again.")) from e


def _unreachable(e: OSError) -> brain.BrainError:
    """Guidance for a timeout or an unreachable server."""
    if isinstance(e, TimeoutError) or isinstance(getattr(e, "reason", None), TimeoutError):
        return brain.BrainError(
            t(f"AI から {brain.TIMEOUT_SECONDS} 秒たっても返事がありませんでした。インターネットにつながっているかを確かめて、もう一度送ってください。",
              f"No reply from the AI after {brain.TIMEOUT_SECONDS} seconds. Check your internet connection and send it again.")
        )
    return brain.BrainError(t("AI のサーバーにつながりません。インターネットにつながっているかを確かめて、もう一度送ってください。",
                              "Cannot reach the AI server. Check your internet connection and send it again."))


# ── Calling on a ChatGPT plan (stream) ─────────────────

CUT = ("ChatGPT からの返事が途中で切れました。インターネットにつながっているかを確かめて、もう一度送ってください。",
       "The reply from ChatGPT was cut off. Check your internet connection and send it again.")


def _plan_error(status: int | None, error: dict, token: str) -> brain.BrainError:
    """Turn a ChatGPT plan failure into guidance to show on the screen (following the table in OpenAI's "Errors and recovery" document)."""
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
    """Send as a stream and read the notices that arrive one line at a time. Return the response of the closing notice (response.completed and so on).

    The text arrives bit by bit, but Rudinex shows it on the screen only once the reply is complete (the same as with Gemini or an API key).
    """
    request = urllib.request.Request(BASE_URL + path, data=json.dumps(body, ensure_ascii=False).encode(), headers={
        "Authorization": f"Bearer {token}", "Content-Type": "application/json", "Accept": "text/event-stream"})
    try:
        with urllib.request.urlopen(request, timeout=brain.TIMEOUT_SECONDS) as response:
            for line in response:  # Notices arrive as "event: name" and "data: JSON" lines. Tell them apart by the type in data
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
    except urllib.error.HTTPError as e:  # Refused before the stream started
        try:
            data = json.loads(e.read())
        except (ValueError, OSError, http.client.HTTPException):
            data = {}
        data = data if isinstance(data, dict) else {}
        if e.code == 401:  # The token is unusable (for example, the connection was cut in the ChatGPT settings)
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
    raise brain.BrainError(t(*CUT))  # Closed without the closing notice arriving


def call_openai(system: list[dict], history: list[dict], tools: list[dict], model: str) -> dict:
    """Send the AI the system prompt (system) and the history, and receive the reply (the return value has the same shape as brain.call_model).

    When it ran on a ChatGPT plan, the return value gets "plan": True (so the cost is not counted).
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
    functions = [{"type": "function", **t} for t in tools]  # The tool descriptions. The same JSON Schema as Gemini can be passed as it is
    if via == "chatgpt" and functions:
        functions = [{"type": "namespace", "name": NAMESPACE, "description": NAMESPACE_DESCRIPTION, "tools": functions}]
    body = {
        "model": model,
        "instructions": "\n\n".join(s["text"] for s in system),
        "input": to_input(history, model, via),
        **({"tools": functions} if functions else {}),
        "store": False,  # Do not keep the conversation on the OpenAI side
        "include": ["reasoning.encrypted_content"],  # Instead, receive what the AI thought and send it back on the next turn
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
                args = {}  # Make an unreadable argument empty (the tool replies that arguments are missing, and the AI can retry)
            tool_calls.append({"name": item.get("name", ""), "args": args if isinstance(args, dict) else {}, "id": item.get("call_id")})

    u = data.get("usage") or {}
    details = u.get("input_tokens_details") or {}
    thoughts = (u.get("output_tokens_details") or {}).get("reasoning_tokens") or 0
    usage = {
        "input": u.get("input_tokens") or 0,
        "cached": details.get("cached_tokens") or 0,  # The part read from the cache (cheap)
        "written": details.get("cache_write_tokens") or 0,  # The part written to the cache (expensive). It does not overlap with the part read
        "output": (u.get("output_tokens") or 0) - thoughts,  # OpenAI's output includes thinking, so count them separately
        "thoughts": thoughts,
    }
    status = data.get("status")
    reason = (data.get("incomplete_details") or {}).get("reason")
    finish_reason = None if status in (None, "completed") else status + (t(f"（{reason}）", f" ({reason})") if reason else "")
    result = {"text": "".join(texts), "tool_calls": tool_calls, "raw": {"model": model, "via": via, "output": output},
              "usage": usage, "finish_reason": finish_reason}
    return {**result, "plan": True} if via == "chatgpt" else result
