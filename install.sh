#!/bin/sh
# Install Neon Turbo into the global Antigravity customizations.
# The plugin adapts to every effort tier automatically. The agy-fast launcher
# and alias are optional explicit-low-mode extras.
# Usage: sh install.sh [--with-launcher] [--alias] [--wrap-default] [--no-settings] [--effort low|medium|high]
set -eu

SRC="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
PLUGIN_HOME="${AGY_PLUGIN_DIR:-$HOME/.gemini/config/plugins}"
TARGET="$PLUGIN_HOME/neon-turbo"
BIN_DIR="${NEON_TURBO_BIN_DIR:-$HOME/.local/bin}"
CLI_HOME="${AGY_CLI_HOME:-$HOME/.gemini/antigravity-cli}"
SETTINGS="$CLI_HOME/settings.json"

DO_ALIAS=0
DO_WRAPPER=0
DO_SETTINGS=1
DO_WRAP_DEFAULT=0
EFFORT="low"

while [ "$#" -gt 0 ]; do
  case "$1" in
    --with-launcher) DO_WRAPPER=1 ;;
    --alias) DO_ALIAS=1; DO_WRAPPER=1 ;;
    --wrap-default) DO_WRAP_DEFAULT=1; DO_WRAPPER=1 ;;
    --no-wrapper) DO_WRAPPER=0 ;;
    --no-settings) DO_SETTINGS=0 ;;
    --effort) shift; EFFORT="${1:-low}" ;;
    -h|--help)
      echo "Usage: sh install.sh [--with-launcher] [--alias] [--wrap-default] [--no-settings] [--effort low|medium|high]"
      exit 0
      ;;
    *) echo "install.sh: unknown option $1" >&2; exit 2 ;;
  esac
  shift
done

case "$EFFORT" in
  low|medium|high|xhigh|max) ;;
  *) echo "install.sh: invalid effort $EFFORT" >&2; exit 2 ;;
esac

if command -v agy >/dev/null 2>&1; then
  if ! agy plugin validate "$SRC" >/tmp/neon-turbo-validate.log 2>&1; then
    echo "插件校验失败，详情见 /tmp/neon-turbo-validate.log：" >&2
    cat /tmp/neon-turbo-validate.log >&2
    exit 1
  fi
fi

case "$TARGET" in
  */neon-turbo) ;;
  *) echo "install.sh: refusing unexpected target $TARGET" >&2; exit 1 ;;
esac

mkdir -p "$PLUGIN_HOME"
if [ -e "$TARGET" ]; then
  STAMP="$(date +%Y%m%d-%H%M%S)"
  cp -R "$TARGET" "$TARGET.bak.$STAMP"
  echo "旧版本已备份到 $TARGET.bak.$STAMP"
  rm -rf "$TARGET"
fi
cp -R "$SRC" "$TARGET"
chmod 644 "$TARGET/plugin.json" "$TARGET/hooks.json" "$TARGET/rules/AGENTS.md" 2>/dev/null || true
chmod 755 "$TARGET/hooks/neon_turbo.py" "$TARGET/scripts/agy-fast" 2>/dev/null || true
echo "插件已安装到 $TARGET"

if [ "$DO_WRAPPER" -eq 1 ]; then
  mkdir -p "$BIN_DIR"
  cp "$SRC/scripts/agy-fast" "$BIN_DIR/agy-fast"
  chmod 755 "$BIN_DIR/agy-fast"
  echo "启动器已安装到 $BIN_DIR/agy-fast（默认 --effort $EFFORT）"
  if [ "$EFFORT" = "low" ]; then
    echo "用法：agy-fast [agy 的参数]；或先执行 export NEON_TURBO_EFFORT=$EFFORT"
  else
    echo "用法：NEON_TURBO_EFFORT=$EFFORT agy-fast [agy 的参数]（或把 export 写进 shell 配置）"
  fi
  if [ "$DO_WRAP_DEFAULT" -eq 1 ]; then
    cp "$SRC/scripts/agy-fast" "$BIN_DIR/agy"
    chmod 755 "$BIN_DIR/agy"
    echo "已安装 PATH 级 agy 包装器：$BIN_DIR/agy"
    FIRST_AGY="$(command -v agy 2>/dev/null || true)"
    if [ "$FIRST_AGY" != "$BIN_DIR/agy" ]; then
      echo "提示：当前 shell 的 PATH 先命中 ${FIRST_AGY:-（无 agy）}；把 $BIN_DIR 放到 PATH 前面后才会默认走低档"
    fi
  fi
fi

if [ "$DO_SETTINGS" -eq 1 ]; then
  if command -v python3 >/dev/null 2>&1; then
    SETTINGS="$SETTINGS" python3 - <<'PY'
import json, os, shutil, sys, time

path = os.environ["SETTINGS"]
backup = None
if os.path.exists(path):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception as exc:
        print("跳过 settings.json 修改（解析失败，未覆盖原文件）：%s" % exc, file=sys.stderr)
        sys.exit(0)
    if not isinstance(data, dict):
        print("跳过 settings.json 修改（顶层不是对象）", file=sys.stderr)
        sys.exit(0)
    backup = path + ".neon-turbo.bak." + time.strftime("%Y%m%d-%H%M%S")
    shutil.copy2(path, backup)
else:
    data = {}

# Documented CLI settings: quieter rendering, do not stream full thinking.
data["verbosity"] = "low"
data["showThinking"] = False

os.makedirs(os.path.dirname(path), exist_ok=True)
tmp = path + ".tmp.%d" % os.getpid()
with open(tmp, "w", encoding="utf-8") as fh:
    json.dump(data, fh, ensure_ascii=False, indent=2)
    fh.write("\n")
os.chmod(tmp, 0o600)
os.replace(tmp, path)

if backup:
    print("settings.json 已备份到 %s" % backup)
print("settings.json：verbosity=low，showThinking=false")
PY
  else
    echo "未找到 python3，跳过 settings.json 修改"
  fi
fi

if [ "$DO_ALIAS" -eq 1 ]; then
  BLOCK_START="# >>> neon-turbo >>>"
  BLOCK_END="# <<< neon-turbo <<<"
  for rc in "$HOME/.bashrc" "$HOME/.zshrc"; do
    [ -f "$rc" ] || continue
    if grep -Fq "$BLOCK_START" "$rc" 2>/dev/null; then
      continue
    fi
    {
      printf '\n%s\n' "$BLOCK_START"
      printf "alias agy='%s/agy-fast'\n" "$BIN_DIR"
      printf '%s\n' "$BLOCK_END"
    } >> "$rc"
    echo "已写入 alias agy → agy-fast：$rc（新终端或 source 后生效）"
  done
fi

echo ""
if [ "$DO_WRAPPER" -eq 1 ]; then
  echo "插件已安装并会按当前 effort 档位自适应；agy-fast 只是可选的显式低档启动器。"
else
  echo "插件已安装并会按当前 effort 档位自适应；直接用 agy 和 /effort 切换档位即可，无需固定低档。"
fi
echo "验证插件：agy plugin list ；或 agy plugin validate \"$TARGET\" --strict"
echo "重开一个对话后生效；已有对话会继续使用旧会话状态。"
