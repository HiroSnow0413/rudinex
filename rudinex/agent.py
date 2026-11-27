"""制御ループ（Agent Loop）：頭脳（brain）と手足（tools）を往復させる、エージェントの心臓部。

  指示を受け取る
  → AI に送る → 返事に「道具を使いたい」があれば、実行して結果を履歴に足す → また AI に送る …
  → 道具を使わない返事が来たら、それが最終回答

このくり返しを、ふつうの for 文で書いています。回数には上限があります（暴走を防ぐため）。
"""

import json
import threading
from pathlib import Path
from typing import Callable

from rudinex import brain
from rudinex.safety import Approvals
from rudinex.tools import DECLARATIONS, ToolEnv, run_tool

MAX_STEPS = 10  # 1つの指示で AI に問い合わせる回数の上限（親）
SUB_MAX_STEPS = 5  # サブエージェントの上限

# コンテキストの内訳で使う、種類ごとの名前
KIND_LABELS = {
    "rules": "基本ルール",
    "agents_md": "AGENTS.md",
    "skills_index": "スキルの一覧",
    "tools": "道具の説明書",
    "user": "人の指示",
    "assistant": "AI の返事",
    "tool": "道具の結果",
    "skill": "読み込んだスキル",
}


def context_breakdown(system: list[dict], tools: list[dict], history: list[dict], input_tokens: int) -> dict:
    """AI に送った中身（コンテキスト）を種類ごとに分け、入力トークン数を文字数の比率で割り振る。

    合計は API が返した実数ですが、内訳は概算です。
    """
    messages = [{"kind": s["kind"], "label": s["label"], "text": s["text"]} for s in system]
    messages.append({"kind": "tools", "label": "道具の説明書", "text": json.dumps(tools, ensure_ascii=False)})
    for h in history:
        if h["role"] == "user":
            messages.append({"kind": "user", "label": "人の指示", "text": h["text"]})
        elif h["role"] == "assistant":
            calls = "\n".join(f"→ {c['name']}({json.dumps(c['args'], ensure_ascii=False)})" for c in h["tool_calls"])
            messages.append({"kind": "assistant", "label": "AI の返事", "text": "\n".join(filter(None, [h["text"], calls]))})
        elif h["name"] == "use_skill":
            messages.append({"kind": "skill", "label": "読み込んだスキル", "text": h["result"]})
        else:
            messages.append({"kind": "tool", "label": f"道具の結果（{h['name']}）", "text": h["result"]})

    chars: dict[str, int] = {}
    for m in messages:
        chars[m["kind"]] = chars.get(m["kind"], 0) + len(m["text"])
    total_chars = sum(chars.values()) or 1
    tokens = {kind: input_tokens * n // total_chars for kind, n in chars.items()}
    biggest = max(tokens, key=lambda k: chars[k])
    tokens[biggest] += input_tokens - sum(tokens.values())  # 端数は一番大きい部分に足して、合計を実数に合わせる
    sections = [{"kind": k, "label": KIND_LABELS[k], "tokens": tokens[k]} for k in chars]
    return {"sections": sections, "total": input_tokens, "messages": messages}


def run_agent(
    instruction: str,
    history: list[dict],
    *,
    emit: Callable[[str, dict], None],
    approvals: Approvals,
    settings: dict,
    stop: threading.Event,
    workspace: Path,
    rules: Path | None = None,
    agent: str = "main",
    max_steps: int = MAX_STEPS,
    call: Callable | None = None,
) -> str:
    """指示を1つ受け取り、Agent Loop を回して最終回答を返す。history はその場で書き足す。

    workspace は AI がファイルを触れるフォルダ。rules は AGENTS.md と skills/ を読むフォルダ（None なら workspace）。
    """
    call = call or brain.call_model
    rules = rules or workspace

    def say(event: str, **data) -> None:  # 画面への知らせ。どのエージェントのものかを必ず付ける
        emit(event, {"agent": agent, **data})

    # サブエージェントには delegate を渡さない（子がさらに子を作れないように）
    tools = DECLARATIONS if agent == "main" else [d for d in DECLARATIONS if d["name"] != "delegate"]
    env = ToolEnv(workspace, ask=lambda kind, detail: approvals.ask(agent, kind, detail), settings=settings, emit=emit, agent=agent, stop=stop, rules=rules)
    system = brain.build_system_prompt(rules, folder="" if workspace.resolve() == rules.resolve() else workspace.name)
    history.append({"role": "user", "text": instruction})

    for step in range(1, max_steps + 1):
        if stop.is_set():
            say("stopped")
            return ""
        say("step", step=step, max_steps=max_steps)

        # ① 頭脳に問い合わせる（モデルは画面で選んだもの。途中で切り替えたら次のステップから変わる）
        model = settings.get("model") or brain.model_name()
        say("thinking", model=model)
        try:
            reply = call(system, history, tools, model)
        except brain.BrainError as e:
            say("error", message=str(e))
            return ""
        usage = reply["usage"]
        cost = brain.cost_usd(usage, model)
        say("usage", step=step, model=model, **usage, cost_usd=cost, cost_jpy=None if cost is None else cost * brain.USD_TO_JPY)
        say("context", **context_breakdown(system, tools, history, usage["input"]))
        history.append({"role": "assistant", "text": reply["text"], "tool_calls": reply["tool_calls"], "raw": reply["raw"]})
        if reply["text"]:
            say("assistant_text", text=reply["text"])

        # ② 文章も道具の呼び出しもない返事（安全のために止められた、など）は、理由を画面に出して終わる
        if not reply["text"] and not reply["tool_calls"]:
            reason = reply.get("finish_reason") or "不明"
            say("error", message=f"AI から空の返事が届きました（理由: {reason}）。言い方を変えて、もう一度送ってください。")
            return ""

        # ③ 道具を使わない返事なら、それが最終回答
        if not reply["tool_calls"]:
            say("done", text=reply["text"])
            return reply["text"]

        # ④ 手足（道具）を動かし、結果を履歴に足す
        for c in reply["tool_calls"]:
            if stop.is_set():  # 停止が押されたら、残りの道具は動かさない（結果だけは AI に返す決まり）
                history.append({"role": "tool", "name": c["name"], "result": "停止ボタンが押されたので、実行しませんでした。", "id": c.get("id")})
                continue
            say("tool_start", name=c["name"], args=c["args"])
            if c["name"] == "delegate" and agent == "main":
                result = _delegate(str(c["args"].get("task", "")), emit=emit, approvals=approvals, settings=settings, stop=stop, workspace=workspace, rules=rules, call=call)
            else:
                result = run_tool(c["name"], c["args"], env)
            say("tool_end", name=c["name"], result=result[:2000])
            history.append({"role": "tool", "name": c["name"], "result": result, "id": c.get("id")})

    say("limit")
    # 上限で止まっても、最後に書いた文章は返す（サブエージェントの報告が途中まででも親に届くように）
    last = next((h["text"] for h in reversed(history) if h["role"] == "assistant" and h["text"]), "")
    return f"{last}\n（ステップの上限に達したので、ここまでの報告です）" if last else ""


def _delegate(task: str, *, emit, approvals, settings, stop, workspace, rules, call) -> str:
    """サブエージェント：まっさらな履歴で同じループを回し、最後の報告だけを親に返す。"""
    if not task.strip():
        return "エラー: delegate には task（任せる仕事の内容）が必要です。"
    emit("sub_start", {"agent": "sub", "task": task})
    result = run_agent(
        task, [], emit=emit, approvals=approvals, settings=settings, stop=stop, workspace=workspace, rules=rules,
        agent="sub", max_steps=SUB_MAX_STEPS, call=call,
    )
    result = result or "サブエージェントは報告を返さずに終わりました（ステップの上限、停止、またはエラー）。"
    emit("sub_end", {"agent": "sub", "result": result})
    return result
