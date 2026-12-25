#!/bin/sh
# Smoke tests: hooks (tier profiles + Turbo Guard) and optional launcher.
set -eu
ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
FAIL=0
check() {
  if [ "$2" -eq 0 ]; then echo "ok - $1"; else echo "FAIL - $1"; FAIL=1; fi
}

python3 "$ROOT/tests/test_hooks.py" || FAIL=1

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
