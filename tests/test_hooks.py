#!/usr/bin/env python3
"""Tests for Neon Turbo tier profiles and Turbo Guard."""

import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOK = os.path.join(ROOT, "hooks", "neon_turbo.py")
TMP = tempfile.mkdtemp(prefix="neon-turbo-test-")
ART = os.path.join(TMP, "art")
AGY_HOME = os.path.join(TMP, "agyhome")
os.makedirs(AGY_HOME, exist_ok=True)
with open(os.path.join(AGY_HOME, "settings.json"), "w", encoding="utf-8") as fh:
    json.dump({"model": "Gemini Neon (Low)", "verbosity": "medium"}, fh)
PASS = 0


def hook(event, payload, extra_env=None):
    env = os.environ.copy()
    env["AGY_CLI_HOME"] = AGY_HOME
    env.pop("NEON_TURBO_GUARD", None)
    env.pop("NEON_TURBO_DEDUPE", None)
    for key in list(env):
        if key.startswith("NEON_TURBO_BUDGET_"):
            env.pop(key)
    if extra_env:
        env.update(extra_env)
    proc = subprocess.run(
        [sys.executable, HOOK, event],
        input=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        timeout=10,
    )
    text = proc.stdout.decode("utf-8")
    return json.loads(text)


def base(conv, model="gemini-4-neon-high", inv=0):
    return {
        "conversationId": conv,
        "artifactDirectoryPath": ART,
        "modelName": model,
        "invocationNum": inv,
    }


def tool(conv, name, args, tid, model="gemini-4-neon-high"):
    return {
        "conversationId": conv,
        "artifactDirectoryPath": ART,
        "modelName": model,
        "toolCall": {"id": tid, "name": name, "args": args},
    }


def steps_text(out):
    return "\n".join(
        s.get("systemMessage", {}).get("systemMessage", "")
        for s in out.get("injectSteps", [])
    )


def check(label, condition):
    global PASS
    if not condition:
        print("FAIL - " + label)
        raise SystemExit(1)
    PASS += 1
    print("ok - " + label)


# ---------- tier profiles ----------
out = hook("session-start", base("c1"))
check("SessionStart uses High profile", "High（深入）" in steps_text(out))

out = hook("pre-invocation", base("c1", inv=0))
check("no duplicate on turn 1", out["injectSteps"] == [])
out = hook("pre-invocation", base("c1", inv=1))
check("no reminder on non-first model call", out["injectSteps"] == [])

out = hook("pre-invocation", base("c1", "gemini-4-neon-xhigh", inv=1))
text = steps_text(out)
check("tier change injects new profile", len(out["injectSteps"]) == 1)
check("tier change names XHigh", "XHigh" in text and "档位切换" in text)

out = hook("session-start", base("c-extra", "Gemini Neon (Extra)"))
check("Extra maps to XHigh", "XHigh" in steps_text(out))

out = hook("session-start", base("c2", "gemini-4-neon-low"))
check("Low profile injected", "Low（快速）" in steps_text(out))
for _ in range(5):
    hook("pre-invocation", base("c2", "gemini-4-neon-low", inv=0))
out = hook("pre-invocation", base("c2", "gemini-4-neon-low", inv=0))
check("Low reminder on turn 6", "提醒（Low）" in steps_text(out))

out = hook("session-start", base("c-med", "gemini-4-neon-medium"))
check("Medium profile injected", "Medium" in steps_text(out))
out = hook("session-start", base("c-max", "gemini-4-neon-max"))
check("Max profile injected", "Max" in steps_text(out))

out = hook("session-start", base("c-auto", "auto"))
check("settings.json fallback picks Low", "Low" in steps_text(out))

out = hook("session-start", base("c3", "claude-opus-5-5-high"))
check("non-Neon session is skipped", out["injectSteps"] == [])

proc = subprocess.run(
    [sys.executable, HOOK, "pre-invocation"],
    input=b"not-json",
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
    env={**os.environ, "AGY_CLI_HOME": AGY_HOME},
    timeout=10,
)
out = json.loads(proc.stdout.decode())
check("malformed stdin fails open", "injectSteps" in out and "terminationBehavior" in out)

