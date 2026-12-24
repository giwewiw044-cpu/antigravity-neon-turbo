#!/bin/sh
# Smoke tests for effort-aware hooks and the optional launcher.
set -eu
ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
FAIL=0
check() {
  if [ "$2" -eq 0 ]; then echo "ok - $1"; else echo "FAIL - $1"; FAIL=1; fi
}

AGY_CLI_HOME="$TMP/agyhome"
export AGY_CLI_HOME
mkdir -p "$AGY_CLI_HOME"
printf '{"model":"Gemini Neon (Low)","verbosity":"medium"}\n' > "$AGY_CLI_HOME/settings.json"

hook() {
  printf '%s' "$2" | python3 "$ROOT/hooks/neon_turbo.py" "$1"
}
mk() {
  printf '{"conversationId":"%s","artifactDirectoryPath":"%s","modelName":"%s","invocationNum":%s}' "$1" "$ART" "$2" "$3"
}
assert_steps() { # assert_steps <json> <expected-count> <substring-optional>
  printf '%s' "$1" | python3 -c '
import json, sys
d = json.load(sys.stdin)
steps = d["injectSteps"]
assert len(steps) == int(sys.argv[1]), steps
if len(sys.argv) > 2:
    text = steps[0]["systemMessage"]["systemMessage"]
    assert sys.argv[2] in text, text
' "$2" ${3:+"$3"}
}

ART="$TMP/art"

# SessionStart picks up the tier from the model id.
OUT="$(hook session-start "$(mk c1 gemini-4-neon-high 0)")"
assert_steps "$OUT" 1 "High（深入）" && check "SessionStart uses High profile" 0 || check "SessionStart uses High profile" 1

# SessionStart recorded the tier, so the first PreInvocation is not duplicated.
OUT="$(hook pre-invocation "$(mk c1 gemini-4-neon-high 0)")"
assert_steps "$OUT" 0 && check "no duplicate on turn 1" 0 || check "no duplicate on turn 1" 1
OUT="$(hook pre-invocation "$(mk c1 gemini-4-neon-high 1)")"
assert_steps "$OUT" 0 && check "no reminder on non-first model call" 0 || check "no reminder on non-first model call" 1

# Switching tier mid-session injects the new profile immediately.
OUT="$(hook pre-invocation "$(mk c1 gemini-4-neon-xhigh 1)")"
assert_steps "$OUT" 1 "档位切换" && check "tier change injects new profile" 0 || check "tier change injects new profile" 1
printf '%s' "$OUT" | python3 -c 'import json,sys; assert "XHigh" in json.load(sys.stdin)["injectSteps"][0]["systemMessage"]["systemMessage"]' \
  && check "tier change names XHigh" 0 || check "tier change names XHigh" 1

# Extra maps to XHigh.
OUT="$(hook session-start "$(mk c-extra 'Gemini Neon (Extra)' 0)")"
assert_steps "$OUT" 1 "XHigh" && check "Extra maps to XHigh" 0 || check "Extra maps to XHigh" 1

# Low tier periodic reminder at turn 6.
OUT="$(hook session-start "$(mk c2 gemini-4-neon-low 0)")"
assert_steps "$OUT" 1 "Low（快速）" && check "Low profile injected" 0 || check "Low profile injected" 1
for _ in 1 2 3 4 5; do
  hook pre-invocation "$(mk c2 gemini-4-neon-low 0)" >/dev/null
done
OUT="$(hook pre-invocation "$(mk c2 gemini-4-neon-low 0)")"
assert_steps "$OUT" 1 "提醒（Low）" && check "Low reminder on turn 6" 0 || check "Low reminder on turn 6" 1

# Medium and Max profiles.
OUT="$(hook session-start "$(mk c-med gemini-4-neon-medium 0)")"
assert_steps "$OUT" 1 "Medium" && check "Medium profile injected" 0 || check "Medium profile injected" 1
OUT="$(hook session-start "$(mk c-max gemini-4-neon-max 0)")"
assert_steps "$OUT" 1 "Max" && check "Max profile injected" 0 || check "Max profile injected" 1

# Settings fallback when the payload only says "auto".
OUT="$(hook session-start "$(mk c-auto auto 0)")"
assert_steps "$OUT" 1 "Low" && check "settings.json fallback picks Low" 0 || check "settings.json fallback picks Low" 1

# Non-Neon model is skipped.
OUT="$(hook session-start "$(mk c3 claude-opus-5-5-high 0)")"
assert_steps "$OUT" 0 && check "non-Neon session is skipped" 0 || check "non-Neon session is skipped" 1

# Malformed stdin fails open with the strict shape.
OUT="$(printf 'not-json' | python3 "$ROOT/hooks/neon_turbo.py" pre-invocation)"
printf '%s' "$OUT" | python3 -c 'import json,sys; d=json.load(sys.stdin); assert set(d)>= {"injectSteps","terminationBehavior"}' \
  && check "malformed stdin fails open" 0 || check "malformed stdin fails open" 1

# Launcher argument tests with a fake agy.
cat > "$TMP/fake-agy" <<'EOF'
#!/bin/sh
printf '%s\n' "$*"
EOF
chmod +x "$TMP/fake-agy"
OUT="$(NEON_TURBO_AGY="$TMP/fake-agy" sh "$ROOT/scripts/agy-fast" plugin list)"
[ "$OUT" = "plugin list" ] && check "subcommand passes through" 0 || check "subcommand passes through" 1
OUT="$(NEON_TURBO_AGY="$TMP/fake-agy" sh "$ROOT/scripts/agy-fast" -p hello)"
[ "$OUT" = "--effort low -p hello" ] && check "adds low effort" 0 || check "adds low effort" 1
OUT="$(NEON_TURBO_AGY="$TMP/fake-agy" sh "$ROOT/scripts/agy-fast" -p hello --effort high)"
[ "$OUT" = "-p hello --effort high" ] && check "respects explicit effort" 0 || check "respects explicit effort" 1
OUT="$(NEON_TURBO_AGY="$TMP/fake-agy" NEON_TURBO_MODEL=gemini-4-neon-low sh "$ROOT/scripts/agy-fast" -p hi)"
[ "$OUT" = "--model gemini-4-neon-low --effort low -p hi" ] && check "optional model override" 0 || check "optional model override" 1

if [ "$FAIL" -eq 0 ]; then echo "ALL TESTS PASSED"; else echo "SOME TESTS FAILED"; exit 1; fi
