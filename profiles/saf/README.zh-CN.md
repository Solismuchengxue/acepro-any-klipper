[English](README.md) · [简体中文首页](../../README.md)

# Simple AF（Pellcorp）安装差异

请先阅读[使用风险](../../README.md#disclaimer-use-at-your-own-risk)。

- 通用的 `acepro_printer_macros.cfg` 与 Simple AF 的 `client.cfg` 都定义了 `PAUSE` 和 `RESUME`。后加载的定义生效。通常由 Simple AF 执行暂停、停放与恢复，通过 `_SAF_ON_PAUSE`、`_SAF_ON_RESUME` 接入 ACE。关闭 `ACE_Pro` 开关时跳过 ACE 附加动作。
- 文件放在配置根目录，便于 `pellcorp-overrides` 备份。保留 Simple AF 管理的 `client.cfg` 和 `start_end.cfg`。若选择添加 Moonraker 更新项，先确认备份及后续更新是否保留它。
- 安装器会询问是否添加 `[include my_saf_hooks.cfg]`。已有自定义行保留，ACE 语句加在钩子开头。一般先执行 `ZERO_OUT_SERVO`，再处理编码器，`_SAF_END_PRINT_START` 顺序相反。无相应硬件时不应启用相关动作。在其他文件定义的钩子只列出，不覆盖。
- 以 `MY_START_PRINT TOOL=...` 开印，完成初次选料后调用自己的 `START_PRINT`。确认包含行只出现一次。升级后检查符号链接，必要时执行 `./installer.sh --repair`。
