# ACE Pro for Klipper 中文维护指南

本 fork 从上游 **v1.1.2**（`de404a2`）开始维护。[中文首页](../README.md)面向本分支。[英文 README](README.en.md) 中的安装命令、机型与测试描述来自上游。只想查看源码或运行离线测试时，无需安装驱动、连接打印机或启动 Moonraker。

## 从哪里开始

| 要解决的问题 | 先看这里 |
| --- | --- |
| 哪些行为要保留，哪些还在讨论 | [项目蓝图](BLUEPRINT.md) · [需求与验收](PRD.md) · [路线图](ROADMAP.md) · [M1](milestones/M1_PLAN.md) · [双语维护](LOCALIZATION.md) · [当前进度](../TODO.md) |
| 驱动和宏怎样配合 | [架构](ARCHITECTURE.zh-CN.md) · [通信协议](PROTOCOL.zh-CN.md) · [连接监控](CONNECTION_SUPERVISION.zh-CN.md) |
| 硬件与配置有哪些前提 | [硬件说明](HARDWARE.zh-CN.md) · [配置说明](../README.md#4-configure-your-printer) · [配置示例](../config/) |
| 如何定位安装或更新问题 | [更新与撤销](../README.md#13-update-and-undo) · [中英文更新记录](CHANGELOG.zh-CN.md) · [故障排查](../README.md#14-troubleshooting) |
| 如何核对命令参数 | [中文示例](example_cmds.zh-CN.txt) · [英文示例](example_cmds.txt) · [当前命令](../extras/ace/commands.py) |
| 如何参与维护 | [执行规则](../AGENTS.md) · [上游署名](../README.md#17-credits-and-license) · [GPL v3](../LICENSE) |

## 版本与已知差异

- **驱动**。以 [VERSION](../VERSION) 和 [CHANGELOG](CHANGELOG.zh-CN.md) 核对版本。架构文档中的 `ace.cfg` 等名称保留了历史写法。当前驱动入口是 [extras/ace](../extras/ace/__init__.py)，配置从 [acepro.cfg](../config/acepro.cfg) 和 [acepro_macros.cfg](../config/acepro_macros.cfg) 查起。
- **Fluidd**。仓库提供基于 **1.37.7** 的[面板说明](../fluidd/README.zh-CN.md)、[基础补丁](../fluidd/fluidd-acepro.patch)、[双语补丁](../fluidd/fluidd-acepro-i18n.patch)和预构建包。[校验文件](../fluidd/fluidd-v1.37.7-acepro.zip.sha256)对应 ZIP，不能用来校验补丁或证明界面已加载。
- **OrcaSlicer 2.5+**。使用 [Spool and Toolhead Mapper 0.7.2](../orca_plugin/spool_toolhead_mapper.py)，保持文件名不变。参见[插件说明开头](../orca_plugin/INSTALL.zh-CN.md)和[面板截图](../orca_plugin/spool-toolhead-mapper.zh-CN.png)。旧教程中的 `ace_spool_mapper.py` 未随此版本提供。
- **面板与写入可分开使用**。`Spools and Toolheads` 显示选料面板。仅查看时无需加入切片步骤。需要写入映射时，还要在对应工艺预设中加入 `Spool and Toolhead Map` 并启用面板中的写入选项。核对导出文件中的映射行，不能仅凭看见面板判断已生效。

## 环境与离线验证

上游[运行要求](../README.md#31-requirements)列出 Python 3.9+、Klipper / Kalico / Simple AF 和 Moonraker。离线测试使用独立 Python 环境，[运行依赖](../requirements.txt)为 pyserial ≥ 3.4、Jinja2 ≥ 3.0.0，另需 pytest。已复验的组合为 Python 3.12.16、pyserial 3.5、Jinja2 3.1.6、pytest 9.2.0。此组合仅供复现。

在仓库根目录用 PowerShell 7 检查已有的项目环境。确认解释器和前缀属于项目虚拟环境，基础前缀指向预期 Python，再核对依赖。

```powershell
.\.venv\Scripts\python.exe -I -B -c "import sys; print(sys.executable, sys.version, sys.prefix, sys.base_prefix)"
.\.venv\Scripts\python.exe -I -B -c "import importlib.metadata as m; print([(p, m.version(p)) for p in ('pyserial', 'Jinja2', 'pytest')])"
```

在已准备好根级 `tmp/` 的仓库中，用单独的 PowerShell 会话运行下列命令。临时路径设置只影响该会话和子进程。

```powershell
$env:TEMP = $env:TMP = $env:TMPDIR = (Resolve-Path .\tmp).Path
.\.venv\Scripts\python.exe -I -B -m pytest -q -p no:cacheprovider
```

v1.1.2 的基线结果为 **42 passed**。[测试入口](../pytest.ini)指向 [tests](../tests/)，覆盖工具映射、续料与计数、单次冲刷量、配置保存、宏分类和插件辅助函数。宏分类使用本机回环服务，插件测试模拟 Orca 接口。若失败，先按[验收表](PRD.md#需求与验收)定位对应测试和实现。

[安装器测试](../tests/installer/run_tests.sh)是单独的 Bash 套件。pytest 结果不覆盖安装器、Klipper 加载、界面交互、串口通信或机械动作。

## 构建与隔离验收

从已包含双语实现的完整、干净提交构建源码包。先核对 `git status --short`、文件清单和目标版本。存在未提交内容时，`git archive` 只导出已提交版本，不能用它验证当前工作区的改动。保持上游版本号，在仓库根目录运行以下 Linux 命令。

```bash
mkdir -p tmp
git archive --prefix=acepro-any-klipper/ --format=tar.gz -o tmp/acepro-bilingual.tar.gz HEAD
(cd tmp && sha256sum acepro-bilingual.tar.gz > acepro-bilingual.tar.gz.sha256)
(cd fluidd && sha256sum -c fluidd-v1.37.7-acepro.zip.sha256)
```

双语安装依赖 [模板生成器](../tools/localize_config.py)、[消息](../tools/config_messages.zh-CN.json)、[注释](../tools/config_comments.zh-CN.json)及各组件资源，必须保留原目录结构。[Fluidd 构建](../fluidd/README.zh-CN.md)需单独复验补丁与产物。解包后核对安装脚本的可执行权限。归档无 Git 元数据，更新管理器相关测试在隔离克隆中运行。

在隔离 Linux 环境使用 `bash tests/installer/run_tests.sh`。该测试创建模拟主目录，部分用例启动回环服务。确认未配置生产服务地址。除语言测试外，核对一至三台的[温度段和旧版迁移](../README.md#44-温度)。`acepro-install.conf` 中 `AUTO_DISABLED_TEMPS` 记录由安装器自动停用的配置段摘要，`none` 表示没有自动停用的段。缺少记录时只对符合原始模板的注释段执行旧版迁移。验收时比较升级、重复更新与撤销后的配置内容，检查阈值和额外字段。界面验收场景见 [M1 计划](milestones/M1_PLAN.md)。

## 核对与同步上游

上游根目录中的架构、连接监控、协议、更新记录和命令示例在本分支归入 `docs/`。同步上游首页时保留[英文入口](README.en.md)，再更新[中文首页](../README.md)。跨目录的图片与链接按各自页面位置解析，操作命令仍从仓库根目录执行。

[安装器](../installer.sh)按版本范围读取[中文更新记录](CHANGELOG.zh-CN.md)，英文模式或缺少中文文件时读取[英文更新记录](CHANGELOG.md)。[发布工作流](../.github/workflows/release.yml)从英文文件提取版本标题和说明。未发布的里程碑摘要放在首个版本标题之前。开发分支交付不改 `VERSION`，不触发发布。

维护工作区约定 `origin` 指向公开 fork，`upstream` 指向直接上游且仅用于拉取。其他克隆需先核对远端。英文 README 第 3、13 节的安装示例跟踪上游 `main`，旧示例中的 `dev` 已停用。若要复现此基线，按[上游安装说明](README.en.md#32-driver-one-command-installer)选择标签 `v1.1.2`。检出标签后，HEAD 直接指向该版本，不跟踪分支。升级时需[明确选择新标签](README.en.md#update-from-github)。

1. 在仓库根目录先查看本地状态。远端跟踪引用只代表上次获取的快照。

   ```text
   git status --short --branch
   git remote -v
   git rev-parse HEAD origin/main upstream/main 'v1.1.2^{commit}'
   ```

2. 需要更新引用且允许联网时，核对远端后使用 `git fetch upstream main`。只做离线比较时跳过此步。
3. 用 `git log --left-right --oneline HEAD...upstream/main` 看双方独有的提交，用 `git diff --stat HEAD...upstream/main` 查看上游自共同祖先以来的变化。另查 `git diff` 和 `git diff --cached`，避免漏掉未提交的工作。
4. 对照变更记录，检查驱动、宏、面板补丁和切片插件是否需要配套更新。保留本地改动，明确合入范围后再整合并复验。提交、推送和设备更新分别处理。

[安装器](../installer.sh)在新增 Moonraker 更新项时会读取当前克隆的 `origin` 和分支。[更新钩子](../tools/post-update.sh)会触发安装流程。勿把维护分支直接当作设备更新源。

## 兼容性边界

上游报告的测试组合为 K1 Max 和两台 ACE Pro。上游列出一至三台的配置方式，ACE 2 Pro 与 [CFS 变体](../variants/cfs-chute/README.zh-CN.md)仍有未实测项。其他组合需要分别核对硬件代际、工具头传感器、走料路径、坐标和宏。报告问题时提供版本、可复现步骤、预期与实际结果，先去除私有路径、地址及凭据。
