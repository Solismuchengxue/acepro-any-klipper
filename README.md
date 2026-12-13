<div align="center">

# ACE Pro for Klipper

**简体中文** · [English](docs/README.en.md)

让 Klipper、Kalico 和 Simple AF 打印机使用 Anycubic ACE Pro 选料、换料、自动续料与烘干。

[安装](#3-install) · [配置](#4-configure-your-printer) · [切片](#5-slicer-setup-orcaslicer) · [选料](#6-choose-spools-at-print-start) · [命令](#10-everyday-use-and-commands) · [排障](#14-troubleshooting)

</div>

> **版本与验证范围**　此分支以 v1.1.2 为基线，提供简体中文和英文，详见[M1 隔离验收](docs/milestones/M1_PLAN.md#当前状态与下一步)。上游报告的测试组合为 K1 Max、树莓派 5、Kalico、Fluidd、KlipperScreen 和两台一代 ACE Pro。本分支尚未完成实机验证。英文原文的克隆指令指向上游，获取本分支时请使用当前仓库及相应分支。

<a id="disclaimer-use-at-your-own-risk"></a>

## ⚠️ 使用前必读

本项目按现状提供，无任何明示或暗示担保。请自行承担安装和使用风险，详见 [GPL v3 第 15、16 节](LICENSE)。项目与 Anycubic、Creality 等厂商无隶属关系。作者及贡献者不承担因使用文件、安装器或说明造成的设备、打印件及其他财产损失、人身伤害或火灾等后果。

先单独备份配置，再核对行程、坐标、温度、速度、引脚和机械结构。示例位置来自特定机器。初次试运行时清空工作区域，分步操作，在场观察并随时准备急停。安装器备份不能代替自己的恢复副本。

<a id="1-what-you-get"></a>

## 1. 🧵 功能概览

| 场景 | 可用功能 |
| --- | --- |
| 管理料卷 | 每台四个料位，配置支持 1–3 台。查看材料、颜色、温度、RFID，向 Moonraker 同步 `lane_data`。 |
| 开印前选料 | 在 OrcaSlicer 选择映射，或从 Fluidd 开印时改选，无需重新切片。 |
| 打印中 | 回抽、切料、退料、进料、冲刷、擦嘴。按设备能力启用切刀、料桶、舵机和自动续料。 |
| 日常维护 | 监看连接、断料和缠料，使用烘干预设、校准向导、换料和切料计数。 |

<a id="2-hardware-and-wiring"></a>

## 2. 🔌 硬件与接线

请先看[硬件指南](docs/HARDWARE.zh-CN.md)。需要能运行 Klipper 与 Moonraker 的主机、ACE 及匹配的连接线、靠近热端的工具头耗材传感器。分料器传感器（RDM）、编码器和舵机按实际配置选择。一代 ACE Pro 与 ACE 2 Pro 的接口不同，不能照搬接线。

![上游测试组合示意](docs/img/hardware.zh-CN.svg)

<a id="3-install"></a>

## 3. 📦 安装

<a id="31-requirements"></a>

### 3.1 准备环境

上游要求 Linux 主机、Python 3.9+、Klipper 或兼容分支以及 Moonraker。确认主机可通过终端操作。驱动依赖见 [requirements.txt](requirements.txt)。仅运行离线测试时按[维护指南](docs/MAINTENANCE.zh-CN.md)操作。

<a id="32-driver-one-command-installer"></a>

### 3.2 预览与安装

使用包含双语文件的完整源码。可从本分支页面选择 **Code → Download ZIP** 下载已发布到该分支的内容，或解压本地验证包。当前工作区中尚未提交的改动只存在于本地。将源码放在长期保留的独立目录，驱动链接依赖它。上游 v1.1.2 的归档不含双语资源。

在**此分支的仓库根目录**运行 Bash。先预览，确认目标配置目录、硬件、备份和待写文件。打印中或暂停时不要执行安装、升级和修复。

```bash
./installer.sh --dry-run --lang zh-CN
```

预览符合预期后，执行 `./installer.sh --lang zh-CN`。新装默认中文，英文使用 `./installer.sh --lang en`。更新沿用原选择，旧安装没有语言记录时保留英文。

1. 选 Klipper、Kalico 或 Simple AF。多实例环境核对服务名与配置目录。
2. 选择设备数，输入工具头传感器引脚，按实际接线启用 RDM 与编码器。
3. 确认是否有舵机、料桶和切刀，选择 Fluidd、KlipperScreen、Spoolman 和校准宏。
4. 核对变更摘要。安装器检查依赖与配置，链接驱动、虚拟引脚和温度模块，写入配置及包含行，按选择安装面板。
5. 重启后检查 Klipper 就绪、驱动加载和设备识别情况。按安装器打印的提示配置切片器。

### 3.3 检查配置

检查 `printer.cfg` 中的 `[include acepro.cfg]`。使用切刀时核对 `[force_move]` 与 `enable_force_move: True`。避免重复声明 `[save_variables]`。使用虚拟引脚前应先加载 `[virtual_pins]`。

- **Klipper**。若其他文件也定义 `PAUSE` 或 `RESUME`，检查载入顺序与 `--check` 的提示。
- **Kalico**。确认加热器配置含 `control:`，否则可能无法启动。
- **Simple AF**。保留原有暂停与恢复流程，通过钩子调用 ACE。核对 [Simple AF 说明](profiles/saf/README.zh-CN.md)与更新后的包含顺序。

### 3.4 Fluidd 面板

安装时选择面板，或按[单独部署说明](fluidd/README.zh-CN.md)校验预构建包并保留原设置。更新后使用 Ctrl+Shift+R（macOS 用 Cmd+Shift+R）强制刷新，进入仪表盘添加 ACE Pro 卡片。

### 3.5 OrcaSlicer 插件

插件运行在切片电脑上。主机安装器仅提供提示。把 [spool_toolhead_mapper.py](orca_plugin/spool_toolhead_mapper.py) 复制到切片电脑并按[第 5.3 节](#53-ace-spool-mapper-plugin)分别配置面板和切片步骤。

<a id="4-configure-your-printer"></a>

## 4. 🛠️ 配置打印机

| 文件 | 用途 |
| --- | --- |
| `acepro_setting.cfg` | `[ace]` 设备数、语言、协议、传感器名称与逐台参数，以及 `ACE_Pro`、`endless_spool`、`AUTO_UNLOAD` 虚拟开关。 |
| `acepro.cfg` | 主入口、传感器、编码器及切料、料桶、擦嘴动作。 |
| `acepro_macros.cfg` | `_ACE_VARS` 中的位置、开关、温度和速度。 |
| `acepro_printer_macros.cfg` | 开印、暂停、恢复、冲刷及 `LOAD_FILAMENT`、`UNLOAD_FILAMENT`、`PARK_FOR_CANCEL`。 |
| `acepro_servo.cfg`、`cut_calibrate.cfg` | 可选舵机与切刀校准。 |
| `acepro-install.conf` | 安装答案，供更新复用。 |

### 4.1 设备数量与语言

在已有 `[ace]` 中设置，不要重复创建配置节。示例使用两台设备。

```ini
[ace]
ace_count: 2
language: zh-CN
```

默认工具号依次为 T0–T3、T4–T7、T8–T11。`feed_speed: 60,1:45` 表示默认 60，编号 1 的设备使用 45。要同步调整宏和驱动语言，请使用带 `--lang` 的更新命令。

### 4.2 传感器

在 `acepro.cfg` 中按实际接线填写 `switch_pin`，再核对 `filament_runout_sensor_name_nozzle` 与 `filament_runout_sensor_name_rdm` 对应的对象名。工具头传感器必需，RDM 和 `ace_encoder` 仅在安装相应硬件时启用。可用 `ACE_DEBUG_SENSORS` 检查状态。

| 检测点 | `acepro.cfg` 中的配置节 | 对应设置 |
| --- | --- | --- |
| 工具头 | `[filament_switch_sensor filament_runout_nozzle]` | `filament_runout_sensor_name_nozzle: filament_runout_nozzle`，默认断料暂停 |
| 分料器 | `[filament_switch_sensor filament_runout_rdm]` | `filament_runout_sensor_name_rdm: filament_runout_rdm`，默认不直接触发暂停 |
| 编码器 | `[filament_motion_sensor ace_encoder]` | 核对 `detection_length`，宏 `SFS_ENABLE_ACE_ENCODER` 和 `SFS_DISABLE_ACE_ENCODER` 分别启用和停用检测 |

### 4.3 测量位置

**新装预设位置处于锁定状态。** 在 Fluidd 控制台运行 `ACE_SETUP_CUTTER` 或 `ACE_SETUP_BUCKET`。向导必要时会归位 X/Y。确认可安全移动后手动点动，每个点用 `ACE_SETUP_SAVE POINT=<名称>` 保存。首次保存保留 `acepro_macros.cfg.before-setup`。

| 部位 | 要核对的参数或点位 |
| --- | --- |
| 切刀 | `cut_block`、`cut_engage`、`cut_full`，见第 9 节 |
| 料桶与抖料 | `poop`、`osc_start`、`osc_stop` |
| 擦嘴 | `wipe_start`、`wipe_length`、`wipe_pattern`、`wipe_zigzag_amp` |
| 温度 | `load_temp`、`unload_min_temp`、`unload_heat_temp`、`startup_cool_temp`、`purge_fallback_temp` |
| 抬升 | `min_zhop`、`zhop_lift`、`allow_unhomed_zhop` |
| 舵机 | `servo_deploy_angle`、`servo_retract_angle`、`servo_min_z` |

核实 `servo_enable`、`cutter_enable`、`poop_enable` 后再执行 `ACE_SETUP_CONFIRM`。手动编辑时，全部位置确认后才可设置 `variable_positions_confirmed: True`。未配置料桶时废料会落到喷嘴下方。固定刷可使用擦嘴动作，独立宏参见[可选示例](examples/servo_wiper.cfg)。

### 4.4 温度

安装器按 `ace_count` 启用温度传感器。每台 ACE 有独立读数。配置中的传感器名从 1 开始，实例号从 0 开始。

| 设备 | 配置节 | 实例参数 |
| --- | --- | --- |
| 第 1 台 | `[temperature_sensor acepro_temp_1]` | `ace_instance: 0` |
| 第 2 台 | `[temperature_sensor acepro_temp_2]` | `ace_instance: 1` |
| 第 3 台 | `[temperature_sensor acepro_temp_3]` | `ace_instance: 2` |

**从旧版升级前请先备份。** v1.1.2 即使选择多台也可能保留第 2、3 台的默认注释。首次更新会按台数恢复与默认模板完全相同的注释段。若曾手动关闭且内容与原模板完全相同，安装器无法区分两者。请在重启前检查 `acepro_setting.cfg`，按需保持该段关闭。

已删除的段不会自动补回。更新时保留自定义阈值、额外参数和手动关闭的段。减少台数时，安装器会注释多余的活动段。再增加台数时只恢复由安装器关闭且内容未改的段。直接使用源码模板时请手动核对台数和注释。用 `ACE_SELFTEST` 检查连接、温度、传感器、位置确认与开关状态。

<a id="5-slicer-setup-orcaslicer"></a>

## 5. 🧩 OrcaSlicer 设置

### 5.1 机器启动代码

先备份机器预设。在多材料设置中开启单挤出机多材料模式，耗材数与所用料位数一致。在连接设置中填写 Moonraker 主机。将启动入口换成 `MY_START_PRINT`，由它载入首个工具并转交原有的 `START_PRINT`。以安装器给出的机器启动代码为准。

```gcode
M140 S0
M104 S0
MY_START_PRINT TOOL={initial_tool} BED_TEMP=[bed_temperature_initial_layer_single] EXTRUDER_TEMP=[nozzle_temperature_initial_layer]
SET_PRINT_STATS_INFO TOTAL_LAYER=[total_layer_count]
```

结束代码沿用 `PRINT_END`。

### 5.2 换层代码

换层后可报告进度。保留切片器变量和指令。若显示屏不支持中文，保留示例的 ASCII 显示格式。

```gcode
;AFTER_LAYER_CHANGE
SET_PRINT_STATS_INFO CURRENT_LAYER={layer_num + 1}
M117 Layer {layer_num+1}/[total_layer_count] : {filament_settings_id[0]}
```

<a id="53-ace-spool-mapper-plugin"></a>

### 5.3 料卷与工具头插件

OrcaSlicer 2.5+ 使用 [Spool and Toolhead Mapper](orca_plugin/INSTALL.zh-CN.md)。只看面板时启用 **Spools and Toolheads** 即可。需要修改导出文件时，另启用 **Spool and Toolhead Map**，在工艺预设中加入该步骤并勾选写入。检查导出文件确认映射。需要转换冲刷体积时，避免同时运行[独立转换脚本](slicer/orca_flush_to_purgelength.py)和插件的冲刷步骤。

<a id="6-choose-spools-at-print-start"></a>

## 6. 🎨 开印前选料

![料卷映射流程](docs/img/spool-mapping-flow.zh-CN.svg)

切片时选定的逻辑工具号可在开印前映射到实际料位。示例把 T0 指向 T3，把 T2 指向 T0。

```gcode
ACE_SET_TOOL_MAP MAP=0:3,2:0 FILE="demo.gcode"
ACE_GET_TOOL_MAP
```

- Fluidd 对同一文件的选择优先于带 `KEEP_EXISTING=1` 的切片映射。`ACE_CLEAR_TOOL_MAP` 清除映射。
- 只有 `T<n>` 使用映射。`ACE_CHANGE_TOOL` 直接选择物理料位。指定文件时只在匹配任务打印或暂停期间生效，结束后清除。
- 自动续料接替后，指向原料位的工具会转向新料位。`ACE_SET_SLOT` 可保存 `FILAMENT_SETTINGS_ID`，供耗材同步使用。

<a id="7-fluidd-ace-panel"></a>

## 7. 🖥️ Fluidd 面板

![Fluidd 中文料位卡片（模拟数据）](docs/img/fluidd-ace-card-zh-CN.png)

在仪表盘的布局编辑器中添加 ACE Pro 卡片。卡片、紧凑条、料架和表格四种布局展示料位和换料进度。单击料位可编辑材料、颜色和温度，设置进退料、烘干及续料顺序。侧栏 ACE Pro 页面提供连接健康、计数器和校准入口。详见[面板与构建](fluidd/README.zh-CN.md)。

<a id="choose-ace-spools-window"></a>

开印或重新打印时，确认每种耗材的实际来源。查看材料不符、色差、空料位和重复使用警告，可拖动交换、保存映射、先烘干或选择按切片结果打印。

![开印前检查料卷与色差警告](docs/img/fluidd-choose-spools-changed-zh-CN.png)

<a id="8-klipperscreen-panel"></a>

## 8. 📱 KlipperScreen

安装器可添加触屏入口。面板跟随 KlipperScreen 的语言，手动复制时保留同目录的 [中文资源](KlipperScreen/acepro_zh_cn.json)，确认系统已提供中文字体。手动配置时，在 `KlipperScreen.conf` 自动生成部分之前加入菜单。

```ini
[menu __main acepro]
name: ACE Pro
icon: settings
panel: acepro

[menu __print acepro]
name: ACE Pro
icon: settings
panel: acepro
```

在设备空闲时重启 KlipperScreen，检查料位、温度、RFID、进退料、烘干与续料。1024×600 可使用 `font_size = small`。[实验界面](KlipperScreen/REDESIGN.zh-CN.md)需要单独选择。

<a id="9-calibrate-the-filament-cutter"></a>

## 9. 📏 切刀校准

![切刀位置](docs/img/cutter-positions.zh-CN.svg)

行程过大可能导致皮带跳齿。确认机构与运动方向后，在 `printer.cfg` 包含 `cut_calibrate.cfg` 并重启。`CUT_CAL_START` 会归位 X/Y 并移动到切刀接触位置。用 `CUT_CAL_STEP` 逐步靠近，可用 `STEP=0.2` 细调。记录开始接触和完全压下的位置，用 `CUT_CAL_END` 退回。`cut_full_x` 只设到刚好完全压下的位置，切勿继续推进。确认后再测试 `CUT_TIP`。切料前回抽量、重复次数和停留时间由 `pre_cut_retract_length`、`cut_repetitions`、`cut_pause_ms` 控制。

<a id="10-everyday-use-and-commands"></a>

## 10. ⌨️ 日常命令

| 任务 | 命令 |
| --- | --- |
| 只读检查 | `ACE_SELFTEST`、`ACE_GET_STATUS`、`ACE_QUERY_SLOTS`、`ACE_DEBUG_SENSORS` |
| 检查所需工具 | `ACE_CHECK_TOOL TOOL=<n>`、`ACE_CHECK_PRINT_TOOLS` |
| 换料 | `T0` 等逻辑工具，或 `ACE_CHANGE_TOOL TOOL=<n>`，`-1` 表示退料 |
| 引导进退料 | `ACE_SMART_LOAD`、`ACE_SMART_UNLOAD`、`ACE_FULL_UNLOAD` |
| 指定料位送丝或回抽 | `ACE_FEED T=<n> LENGTH=<mm>`、`ACE_RETRACT` |
| 烘干 | `ACE_START_DRYING`、`ACE_STOP_DRYING` |
| 连接 | `ACE_GET_CONNECTION_STATUS`、`ACE_RECONNECT`、`ACE_REDETECT` |
| 缠料检测 | `ACE_TANGLE_DETECTION ENABLE=1` 开启，`0` 关闭 |
| 计数器 | `ACE_RESET_STATS`，可指定 `WHAT=cuts`、`tool_changes` 或 `purge_mm` |
| 机械动作 | `CUT_TIP`、`FLUSH_POOP` 和 `SERVO_TEST` 会操作对应机构，仅在已安装并校准后使用 |

开印时若目标耗材已在喷嘴处，`MY_START_PRINT` 跳过重复进料。关闭 ACE 后直接转到 `START_PRINT`。`PAUSE` 停放工具头并启动喷嘴超时计时。断料时按提示处理，`RESUME` 恢复正确料位，必要时使用 `CANCEL_PRINT`。另见[命令示例](docs/example_cmds.zh-CN.txt)。

<a id="11-endless-spool"></a>

## 11. 🔄 自动续料

可在面板或控制台用 `ACE_ENABLE_ENDLESS_SPOOL`、`ACE_DISABLE_ENDLESS_SPOOL` 切换。`ACE_SET_ENDLESS_SPOOL_MODE MODE=exact` 按材料和颜色匹配，`material` 只匹配材料，`next` 选下一个就绪料位。未知材料不能互相匹配，请先用 `ACE_SET_SLOT` 标注。

`ACE_SET_ENDLESS_CHAIN TOOL=0 NEXT=4,5` 指定先用 T4，再用 T5。候选均未就绪时才按匹配模式选择。`ACE_GET_ENDLESS_CHAIN` 查询，`ACE_CLEAR_ENDLESS_CHAIN TOOL=0` 清除指定顺序。

启用 Spoolman 时核对 `[include spoolman_logic.cfg]`、Moonraker 和 `[save_variables]`。手工绑定 `SPOOLMAN_MANUAL_SLOT SLOT=<编号> ID=<料卷编号>` 优先，其次读取 RFID 或 SKU。`MAP_SKU` 建立对应关系，`UNMAP_SKU` 解除。找不到匹配时清除活动料卷。

<a id="12-connection-supervision"></a>

## 12. 📡 连接监控

默认启用。检查各设备的串口状态与重连历史，按[连接监控说明](docs/CONNECTION_SUPERVISION.zh-CN.md)排查。出现暂停提示时先确认供电、通信、耗材位置及当前任务状态。关闭弹窗不会恢复打印。

<a id="13-update-and-undo"></a>

## 13. 🧰 更新与恢复

<a id="update-from-github"></a>

先保存本地改动和设备配置，核对来源、分支和[变更记录](docs/CHANGELOG.zh-CN.md)。跟踪分支可在确认变更后快进更新，固定标签需显式选择新标签。仅做源码维护时见[上游同步](docs/MAINTENANCE.zh-CN.md#核对与同步上游)。

| 参数 | 用途 |
| --- | --- |
| `--check`、`--dry-run` | 检查已有配置或预览变更 |
| `--update` | 更新驱动和宏，保留支持迁移的设置。手改宏逻辑请单独比对 |
| `--update --auto` | 自动更新，不提问、不自行重启，由 Moonraker 处理后续重启 |
| `--doctor` | 解释问题并在获准后修复 |
| `--repair` | 修复链接和包含行 |
| `--undo` | 恢复最近一次安装器备份 |
| `--uninstall` | 备份并卸载安装器管理的内容 |
| `--support-bundle` | 收集排障材料。分享前人工复查敏感信息 |

运行 `./installer.sh --update --lang en` 可切换到英语。升级后重新检查工具号、坐标、宏和面板版本。

### 旧值、备份和修复

首次安装若发现已有配置、安装器备份或旧卸载目录，先比较与默认值的差异，再选取要继承的位置和速度，也可不导入。更新会保留受支持的参数，手改宏代码需自行合并。先运行 `./installer.sh --doctor --dry-run` 检查包含关系、驱动链接、自动保存区、虚拟引脚和重名宏。确认原因后再选择修复。要恢复指定备份时用 `./installer.sh --undo <备份目录>`。

### 手动更新需要保留的行为

- 如果只手动合并部分宏，检查 `CUT_TIP` 是否在 `RESTORE_GCODE_STATE NAME=cut_tip_state` 前调用 `ACE_COUNT_CUT`。缺少这行时，Fluidd 切料次数不会更新。
- `[ace]` 中 `feed_assist_off_when_idle` 和 `stop_ace_on_shutdown` 默认开启，分别管理空闲时的辅助送丝和关机时的停止操作。旧配置若需沿用原来的空闲行为，应先核实是否确实需要 `feed_assist_off_when_idle: False`。
- 安装器以外的工具支持 `--lang en` 和 `--lang zh-CN`。运行 `python3 -I tools/validate_config.py --help` 查看只读检查用法。配置编辑器 [ace_cfg_tool.py](tools/ace_cfg_tool.py) 和串口诊断工具 [ace_console.py](tools/ace_console.py) 各有独立帮助。后者会连接指定串口，不要与驱动同时占用。

### Fluidd 分类与软件更新

安装器将尚未分类的 ACE 宏加入 `ACEPRO MACRO`。已有的自定义分类会保留。分类存于 Moonraker 数据库，服务不可用时跳过。卸载会移除这个分类，撤销可恢复之前的设置。

只有可跟踪分支的克隆才能通过 Git 拉取更新。核对 `moonraker.conf` 的 `[update_manager acepro]` 来源后再使用软件更新。Simple AF 可能重写此文件。更新钩子执行无人值守安装，日志在 `~/printer_data/logs/acepro-update.log`。更新 Fluidd 本身可能覆盖定制面板，重新安装本仓库的面板会使前端回到 1.37.7。使用源码归档时先取得新包，保留旧目录和备份，在新目录运行更新并核对链接。

<a id="14-troubleshooting"></a>

## 14. 🩺 常见问题

| 症状 | 检查方法 |
| --- | --- |
| 找不到 ACE 或频繁掉线 | 检查供电、USB 数据线、`ls /dev/serial/by-id/` 和驱动状态。重连后偶发 `UNSOLICITED` 可能是旧回复。 |
| 引脚无效或虚拟引脚无法加载 | 核对 MCU 前缀、反相标记及包含顺序。 |
| 提示位置未确认或切刀处跳齿 | 停止动作并复核第 4、9 节，勿直接解除位置锁。 |
| 暂停行为异常 | 用 `--check` 查找宏重名与载入顺序。Simple AF 使用自己的钩子。 |
| 走料路径堵塞或回卷松散 | 先检查传感器与路径，核对 `retract_speed`。不要反复强制进料。 |
| 面板缺失或版本过旧 | 核对部署目录和校验值，强制刷新浏览器。Orca 需核对插件文件名、版本及启用状态。 |
| Pi 5 加 USB HAT 后多个设备同时失联 | 检查内核与 xHCI 相关日志。上游报告见[英文排障](docs/README.en.md#14-troubleshooting)。先用 `tools/pin-pi5-kernel.sh --check` 查看，勿盲目更换内核。 |

<a id="15-cfs-purge-chute-variant-k1-max-untested"></a>

## 15. 🧪 CFS 排料槽变体

[可选变体](variants/cfs-chute/README.zh-CN.md)面向带原厂 CFS 排料槽的 K1 Max，不由安装器自动部署。上游标明未实机验证。请勿混用主配置和变体。

<a id="16-repository-layout"></a>

## 16. 🗂️ 源码与维护

[驱动架构](docs/ARCHITECTURE.zh-CN.md) · [通信协议](docs/PROTOCOL.zh-CN.md) · [维护指南](docs/MAINTENANCE.zh-CN.md) · [翻译清单](docs/LOCALIZATION.md)

[项目蓝图](docs/BLUEPRINT.md) · [需求](docs/PRD.md) · [路线图](docs/ROADMAP.md) · [M1 计划](docs/milestones/M1_PLAN.md) · [进度](TODO.md)

驱动在 [extras/ace](extras/ace/)，配置和宏在 [config](config/)，安装配置在 [profiles](profiles/)，辅助工具在 [tools](tools/)，离线回归在 [tests](tests/)。

<a id="17-credits-and-license"></a>

## 17. 📜 致谢与许可

配置由 **ducati1198** 整理与维护。感谢下列项目及其作者。保留[原始署名与许可说明](docs/README.en.md#17-credits-and-license)。

- [Kobra-S1/ACEPRO](https://github.com/Kobra-S1/ACEPRO)
- [szkrisz/ACEPROSV08](https://github.com/szkrisz/ACEPROSV08)
- [utkabobr/DuckACE](https://github.com/utkabobr/DuckACE)
- [agrloki/ValgACE](https://github.com/agrloki/ValgACE)
- [swilsonnc/ACEPROK1Max](https://github.com/swilsonnc/ACEPROK1Max) (CFS 排料槽变体的参考实现)

本项目采用 GNU General Public License v3.0，详见 [LICENSE](LICENSE)。
