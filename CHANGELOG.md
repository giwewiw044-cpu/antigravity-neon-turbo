# Changelog

## 1.2.0 — 2026-12-25

### Added

- **Turbo Guard 工具层守卫**：`PreToolUse` 拦截同一回合内相同工具 + 相同参数的重复读取/搜索/命令（读取、搜索、只读命令、已成功/执行中的 `run_command`）。
- 按档位的每回合探索预算：Low 6、Medium 10、High 18、XHigh 30、Max 40、Auto 10；超限后继续探索工具会被拒绝，并提示先动手或汇报。
- 写入/编辑/补丁及带写入语义的 shell 命令会清空重复记录并重置探索预算；失败调用可重试（`PostToolUse` 处理 error）。
- 探索达到 70% 预算时，在下次模型调用前注入一次提醒。
- 环境变量控制：`NEON_TURBO_GUARD=0`、`NEON_TURBO_DEDUPE=0`、`NEON_TURBO_BUDGET_<TIER>=N`。
- 新增 37 项 hook 检查（总计 41 项），覆盖重复拦截、预算、重试、重置、档位切换与开关。

### Changed

- `hooks.json` 增加 `PreToolUse` / `PostToolUse` 全工具匹配。
- README 新增「特色：Turbo Guard」与守卫排障说明。

## 1.1.0 — 2026-12-24

### Changed

- 插件不再绑定低思考档，改为**档位自适应**：启动时注入当前档位说明，`/effort` 切换后立即注入新档说明。
- 新增档位配置：Low / Medium / High / XHigh / Max / Auto，各自对应不同的探索预算、计划、验证范围和汇报长度。
- 提醒频率按档位调整：Low 6 轮、Medium 8 轮、High 12 轮、XHigh·Max 20 轮。
- 档位检测优先级：payload 的 `effort` 等字段 → `modelName` / `model` 标签或 ID → `settings.json` 的 `model` / `orchestrator` 配置 → Auto 兜底。`Extra` 映射为 XHigh。
- 安装默认不再安装 `agy-fast`、不再写 shell alias；`agy-fast` 变为可选的显式低档启动器（`--with-launcher` / `--alias` / `--wrap-default`）。
- README 增加“为什么制作”“档位自适应表”“安装/使用/排障”说明。
- 测试从 10 项扩展到 17 项，覆盖档位识别、切换、提醒频率与 settings 兜底。

## 1.0.0 — 2026-12-24

### Added

- 初始本地插件：常驻执行规则、SessionStart/PreInvocation 提醒、`/neon-turbo` 技能、`agy-fast` 低思考启动器与安装/卸载脚本。
