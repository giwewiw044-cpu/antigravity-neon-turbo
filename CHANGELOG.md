# Changelog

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
