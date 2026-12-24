#!/bin/sh
# Remove Neon Turbo plugin, wrapper and shell alias block. Settings are kept
# unless --restore-settings is passed (restores the newest saved backup).
set -eu

PLUGIN_HOME="${AGY_PLUGIN_DIR:-$HOME/.gemini/config/plugins}"
TARGET="$PLUGIN_HOME/neon-turbo"
BIN_DIR="${NEON_TURBO_BIN_DIR:-$HOME/.local/bin}"
CLI_HOME="${AGY_CLI_HOME:-$HOME/.gemini/antigravity-cli}"
RESTORE=0

while [ "$#" -gt 0 ]; do
  case "$1" in
    --restore-settings) RESTORE=1 ;;
    -h|--help) echo "Usage: sh uninstall.sh [--restore-settings]"; exit 0 ;;
    *) echo "uninstall.sh: unknown option $1" >&2; exit 2 ;;
  esac
  shift
done

case "$TARGET" in
  */neon-turbo)
    if [ -d "$TARGET" ]; then
      rm -rf "$TARGET"
      echo "已移除插件：$TARGET"
    else
      echo "插件不存在：$TARGET"
    fi
    ;;
esac

if [ -f "$BIN_DIR/agy-fast" ]; then
  rm -f "$BIN_DIR/agy-fast"
  echo "已移除启动器：$BIN_DIR/agy-fast"
fi
if [ -f "$BIN_DIR/agy" ] && grep -Fq "launch Antigravity CLI with a fast reasoning budget" "$BIN_DIR/agy" 2>/dev/null; then
  rm -f "$BIN_DIR/agy"
  echo "已移除 PATH 级包装器：$BIN_DIR/agy"
fi

for rc in "$HOME/.bashrc" "$HOME/.zshrc"; do
  [ -f "$rc" ] || continue
  if grep -Fq "# >>> neon-turbo >>>" "$rc" 2>/dev/null; then
    tmp="$rc.neon-turbo.tmp.$$"
    awk '
      /^# >>> neon-turbo >>>$/ { skip=1; next }
      /^# <<< neon-turbo <<<$/ { skip=0; next }
      skip == 0 { print }
    ' "$rc" > "$tmp"
    cat "$tmp" > "$rc"
    rm -f "$tmp"
    echo "已清理别名块：$rc"
  fi
done

if [ "$RESTORE" -eq 1 ]; then
  LATEST="$(ls -t "$CLI_HOME"/settings.json.neon-turbo.bak.* 2>/dev/null | head -n 1 || true)"
  if [ -n "$LATEST" ] && [ -f "$LATEST" ]; then
    cp "$LATEST" "$CLI_HOME/settings.json"
    chmod 600 "$CLI_HOME/settings.json"
    echo "已恢复 settings.json：$LATEST"
  else
    echo "未找到 settings 备份，未恢复"
  fi
else
  echo "settings.json 中的 verbosity/showThinking 保留不变；如需恢复用 --restore-settings"
fi
