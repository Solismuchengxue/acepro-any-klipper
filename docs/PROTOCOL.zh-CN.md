[English](PROTOCOL.md) · [简体中文首页](../README.md)

# Anycubic ACE Pro 通信协议

本文整理第一代 ACE Pro 的逆向观察。**上游将 RPC 描述标为未经验证，字段、长度限制和示例均可能随固件变化。** 第二代使用不同的[协议实现](../extras/ace/protocol_ace2.py)，不要套用本页帧结构。对照[一代实现](../extras/ace/protocol_ace1.py)和[串口管理](../extras/ace/serial_manager.py)阅读。

## 传输与帧

USB CDC 传输没有流控或独立的数据完整性保证。收发可能共用环形缓冲区，连续快速发送可能丢失应答。发送请求到读取应答期间应串行化访问，后台每秒保活的线程也要参与同一调度。短时间内约 1024 字节是经验观察值，不能当作保证。上游曾观察到声明超长帧后设备无响应，继续补齐数据也无法恢复。

| 顺序 | 内容 | 长度与编码 |
| --- | --- | --- |
| 1 | 帧头 | `FF AA`，2 字节 |
| 2 | JSON 载荷字节数 | 2 字节，小端 |
| 3 | JSON | 依长度字段读取 |
| 4 | JSON 的 CRC-16/MCRF4XX | 2 字节，小端 |
| 5 | 帧尾 | `FE`，1 字节 |

上游观察到 CRC 和帧尾之间的额外字节可能被忽略，发送时不要添加。约 3 秒未发送完整帧时设备可能断开再重连，观察到的行为与长度和校验是否有效无关。不要假设重连能清空半帧，帧可能跨连接。帧头损坏通常导致该帧被忽略，若其余内容也出现 `FF AA`，接收方可能误读为新帧并长时间等待。原记录提出过重新生成载荷以避开 CRC 字节恰为 `FF AA`，效果未经验证。

## RPC 字段和方法

请求包含编号 `id` 和方法字符串 `method`。参数字典 `params` 为空时省略。响应以 `id` 对应请求，`result` 为方法相关的返回字典，`code` 为状态码，`msg` 为原始消息。下表列的是观察样例，数字保留设备原值，未注明的单位不作推断。除表中另注外，示例响应为 `code=0`、`msg="success"`，无额外返回值。

| 方法 | 请求参数 | 作用及返回 |
| --- | --- | --- |
| `enable_rfid` / `disable_rfid` | 无 | 开启或关闭 RFID |
| `get_info` | 无 | 例为 `id=0`、`slots=4`、`model="Anycubic Color Engine Pro"`、`firmware="V1.3.82"`、`boot_firmware="V1.0.1"` |
| `get_filament_info` | `index` | 查询指定料位的耗材，见下文 |
| `get_status` | 无 | 查询设备、烘干和料位状态 |
| `drying` | `temp`（°C）、`fan_speed=7000`（RPM）、`duration=240`（分钟） | 启动烘干，`msg="drying"` |
| `drying_stop` | 无 | 停止烘干 |
| `unwind_filament` | `index`、`length`（300 或 70）、`speed`（10 或 15）、`mode`（0 普通，1 增强） | 回抽 |
| `update_unwinding_speed` | `index`、`speed=15` | 更新回抽速度 |
| `stop_unwind_filament` | `index` | 停止回抽 |
| `feed_filament` | `index`、`length=2000`、`speed=25` | 送丝 |
| `update_feeding_speed` | `index`、`speed=25` | 更新送丝速度 |
| `stop_feed_filament` | `index` | 停止送丝 |
| `start_feed_assist` | `index` | 开始辅助送丝 |
| `stop_feed_assist` | `index` | 停止辅助送丝，`msg=""` |

## 耗材信息

`index` 是料位编号。`sku` 为商品编码（如 `AHHSBK-103`），`brand` 为品牌缩写（如 `AC`），`type` 为材料名（如 PLA、PLA+、PLA High Speed、TPU、ABS、PETG）。`color` 为旧版 RGB 三元组，`colors` 为 RGBA 数组，各分量均为 0–255。`icon_type=0` 的含义未知。`diameter` 的示例是 1.75 mm。`total=330` 和 `current=0` 分别表示总量和当前用量，单位未确认。

| rfid | 驱动常量 | 含义 |
| --- | --- | --- |
| 0 | `RFID_STATE_NO_INFO` | 无信息或未检出标签 |
| 1 | `RFID_STATE_FAILED` | 标签识别失败 |
| 2 | `RFID_STATE_IDENTIFIED` | 已取得有效数据 |
| 3 | `RFID_STATE_IDENTIFYING` | 正在识别 |

`extruder_temp` 和 `hotbed_temp` 均以整数摄氏度表示 `min`、`max`。上游描述的 RFID 温度选择使用内置材料表，例如 PLA 200°C、PLA High Speed 215°C 和 ABS 240°C。这些值用于解释驱动行为，不能据此推断某个料卷的推荐温度。

## 状态

- 主状态 `status` 可见 `ready`、`busy`。动作 `action` 可见 `feeding`（送丝）、`unwinding`（回抽）、`shifting`（切换齿轮）。`temp` 为烘干温度（°C），`enable_rfid` 示例为 1，`fan_speed` 单位 RPM，`feed_assist_count` 示例为 0，`cont_assist_time` 为连续辅助送丝时间（毫秒）。
- `dryer_status` 中，`status` 为 `stop` 或 `drying`，示例目标温度 `target_temp=60`，总时长 `duration=300`、剩余 `remain_time=50`，时间单位为分钟。
- `slots` 是料位字典数组。每项包含 `index`、`status`（如 `ready`）、`sku`、`brand`、`type`、`color` 和 `rfid`。RGB 范围与 RFID 状态码同上。保留原枚举便于与驱动和原始响应比对。