# ---------- Turbo Guard ----------
hook("pre-invocation", base("c-dup", inv=0))
read_args = {"AbsolutePath": "/tmp/example.py", "StartLine": 1, "EndLine": 80}
out = hook("pre-tool-use", tool("c-dup", "read_file", read_args, "t1"))
check("first read is allowed", out == {})
hook("post-tool-use", {**tool("c-dup", "read_file", read_args, "t1"), "error": ""})
out = hook("pre-tool-use", tool("c-dup", "read_file", read_args, "t2"))
check("duplicate read is denied", out.get("decision") == "deny" and "重复调用" in out.get("reason", ""))
out = hook("pre-tool-use", tool("c-dup", "edit_file", {"AbsolutePath": "/tmp/example.py"}, "t3"))
check("mutation is allowed", out == {})
out = hook("pre-tool-use", tool("c-dup", "read_file", read_args, "t4"))
check("edit clears duplicate cache", out == {})

hook("pre-invocation", base("c-retry", inv=0))
rargs = {"AbsolutePath": "/tmp/retry.py", "StartLine": 1, "EndLine": 20}
out = hook("pre-tool-use", tool("c-retry", "view_file", rargs, "r1"))
check("retry: first call allowed", out == {})
hook("post-tool-use", {**tool("c-retry", "view_file", rargs, "r1"), "error": "boom"})
out = hook("pre-tool-use", tool("c-retry", "view_file", rargs, "r2"))
check("failed call can be retried", out == {})

hook("session-start", base("c-budget", "gemini-4-neon-low"))
hook("pre-invocation", base("c-budget", "gemini-4-neon-low", inv=0))
for i in range(6):
    args = {"AbsolutePath": "/tmp/budget_%d.py" % i, "StartLine": 1, "EndLine": 10}
    out = hook("pre-tool-use", tool("c-budget", "read_file", args, "b%d" % i, "gemini-4-neon-low"))
    check("budget read %d allowed" % (i + 1), out == {})
out = hook("pre-tool-use", tool("c-budget", "read_file", {"AbsolutePath": "/tmp/budget_x.py"}, "bx", "gemini-4-neon-low"))
check("low budget denies 7th exploration", out.get("decision") == "deny" and "探索预算" in out.get("reason", ""))
out = hook("pre-tool-use", tool("c-budget", "edit_file", {"AbsolutePath": "/tmp/budget_0.py"}, "be", "gemini-4-neon-low"))
check("edit resets exploration budget", out == {})
out = hook("pre-tool-use", tool("c-budget", "read_file", {"AbsolutePath": "/tmp/budget_x.py"}, "bx2", "gemini-4-neon-low"))
check("read allowed after budget reset", out == {})

hook("session-start", base("c-warn", "gemini-4-neon-low"))
hook("pre-invocation", base("c-warn", "gemini-4-neon-low", inv=0))
for i in range(4):
    args = {"AbsolutePath": "/tmp/warn_%d.py" % i}
    hook("pre-tool-use", tool("c-warn", "read_file", args, "w%d" % i, "gemini-4-neon-low"))
out = hook("pre-invocation", base("c-warn", "gemini-4-neon-low", inv=1))
check("budget warning injected at 4/6", "预算提醒" in steps_text(out) and "4/6" in steps_text(out))
out = hook("pre-invocation", base("c-warn", "gemini-4-neon-low", inv=2))
check("budget warning injects once per turn", "预算提醒" not in steps_text(out))

hook("pre-invocation", base("c-cmd", inv=0))
cmd = {"CommandLine": "ls -la"}
out = hook("pre-tool-use", tool("c-cmd", "run_command", cmd, "cmd1"))
check("first command allowed", out == {})
hook("post-tool-use", {**tool("c-cmd", "run_command", cmd, "cmd1"), "error": ""})
out = hook("pre-tool-use", tool("c-cmd", "run_command", cmd, "cmd2"))
check("duplicate command denied", out.get("decision") == "deny" and "重复命令" in out.get("reason", ""))
out = hook("pre-tool-use", tool("c-cmd", "edit_file", {"AbsolutePath": "/tmp/x.py"}, "cmd3"))
check("mutation clears command cache", out == {})
out = hook("pre-tool-use", tool("c-cmd", "run_command", cmd, "cmd4"))
check("command allowed after mutation", out == {})

hook("pre-invocation", base("c-off", inv=0))
off_args = {"AbsolutePath": "/tmp/off.py"}
out = hook("pre-tool-use", tool("c-off", "read_file", off_args, "off1"), {"NEON_TURBO_GUARD": "0"})
check("guard disabled: first read allowed", out == {})
out = hook("pre-tool-use", tool("c-off", "read_file", off_args, "off2"), {"NEON_TURBO_GUARD": "0"})
check("guard disabled: duplicate read allowed", out == {})

out = hook("post-tool-use", tool("c-dup", "read_file", read_args, "t4"))
check("PostToolUse returns empty object", out == {})

print("ALL HOOK TESTS PASSED (%d checks)" % PASS)
shutil.rmtree(TMP, ignore_errors=True)
