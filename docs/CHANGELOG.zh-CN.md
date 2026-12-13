[English](CHANGELOG.md) · [简体中文首页](../README.md)

# 更新记录

> **本分支 M1（未发布）** 已完成双语安装、界面和文档的[隔离验收](milestones/M1_PLAN.md#当前状态与下一步)，同时修复第二、第三台默认温度段未启用的问题。升级前请阅读[迁移说明](../README.md#44-温度)。以下按上游版本整理。

## 1.1.2 (OrcaSlicer 插件 0.7.2)

- `WM_SET_TOOL_MAP` 和 `ACE_SET_TOOL_MAP` 的 `FILE=` 只写文件名，避免完整路径导致 Fluidd 选择被覆盖。切片步骤记录启动、跳过和写入结果。新增 3 项检查。

## 1.1.1 (OrcaSlicer 插件 0.7.1)

- 每个打印机预设可单独保存地址。去除主机引号，检测预设和耗材变化，每 30 秒重新读取。增加 `printer_kind`、状态和日志。两种设备特征并存时优先显示 WonderMaker 工具头。保持 `spool_toolhead_mapper.py` 文件名。新增插件辅助函数检查。

## 1.1.0 (安装检查、卸载、诊断与位置向导)

- Spoolman 用 `MAP_SKU`、`UNMAP_SKU` 保存绑定。升级后需重建旧宏内的 SKU 表。支持手动锁定。
- Simple AF 的喷嘴加热、取消、断料和擦嘴钩子不再新增 `ZERO_OUT_SERVO`。暂停先回抽和抬升，后复位舵机。CFS 变体未同步该行为。
- 更新会重新读取舵机、切刀和料桶开关。损坏的符号链接改为报告错误，移除未使用的回抽变量。
- Moonraker 更新管理可调用 `tools/post-update.sh` 进行无交互更新，先备份，由 Moonraker 重启 Klipper。记录面板校验值，必要时恢复 ACE 面板。Simple AF 需留意更新配置被覆盖。
- 驱动以 `toolchange_phase` 和 `toolchange_steps` 报告实际步骤。面板显示进度和清单，退料按钮改用 `UNLOAD_TOOL`。
- 退料前等待挤出机动作完成并额外等待 0.25 秒。恢复默认取消多余补料，`resume_post_wipe_retract` 默认 1 mm，`resume_extra_prime` 和 `resume_pre_purge_retract` 默认 0。
- 抬升、未归位处理、传感器消息、舵机名称和延迟、挤出状态恢复、位置确认及擦嘴和温度参数修正。每台 ACE 单独配置温度传感器。
- 打印或暂停时禁止变更操作，仍允许只读检查、支持包和预览。检测虚拟引脚载入顺序，USB 未识别时警告。支持多实例、非默认目录与实验性 K1 原生布局。
- `--uninstall` 备份后移除安装器新增内容。`--doctor` 检查包含行、失效链接、保存区、引脚顺序及重复宏，确认后修复。新装可从旧安装或备份导入参数。
- `ACE_SETUP_CUTTER`、`ACE_SETUP_BUCKET` 引导位置测量，保存时备份并更新运行变量，`ACE_SETUP_CONFIRM` 确认位置。`ACE_SELFTEST` 只读检查，不产生运动。
- Fluidd 增加 `ACEPRO MACRO` 分类，保留用户分类，卸载时移除，撤销时恢复。新增未实测的可选 CFS 变体。更新后可显示版本间差异。

## 1.0.0 (统一安装器)

- 合并 Klipper、Kalico 和 Simple AF 安装入口。根据主机建议配置，询问传感器、舵机、切刀、料桶及扩展。安装前备份，写入及重启前检查，重启后自检。位置默认锁定。
- 支持 `--update`、`--check`、`--repair`、`--undo`、`--dry-run` 和 `--support-bundle`。
- Simple AF 在主配置目录保存文件，沿用原有暂停与恢复宏，按 ACE 开关执行钩子。已有钩子中的用户行保留，编码器行按硬件增减。
- 修正 `SAVE_CONFIG` 后写入配置、重复 `[force_move]`、宏行尾注释误报。舵机配置独立可选，支持关闭对应动作。
- 补充 `PUSHOVER_ENCODER_SENSOR` 空实现，去掉不存在的 `SMART_TOOL` 分支。增加擦嘴和钩子示例，以及使用模拟目录的安装器测试。
