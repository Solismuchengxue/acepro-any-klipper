[English](INSTALL.md) · [简体中文首页](../README.md)

# OrcaSlicer 2.5+ 料卷与工具头映射

使用 [Spool and Toolhead Mapper 0.7.2](spool_toolhead_mapper.py)。ACE Pro 按料位选料，WonderMaker ZR Ultra-S 按工具头分配耗材。两者都未识别时不改写 G-code。

## 安装与语言

1. 在 OrcaSlicer 2.5.3 中，点击 **File** 右边的菜单图标，打开 **Plugins**。停用重复的旧插件。从 **Install plugin** 旁的下拉菜单选择 **Install local plugin**（安装本地插件），选中 `spool_toolhead_mapper.py`。不要给文件名添加空格、版本号或额外的点。
2. 设置当前打印机预设的主机地址。若面板没有取得地址，输入主机名并保存。只向已核实的打印主机授予网络访问。
3. 展开 **Spool and Toolhead Mapper**，在 **Activate** 列分别勾选需要的功能。打开 **Config**，依次选择使用的面板或切片步骤，将各自的 `language` 设为 `zh-CN`（默认）或 `en`，点击 **Save**。关闭重开面板或重启 Orca。下列英文名称与宿主预设一致。

| 用途 | 设置 | 如何检查 |
| --- | --- | --- |
| 只查看和选料 | 仅启用 **Spools and Toolheads**，不添加切片步骤 | 面板显示料位，本插件不改写导出文件 |
| 导出时写入 | 另启用 **Spool and Toolhead Map**。高级模式下在「工艺 → 其他 → 切片流水线插件」添加该步骤，每个工艺预设分别保存。勾选写入映射 | 检查实际导出的文件，预览可能早于后处理 |
| 临时关闭 | 取消「发送时将料位映射写入 G-code」 | 重新导出后不新增映射或冲刷指令 |

<img src="spool-toolhead-mapper.zh-CN.png" width="330" alt="双语插件中文面板，显示两种 PLA、映射开关和冲刷参数">

上图为插件 HTML 使用模拟数据的独立渲染，宿主样式可能不同。

## 选择料卷

「自动匹配」优先同材料、近似颜色并尽量避免重复。也可手动指定或按切片结果打印。切换预设会重新读取。耗材颜色或类型变化时旧选择失效。重复料位、色差过大或工具头为空时会警告。ACE 空料位不可选。

在同时具有 ACE 和 WonderMaker 传感器的设备上，自动模式优先显示工具头。需要 ACE 视图时将 `printer_kind` 设为 `ace`。`printer_url` 优先于面板保存地址和预设主机。`open_on_start` 可控制自动打开。面板约每 30 秒刷新，可手动刷新。

## 检查切片结果

```gcode
ACE_SET_TOOL_MAP MAP=1:4,3:1 FILE=benchy.gcode KEEP_EXISTING=1
```

T1 使用 T4，T3 使用 T1。ACE 只写变动项，WonderMaker 用 `WM_SET_TOOL_MAP` 写全四项。文件名不含目录。同文件在 Fluidd 已选定的映射优先。断线时可能使用同一主机的缓存，开印前核对实际耗材。没有可识别设备时保留原文件。

冲刷长度功能默认关闭，仅适用于 ACE。启用后检查倍率、速度、上下限和恢复长度，避免叠加其他转换脚本。`purge_multiplier` 应为 1.0，恢复值应与 `default_color_change_purge_length` 匹配。

## 故障排查

面板不出现时检查文件名、插件启用状态和启动选项。也可展开插件，点击 **Spools and Toolheads** 行的 ▶ 重新打开。

首次使用先打开面板并刷新。逐项核对宿主请求的地址、偏好文件和日志路径。遇到权限提示时，可在 **Plugins → Permissions** 查看已授予的权限。保存工艺后重新启动 Orca，再导出到新文件，检查文件开头的映射指令。若导出中断，请勿使用旧文件或未写完的文件。

未写映射时检查工艺预设、面板开关及文件是否已含映射。无法写入 `~/.spool_toolhead_mapper.json` 时选择仅在本次会话有效。`~/.spool_toolhead_mapper.log` 可用于排查，分享前移除私人信息。
