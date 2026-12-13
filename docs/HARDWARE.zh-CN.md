[English](HARDWARE.md) · [简体中文首页](../README.md)

# 硬件与接线

> 引脚图来自 [Kobra-S1/ACEPRO](https://github.com/Kobra-S1/ACEPRO) 和社区转接方案。上游未逐台测量，接入前必须用万用表核实。参阅[风险说明](../README.md#disclaimer-use-at-your-own-risk)。

## 1. 准备清单

- 1–3 台 Anycubic Color Engine Pro，每台配一条匹配的连接线。上游用两台一代设备测试。
- 运行 Klipper 的主机，USB 端口不足时考虑有源集线器。
- 靠近热端的工具头耗材传感器，负责检测断料及耗材到达。可选 RDM 分料器传感器用于确认路径和退料。引脚配置在 `acepro.cfg`。
- 建议使用切刀，料桶和舵机料篮可选。上游使用工具头推动的机械切刀及 EZMAX ES3004。

## 2. 识别代际

一代 ACE Pro 为原生 USB，在 Linux 中通常显示为 `/dev/ttyACM*`。ACE 2 Pro 使用 RS-485，不能套用下方 USB 接线。上游建议使用适用于 KS1/K3 的[原厂转换线](https://ca.anycubic.com/products/ace-2-pro-usb-to-rs485-signal-cable)，Kobra-X 或 KS1-Max 线缆不能直接替代。参阅[兼容说明](https://wiki.anycubic.com/en/fdm-3d-printer/ace-2-pro/compatibility-guide-for-other-models)。

驱动 `protocol: auto` 自动识别，`ace2` 强制使用二代协议。二代通过共享 RS-485 总线传输 protobuf，波特率 230400。该组合上游未实测，转换器名称也可能无法通过安装器的 USB 识别检查。

## 3. 一代 ACE Pro 转接方案

![线缆连接](img/connection-chain.zh-CN.svg)

**只连接 D+、D- 和 GND。切勿接入 VBUS（5 V）。** ACE 自带电源，额外供电可能损坏主机或设备。

方案 A 保留原装线，在打印机一端用 4 针插座转 USB-A，便于恢复。方案 B 使用 6 针插头直接接 ACE 背面，线缆更短。6 针方案的第三列留空。插座和插头正面互为镜像，按位置判断，不能依赖线色。

![连接器端面](img/connector-pinout.zh-CN.svg)

## 4. 插接前检查

断电，断开 ACE 和主机，用万用表核对下表。D+、D-、GND 任意两者之间都不应短路。

| ACE 信号 | USB-A 引脚 |
| --- | --- |
| D+ | 3 |
| D- | 2 |
| GND | 4 |
| NC | 1（VBUS）悬空，与 ACE 侧任一引脚都不导通 |

确认接线后再接入并供电。主机用 `ls /dev/serial/by-id/` 查看设备。Klipper 启动后用 `ACE_GET_STATUS` 核对。

## 5. 树莓派与配件

树莓派 5 上接入 Waveshare PCIe 转 USB HAT+ 时，若多个设备同时失联，请参考[排障说明](../README.md#14-troubleshooting)。另见[转接件](https://www.printables.com/model/1163780-anycubic-ace-pro-usb-a-adapter)和 [USB-C 后盖](https://www.printables.com/model/1227630-anycubic-acepro-back-cover-for-usb-c)。
