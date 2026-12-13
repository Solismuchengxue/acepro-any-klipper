[English](ARCHITECTURE.md) · [简体中文首页](../README.md)

# ACE Pro 驱动架构

本文面向维护和排障，按 v1.1.2 的实现组织。上游英文版另有历史类接口和伪代码。旧文的 `ace.cfg` 指代的功能现在分布在 [acepro.cfg](../config/acepro.cfg)、[acepro_macros.cfg](../config/acepro_macros.cfg) 和 [acepro_setting.cfg](../config/acepro_setting.cfg)。先读[配置说明](../README.md#4-configure-your-printer)，再按下列路径跟踪数据。

## 一次请求如何到达设备

1. 切片文件中的 `Tn`、面板操作或控制台命令进入 Klipper。宏负责与具体机型相关的运动和提示，驱动解析目标实例和料位。
2. [加载入口](../extras/ace/__init__.py)读取 `[ace]`，设置显示语言并初始化 [AceManager](../extras/ace/manager.py)。它注册命令、传感器和状态入口，维护当前工具及跨设备操作。根级 [ace](../ace/__init__.py) 仅用于兼容导入。
3. 每台设备由一个 [AceInstance](../extras/ace/instance.py) 管理。实例跟踪本机料位、库存、温度、辅助送丝状态和请求。每台有 4 个料位，工具号等于 `实例号 × 4 + 本地料位`。两台设备时，T6 对应第二台的料位 2，编号均从 0 开始。
4. [协议层](../extras/ace/protocol.py)处理代际差异。一代使用 [JSON 帧](PROTOCOL.zh-CN.md)，二代另有[协议适配](../extras/ace/protocol_ace2.py)与[总线实现](../extras/ace/ace2_bus.py)。[串口管理器](../extras/ace/serial_manager.py)处理收发、应答关联和重连。超时、重复应答、未匹配消息必须分开统计。
5. 返回值更新运行状态。Klipper 和 Moonraker 向前端提供状态，前端根据机器字段绘制界面。不要用本地化后的显示名称回写协议或比较枚举值。

## 配置与命令

[config.py](../extras/ace/config.py) 管理共享常量、配置解析、工具解析和库存字段。支持逐台覆盖的参数可写为 `60,1:45`，表示默认 60、实例 1 使用 45。距离一般为 mm，送丝速度与宏中 G-code 的进给率可能分别使用 mm/s 和 mm/min。核对每个字段的单位。

[commands.py](../extras/ace/commands.py) 与管理器共同提供命令。支持显式目标的命令可指定 `INSTANCE` 和 `INDEX`，也可按命令使用 `T` 或 `TOOL`。省略目标的语义因命令而异，可能作用于当前工具、默认实例或全部设备。查阅[命令示例](example_cmds.zh-CN.txt)和实际注册逻辑。

## 工具映射与换料

开印选料或切片插件通过 `ACE_SET_TOOL_MAP` 提交映射。[映射模块](../extras/ace/tool_map.py) 将文件和映射保存为 `ace_tool_map`。仅在打印或暂停且文件匹配时，切片中的逻辑 `Tn` 才按映射查找实物。`KEEP_EXISTING=1` 用于保留已有选择，显式选择按切片结果时也要避免被第二个来源覆盖。手动 `ACE_CHANGE_TOOL` 使用物理目标。自动续料发生后还要检查接替关系。

![逻辑工具与实际料位的对应关系](img/spool-mapping-flow.zh-CN.svg)

- **准备**。确定目标、检查是否已进料及传感器状态。需要运动时，由对应宏保存状态并处理归零、抬高 Z 和温度。不得把特定机型的切刀坐标直接移植到其他机型。
- **退出旧料**。按机型和配置切料、回抽，检查工具头和路径传感器。智能退料与完全退料的终点不同。仅在路径已清空后进入下一段。
- **送入新料**。目标实例从停放位置送丝，经传感器确认后慢速推到喷嘴。按设定限制最大送丝距离及重试次数。位置记录需与传感器共同判断。
- **冲刷与恢复**。执行所需冲刷、擦嘴并恢复温度与位置。`purge_override_pending` 是单次覆盖，不能遗留给下一次换料。异常路径保留暂停和用户确认逻辑。
- **结束打印**。根据所选宏执行回抽和停放，清理当前打印使用的映射与临时状态，并保存待写数据。更换宏时同时检查暂停、恢复、取消和结束入口。

## 断料和连接异常

[断料监控](../extras/ace/runout_monitor.py)结合当前供料工具判断断料。启用[自动续料](../extras/ace/endless_spool.py)时，根据优先顺序寻找就绪料位。`exact` 要求材料及颜色匹配，`material` 仅匹配材料，`next` 按顺序选择。无可用料时进入人工处理。恢复前核对实际耗材位置，避免重复进料。

通信异常另走[连接监控](CONNECTION_SUPERVISION.zh-CN.md)。180 秒内重连达到 4 次是当前不稳定判据之一，旧文的 6 次示例不适用于此基线。暂停队列与当前打印状态分开维护，迟到的回调不能重新暂停已取消的任务。

## 状态、库存和持久化

| 所在位置 | 维护内容 | 排查要点 |
| --- | --- | --- |
| 管理器 | 当前工具、耗材位置、换料阶段、暂停与续料状态 | 状态可能处于换料中间步骤，先检查是否忙碌 |
| 实例 | 本机串口、设备状态、各料位库存、RFID 与烘干 | 区分无标签、读取失败、识别中和识别成功 |
| `[save_variables]` | 当前工具、位置、各实例库存、映射和计数等跨重启数据 | 不要在多处重复定义；断电时未刷盘值可能丢失 |
| Moonraker | 供切片器使用的料位快照 | 与设备即时状态和本地持久化文件分别核对 |

[PersistentState](../extras/ace/persistent_state.py) 从 Klipper 的变量表取最新值。`set` 更新内存并标记待写，`set_and_save` 按 `persistence_mode` 选择写回时机。默认 `deferred` 在适当时机批量保存，`immediate` 对要求保存的更新立即写盘。`flush` 处理积压数据。不要为翻译显示文本增加同步磁盘写入。

料位从有料变为空时，区分设备状态、保留的材料资料和对外可用性。同步空料位时必须清掉对外显示的材料和颜色，否则切片器会继续使用过期信息。RFID 状态定义见[协议](PROTOCOL.zh-CN.md)。

## Moonraker 与切片器

[lane_data 同步模块](../extras/ace/moonraker_lane_sync.py) 将每个本地料位转换为全局索引 `i = instance.tool_offset + local_slot`。数据库键为 `lane{i+1}`，记录中的 `lane` 为从 0 开始的字符串。第一台第一个料位因此对应 `lane1` 和 `"0"`。材料、`#RRGGBB` 颜色以及可选的喷嘴温度、热床温度、供应商、SKU 和料卷编号供切片器读取。数字 SKU 可用于生成数字 `spool_id`。空料位使用同一键，材料与颜色置空。

遇到未知材料时，按当前配置选择保留、置空或映射。核对 `[ace]` 中的同步选项、数据库中的 `lane_data` 和切片器刷新结果。切片器有数据显示只说明同步可用，是否写入 G-code 另见[插件说明](../orca_plugin/INSTALL.zh-CN.md)。

## 调试顺序

先用 `ACE_GET_STATUS` 获取机器可读快照，再用 `VERBOSE=1` 阅读详情。`ACE_DEBUG_STATE` 查工具与位置，`ACE_DEBUG_SENSORS` 查路径，`ACE_SHOW_INSTANCE_CONFIG` 查逐台解析结果。与[离线测试](MAINTENANCE.zh-CN.md#环境与离线验证)对照时保留原始状态名和错误，去除主机地址与私有信息。语言资源及检查方法见[双语维护](LOCALIZATION.md)。
