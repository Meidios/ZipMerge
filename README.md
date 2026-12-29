<p align="center">
  <img src="assets/icons/app-readme.png" width="112" alt="ZipMerge 应用图标">
</p>

# ZipMerge

**多压缩包，一个交付工作台。**

简体中文 · [English](README.en.md)

ZipMerge 是面向 Windows 的多压缩包合并与整理工具。把多个压缩包、磁盘文件和文件夹放进同一个工作区，在目标结构中拖拽归类、改名、预览，再导出为一份命名统一的 ZIP 或 7z。

它起源于游戏音频交付：把同事分别提交的 SFX、VO、音乐素材包，整理成一份可直接交给客户的交付包。项目也适用于多来源素材归档与文件交付。

[快速开始](#快速开始) · [从源码运行](#从源码运行) · [贡献指南](CONTRIBUTING.zh-CN.md) · [问题反馈](https://github.com/Meidios/ZipMerge/issues)

## 工作方式

1. 添加多个源压缩包，也可以把磁盘文件或文件夹拖入目标结构。
2. 在虚拟目标树中整理目录、改名、摊平或移动文件；支持复制、粘贴、撤销与重做。
3. 预览内容，处理同名冲突，选择命名模板和输出格式。
4. 导出持久交付包，或生成可拖到资源管理器及支持文件拖放的客户端的临时包。

目标树记录文件来源与最终路径，整理时不要求把所有源包先完整解压。预览、拖出或导出时，所需内容会提取到临时目录。**源压缩包不会被改写。**

## 主要功能

| 功能 | 说明 |
| --- | --- |
| 多包工作区 | 多个源包共享一个目标结构，多标签处理独立交付任务 |
| 文件整理 | 拖拽、目录摊平、批量移动、改名、复制粘贴、撤销与重做 |
| 内容预览 | Word 正文、Excel 工作表、PDF 翻页、GIF 动画、文本与图片、分声道音频波形和视频播放 |
| 交付命名 | 项目名、需求名、内容标识、日期与版本组成命名模板，可保存模板 |
| ZIP / 7z 导出 | 密码保护、冲突检查、后台进度和取消；ZIP 中文文件名按 UTF-8 写入 |
| 临时交付包 | 生成后直接拖出，支持独立只读查看实际包内容；关闭会话后清理 |
| Windows 集成 | 添加到当前合并会话、打开压缩包、解压到此处、文件或文件夹压缩为 ZIP |
| 桌面外观 | 深色与微暖灰浅色主题、实时主题预览、可调字号、两套工作区布局、窗口与布局记忆 |

## 格式与平台

| 项目 | 支持范围 |
| --- | --- |
| 输入 | ZIP、7z、RAR4 / RAR5、TAR、GZIP、BZIP2、XZ、CAB、ISO；识别 `.tgz`、`.tar.gz`、`.tar.bz2`、`.tar.xz` |
| 输出 | ZIP、7z |
| 平台 | Windows 10 / 11，x64；主要在 Windows 11 验证 |
| 界面语言 | 默认跟随系统；可在「设置 → 常规」选择简体中文、繁體中文或 English，重启后生效 |
| 实现 | Python 3.13、PySide6 / Qt Widgets、Pillow、独立 7-Zip 引擎 |
| 当前版本 | [0.1.33 正式版](https://github.com/Meidios/ZipMerge/releases/tag/v0.1.33) |

RAR 仅作只读输入，不支持生成 RAR；加密 RAR、多卷 RAR及恢复记录尚未专项验证。音视频格式能否播放取决于 Qt Multimedia 随附的 FFmpeg 后端及素材编码，不能保证所有编码均可预览。

## 快速开始

从 [GitHub Releases](https://github.com/Meidios/ZipMerge/releases) 下载 Windows x64 安装包；同页提供校验和、完整第三方许可与对应源码资料包。软件自有源码采用 MIT，安装包中第三方组件仍保留各自许可。

ZipMerge 免费开源，无需登录。打开「设置 → 更新」可阅读离线记录，选择自动、腾讯云或 GitHub。自动模式比较两端已验签的版本。也可从上方 GitHub Releases 手动下载安装包。

支持一键更新的 Windows 安装版会在更新说明中提供「立即更新」。确认后，ZipMerge 会下载并校验安装包，保存工作区，停止当前任务，安装并重启。已有校验通过的安装包时，选择「重启更新」即可。重启后会恢复标签页和导出草稿。加密内容需重新输入密码。若当前版本仍使用安装向导，请先导出要保留的会话。

安装版面向当前用户，不要求管理员权限。系统集成通过程序设置管理；Windows 11 的经典右键项位于“显示更多选项”。设为默认打开程序需要你在 Windows 系统设置中确认，ZipMerge 不会静默抢占已有默认程序。

关闭标签页或退出程序时，ZipMerge 会直接放弃未导出的修改并清理会话临时包。请在关闭前手动导出需要保留的内容。

ZipMerge 会在导出前检查来源变化和磁盘空间，验证候选包完整性及文件清单后才提交。同一条目可复制到多个交付目录。若输出路径指向源包，请选择递增版本或另存。

异常退出后，可在下次启动时逐个恢复未导出的标签。程序在本机保存最近的整理结构、来源路径和输出参数。请保留原始文件，移走的来源需要重新定位，加密输入和输出需要重新输入密码。恢复以最近一次成功写入的记录为准。

## 从源码运行

需要 Windows x64、Python 3.13 和 Git。首次获取资源时，还需在本机安装可用的 **7-Zip 或 Bandizip**，用于解开官方 7-Zip 安装器；安装 7-Zip 后若命令不在 PATH，可在当前 PowerShell 中追加其目录。

```powershell
git clone https://github.com/Meidios/ZipMerge.git
cd ZipMerge
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 如 7z.exe 不在 PATH，按实际安装位置设置：
$env:Path += ";C:\Program Files\7-Zip"

.\.venv\Scripts\python.exe tools/fetch_vendor.py
.\.venv\Scripts\python.exe tools/verify_7zip.py
.\.venv\Scripts\python.exe main.py
```

`tools/fetch_vendor.py` 按 [config/sources.json](config/sources.json) 下载并校验固定 SHA-256 的 7-Zip、图标字体、Inter、Noto Sans SC 与测试样本。二进制引擎和字体不存入 Git，源码 ZIP 下载后也需要执行此步骤。上游文件变化导致哈希不符时，应停止使用该资源并核对来源，不要直接重写锁定哈希。

运行时 Python 第三方依赖仅有 `PySide6==6.10.2` 和 `Pillow==12.1.0`。程序执行压缩包操作时统一调用项目资源目录下的 `vendor/7zip/7z.exe`。

从源码调试资源管理器的动态压缩菜单时，需安装 Visual Studio C++ x64 构建工具和 Windows SDK，运行 `.\native\shell\build.cmd`，再通过程序的系统集成设置应用菜单。正式打包脚本会自动编译并收录该组件。

## 测试与构建

在完成资源准备后运行：

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -t .
.\.venv\Scripts\python.exe -m compileall -q main.py src tests tools
```

测试使用标准库 `unittest`。Qt 测试使用离屏平台，注册表测试使用临时测试键。涉及拖放和系统集成的最终体验仍需真实 Windows 验证。

构建安装包需要额外安装 **PyInstaller 6.18.0** 和 **Inno Setup 6**（已验证 6.7.3）：

```powershell
.\.venv\Scripts\python.exe -m pip install PyInstaller==6.18.0
.\.venv\Scripts\python.exe -X utf8 tools/build_release.py
.\.venv\Scripts\python.exe tools/verify_bundle.py
```

正式发布构建会自动调用 `tools/prepare_release_legal.py`，按 `config/sources.json` 下载并验证对应源码，再将完整许可放进安装包。该发布环境固定 Python 3.13.14 与 OpenSSL 3.0.21；更换运行库版本时需要同步审核源码清单。`tools/package_release_assets.py` 生成安装器、许可 ZIP、对应源码 7z 和校验和；仓库的 Windows release workflow 在校验通过后发布。

应用目录位于 `dist/ZipMerge/`，安装包位于 `installer/Output/`。仅需应用目录时使用 `--skip-installer`；未安装 Inno Setup 时脚本只生成应用目录并提示安装器缺失。

## 项目结构与边界

| 路径 | 用途 |
| --- | --- |
| `src/zipmerge/engine/` | 不依赖 Qt 的 7-Zip 封装 |
| `src/zipmerge/core/` | 会话、虚拟结构、冲突、导出与解压 |
| `src/zipmerge/ui/` | Qt Widgets 界面；`design/` 集中管理设计令牌 |
| `src/zipmerge/platform/` | 当前用户范围的 Windows 系统集成 |
| `tests/` | 单元测试与回归样本 |
| `tools/`、`installer/` | 资源获取、校验、打包与安装器 |

[PLAN.md](PLAN.md) 是产品与实现规格，[MEMORY.md](MEMORY.md) 记录架构决策与历史验证。当前不支持跨平台、会话工程保存、分卷输出、权限与软链接保留或命令行批量合并。多 GB 素材、所有视频编码、全部高 DPI / 多屏组合尚未全面验证。

## 开源许可与致谢

ZipMerge 自有代码与原创资产采用 [MIT License](LICENSE)，Copyright © 2026 MEI (Meidios)。第三方组件与素材仍遵循各自许可证，详见 [第三方许可说明](THIRD_PARTY_NOTICES.md)；项目的 MIT 许可不会替代 Qt / PySide6、7-Zip、FFmpeg、字体及测试样本的原有条款。

感谢 7-Zip、Qt / PySide6、Pillow、Microsoft Fluent UI System Icons、Noto、FFmpeg、libarchive 及 Inno Setup 中文翻译的维护者。
