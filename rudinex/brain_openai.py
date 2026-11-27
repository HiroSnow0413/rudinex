"""頭脳（OpenAI）：OpenAI の Responses API で AI を呼ぶ部分。

Gemini（brain.py）と同じ形の返事 {text, tool_calls, raw, usage, finish_reason} を返すので、
制御ループ（agent.py）は、どちらの会社のモデルかを知らずに動けます。

ここでは SDK を使わず、標準ライブラリで JSON を送り、JSON を受け取ります。
「AI を呼ぶ」とは、台本と履歴と道具の説明書を JSON にして送ることだと、コードで読めるようにするためです。
ローカル LLM（Ollama、LM Studio）も同じ形の API を持っているので、将来は BASE_URL を変えれば届きます。
"""

import http.client
import json
import os
import urllib.error
import urllib.request

from rudinex import brain

BASE_URL = "https://api.openai.com/v1"  # つなぎ先


# ── 履歴の変換 ──────────────────────────────────────────


def to_input(history: list[dict], model: str) -> list[dict]:
    """Rudinex の履歴を、Responses API の input（項目のリスト）に変換する。

    OpenAI の返事は、同じモデルに送るときだけ、そのまま送り返す（AI が考えた中身＝暗号化された推論を、続けて使わせるため）。
    それ以外（Gemini の返事、別のモデルの返事）は、文章と道具の呼び出しから作り直す。
    """
    items: list[dict] = []
    waiting: list[str] = []  # 名前（call_id）を付けた呼び出しのうち、まだ結果が来ていないもの
    count = 0
    for item in history:
        if item["role"] == "user":
            items.append({"role": "user", "content": item["text"]})
        elif item["role"] == "assistant":
            raw = item.get("raw")
            if isinstance(raw, dict) and raw.get("model") == model:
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
                items.append({"type": "function_call", "call_id": call_id, "name": c["name"],
                              "arguments": json.dumps(c["args"], ensure_ascii=False)})
        else:  # tool
            call_id = item.get("id") or (waiting.pop(0) if waiting else "")
            items.append({"type": "function_call_output", "call_id": call_id, "output": item["result"]})
    return items


# ── 呼び出し ────────────────────────────────────────────


def _explain(status: int, detail: str) -> str:
    """HTTP の失敗を、画面に出す日本語の案内に変える。"""
    if status == 401:
        return "OpenAI の API キーが正しくありません（401）。画面の右上の［設定］で、OpenAI API キーを入れ直してください。"
    if status == 429:
        return "OpenAI の利用の上限に達したか、残高が足りません（429）。OpenAI のサイトで、使用量と支払いを確かめてください。"
    if status == 404:
        return f"モデルが見つかりません（404）。{detail}"
    return f"OpenAI の呼び出しに失敗しました（{status}）。{detail}"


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
            detail = json.loads(e.read())["error"]["message"]
        except (ValueError, KeyError, TypeError, OSError, http.client.HTTPException):
            detail = ""
        raise brain.BrainError(_explain(e.code, str(detail).replace(key, "…"))) from e
    except http.client.HTTPException as e:  # 返事の本文が途中で切れた（IncompleteRead など）
        raise brain.BrainError("OpenAI からの返事が途中で切れました。インターネットにつながっているかを確かめて、もう一度送ってください。") from e
    except TimeoutError as e:
        raise brain.BrainError(
            f"AI から {brain.TIMEOUT_SECONDS} 秒たっても返事がありませんでした。インターネットにつながっているかを確かめて、もう一度送ってください。"
        ) from e
    except (urllib.error.URLError, OSError) as e:
        if isinstance(getattr(e, "reason", None), TimeoutError):
            raise brain.BrainError(f"AI から {brain.TIMEOUT_SECONDS} 秒たっても返事がありませんでした。もう一度送ってください。") from e
        raise brain.BrainError("AI のサーバーにつながりません。インターネットにつながっているかを確かめて、もう一度送ってください。") from e
    except ValueError as e:  # 200 なのに JSON でない
        raise brain.BrainError("OpenAI から、読めない返事が届きました。もう一度送ってください。") from e


def call_openai(system: list[dict], history: list[dict], tools: list[dict], model: str) -> dict:
    """AI に台本（system）と履歴を送り、返事を受け取る（返り値は brain.call_model と同じ形）。"""
    key = os.getenv("OPENAI_API_KEY")
    if not key:
        raise brain.BrainError("OpenAI の API キーがありません。画面の右上の［設定］で、OpenAI API キーを入れてください。")
    body = {
        "model": model,
        "instructions": "\n\n".join(s["text"] for s in system),
        "input": to_input(history, model),
        # 道具の説明書。Gemini と同じ JSON Schema をそのまま渡せる
        **({"tools": [{"type": "function", **t} for t in tools]} if tools else {}),
        "store": False,  # 会話を OpenAI 側に残さない
        "include": ["reasoning.encrypted_content"],  # 代わりに、AI が考えた中身を受け取り、次の手番で送り返す
    }
    data = _post("/responses", body, key)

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
    thoughts = (u.get("output_tokens_details") or {}).get("reasoning_tokens") or 0
    usage = {
        "input": u.get("input_tokens") or 0,
        "cached": (u.get("input_tokens_details") or {}).get("cached_tokens") or 0,
        "output": (u.get("output_tokens") or 0) - thoughts,  # OpenAI の出力は思考を含むので、分けて数える
        "thoughts": thoughts,
    }
    status = data.get("status")
    reason = (data.get("incomplete_details") or {}).get("reason")
    finish_reason = None if status in (None, "completed") else status + (f"（{reason}）" if reason else "")
    return {"text": "".join(texts), "tool_calls": tool_calls, "raw": {"model": model, "output": output},
            "usage": usage, "finish_reason": finish_reason}
