# Neon Turbo · 档位自适应执行 + Turbo Guard

<img src="assets/logo.svg" width="96" alt="Neon Turbo">

[![release](https://img.shields.io/badge/release-1.2.0-39ff88)](CHANGELOG.md)
[![license](https://img.shields.io/badge/license-MIT-blue)](LICENSE)
[![plugin](https://img.shields.io/badge/antigravity-plugin-7df9ff)](plugin.json)

给 Antigravity 的 Gemini Neon 使用的本地插件。它不绑定低思考档：**每一档 effort 都自动匹配合适的探索、验证和汇报深度**，并且不只停留在提示词——内置 **Turbo Guard** 工具层守卫，直接拦截重复读取/搜索/命令、按档位限制探索预算。

## 为什么制作

用 Gemini Neon 写代码、改配置、查问题时，经常遇到这几个问题：

1. **默认 High 档思考太久**：一句话就能开始改的任务，模型先花大量时间做规划、推演备选方案，执行反而慢。
2. **探索和计划过量**：同一个文件反复看、无关通读、推翻重来，真正动手的时间被压缩。
3. **汇报版式松散**：大段复述需求、贴没改过的整段代码、结尾客套总结，读起来费劲。
4. **一键提速容易“把脑子关掉”**：粗暴固定低档，只会让复杂任务质量下降。正确做法是让节奏跟着档位走。
5. **纯提示词插件太软**：规则和提醒只能“劝”模型少读，模型可以无视。真正能改变体感的是在工具调用层拦截重复动作和无限探索。

Neon 缺的不是智力，而是**合适的分寸**。所以这个插件不改模型权重、不碰服务端，做四件事：

- 启动时和会话中档位切换时，自动检测当前 effort，并注入对应档位的执行说明（Low 快 / Medium 均衡 / High 深入 / XHigh·Max 完整）；
- 用常驻规则 + 按档位频率的提醒 + `/neon-turbo` 技能，固定“探索预算、并行取信息、验证范围、汇报版式”；
- 用 **Turbo Guard** 在 PreToolUse 层硬拦截重复读取/搜索/命令和预算超限的探索调用，PostToolUse 记录结果、失败可重试，写入/编辑后自动清空记录并重置预算；
- 用统一的输出模板和安静一点的终端渲染（`verbosity=low`、`showThinking=false`）修版式。

需要更快时手动切 Low；需要更深时切 High / XHigh / Max，插件会自动换挡，不需要重新安装或改配置。

## 档位自适应

| 档位 | 探索 | 计划 | 验证 | 汇报 |
| --- | --- | --- | --- | --- |
| Low | 简单 ≤1 轮，复杂 ≤3 轮 | 不写；必要时一行 | 最小相关验证 | ≤8 行，极简 |
| Medium | 简单 ≤2 轮，复杂 ≤4 轮 | 必要时 ≤3 行 | 相关测试 | ≤12 行，结果 + 关键理由 |
| High | 覆盖相关模块，不重复读取 | 改动前简短计划 | 相关测试 + 边界 | 按需展开：结论、依据、风险 |
| XHigh / Max | 可跨模块全面探索 | 清晰计划 | 全面验证 + 失败路径 | 详细但不啰嗦，不压缩 |
| 未识别 / auto | 按任务复杂度与用户要求 | 同左 | 同左 | 同左 |

实现方式：`hooks/neon_turbo.py` 在每次模型调用前读取 payload 中的 `modelName` / `model` / `effort` 等字段，解析出档位；检测到档位变化就立即注入新档说明。读不到时回退读取 `~/.gemini/antigravity-cli/settings.json` 的 `model`（及 orchestrator 配置）；仍识别不到时发 `Auto（自适应）` 说明，不预设低档。

## 特色：Turbo Guard（真实工具层守卫）

这是插件自己的硬功能，不依赖模型“自觉”：

| 守卫 | 行为 |
| --- | --- |
| 重复调用拦截 | 同一回合内，相同工具 + 相同参数重复调用（读取、搜索、只读命令、已成功/执行中的 `run_command`）直接 `deny`，并告诉模型复用已有结果 |
| 探索预算 | 每回合探索型工具调用上限：Low 6、Medium 10、High 18、XHigh 30、Max 40、Auto 10；超限后继续读取/搜索会被拒绝 |
| 重置机制 | 写入、编辑、补丁类工具，以及带写入/安装/提交语义的命令，会清空本回合重复记录并重置探索预算 |
| 失败重试 | 工具调用失败后，相同调用可以重试，不会被重复缓存卡住 |
| 预算提醒 | 探索达到 70% 时在模型调用前注入一次预算提醒，避免直接撞墙 |

守卫只记录工具名/参数的哈希、计数和工具调用 ID，不保存文件内容或命令原文。环境变量控制：

```sh
NEON_TURBO_GUARD=0                 # 整体关闭守卫（档位说明仍保留）
NEON_TURBO_DEDUPE=0                # 只关闭重复调用拦截
NEON_TURBO_BUDGET_LOW=10           # 覆盖某档位的探索预算；0 表示不限
```

## 工作原理

| 组件 | 作用 | 文件 |
| --- | --- | --- |
| 档位检测 + 提醒 | 启动注入档位说明；档位切换即时换挡；按档位频率（Low 6 轮 / Medium 8 / High 12 / XHigh·Max 20）注入短提醒 | `hooks.json`、`hooks/neon_turbo.py` |
| Turbo Guard | PreToolUse 拦截重复调用与超预算探索；PostToolUse 处理失败重试；状态按会话/回合记录在 scratch 下 | `hooks.json`、`hooks/neon_turbo.py` |
| 常驻规则 | 档位预算表、通用执行纪律、版式规范 | `rules/AGENTS.md` |
| 快速技能 | 会话里 `/neon-turbo` 加载档位自适应执行协议与汇报模板 | `skills/neon-turbo/SKILL.md` |
| 可选启动器 | `agy-fast` 显式固定低档启动，不参与默认流程 | `scripts/agy-fast` |

> 插件不改变 API 的思考预算；它只根据你已选定的 effort 调整工作方式和输出规范。速度仍由档位决定：Low 最快、XHigh/Max 最深。

## 安装

要求：Antigravity CLI 1.5.32+（`agy` 在 PATH 中）、Python 3（hook 与安装脚本使用）。

### 一键安装（推荐）

```sh
git clone https://github.com/giwewiw044-cpu/antigravity-neon-turbo.git
cd antigravity-neon-turbo
sh install.sh
```

默认只做两件事：

- 把插件复制到 `~/.gemini/config/plugins/neon-turbo/`
- 合并 `~/.gemini/antigravity-cli/settings.json`：`verbosity=low`、`showThinking=false`（先备份原文件）

**不修改你的 `agy` 命令、不锁定思考档位。** 想要一个显式低档启动器再加参数：

```sh
sh install.sh --with-launcher          # 安装 agy-fast（默认 --effort low）
sh install.sh --alias                  # 安装 agy-fast 并 alias agy='~/.local/bin/agy-fast'
sh install.sh --wrap-default           # 安装 ~/.local/bin/agy，PATH 级默认低档
```

| 选项 | 作用 |
| --- | --- |
| `--with-launcher` | 安装可选启动器 `~/.local/bin/agy-fast`（显式低档） |
| `--alias` | 同时写 shell alias；仅适合想固定低档起步的人 |
| `--wrap-default` | 同时安装 PATH 级 `agy` 包装器（需 `~/.local/bin` 在 PATH 前面） |
| `--no-settings` | 不改 `settings.json` |
| `--effort low\|medium\|high\|xhigh\|max` | 可选启动器的默认档位（默认 `low`） |

### 手动安装

```sh
mkdir -p ~/.gemini/config/plugins
cp -R . ~/.gemini/config/plugins/neon-turbo
agy plugin enable neon-turbo
```

或使用插件管理器：

```sh
agy plugin validate . --strict
agy plugin install .
agy plugin list
```

安装后**重开一个对话**生效；已有对话沿用旧会话状态。

## 使用

直接用正常的 `agy`（或在 Antigravity / App 里继续用当前选择），然后按任务切档：

```text
/effort low      日常小改、查语法、改文案：快
/effort medium   默认均衡
/effort high     多文件改动、架构问题：深入
/effort xhigh    最难的调试/并发/迁移：完整
```

插件会检测到档位变化并自动注入对应档说明，不需要重装。也可以随时手动加载技能：

```text
/neon-turbo
```

示例：

```text
> 修复这个空指针并加测试
（Low 档：≤3 轮探索，直接改，跑最小相关测试，≤8 行汇报）

> /effort high 重构这块缓存逻辑，考虑并发和边界
（High 档：覆盖调用链、给简短计划、测边界、汇报依据和风险）

> /effort xhigh 完整审计这个模块
（XHigh 档：跨模块全面探索、多路径验证、详细结论）
```

可选低档启动器：

```sh
agy-fast -p "修复这个 bug"     # 等价 agy --effort low
NEON_TURBO_EFFORT=medium agy-fast -p "重构这段代码"
```

显式传入 `--effort` / `--model` 时启动器尊重你的选择；`plugin`、`models`、`login` 等子命令原样透传。

## 测试与校验

```sh
sh tests/run.sh
agy plugin validate . --strict
```

当前版本测试覆盖：档位注入与切换、Extra→XHigh、Low 第 6 轮提醒、settings 兜底、非 Neon 跳过、畸形输入失败开放；Turbo Guard 的首次允许、重复读取/命令拦截、编辑后清缓存、失败重试、Low 6 次预算、第 7 次拒绝、编辑重置预算、70% 预算提醒只发一次、`NEON_TURBO_GUARD=0` 关闭守卫；启动器参数透传与覆盖（共 41 项检查）。

## 目录结构

```text
antigravity-neon-turbo/
├── plugin.json                # 插件清单
├── rules/AGENTS.md            # 档位自适应常驻规则
├── hooks.json                 # SessionStart / PreInvocation / PreToolUse / PostToolUse
├── hooks/neon_turbo.py        # 档位检测、提醒注入、Turbo Guard（失败开放）
├── skills/neon-turbo/SKILL.md # /neon-turbo 档位执行协议
├── scripts/agy-fast           # 可选显式低档启动器
├── assets/logo.svg
├── install.sh / uninstall.sh
├── tests/run.sh
├── tests/test_hooks.py
├── CHANGELOG.md
└── LICENSE
```

## 调参与关闭

```sh
# 临时关闭插件的规则/技能/提醒（不影响你在 UI 里切档）
agy plugin disable neon-turbo
agy plugin enable neon-turbo

# 只调整终端显示
# settings.json: verbosity = high|medium|low, showThinking = true|false

# 守卫开关
# NEON_TURBO_GUARD=0       关闭 Turbo Guard（档位说明仍保留）
# NEON_TURBO_DEDUPE=0      只关闭重复调用拦截
# NEON_TURBO_BUDGET_LOW=10 覆盖某档位的探索预算；0 表示不限
```

`uninstall.sh`：

```sh
sh uninstall.sh                      # 移除插件、启动器、别名；保留 settings 字段
sh uninstall.sh --restore-settings   # 同时恢复安装时的 settings.json 备份
```

## 排障

| 现象 | 处理 |
| --- | --- |
| 插件没出现 | 确认目录是 `~/.gemini/config/plugins/neon-turbo/` 且含 `plugin.json`；重开对话或刷新插件面板 |
| 档位说明没更新 | 确认对话里切过 `/effort`；新开对话；查看 `agy plugin list` 是否启用 |
| 切了档位但行为没变 | hook 依赖会话元数据里的 `modelName`；若宿主不传档位，会回退读 `settings.json` 的 `model` 标签，仍读不到时使用 Auto 自适应说明 |
| 读取/命令被拒绝 | 这是 Turbo Guard 在工作：同一回合重复调用或探索预算用尽。复用已有结果、先动手/汇报，或提高档位；需要临时关闭用 `NEON_TURBO_GUARD=0` |
| `agy-fast: agy not found` | 设置 `NEON_TURBO_AGY=/实际路径/agy`，或把 agy 目录加入 PATH |
| `--wrap-default` 后 PATH 仍命中旧 agy | `export PATH="$HOME/.local/bin:$PATH"` |
| settings.json 格式特殊 | 脚本解析失败会跳过修改、不覆盖；也可 `--no-settings` |

## English

Neon Turbo is a local plugin for Google Antigravity's Gemini Neon that adapts to **every** thinking tier instead of pinning the model to low effort. At session start and whenever the effort changes, hooks detect the current tier (Low / Medium / High / XHigh / Max) and inject the matching execution profile: exploration budget, planning, verification depth, and response format. Its distinctive feature is **Turbo Guard**: PreToolUse hooks actually deny duplicate reads/searches/commands in the same turn and enforce a per-tier exploration budget, while mutations reset the budget and failed calls can be retried. The plugin does not change model weights or server settings; optional `agy-fast` remains available when you explicitly want a low-effort session.

## License

[MIT](LICENSE) © 2026 Xavier
