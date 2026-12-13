[English](README.md) · [简体中文首页](../../README.md)

# K1 Max 原厂 CFS 排料槽变体

**尚未在任何 K1 系列机器上实测。** 上游作者没有对应的排料槽、挤出机与切刀座，也未在该硬件上通过安装器验证。配置仅供参考。错误坐标可导致碰撞。请阅读[风险说明](../../README.md#disclaimer-use-at-your-own-risk)，默认保持 `variable_positions_confirmed: False`。

## 工作过程与示例位置

本变体用排料槽代替舵机料篮。以下都是上游 K1 Max 示例，须逐一实测，尤其不可直接用于 220 mm 平台。

| 动作 | 原示例 | 相关变量 |
| --- | --- | --- |
| 切刀座、接触与闭合 | X50、43、32，Y304 | `variable_cut_block_*`、`variable_cut_engage_*`、`variable_cut_full_*` |
| 排料与慢速接近 | X180.5 Y303，从 Y287 以 700 mm/min 接近和退出 | `variable_poop_*`、`variable_chute_approach_*` |
| 冲刷后回抽 | 2 mm，500 mm/min，擦嘴后补回 | `variable_post_purge_retract`、`_speed` |
| 抖落废料 | Y303 与 Y295 间 10 次 | `variable_chute_hit_*` |
| 硅胶片擦嘴 | Y305.5 受轴上限约束，X199 至 X209，2 遍，3000 mm/min | `variable_flap_wipe_*` |
| 常规擦嘴与避让 | 从 X175 Y278 锯齿擦拭 13 mm，避让高度 Z60 | `variable_wipe_*`、`variable_clearance_z_height` |

上游示例的 Y 上限为 304。核对自己的 `position_max`、工具头、切刀、传感器与排料槽。先在冷喷嘴、无耗材条件下逐项低速确认，随时准备急停。位置未确认时锁定切料、排料、抖料、擦嘴和换料后冲刷。

## 手动配置

需要中文注释和宏提示时，先按[模板生成说明](../../docs/LOCALIZATION.md#生成中文配置和切换语言)生成文件。仅取下表五份，核对生成的 `[ace]` 语言和温度传感器配置。变体不会继承主安装器的多机传感器处理。

| 文件 | 作用 |
| --- | --- |
| [cfs_acepro.cfg](cfs_acepro.cfg) | 主入口、传感器、`TO_THROW_POSITION`、`CUT_TIP` 和 `RESUME_NOZZLE_WIPE_SEQUENCE` |
| [cfs_acepro_setting.cfg](cfs_acepro_setting.cfg) | 驱动、虚拟引脚、温度传感器 |
| [cfs_acepro_macros.cfg](cfs_acepro_macros.cfg) | `_ACE_VARS` 坐标、换料后冲刷、抖料和硅胶片擦嘴 |
| [cfs_acepro_printer_macros.cfg](cfs_acepro_printer_macros.cfg) | `PAUSE`、`RESUME`、`MY_START_PRINT` 与冲刷宏 |
| [cfs_cut_calibrate.cfg](cfs_cut_calibrate.cfg) | `CUT_CAL_START`、`CUT_CAL_STEP` 与 `CUT_CAL_END` 校准流程 |

1. 主安装器只负责标准配置及驱动链接。将本目录五个 `cfs_*.cfg` 文件一同放在 `printer.cfg` 旁，先备份已有文件。
2. 将 `[include acepro.cfg]` 替换为 `[include cfs_acepro.cfg]`。**两套文件不能同时加载**。核对主文件中的三个传感器引脚。设置文件管理驱动、虚拟引脚与温度，宏文件管理坐标和动作，打印宏负责开印与暂停，校准文件提供 `CUT_CAL_*`。
3. 核实测量后才可在 `cfs_acepro_macros.cfg` 中确认位置。检查配置后重启。单独验证 `WIPE_ON_CHUTE_FLAP` 与 `HIT_PURGE_CHUTE`。测试期间有人值守，注意加热状态。
4. `--repair` 或 `--doctor` 可能建议恢复标准包含行，应拒绝。标准更新和卸载不会维护此变体的文件。

## 兼容性与排障

基于较早的 V3.0 配置，缺少主线 Simple AF 开关行为、钩子管理、部分硬件开关与后续修复。需提供 `START_PRINT`，Simple AF 另查 `_SAF_ACE_TOOL_LOAD`。舵机配置默认注释。可逐项排查回抽、硅胶片擦嘴、慢速接近与抖料。耗材不足时先检查擦嘴后的补回。

以下设置用于在已确认行程的前提下逐项定位问题。每次只改变一项，记录原值。

- `variable_post_purge_retract: 0` 停用冲刷后的回抽。出现拉丝时核对回抽量。
- `variable_flap_wipe_enable: False` 和 `variable_chute_hit_enable: False` 分别停用硅胶片擦嘴和抖料。
- `variable_chute_approach_y: 0` 停用慢速接近。`variable_chute_approach_speed` 同时影响接近和退出速度。
- 只有实际安装舵机并核对引脚后才考虑启用 `[servo servo_wipe]` 和 `variable_servo_enable`。原示例引脚并非通用值。

原驱动来自 [Kobra-S1/ACEPRO](https://github.com/Kobra-S1/ACEPRO)，慢速接近、硅胶片与回抽参考 [swilsonnc/ACEPROK1Max](https://github.com/swilsonnc/ACEPROK1Max)。由 Ducati_1198 整理。沿用 [GPL v3](../../LICENSE)。
