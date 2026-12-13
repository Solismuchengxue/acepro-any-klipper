# 双语维护与文本清单

## 语言与回退

简体中文用 `zh-CN`，英语用 `en`。新装默认中文，旧安装无记录时使用英文。已有选择随更新保留。译文缺失时显示英文原文，不向用户显示内部键名。翻译在显示边界完成，不能用本地化名称做状态判断。

## 术语

| 英文 | 简体中文 | 英文 | 简体中文 |
| --- | --- | --- | --- |
| Spool | 料卷 | Slot | 料位 |
| Filament | 耗材 | Toolhead | 工具头 |
| Tool Change | 换料 | Endless Spool | 自动续料 |
| Load / Unload | 进料 / 退料 | Feed / Retract | 送丝 / 回抽 |
| Spool Mapping | 料卷映射 | Purge | 冲刷 |
| Wipe | 擦嘴 | Cutter | 切刀 |
| Dryer | 烘干 | Runout | 断料 |
| Tangle | 缠料 | As sliced | 按切片结果 |
| Splitter | 汇流器（分料器） | Feed assist | 辅助送丝 |

## 文本归属与检查入口

| 来源 | 覆盖与检查 |
| --- | --- |
| [中文首页](../README.md)、[英文首页](README.en.md)、组件说明和[命令示例](example_cmds.zh-CN.txt) | 首页、操作、协议、架构、更新、故障和图表。校对两种语言的链接、图片、单位和命令。 |
| installer.sh、tools、slicer | 选择、提示、帮助、错误和恢复说明。核对返回码、非交互输出和旧安装兼容。 |
| config、profiles、variants、examples | 注释、描述、提示框和按钮文字。比较节名、Jinja 表达式、按钮动作与参数。 |
| extras | 驱动反馈、错误与命令帮助。检查占位符、异常、缺词回退与控制指令。 |
| fluidd | 仪表盘、料位、选料、健康、烘干与校准。检查补丁顺序、重建包和宿主语言。 |
| orca_plugin | 单文件插件中的 HTML、动态状态、警告、配置和执行反馈。核对语言切换与导出结果。 |
| KlipperScreen | 默认及实验面板，检查动态状态、窄屏和对话框。 |

## 生成中文配置和切换语言

新装时运行 `./installer.sh --lang zh-CN`。用 `./installer.sh --update --lang en` 切换成英文。安装器保存 `LANGUAGE`，并同步驱动的 `[ace]` 下的 `language`。只需阅读模板时可从仓库根目录执行下列命令，在新目录中生成带中文说明的配置。输出目录已有同名文件时工具拒绝覆盖。

```bash
python3 -I tools/localize_config.py --lang zh-CN --output-dir tmp/cfg-zh \
  config/*.cfg examples/*.cfg profiles/saf/*.cfg variants/cfs-chute/*.cfg
```

位置、引脚与设备数量仍需按实际机器核实。主配置和可选变体分别使用，切勿将整个预览目录一并加载。源模板用英文。注释和宏提示分别使用 [comments](../tools/config_comments.zh-CN.json) 与 [messages](../tools/config_messages.zh-CN.json)，只匹配已知模板，自定义内容需用户自行核对。独立 Python 工具可用 `--lang en --help` 查看英文帮助。[命令行帮助](../tools/cli_i18n.py)为配置生成、检查和诊断工具提供中文标题和参数错误说明。保留原始参数诊断和 `ERROR:`、`warning:`、`note:` 前缀，安装器按这些前缀判断检查结果。主机显示的 `Mock ACE Pro` 为模拟打印机名，材料名称、接口名称和参数原样显示。

[虚拟引脚](../extras/virtual_pins.py)可能在 ACE 驱动之前注册，[温度扩展](../extras/temperature_ace.py)也可独立加载，因此直接读取同一份 `[ace]` 语言设置。没有该节时保留英文。

驱动在 [zh_cn.py](../extras/ace/zh_cn.py) 中维护消息模板。Fluidd 按[构建说明](../fluidd/README.zh-CN.md)应用两份补丁。KlipperScreen 读取[面板词典](../KlipperScreen/acepro_zh_cn.json)。[Orca 插件](../orca_plugin/INSTALL.zh-CN.md)的面板和切片步骤各自保存语言，均可选择 `en`。面板切换语言后关闭再打开。最近的映射和冲刷摘要跟随面板语言，切片回执跟随步骤语言。G-code 内的诊断注释保留英文。

## 同步上游

对照[维护指南](MAINTENANCE.zh-CN.md)检查新增文本及新的组件。保留 G-code、宏、机器字段、状态枚举、路径、品牌、材料代号、内部注释、原始调试日志、第三方错误和 GPL 原文。标识符同时出现在界面时提供中文解释。不得更改插值字段、数字、单位或警告等级。使用模拟数据重新核对中英文以及空值、异常和长文本。
