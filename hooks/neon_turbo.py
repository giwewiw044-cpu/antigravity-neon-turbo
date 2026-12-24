#!/usr/bin/env python3
"""Neon Turbo lifecycle hooks (effort-aware).

SessionStart injects the profile for the current thinking tier. PreInvocation
re-checks the tier on every model call and injects a new profile immediately
when the tier changes (for example after /effort high). A short periodic
reminder is added at a tier-specific cadence to fight drift without bloating
the trajectory. All output follows the strict hook schemas from the
Antigravity customization docs; on any error the hook fails open.
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import time

TIERS = ("low", "medium", "high", "xhigh", "max", "auto")
PERIOD = {"low": 6, "medium": 8, "high": 12, "xhigh": 20, "max": 20, "auto": 8}
STATE_MAX_AGE_S = 14 * 24 * 3600
STATE_MAX_CONVERSATIONS = 80

LABELS = {
    "low": "Low（快速）",
    "medium": "Medium（均衡）",
    "high": "High（深入）",
    "xhigh": "XHigh（最深入）",
    "max": "Max（最深入）",
    "auto": "Auto（自适应）",
}

GUIDES = {
    "low": (
        "直接动手，不写长计划或备选方案；简单任务≤1轮、复杂任务≤3轮探索，"
        "独立读取同轮并行；只跑最小相关验证；回复≤8行，结果先行、代码用围栏、"
        "不贴未改内容。用户明确要求深度分析时照常展开。"
    ),
    "medium": (
        "先给结论再给关键步骤；探索按需但简单≤2轮、复杂≤4轮，独立信息同轮并行；"
        "必要时给≤3行短计划；跑相关验证；回复≤12行，保留关键理由与取舍，不写客套。"
    ),
    "high": (
        "先结论，再给关键依据、取舍与风险；探索可覆盖相关模块，但不重复读取、"
        "不逐文件通读无关内容；改动前给简短计划；验证相关测试与边界情况；"
        "回复按需展开，结构清楚，不寒暄。"
    ),
    "xhigh": (
        "完整深入分析：结论、依据、取舍、风险、验证都要充分；跨模块探索与多路径"
        "验证可以展开，但独立调用并行去重；计划清晰，覆盖边界与失败路径；"
        "回复按需详尽，不因精简规则压缩。"
    ),
    "max": (
        "完整深入分析：结论、依据、取舍、风险、验证都要充分；跨模块探索与多路径"
        "验证可以展开，但独立调用并行去重；计划清晰，覆盖边界与失败路径；"
        "回复按需详尽，不因精简规则压缩。"
    ),
    "auto": (
        "按当前实际 effort 与任务复杂度调整深度、探索与验证（Low 快 / Medium 均衡 / "
        "High 深入 / XHigh·Max 完整）；用户明确要求优先。保持结果先行、结构清楚、"
        "不重复、不编造。"
    ),
}

REMINDERS = {
    "low": (
        "NEON TURBO 提醒（Low）：直接动手、少复述、并行取信息、最小验证；"
        "别重复已读内容或已通过的检查。"
    ),
    "medium": (
        "NEON TURBO 提醒（Medium）：结果先行，必要时给≤3行计划，跑相关验证；"
        "别重复探索或写废话。"
    ),
    "high": (
        "NEON TURBO 提醒（High）：结论 + 依据 + 风险；探索覆盖相关模块但去重，"
        "别漏掉边界验证。"
    ),
    "xhigh": (
        "NEON TURBO 提醒（XHigh）：充分验证边界与失败路径，证据写清；"
        "不压缩结论，保持并行与去重。"
    ),
    "max": (
        "NEON TURBO 提醒（Max）：充分验证边界与失败路径，证据写清；"
        "不压缩结论，保持并行与去重。"
    ),
    "auto": (
        "NEON TURBO 提醒（Auto）：按当前档位和用户要求调整深度；"
        "结果先行、去重、验证真实。"
    ),
}


def parse_tier(value) -> str | None:
    """Extract a thinking tier from a model label/id or effort field."""
    if not isinstance(value, str) or not value.strip():
        return None
    lowered = value.strip().lower()
    tokens = re.findall(r"[a-z]+", lowered)
    token_set = set(tokens)
    # Longest/most specific tiers first.
    if "xhigh" in token_set or "extra" in token_set:
        return "xhigh"
    if "max" in token_set:
        return "max"
    if "medium" in token_set:
        return "medium"
    if "low" in token_set:
        return "low"
    if "high" in token_set:
        return "high"
    return None


def settings_values(payload: dict):
    """Read model labels/ids from known CLI settings locations as a fallback."""
    candidates = []
    cli_home = os.environ.get("AGY_CLI_HOME")
    if cli_home:
        candidates.append(os.path.join(cli_home, "settings.json"))
    app_dir = os.environ.get("ANTIGRAVITY_APP_DATA_DIR")
    if app_dir:
        candidates.append(os.path.join(app_dir, "settings.json"))
    candidates.append(os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli", "settings.json"))
    candidates.append(os.path.join(os.path.expanduser("~"), ".config", "antigravity", "settings.json"))
    for path in candidates:
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        values = []
        if isinstance(data.get("model"), str):
            values.append(data["model"])
        orch = data.get("orchestrator")
        if isinstance(orch, dict):
            for key in ("planner", "executor"):
                if isinstance(orch.get(key), str):
                    values.append(orch[key])
        if values:
            return values
    return []


def detect_tier(payload: dict) -> str:
    for key in ("effort", "effortLevel", "reasoningEffort", "thinkingLevel", "thinking"):
        tier = parse_tier(payload.get(key))
        if tier:
            return tier
    for key in ("modelName", "model", "modelId", "currentModel"):
        tier = parse_tier(payload.get(key))
        if tier:
            return tier
    for value in settings_values(payload):
        tier = parse_tier(value)
        if tier:
            return tier
    return "auto"


def is_neon_session(payload: dict) -> bool:
    model = str(payload.get("modelName") or payload.get("model") or "").strip().lower()
    if "neon" in model:
        return True
    if model and model not in ("auto", "default", "unknown"):
        return False
    values = settings_values(payload)
    if values:
        return any("neon" in value.lower() for value in values)
    # Unknown model metadata: keep applying the universal rules/reminders.
    return True


def state_path(payload: dict) -> str:
    base = payload.get("artifactDirectoryPath")
    if base:
        directory = os.path.join(str(base), "scratch")
    else:
        directory = os.path.join(tempfile.gettempdir(), "neon-turbo-%s" % os.getuid())
    return os.path.join(directory, "neon-turbo-state.json")


def load_state(path: str) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_state(path: str, state: dict) -> None:
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp.%d" % os.getpid()
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(state, fh, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:
        pass


def touch_conversations(payload: dict):
    path = state_path(payload)
    state = load_state(path)
    convs = state.get("conversations")
    if not isinstance(convs, dict):
        convs = {}
    now = time.time()
    convs = {
        k: v
        for k, v in convs.items()
        if isinstance(v, dict) and now - float(v.get("ts", 0)) < STATE_MAX_AGE_S
    }
    cid = str(payload.get("conversationId") or "default")
    entry = convs.get(cid) if isinstance(convs.get(cid), dict) else {}
    return path, convs, cid, entry, now


def save_conversations(path: str, convs: dict) -> None:
    if len(convs) > STATE_MAX_CONVERSATIONS:
        ordered = sorted(convs.items(), key=lambda kv: float(kv[1].get("ts", 0)))
        convs = dict(ordered[-STATE_MAX_CONVERSATIONS:])
    save_state(path, {"conversations": convs})


def system_step(text: str) -> dict:
    return {"systemMessage": {"systemMessage": text}}


def tier_message(tier: str, changed: bool = False) -> str:
    prefix = "NEON TURBO · 档位切换 → " if changed else "NEON TURBO · 当前档位 "
    return prefix + LABELS.get(tier, LABELS["auto"]) + "：" + GUIDES.get(tier, GUIDES["auto"])


def session_start(payload: dict) -> None:
    steps = []
    tier = detect_tier(payload)
    if is_neon_session(payload):
        path, convs, cid, entry, now = touch_conversations(payload)
        entry["tier"] = tier
        entry.setdefault("turn", 0)
        entry["ts"] = now
        convs[cid] = entry
        save_conversations(path, convs)
        steps = [system_step(tier_message(tier))]
    print(json.dumps({"injectSteps": steps}, ensure_ascii=False))


def pre_invocation(payload: dict) -> None:
    result = {"injectSteps": [], "terminationBehavior": ""}
    if not is_neon_session(payload):
        print(json.dumps(result, ensure_ascii=False))
        return

    tier = detect_tier(payload)
    path, convs, cid, entry, now = touch_conversations(payload)
    last_tier = entry.get("tier")
    messages = []
    changed = False
    if last_tier is None:
        messages.append(system_step(tier_message(tier)))
        entry["tier"] = tier
        changed = True
    elif last_tier != tier:
        messages.append(system_step(tier_message(tier, changed=True)))
        entry["tier"] = tier
        changed = True

    if payload.get("invocationNum") == 0:
        turn = int(entry.get("turn", 0)) + 1
        entry["turn"] = turn
        period = PERIOD.get(tier, PERIOD["auto"])
        if not messages and turn > 1 and turn % period == 0:
            messages.append(system_step(REMINDERS.get(tier, REMINDERS["auto"])))

    entry["ts"] = now
    convs[cid] = entry
    save_conversations(path, convs)
    result["injectSteps"] = messages
    print(json.dumps(result, ensure_ascii=False))


def main() -> None:
    event = sys.argv[1] if len(sys.argv) > 1 else "pre-invocation"
    try:
        payload = json.load(sys.stdin)
        if not isinstance(payload, dict):
            payload = {}
    except Exception:
        payload = {}
    try:
        if event == "session-start":
            session_start(payload)
        else:
            pre_invocation(payload)
    except Exception:
        if event == "session-start":
            print(json.dumps({"injectSteps": []}, ensure_ascii=False))
        else:
            print(json.dumps({"injectSteps": [], "terminationBehavior": ""}, ensure_ascii=False))


if __name__ == "__main__":
    main()
