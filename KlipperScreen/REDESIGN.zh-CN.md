[English](REDESIGN.md) · [简体中文首页](../README.md)

# KlipperScreen 实验面板

[实验版](acepro_redesign.py)复用同目录的[默认面板](acepro.py)，安装器默认使用后者。两版跟随 KlipperScreen 的语言；简体中文使用 [acepro_zh_cn.json](acepro_zh_cn.json)，找不到译文时保留英文。手工复制时把资源与两个 Python 文件放在一起。使用符号链接时保留原目录，确保系统有简体中文字体。实验版包含耗材路径、料位测试、换料进度、选色、烘干、传感器和计数器、切刀寿命、开印检查、自动续料顺序、速度、位置修正、ACE 2 固件更新及库存重置等入口。

上游报告在 7 英寸 600×1024 竖屏上试用过原版。双语版在 KlipperScreen 隔离宿主内验证了 480×320、480×800 和 800×480。显示方向跟随宿主窗口。设备端仍需安装提供简体中文字形的字体。

## 中文面板预览

下图来自 KlipperScreen 与 GTK 3，使用模拟打印机数据。前两张为 800×480 横屏，烘干页为 480×800 竖屏。

![默认面板上的料位、工具和烘干控制](../docs/img/klipperscreen-default.zh-CN.png)

![实验面板中的耗材路径和传感器](../docs/img/klipperscreen-redesign.zh-CN.png)

![烘干页中的预设、目标温度和时长](../docs/img/klipperscreen-dryer.zh-CN.png)

## 切换与恢复

以下沿用上游目录示例。先确认当前入口为预期符号链接，备份原入口。若目标为普通文件或目录，请停止并核实。仅在设备空闲时操作。

```bash
ln -sfn ~/acepro-any-klipper/KlipperScreen/acepro_redesign.py ~/KlipperScreen/panels/acepro.py
sudo systemctl restart KlipperScreen
```

恢复默认面板时，把第一行源文件改回 `~/acepro-any-klipper/KlipperScreen/acepro.py`，再重启 KlipperScreen。检查横竖屏、料位、确认和取消按钮是否完整。
