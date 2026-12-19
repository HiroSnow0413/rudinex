"""The brain (Claude): the part that calls the AI through Anthropic's Messages API.

It returns a reply in the same shape as Gemini (brain.py) and OpenAI (brain_openai.py), {text, tool_calls, raw, usage, finish_reason},
so the control loop (agent.py) can run without knowing which provider's model it is.

Like brain_openai.py, no SDK is used: it sends JSON and receives JSON with the standard library.
Compare the three: the loop and the tools are the same, and only the shape of the JSON sent just before calling differs.
  Gemini: contents + function_declarations   OpenAI: input + tools (type function)   Claude: messages + tools (input_schema)

Only an Anthropic API key is supported. Anthropic does not allow the Claude monthly plans (Pro, Max) to be used from other apps.
"""

import http.client
import json
import os
import urllib.error
import urllib.request

from rudinex import brain
from rudinex.brain_openai import _unreachable
from rudinex.lang import t

BASE_URL = "https://api.anthropic.com"  # Where to connect
VERSION = "2026-10-21"  # The API version (anthropic-version header)
MAX_TOKENS = 16000  # The most it may write in one reply (thinking included). Higher values need streaming, which Rudinex does not use
# Claude's thinking is tied to the conversation it was made in. Rudinex rebuilds the system prompt for each instruction (memory, TODO)
# and replaces old turns with a summary when it compacts, so thinking that no longer fits is dropped by the API instead of failing
BINDING = "thinking-binding-controls-2026-08-01"
# When the safety check declines, the API answers again with another model in the same call. Only these models have it
FALLBACK = "server-side-fallback-2026-07-01"
FALLBACK_MODELS = {"claude-opus-5-5"}


# ── Converting the history ──────────────────────────────────────────


def to_messages(history: list[dict]) -> list[dict]:
    """Convert Rudinex's history into the Messages API messages.

    A Claude reply is sent back as it is, even to another Claude model (thinking included; the API drops what that model cannot read).
    Everything else (Gemini and OpenAI replies) is rebuilt from the text and the tool calls.
    """
    messages: list[dict] = []
    waiting: list[str] = []  # Calls we gave a name (id) that have not had a result yet
    count = 0
    for item in history:
        if item["role"] == "user":
            messages.append({"role": "user", "content": item["text"]})
        elif item["role"] == "assistant":
            if not item["text"].strip() and not item["tool_calls"]:  # A reply with nothing in it (refused, or only thinking) is not sent
                continue
            raw = item.get("raw")
            if isinstance(raw, dict) and raw.get("content"):
                messages.append({"role": "assistant", "content": raw["content"]})
                continue
            content = [{"type": "text", "text": item["text"]}] if item["text"].strip() else []  # Claude rejects whitespace-only text
            for c in item["tool_calls"]:
                call_id = c.get("id")
                if not call_id:  # A Gemini call may have no name. Name them in the same order as the results
                    count += 1
                    call_id = f"toolu_{count}"
                    waiting.append(call_id)
                content.append({"type": "tool_use", "id": call_id, "name": c["name"], "input": c["args"]})
            messages.append({"role": "assistant", "content": content})
        else:  # tool
            block = {"type": "tool_result", "tool_use_id": item.get("id") or (waiting.pop(0) if waiting else ""),
                     **({"content": item["result"]} if item["result"] else {})}
            last = messages[-1] if messages else None
            if last and last["role"] == "user" and isinstance(last["content"], list):  # Results in a row go in one message
                last["content"].append(block)  # (split up, Claude learns to stop using tools in parallel)
            else:
                messages.append({"role": "user", "content": [block]})
    return messages


# ── Calling ────────────────────────────────────────────


def _explain(status: int, detail: str) -> str:
    """Turn an HTTP failure into guidance to show on the screen."""
    if status == 401:
        return t("Anthropic の API キーが正しくありません（401）。画面の右上の［設定］で、Anthropic API キーを入れ直してください。",
                 "The Anthropic API key is not valid (401). Enter the Anthropic API key again in [Settings] at the top right.")
    if status == 402:
        return t(f"Anthropic の支払いに問題があります（402）。Claude Console の Billing で、残高と支払い方法を確かめてください。{detail}",
                 f"There is a billing problem with Anthropic (402). Check your balance and payment method under Billing in the Claude Console. {detail}")
    if status == 429:
        return t(f"Anthropic の利用の上限に達しました（429）。少し待つか、Claude Console で上限を確かめてください。{detail}",
                 f"You have reached the Anthropic usage limit (429). Wait a moment, or check your limits in the Claude Console. {detail}")
    if status == 404:
        return t(f"モデルが見つかりません（404）。画面の上の「モデル」か、サブエージェントのモデルを、ほかのものにしてください。{detail}",
                 f"Model not found (404). Choose another model under \"Model\" at the top of the screen, or another model for the sub-agent. {detail}")
    if status == 529:
        return t("Claude が混んでいます（529）。少し待ってから、もう一度送ってください。",
                 "Claude is overloaded (529). Wait a moment and send it again.")
    if status >= 500:
        return t(f"Anthropic の側で問題が起きています（{status}）。少し待ってから、もう一度送ってください。{detail}",
                 f"Anthropic has a problem on its side ({status}). Wait a moment and send it again. {detail}")
    return t(f"Claude の呼び出しに失敗しました（{status}）。{detail}", f"The Claude call failed ({status}). {detail}")


