#!/usr/bin/env python3
"""Neon Turbo lifecycle hooks.

Two layers:
1. Effort-aware profiles (SessionStart / PreInvocation): inject the profile
   for the current thinking tier and re-inject immediately when it changes.
2. Turbo Guard (PreToolUse / PostToolUse): enforce tool-level discipline by
   rejecting exact duplicate reads/searches/commands in the same turn and by
   enforcing a per-tier exploration budget. Mutations reset the budget.

All outputs follow the strict hook schemas from the Antigravity customization
docs. Any internal error fails open so the session is never blocked by a
broken hook.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import re
import sys
import tempfile
import time

TIERS = ("low", "medium", "high", "xhigh", "max", "auto")
PERIOD = {"low": 6, "medium": 8, "high": 12, "xhigh": 20, "max": 20, "auto": 8}
BUDGETS = {"low": 6, "medium": 10, "high": 18, "xhigh": 30, "max": 40, "auto": 10}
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

MUTATION_NAME_RE = re.compile(
    r"(^|[^a-z])(edit|write|replace|patch|apply|create|delete|remove|rename|move|"
    r"mkdir|upload|insert|update)([^a-z]|$)"
)
EXPLORE_NAME_RE = re.compile(
    r"(^|[^a-z])(read|view|grep|search|find|glob|list|stat|inspect|locate|open|"
    r"download|fetch)([^a-z]|$)"
)
MUTATING_CMD_RE = re.compile(
    r"(?<![0-9])>>?(?!&)|\b(?:rm|mv|cp|tee|touch|mkdir|rmdir|chmod|chown|ln|"
    r"truncate|dd)\b|sed\s+-i|"
    r"\bgit\s+(?:commit|push|pull|reset|checkout|switch|apply|merge|rebase|add|"
    r"rm|mv|init)\b|\bnpm\s+(?:install|i|ci)\b|\bpnpm\s+(?:install|add|remove)\b|"
    r"\bpip\s+install\b|\b(?:apt|apt-get)\s+(?:install|remove|update|upgrade)\b",
    re.I,
)
READONLY_CMD_RE = re.compile(
    r"\b(?:cat|tac|head|tail|less|more|grep|egrep|fgrep|rg|find|ls|tree|stat|"
    r"file|du|pwd|wc|sort|uniq|cut|awk|sed\s+-n|"
    r"git\s+(?:status|diff|show|log|blame|branch|rev-parse|ls-files)|which|type|"
    r"echo)\b",
    re.I,
)


def env_flag(name: str, default: bool = True) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() not in ("0", "false", "off", "no", "")


def guard_enabled() -> bool:
    return env_flag("NEON_TURBO_GUARD", True)


def dedupe_enabled() -> bool:
    return guard_enabled() and env_flag("NEON_TURBO_DEDUPE", True)


def explore_budget(tier: str):
    env_key = "NEON_TURBO_BUDGET_" + str(tier).upper()
    raw = os.environ.get(env_key)
    if raw is not None:
        try:
            value = int(raw)
            return value if value > 0 else None
        except ValueError:
            pass
    return BUDGETS.get(tier, BUDGETS["auto"])


def parse_tier(value) -> str | None:
    """Extract a thinking tier from a model label/id or effort field."""
    if not isinstance(value, str) or not value.strip():
        return None
    lowered = value.strip().lower()
    tokens = set(re.findall(r"[a-z]+", lowered))
    if "xhigh" in tokens or "extra" in tokens:
        return "xhigh"
    if "max" in tokens:
        return "max"
    if "medium" in tokens:
        return "medium"
    if "low" in tokens:
        return "low"
    if "high" in tokens:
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


@contextlib.contextmanager
def locked_state(payload: dict):
    path = state_path(payload)
    directory = os.path.dirname(path)
    lock = None
    try:
        os.makedirs(directory, exist_ok=True)
        lock = open(path + ".lock", "a+")
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
    except Exception:
        lock = None
    try:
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
        entry.setdefault("turn", 0)
        entry.setdefault("tier", None)
        entry.setdefault("explored", 0)
        entry.setdefault("seen", {})
        entry.setdefault("calls", {})
        entry.setdefault("warned", 0)
        yield convs, cid, entry, now
        entry["ts"] = now
        convs[cid] = entry
        if len(convs) > STATE_MAX_CONVERSATIONS:
            ordered = sorted(convs.items(), key=lambda kv: float(kv[1].get("ts", 0)))
            convs = dict(ordered[-STATE_MAX_CONVERSATIONS:])
        save_state(path, {"conversations": convs})
    finally:
        if lock is not None:
            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
            except Exception:
                pass
            try:
                lock.close()
            except Exception:
                pass


def system_step(text: str) -> dict:
    return {"systemMessage": {"systemMessage": text}}


def guard_suffix() -> str:
    if not guard_enabled():
        return ""
    return " 工具层守卫：本回合重复读取/搜索/命令会被拦截；探索预算用尽后先动手或汇报。"


def tier_message(tier: str, changed: bool = False) -> str:
    prefix = "NEON TURBO · 档位切换 → " if changed else "NEON TURBO · 当前档位 "
    return prefix + LABELS.get(tier, LABELS["auto"]) + "：" + GUIDES.get(tier, GUIDES["auto"]) + guard_suffix()


def budget_warning(tier: str, explored: int, budget: int) -> str:
    return (
        "NEON TURBO 预算提醒：本回合探索已用 %d/%d（%s）。优先基于已有信息开始修改或作答；"
        "若确实需要继续探索，先向用户说明原因；提高 /effort 档位或下一条用户消息会刷新预算。"
        % (explored, budget, LABELS.get(tier, LABELS["auto"]))
    )


def extract_command(args) -> str:
    if isinstance(args, dict):
        for key in ("CommandLine", "command", "cmd", "Command"):
            value = args.get(key)
            if isinstance(value, str):
                return value
        for value in args.values():
            if isinstance(value, str):
                return value
    if isinstance(args, str):
        return args
    return ""


def classify_tool(name: str, args) -> tuple[str, bool]:
    """Return (kind, dedupe_eligible). kind is mutation|explore|other."""
    if MUTATION_NAME_RE.search(name):
        return "mutation", False
    if EXPLORE_NAME_RE.search(name):
        return "explore", True
    if name == "run_command" or name.endswith("run_command"):
        command = extract_command(args)
        if MUTATING_CMD_RE.search(command):
            return "mutation", False
        if READONLY_CMD_RE.search(command):
            return "explore", True
        return "other", True
    return "other", False


def call_key(name: str, args) -> str:
    try:
        raw = json.dumps(args, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    except Exception:
        raw = repr(args)
    return hashlib.sha1((name + "\0" + raw).encode("utf-8")).hexdigest()


def session_start(payload: dict) -> None:
    steps = []
    tier = detect_tier(payload)
    if is_neon_session(payload):
        with locked_state(payload) as (convs, cid, entry, now):
            entry.clear()
            entry.update({"turn": 0, "tier": tier, "explored": 0, "seen": {}, "calls": {}, "warned": 0, "ts": now})
            convs[cid] = entry
        steps = [system_step(tier_message(tier))]
    print(json.dumps({"injectSteps": steps}, ensure_ascii=False))


def pre_invocation(payload: dict) -> None:
    result = {"injectSteps": [], "terminationBehavior": ""}
    if not is_neon_session(payload):
        print(json.dumps(result, ensure_ascii=False))
        return

    tier = detect_tier(payload)
    messages = []
    with locked_state(payload) as (convs, cid, entry, now):
        last_tier = entry.get("tier")
        if payload.get("invocationNum") == 0:
            entry["turn"] = int(entry.get("turn", 0)) + 1
            entry["explored"] = 0
            entry["seen"] = {}
            entry["calls"] = {}
            entry["warned"] = 0
        if last_tier is None:
            messages.append(system_step(tier_message(tier)))
        elif last_tier != tier:
            messages.append(system_step(tier_message(tier, changed=True)))
        entry["tier"] = tier

        turn = int(entry.get("turn", 0))
        period = PERIOD.get(tier, PERIOD["auto"])
        if payload.get("invocationNum") == 0 and not messages and turn > 1 and turn % period == 0:
            messages.append(system_step(REMINDERS.get(tier, REMINDERS["auto"])))

        if guard_enabled() and not messages:
            budget = explore_budget(tier)
            explored = int(entry.get("explored", 0))
            if budget is not None and explored >= max(1, int(budget * 0.7)) and entry.get("warned") != turn:
                messages.append(system_step(budget_warning(tier, explored, budget)))
                entry["warned"] = turn

    result["injectSteps"] = messages
    print(json.dumps(result, ensure_ascii=False))


def pre_tool_use(payload: dict) -> None:
    out: dict = {}
    if not guard_enabled():
        print("{}")
        return
    tc = payload.get("toolCall")
    if not isinstance(tc, dict):
        print("{}")
        return
    name = str(tc.get("name") or "").strip().lower()
    if not name:
        print("{}")
        return
    args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
    kind, dedupe_ok = classify_tool(name, args)
    tool_id = str(tc.get("id") or "")
    key = call_key(name, args)

    with locked_state(payload) as (convs, cid, entry, now):
        tier = entry.get("tier") or detect_tier(payload)
        entry["tier"] = tier
        seen = entry.get("seen") if isinstance(entry.get("seen"), dict) else {}
        calls = entry.get("calls") if isinstance(entry.get("calls"), dict) else {}
        explored = int(entry.get("explored", 0))

        if dedupe_ok and dedupe_enabled() and key in seen:
            if name == "run_command" or name.endswith("run_command"):
                reason = (
                    "NEON TURBO 已拦截重复命令：本回合已经执行/正在执行相同命令（%s）。"
                    "需要重跑请先修改相关文件或向用户说明原因。"
                ) % name
            elif kind == "explore":
                reason = (
                    "NEON TURBO 已拦截重复调用：本回合已经执行/正在执行相同工具和参数"
                    "（%s）。请直接复用已有结果，不要重复读取或搜索，也不要靠改名参数绕过。"
                ) % name
            else:
                reason = (
                    "NEON TURBO 已拦截重复命令：本回合已经执行/正在执行相同命令（%s）。"
                    "需要重跑请先修改相关文件或向用户说明原因。"
                ) % name
            out = {"decision": "deny", "reason": reason}
        else:
            budget = explore_budget(tier)
            if kind == "explore" and budget is not None and explored >= budget:
                out = {
                    "decision": "deny",
                    "reason": (
                        "NEON TURBO 探索预算已用尽（%s %d/%d）。请基于已读内容开始修改或作答；"
                        "若确实需要继续探索，先向用户说明原因；提高 /effort 档位或下一条用户消息会刷新预算。"
                    ) % (LABELS.get(tier, LABELS["auto"]), explored, budget),
                }
            else:
                if kind == "mutation":
                    seen = {}
                    calls = {}
                    entry["explored"] = 0
                    entry["warned"] = 0
                else:
                    if dedupe_ok:
                        seen[key] = tool_id
                        if tool_id:
                            calls[tool_id] = key
                    if kind == "explore":
                        entry["explored"] = explored + 1
                entry["seen"] = seen
                entry["calls"] = calls

    print(json.dumps(out, ensure_ascii=False))


def post_tool_use(payload: dict) -> None:
    if not guard_enabled():
        print("{}")
        return
    tc = payload.get("toolCall")
    if not isinstance(tc, dict):
        print("{}")
        return
    tool_id = str(tc.get("id") or "")
    if not tool_id:
        print("{}")
        return
    with locked_state(payload) as (convs, cid, entry, now):
        calls = entry.get("calls") if isinstance(entry.get("calls"), dict) else {}
        seen = entry.get("seen") if isinstance(entry.get("seen"), dict) else {}
        key = calls.pop(tool_id, None)
        if key and payload.get("error"):
            seen.pop(key, None)
        entry["calls"] = calls
        entry["seen"] = seen
    print("{}")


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
        elif event == "pre-tool-use":
            pre_tool_use(payload)
        elif event == "post-tool-use":
            post_tool_use(payload)
        else:
            pre_invocation(payload)
    except Exception:
        if event in ("pre-tool-use", "post-tool-use"):
            print("{}")
        elif event == "session-start":
            print(json.dumps({"injectSteps": []}, ensure_ascii=False))
        else:
            print(json.dumps({"injectSteps": [], "terminationBehavior": ""}, ensure_ascii=False))


if __name__ == "__main__":
    main()
