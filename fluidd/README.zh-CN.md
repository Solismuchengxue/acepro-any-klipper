[English](README.md) · [简体中文首页](../README.md)

# Fluidd 1.37.7 的 ACE Pro 面板

使用前阅读[风险说明](../README.md#disclaimer-use-at-your-own-risk)，保存原 Fluidd 目录及用户配置。面板要求兼容版本的驱动和宏。

## 使用

在仪表盘布局编辑器中添加 ACE Pro。卡片、紧凑条、料架、表格四种布局均可查看料位和状态。点选料位可查看颜色、材料、温度和 RFID，进行进退料或修改信息。设置菜单提供烘干预设、续料匹配方式与接替顺序。换料时检查当前步骤。

从侧栏或 `#/ace` 查看连接、使用计数和切刀校准。开印或重新打印时可以改选每种耗材对应的实际料卷，检查颜色与材料警告。选择仅作用于本次打印。开关对象名保持 `[output_pin endless_spool]` 和 `[output_pin ACE_Pro]`。

## 中文操作图解

以下截图使用模拟数据。切换 Fluidd 的语言后复查按钮，术语与驱动保持一致。

### 在仪表盘切换布局

卡片布局

![卡片布局](../docs/img/fluidd-ace-card-zh-CN.png)

紧凑条

![紧凑条](../docs/img/fluidd-layout-strip-zh-CN.png)

料架

![料架](../docs/img/fluidd-layout-rack-zh-CN.png)

表格

![表格](../docs/img/fluidd-layout-table-zh-CN.png)

### 检查料位、换料和烘干设置

点击料位查看耗材信息

![点击料位查看耗材信息](../docs/img/fluidd-slot-dialog-zh-CN.png)

打开面板菜单

![打开面板菜单](../docs/img/fluidd-menu-zh-CN.png)

检查换料阶段和进度

![检查换料阶段和进度](../docs/img/fluidd-toolchange-progress-zh-CN.png)

### 开印前确认料卷

先核对自动匹配结果

![先核对自动匹配结果](../docs/img/fluidd-choose-spools-zh-CN.png)

改选料卷后检查色差提示

![改选料卷后检查色差提示](../docs/img/fluidd-choose-spools-changed-zh-CN.png)

在映射视图核对每条连接

![在映射视图核对每条连接](../docs/img/fluidd-picker-map-zh-CN.png)

核对面板显示的工具映射

![核对面板显示的工具映射](../docs/img/fluidd-ace-card-mapped-zh-CN.png)

### 查看维护页面

从侧栏进入 ACE Pro 页面

![从侧栏进入 ACE Pro 页面](../docs/img/fluidd-ace-page-zh-CN.png)

查看连接和计数

![查看连接和计数](../docs/img/fluidd-health-zh-CN.png)

打开切刀校准向导，操作前核对机型和行程

![打开切刀校准向导，操作前核对机型和行程](../docs/img/fluidd-cutter-wizard-zh-CN.png)

## 校验和部署

在本目录运行 `sha256sum -c fluidd-v1.37.7-acepro.zip.sha256`。确认版本与校验通过后解压到独立目录，恢复原有 `config.json`，确认页面加载正常后再切换。浏览器强制刷新，必要时恢复原目录。新面板应随宿主语言切换，原上游包不含此分支双语改动。

## 源码构建

复验环境为 Node.js 24.21.0 和 pnpm 12.11.2，Fluidd 标签 v1.37.7 对应 b2edab5。在包含本仓库 `fluidd` 子目录的根目录执行，使用独立的构建目录和上游指定的包管理器。先应用原始面板补丁，再应用本地化补丁。

```bash
git clone --branch v1.37.7 https://github.com/fluidd-core/fluidd tmp/fluidd-build
cd tmp/fluidd-build
git apply ../../fluidd/fluidd-acepro.patch
git apply ../../fluidd/fluidd-acepro-i18n.patch
pnpm install --frozen-lockfile
pnpm run type-check
pnpm run build
```

对 `dist/` 的内容打包，确保归档根目录直接包含 `index.html`。重新生成 SHA-256 并在独立目录复验。校验结果只证明文件相符，界面和打印流程另验。
