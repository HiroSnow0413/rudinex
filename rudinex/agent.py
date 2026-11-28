"""制御ループ（Agent Loop）：頭脳（brain）と手足（tools）を往復させる、エージェントの心臓部。

  指示を受け取る
  → AI に送る → 返事に「道具を使いたい」があれば、実行し、柵が結果を調べてから履歴に足す → また AI に送る …
  → 道具を使わない返事が来たら、それが最終回答

このくり返しを、ふつうの for 文で書いています。回数には上限があります（暴走を防ぐため）。
"""

import json
import threading
from pathlib import Path
from typing import Callable

from rudinex import brain, limits
from rudinex.parts import load_agents, map_tools
from rudinex.safety import Approvals, inspect
from rudinex.tools import ToolEnv, declarations, run_tool, tool_icon


def sub_tools(root: Path) -> list[dict]:
    """サブエージェントに渡せる道具。delegate は渡さない（子がさらに子を作れないように）。"""
    return [d for d in declarations(root) if d["name"] != "delegate"]

# 1つの指示で AI に問い合わせる回数の上限は rudinex/limits.py にある（親は max_steps、同僚は sub_max_steps）

# コンテキストの内訳で使う、種類ごとの名前
KIND_LABELS = {
    "rules": "基本ルール",
    "agents_md": "AGENTS.md",
    "skills_index": "スキルの一覧",
    "agents_index": "サブエージェントの一覧",
    "agent_prompt": "サブエージェントの指示",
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
    max_steps: int | None = None,
    call: Callable | None = None,
    profile: dict | None = None,
) -> str:
    """指示を1つ受け取り、Agent Loop を回して最終回答を返す。history はその場で書き足す。

    workspace は AI がファイルを触れるフォルダ。rules は AGENTS.md と skills/ と agents/ を読むフォルダ（None なら workspace）。
    profile は名前のあるサブエージェントの設定 {"name", "body"（指示）, "tools"（None ならすべて）, "model"（None なら親と同じ）}。
    max_steps は問い合わせる回数の上限。省くと、画面の［設定］の値（settings の max_steps）。
    """
    call = call or brain.call_model
    rules = rules or workspace
    max_steps = limits.get(settings, "max_steps") if max_steps is None else max_steps

    def say(event: str, **data) -> None:  # 画面への知らせ。どのエージェントのものかを必ず付ける
        emit(event, {"agent": agent, **data})

    tools = declarations(rules) if agent == "main" else sub_tools(rules)  # 画面の［ツール］の設定を重ねた説明書
    if profile and profile["tools"] is not None:  # 名前のあるサブエージェントは、選んだ道具だけ
        tools = [d for d in tools if d["name"] in profile["tools"]]
    given = {t["name"] for t in tools}
    env = ToolEnv(workspace, ask=lambda kind, detail: approvals.ask(agent, kind, detail), settings=settings, emit=emit, agent=agent, stop=stop, rules=rules)
    folder = "" if workspace.resolve() == rules.resolve() else workspace.name
    system = brain.build_system_prompt(rules, folder=folder, with_agents=agent == "main" and "delegate" in given,
                                       with_skills="use_skill" in given, with_edit="edit_file" in given,
                                       with_search="search_files" in given)
    if profile:  # 台本の最後に、そのサブエージェントへの指示（役割）を足す
        system.append({"kind": "agent_prompt", "label": f"サブエージェント {profile['name']} の指示", "text": profile["body"]})
    history.append({"role": "user", "text": instruction})

    for step in range(1, max_steps + 1):
        if stop.is_set():
            say("stopped")
            return ""
        say("step", step=step, max_steps=max_steps)

        # ① 頭脳に問い合わせる（モデルは画面で選んだもの。途中で切り替えたら次のステップから変わる）
        model = (profile or {}).get("model") or settings.get("model") or brain.model_name()
        say("thinking", model=model)
        try:
            reply = call(system, history, tools, model)
        except brain.BrainError as e:
            say("error", message=str(e), **({"link": e.link} if e.link else {}))
            return ""
        usage = reply["usage"]
        plan = reply.get("plan", False)  # ChatGPT の月額プランで動いた分は、API の料金がかからない
        cost = 0.0 if plan else brain.cost_usd(usage, model)
        say("usage", step=step, model=model, **usage, cost_usd=cost, cost_jpy=None if cost is None else cost * brain.USD_TO_JPY,
            **({"plan": True} if plan else {}))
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
            say("tool_start", name=c["name"], args=c["args"], icon=tool_icon(rules, c["name"]))
            if c["name"] not in given:  # 渡していない道具は動かさない（説明書にない道具を、AI が呼ぶこともあるため）
                result = f"エラー: {c['name']} は、渡されていない道具なので使えません。"
            elif c["name"] == "delegate":
                args = c["args"]
                result = _delegate(str(args.get("task", "")), str(args.get("agent") or ""), emit=emit, approvals=approvals,
                                   settings=settings, stop=stop, workspace=workspace, rules=rules, call=call)
            else:
                result = run_tool(c["name"], c["args"], env)
            result = _guard(result, c["name"], say=say, approvals=approvals, settings=settings)  # 柵：AI に渡す前に調べる
            say("tool_end", name=c["name"], result=result)  # 結果はまるごと（最後の書き置きまで見えるように）
            history.append({"role": "tool", "name": c["name"], "result": result, "id": c.get("id")})

    say("limit", max_steps=max_steps)
    # 上限で止まっても、最後に書いた文章は返す（サブエージェントの報告が途中まででも親に届くように）
    last = next((h["text"] for h in reversed(history) if h["role"] == "assistant" and h["text"]), "")
    return f"{last}\n（ステップの上限に達したので、ここまでの報告です）" if last else ""