def _post(body: dict, key: str, betas: list[str]) -> dict:
    request = urllib.request.Request(
        BASE_URL + "/v1/messages",
        data=json.dumps(body, ensure_ascii=False).encode(),
        headers={"x-api-key": key, "anthropic-version": VERSION, "anthropic-beta": ",".join(betas), "content-type": "application/json"},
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
        raise brain.BrainError(t("Claude からの返事が途中で切れました。インターネットにつながっているかを確かめて、もう一度送ってください。",
                                 "The reply from Claude was cut off. Check your internet connection and send it again.")) from e
    except (urllib.error.URLError, OSError) as e:
        raise _unreachable(e) from e
    except ValueError as e:  # A 200 that is not JSON
        raise brain.BrainError(t("Claude から、読めない返事が届きました。もう一度送ってください。",
                                 "Claude sent a reply that could not be read. Send it again.")) from e


def call_claude(system: list[dict], history: list[dict], tools: list[dict], model: str) -> dict:
    """Send the AI the system prompt (system) and the history, and receive the reply (the return value has the same shape as brain.call_model).

    When another model answered because this one declined, the return value gets "model": that model (so the cost uses its price).
    """
    key = os.getenv("ANTHROPIC_API_KEY")
    if not key:
        raise brain.BrainError(t("Anthropic の API キーがありません。画面の右上の［設定］で、Anthropic API キーを入れてください。",
                                 "There is no Anthropic API key. Enter an Anthropic API key in [Settings] at the top right."))
    fallback = model in FALLBACK_MODELS
    prompt = "\n\n".join(s["text"] for s in system)
    body = {
        "model": model,
        "max_tokens": MAX_TOKENS,
        **({"system": prompt} if prompt else {}),
        "messages": to_messages(history),
        # The tool definitions. The same JSON Schema as Gemini, only the key is called input_schema
        **({"tools": [{"name": x["name"], "description": x["description"], "input_schema": x["parameters"]} for x in tools]} if tools else {}),
        "thinking": {"type": "adaptive", "block_binding": {"prefix_mismatch_behavior": "drop_block"}},  # It decides how much to think
        "output_config": {"effort": "medium"},  # How deeply it thinks (the default for both models, written down so it shows)
        "cache_control": {"type": "ephemeral"},  # Keep the part sent so far for 5 minutes, so the next call reads it cheaply
        **({"fallbacks": "default"} if fallback else {}),
    }
    data = _post(body, key, [BINDING, FALLBACK] if fallback else [BINDING])

    u = data.get("usage") or {}
    cached, written = u.get("cache_read_input_tokens") or 0, u.get("cache_creation_input_tokens") or 0
    usage = {
        "input": (u.get("input_tokens") or 0) + cached + written,  # Claude counts the three parts separately; Rudinex's input is all of them
        "cached": cached,  # The part read from the cache (cheap)
        "written": written,  # The part written to the cache (1.25 times normal input)
        "output": u.get("output_tokens") or 0,  # Thinking is included here; Claude does not report it separately
        "thoughts": 0,
    }
    served = {"model": data.get("model")} if any(i.get("type") == "fallback_message" for i in u.get("iterations") or []) else {}
    stop = data.get("stop_reason")
    if stop in ("refusal", "max_tokens"):  # What it wrote before stopping is not a finished answer, so it is dropped
        category = (data.get("stop_details") or {}).get("category")  # (a call cut off at the limit could write half a file)
        if stop == "max_tokens":
            reason = t(f"返事が長さの上限（{MAX_TOKENS} トークン、思考を含む）に届き、途中で切れました",
                       f"The reply reached the length limit ({MAX_TOKENS} tokens, thinking included) and was cut off")
        elif category:
            reason = t(f"Claude が安全のため答えませんでした：{category}", f"Claude declined for safety: {category}")
        else:
            reason = t("Claude が安全のため答えませんでした", "Claude declined for safety")
        return {"text": "", "tool_calls": [], "raw": None, "usage": usage, "finish_reason": reason, **served}

    content = data.get("content") or []
    text = "".join(b.get("text") or "" for b in content if b.get("type") == "text")
    tool_calls = [{"name": b.get("name", ""), "args": b["input"] if isinstance(b.get("input"), dict) else {}, "id": b.get("id")}
                  for b in content if b.get("type") == "tool_use"]
    finish_reason = None if stop in (None, "end_turn", "tool_use", "stop_sequence") else stop
    return {"text": text, "tool_calls": tool_calls, "raw": {"model": data.get("model") or model, "content": content},
            "usage": usage, "finish_reason": finish_reason, **served}