def _guard(result: str, tool: str, *, say: Callable, approvals: Approvals, settings: dict) -> str:
    """柵：道具の結果を調べる（rudinex/safety.py の inspect）。

    見えない文字は印に変え、AI への指示のような文（プロンプトインジェクション）があれば、結果の最後に注意書きを足す。
    見つけたら画面に知らせ、ゆるめていた守り（全て許可、書き込みの確認なし）を元に戻す。
    """
    result, found = inspect(result)
    if not found:
        return result
    say("guard_found", tool=tool, findings=found)
    allow_all, confirm_write = approvals.all_allowed, settings.get("confirm_write") is False
    if allow_all:
        approvals.allow_all(False)
    if confirm_write:
        settings["confirm_write"] = True
    if allow_all or confirm_write:
        say("guard_tightened", allow_all=allow_all, confirm_write=confirm_write)
    return result


def _delegate(task: str, name: str, *, emit, approvals, settings, stop, workspace, rules, call) -> str:
    """サブエージェント：まっさらな履歴で同じループを回し、最後の報告だけを親に返す。

    name があれば、agents/<name>.md の指示・道具・モデルで動く。なければ、名前のない同僚（親と同じ道具とモデル）。
    """
    if not task.strip():
        return "エラー: delegate には task（任せる仕事の内容）が必要です。"
    profile, icon = None, ""
    if name:
        agents = load_agents(rules)
        found = agents.get(name)
        if found is None:
            return f"エラー: {name} というサブエージェントはありません。あるのは: {', '.join(agents) or 'なし'}（agent を省くと、名前のない同僚に任せます）"
        mapped, _ = map_tools(found["tools"], [d["name"] for d in sub_tools(rules)])  # Claude Code の名前（Read など）も読み替える
        profile = {
            "name": name,
            "body": found["body"],
            "tools": mapped if found["tools"] else None,  # tools: を書いていなければ、すべての道具
            "model": found["model"] if found["model"] in brain.available_models() else None,  # 選べないモデルなら、親と同じ
        }
        icon = found["icon"]
    emit("sub_start", {"agent": "sub", "task": task, "name": name, "icon": icon})
    result = run_agent(
        task, [], emit=emit, approvals=approvals, settings=settings, stop=stop, workspace=workspace, rules=rules,
        agent="sub", max_steps=limits.get(settings, "sub_max_steps"), call=call, profile=profile,
    )
    result = result or "サブエージェントは報告を返さずに終わりました（ステップの上限、停止、またはエラー）。"
    emit("sub_end", {"agent": "sub", "result": result})
    return result
