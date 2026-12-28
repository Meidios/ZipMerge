# ZipMerge 开发方案

> 多压缩包合并工作台 · Windows 桌面工具
> 当前规格为 0.1.32，修复切回已播放的音视频时无声、同分辨率视频无法重播，以及从压缩包首次拖出大文件时松键丢失的问题。源码采用 MIT 许可证，中英文使用说明见 README.md 和 README.en.md。
> 最后更新于 2026-12-28

---

## 1. 背景与目标

### 1.1 真实场景

甲方给一批需求（含 SFX 与 VO）。项目管理者把工作分给两位同事，同事 A 交付 `项目xxx_SFX_20260910_Demo_V1.zip`，同事 B 交付 `0910项目xxx_vo_demo.7z`。两个包内容都可提交，但不能原样转发给客户：

- 一批需求返回两个压缩包，客户侧容易混乱；
- 两个包命名风格与格式不一致，不专业；
- 交付物形态不统一，增加自身管理与归档难度。

现状做法是：手动全部解压到本地 → 重新归类文件夹与子文件夹 → 重新打包成一个 `项目xxx_需求名_SFX&VO_20260910_V1.zip`。

### 1.2 核心目标

把上述手动流程压缩成一次工作台操作：

1. 打开、浏览、解压、预览常见压缩包格式；
2. 在同一个窗口中同时挂载多个压缩包；
3. 通过拖拽把多个包的内部文件整理成一个统一结构；
4. 按命名规范一键导出为单一最终压缩包。

### 1.3 与市面工具的区别

Bandizip / 7-Zip / WinRAR 均以「单个压缩包」为中心组织交互，多包之间没有共享工作区，合并必须落地到磁盘文件系统手动搬运。ZipMerge 以「一次交付任务」为中心：多个源包共享一个虚拟目标结构，整理过程不产生磁盘中间态，导出时才统一落地。

---

## 2. 已确认决策速查

| 项目 | 决策 |
| --- | --- |
| UI 框架 | Qt Widgets（不用 QML） |
| 组件层 | 原生控件 + 自研设计令牌 + 统一 QSS |
| 外观主题 | 跟随系统，可强制深色 / 浅色 |
| 强调色 | 跟随系统强调色，可手动覆盖 |
| 图标 | Microsoft Fluent UI System Icons（MIT），字形渲染 |
| 字体 | 内置 FrameNote 同版 Inter 与可变 Noto Sans SC，均按 OFL 分发 |
| 窗口边框 | 原生标题栏 + DWM 圆角与 Mica |
| 主布局 | 三栏并排 / 两栏 + 底部预览，可切换并记忆 |
| 音频预览 | 格式 / 声道 / 采样率 / 位深信息 + 分声道波形 + 播放头 |
| 视频预览 | 选中即就绪、空格播放 + 基础播放控制 + 全屏 |
| 解压引擎 | 内置 7-Zip 26.06 独立版 |
| RAR | RAR4 / RAR5 只读：导入、浏览、解压、拖出与合并导出；不生成 RAR |
| 分发形式 | PyInstaller onedir + Inno Setup 安装包，当前用户安装 |
| 会话模型 | 单窗口多标签，每个标签一个独立合并会话 |
| 导入语义 | 压缩包以「包名文件夹」占一层，可摊平 |
| 整理方式 | 虚拟目标树 + 拖拽归位（不落磁盘中间态） |
| 预览深度 | 文本 / 代码、图片与 GIF、Word、Excel、PDF、音频、视频 |
| 重名策略 | 导出前统一询问，整体策略 + 单项指定 |
| 输出命名 | 带命名模板（项目名 / 需求名 / 内容标识 / 日期 / 版本） |
| 会话恢复 | 本机自动保存未导出会话的恢复记录，异常退出后逐标签恢复 |
| 临时目录 | 默认 `%TEMP%\ZipMerge`，随标签页关闭清理，可配置 |
| 默认打开方式 | 注册关联 + 引导确认、打开方式对话框，两种入口都提供 |
| 自定义后缀 | 完全系统级注册 |
| 右键菜单 | 根据所选文件类型和数量显示操作（见 8.3） |
| Win11 新式右键菜单 | 不做，只做经典菜单 |
| 升级方式 | 腾讯云与 GitHub 双源签名更新。从 0.1.31 起，Windows 安装版在用户确认一次后自动校验、保存工作区、停止任务、安装、重启和恢复 |
| 注册逻辑归属 | 程序内统一管理，安装器不写注册表 |
| 设置范围 | 系统集成 / 临时目录 / 常规 / 预览 / 密码 五组 |

---

## 3. 范围界定

### 3.1 首版包含

- 压缩包基础能力：打开、目录浏览、解压到指定目录、完整性测试、新建压缩包、删除包内条目；输入支持 zip / 7z / RAR4 / RAR5 / tar / gzip / bzip2 / xz / cab / iso，输出仅支持 zip / 7z；
- 多压缩包同窗口挂载（多标签会话）；
- 虚拟目标结构树的全部整理操作（新建、改名、删除、剪切 / 复制 / 粘贴、跨目录拖拽、多选批量移动、重排、撤销 / 重做）；
- 冲突检测与三种解决策略；
- 命名模板、持久导出与可直接拖拽发送的会话临时包；
- 文本、图片、GIF、Word、Excel、PDF、波形音频与视频预览；
- Windows 系统集成：文件关联、自定义后缀、右键菜单、单实例、临时目录管理；
- PyInstaller 打包与 Inno Setup 安装包。

### 3.2 首版不做

- 手动保存工程、跨机迁移和断点续压暂缓，异常退出恢复见 7.5。
- 不做命令行合并入口；
- 不做静默安装或强制重启；
- 不做 Win11 新式右键菜单（需代码签名与打包应用）；
- 不做分卷压缩；
- 不保留文件权限与软链接；
- 不修改源压缩包内容（仅新建包内删除，不就地改写源包）；
- 不做「解压到暂存区再整理」的降级模式，目标树始终为虚拟结构；
- 不做文件加密与密码管理以外的安全功能。

---

## 4. 平台约束（必须知晓）

以下为 Windows 平台硬约束，影响用户预期，不属于实现选择：

1. **默认打开方式无法静默设置。** Win10/11 的 `UserChoice` 带哈希保护，程序写入会被判定异常并重置。因此「设为默认」只能做实为「注册关联 + 引导用户在系统设置中确认一次」，两个入口：打开系统「打开方式」对话框（勾选「始终使用」）、跳转系统「默认应用」设置页并高亮目标格式。
2. **Win11 新式右键菜单只认已签名打包的应用。** 本工具右键项位于「显示更多选项」（Shift+F10 或右键第二层）的经典菜单内。
3. **本机当前环境参考：** Windows 11 23H2、非管理员账户、3440×1440 @100% 缩放、已安装 Bandizip 7.40 并占用 .zip / .7z / .rar 关联。ZipMerge 只注册为「打开方式」候选，不抢占现有默认。

---

## 5. 技术选型

| 层 | 选型 | 说明 |
| --- | --- | --- |
| 运行环境 | Python 3.13 | 本机已装 3.13.9 / 3.13.7 |
| UI | PySide6 6.10.2 | 已装，QtWidgets / QtMultimedia / QAudioDecoder 已验证可用 |
| 图片处理 | Pillow 12.1.0 | 已装，仅用于预览解码与缩放 |
| 解压引擎 | 7-Zip 26.06 独立版（`7z.exe` + `7z.dll`） | 随程序分发，不依赖用户环境 |
| 打包 | PyInstaller 6.18.0 | 已装，采用 onedir |
| 安装包 | Inno Setup | 未安装，实施阶段 `winget install JRSoftware.InnoSetup` |
| 测试 | unittest（标准库） | 不引入新的测试依赖 |

**运行期第三方 Python 依赖为零新增**（仅 PySide6 + Pillow，均已安装）。

### 5.1 为什么不用 PySide6-Fluent-Widgets

该库为 **GPLv3**，作者官方声明：非商业使用 GPLv3，商业用途需在官网购买授权（599 USD，限 1 名开发者、最多 3 台设备）。

本项目属商业项目交付，且需要打包分发给同事。GPLv3 一经分发即要求整个 ZipMerge 以 GPLv3 开源并提供源码，在公司项目场景不可接受。因此改为自研设计令牌 + 统一 QSS，Win11 原生观感（Mica、圆角、暗色标题栏）通过 ctypes 直接调用 DWM 实现。

补充：PySide6 本身是 LGPL，可商用，但这与第三方组件库的授权互相独立，不能相互推导。

---

## 6. 视觉与交互设计

### 6.1 设计令牌（语义命名，深浅两套值）

**颜色**

| 令牌 | 深色基准 | 浅色基准 |
| --- | --- | --- |
| `bg.base` | #141416 | #E5E9EE |
| `bg.chrome` | #1B1B1D | #EDF0F4 |
| `bg.layer` | #202022 | #F4F6F9 |
| `bg.card` | #252628 | #F8FAFC |
| `bg.canvas` | #18181A | #EEF2F6 |
| `bg.hover` | #2A2B2E | #EBEFF4 |
| `bg.pressed` | #18181A | #E2E7ED |
| `border.subtle` | #34373C | #AEB7C2 |
| `border.strong` | #44484E | #929EAB |
| `text.primary` | #ECEEF1 | #1C232A |
| `text.secondary` | #A5AAB2 | #495766 |
| `text.disabled` | #6E747C | #7B8794 |
| `accent` | 系统强调色 | 系统强调色 |
| `danger` / `warning` / `success` | 语义色 | 语义色 |
| `source.badge` | 来源包角标色 | 来源包角标色 |

强调色继承系统或手选值。无法读取系统色时采用 FrameNote 浅蓝 `#A8DDFD`。实心按钮使用原色，文字按底色选择黑或白。主题分别派生状态边界色与链接色，常规链接对实际底色的对比度至少达到 4.5:1。

鼠标点击与键盘定位共用 Qt 的焦点和操作热区。键盘导航时，按钮、输入框和当前设置项通过底色提示焦点，复选框与单选框通过自身的小指示器提示焦点。控件外侧不绘制焦点框。活动会话的下划线、文件的选中高亮、设置的勾选和鼠标跟随高光分别反映各自状态。

FrameNote 的明暗层级覆盖主窗口、设置、菜单和独立右键任务。标题与工具栏使用 `bg.chrome`，工作面板与设置卡片使用 `bg.layer`，输入与设置导航使用 `bg.card`。预览舞台与设置正文使用 `bg.canvas`。树视图使用面板底色，来源标记和波形保留各自的数据色。任务百分比显示在进度条旁，准备阶段保留进行中提示。

**其他令牌**

- 紧凑高亮、输入与按钮、卡片、设置分栏的圆角依次为 5、7、9、12 个逻辑像素。窗口圆角由 DWM 提供。
- 间距阶梯：4 / 8 / 12 / 16 / 24；
- 字号阶梯：12 / 14（正文）/ 17（小标题）/ 20（标题）；
- 信息密度：舒适行高 32px，紧凑行高 28px（同步调整图标尺寸与内边距）。

主题由令牌驱动，一套代码两套值，QSS 由令牌表生成而非手写硬编码。

### 6.2 图标

内置 Microsoft Fluent UI System Icons（MIT）的图标字体与码点表。标题栏齿轮使用 FrameNote 随附的 Fluent Settings 16 Regular SVG，以 14×14 显示，热区为 46×30。两者共用 Fluent 的 MIT 许可。

标题栏的撤销与重做使用 FrameNote 对应的 Lucide 矢量路径，18×18 图标位于 40×26 热区。

- 优点：字形图标可被 QSS `color` 直接染色，主题与选中态零成本适配；
- 映射示例：压缩包 `folder_zip` / `archive_multiple`、音频 `music_note`、图片 `image`、文本 `document`、功能位 `add` / `delete` / `save` / `export` / `import` / `filter` / `search` / `arrow_sync` / `checkmark` / `warning`；
- 压缩包内部格式差异由文件扩展名体现，不额外自绘徽标。
- Archive wrapper nodes in the target tree use `folder_zip` based on archive provenance and an empty entry path; renaming or moving a wrapper does not change its icon. Ordinary archive subdirectories, disk directories and virtual folders retain their folder icons.
- Glyphs are painted in logical coordinates into DPR-tagged pixel buffers. QIcon contains multiple DPR representations rather than using the primary screen's ratio. QSS uses versioned base images with @2x/@3x/@4x siblings; old renderer caches cannot override the corrected assets.
- 产品身份图标另用两张同色系位图资产：应用图标 `ZipMerge.ico` 用「多个压缩文件汇入整理箱」，压缩包文件图标 `ZipMergeArchive.ico` 用「折角文档 + 拉链」；两者视觉相关但轮廓不同。

### 6.3 字体

- 字体文件与 FrameNote 0.9.6 相同。Inter 使用 Regular、Medium、SemiBold、Bold 四个原始文件，中文使用带 100–900 字重轴的 Noto Sans SC。两套字体与 OFL 许可的来源和 SHA-256 固定于 `config/sources.json`。
- 默认正文 14，说明 13，提示及紧凑标注 12。标题栏菜单为 14 Medium，菜单选项为 14 Regular。列表标题为 17 SemiBold，设置窗口标题 19 SemiBold，更新记录 18 SemiBold，关于页产品名 20 SemiBold。辅助说明行高 21，帮助与更新记录正文行高 23；字号设置和显示缩放同步作用于文字。
- 音视频时间码、波形刻度、进度和解压统计使用 Inter 的 OpenType `tnum` 等宽数字特性。
- 文本 / 代码预览：Cascadia Mono → Consolas 回退。

### 6.4 主题

- 默认跟随系统：读 `HKCU\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize\AppsUseLightTheme` 决定初始明暗；
- 实时切换：用注册表变更通知（`RegNotifyChangeKeyValue`）监听，不依赖 `darkdetect`（它只读一次、不监听）；
- 同时提供手动强制深色 / 浅色；
- 强调色默认读系统 `HKCU\...\DWM\AccentColor`，设置内可覆盖为指定颜色。

### 6.5 窗口

- Windows 主窗口将菜单延伸进标题区。左侧保留系统菜单入口和四个主菜单，右侧齿轮紧邻原生窗口按钮。DWM 负责窗口按钮、圆角与 Mica，Qt 负责菜单和齿轮。平台无法提供桌面合成时使用标准窗口框架。
- 打开或关闭设置后，主窗口标题栏仍可拖动，最小化、最大化、还原、关闭由 Windows 执行。设置窗口也支持标题栏拖动和原生关闭键。
- 调用失败或系统不支持时静默降级为纯色背景；
- 贴靠布局、最大化、多屏、DPI 缩放全部交给系统处理。
- 正常关闭时通过 QSettings 保存窗口位置、大小及最大化状态，下次在首个工作区创建后恢复；显示器或 DPI 变化时由 Qt 将窗口约束回当前可见区域，损坏的几何配置回退默认 `1180 × 720`。
- 任务栏和 Windows 窗口切换器使用 `assets/icons/ZipMerge.ico`，由 `QApplication.setWindowIcon` 与 `MainWindow` 统一设置。自绘标题栏从「文件」菜单直接起排。

### 6.6 布局

两套可切换工作区，设置与快捷键均可切换，选择持久化：

1. **三栏并排**（宽屏默认）：源包列表 | 目标结构树 | 预览面板，底部一条导出栏。The initial split is 20 : 48 : 32; saved splitter sizes take precedence. The name column initially uses 68% of the target tree until the user resizes that column.
2. **两栏 + 底部预览**：源包 | 目标树，预览折叠于底部。

分割条可拖拽、面板可单独折叠；两套布局的外层比例、「两栏 + 底部预览」中的源包/目标内层比例及源包/预览面板显隐状态均持久化。隐藏面板时保留隐藏前的非零比例，重新显示后恢复原布局。

标题栏从左侧的「文件」「编辑」「视图」「帮助」起排，后接撤销与重做。中文菜单保留 Alt+F/E/V/H，平时只显示菜单名。设置齿轮紧邻 Windows 窗口按钮。其下的主工具栏高 58，两侧留白 18，右端的「切换布局」在两套预设间切换。单独折叠源包或预览面板仍通过「视图」菜单。

主菜单标题的命中区最小宽 56，高亮向左、右分别内缩 5、9，默认双字标题的高亮为 42 × 26。「文件」的标签和弹层另向右微调 4。弹层从标题下缘向右偏移 12，遇屏幕边缘时平移或翻转。菜单面层使用卡片底色、1 像素边框、9 像素圆角和 4 像素内边距。命令行最小 168 × 22，左侧预留 20 显示勾选，快捷键用次要文字色靠右对齐，与命令至少相隔 8。字号放大或文字较长时菜单按内容增长。

每个会话底部的导出表单在宽窗口中分为两行。上排从左到右为模板选择、命名齿轮、项目名、需求名、内容标识、日期和版本。下排从左到右为完整输出路径、格式、压缩级别、密码、生成临时包和导出。输出目录可编辑，浏览按钮位于路径框右端。生成的文件名连同扩展名以主题强调文字色显示。路径较长时优先显示文件名，悬停可查看完整路径，右键可复制完整路径。重名时路径框显示警示边框和提示。窄窗口按组换行。临时包生成后仍在表单内显示可拖出的文件卡片。

Temporary delivery diagnostics retain the latest 512 events in memory for the current process. Help exports a JSON report on request, including metadata, a one-byte read outcome, native error codes, cleanup requests and Qt drag results. Paths are represented by per-run pseudonymous identifiers. No archive contents, filenames, passwords or recipient process details are exported. A successful read only describes this process at the time of the probe.

Target cleanup (0.1.18): on explicit request, traverse the current tab’s target nodes. Remove directories named exactly `__MACOSX` with their contents and files named exactly `.DS_Store` or beginning with `._` followed by a name. Preserve synthetic archive wrappers. Count a removed directory as one item. This is one undoable edit; a no-op does not affect undo history. Do not scan inside opaque disk-folder references or nested archive files, filter future imports, or modify source files.

Preview volume (0.1.19): one percentage shared by audio and video across workspace tabs. Default to 100% without a saved value; restore explicit values including zero on restart. Video mute is independent. The batch rename rule scroll area uses the current app theme even when the Qt system palette differs.

Tree shortcuts (0.1.20): Ctrl+A on a file selects its siblings; on a directory it selects its immediate children. A second press selects the whole current tree, including collapsed rows. Selection stays within the active tab and pane; the source list is flat. Ctrl+C in the target tree places complete ordinary file URLs and a copy effect on the system clipboard, using a fresh materialized snapshot with current target names. Explicitly selected descendants of a selected parent are not duplicated. Keep external snapshots outside session directories so closing a tab does not break paste; remove copies older than seven days on a later successful copy. Failure or cancellation leaves the clipboard unchanged. Copy on the source list publishes original archive paths. Target-to-target copy/paste and internal cut/move remain available.

只有一个会话时整行标签收起，工作区直接接在主工具栏下。源包、文件夹和文件计数及临时操作提示显示在工具栏右侧的空白处。打开第二个会话时，计数和提示回到标签行右侧。首个标签与工作面板的 8 像素左边距对齐，关闭图标向内收，保留 32 个逻辑像素宽的点击区，当前标签由 2px 强调色下边线标记。

**视觉层次**：工作区外沿、面板之间及面板与导出栏之间统一保留 8px 沟槽；面板使用 1px 边框，列表 / 树视图透明落在面板表面并用行分隔线组织内容，媒体预览使用独立深层画布；列表与面板不加阴影。

Selected target rows use a solid token-derived background in ancestor indentation cells, without repeated vertical accent markers. Expand/collapse icons and selection feedback remain visible.

### 6.7 动效

全部使用 `QPropertyAnimation` + `QEasingCurve`，不引入 QML：

- 面板展开 / 折叠 200ms OutCubic；
- 标签切换 150ms 淡入；
- 拖拽插入指示线 120ms；
- 提示条滑入 200ms。
- 主工具栏、面板和对话框中的按钮及下拉选择器共用组内的鼠标位置。光斑从指针中心的 17% 正文色渐变到 64 个逻辑像素外的透明色，只绘在控件边框以内。相邻按钮可以同时接到光斑，进入和离开各用 140ms。按下、开始拖动、弹出菜单或窗口失焦时收起。禁用控件和标题栏的窗口级按钮沿用静态反馈。系统关闭动画或开启高对比度时停用光效。

启动时用 `SystemParametersInfo(SPI_GETCLIENTAREAANIMATION)` 读取系统「在 Windows 中显示动画」设置，若关闭则跳过全部动效。

### 6.8 预览面板

| 类型 | 行为 |
| --- | --- |
| 文本 / 代码 | 上限 5 MB，自动识别 UTF-8 / GBK，等宽只读显示 |
| Markdown（.md / .markdown） | 沿用文本预览的编码检测和大小上限。按 GitHub 风格排版标题、表格、列表、粗体和代码块；磁盘文件和包内条目均可只读预览。 |
| 图片 | Pillow 校验与静态解码；GIF 由 QMovie 按原帧时长和循环信息自动播放，自适应缩放并限制解码尺寸 |
| Word | DOCX / DOCM 只读显示正文、段落、制表符、换行与表格文字；DOC 通过 Windows 内容筛选器显示文本 |
| Excel | XLSX / XLSM 可切换可见工作表，按原行列坐标显示单元格值。公式优先显示文件内的缓存结果；无缓存时显示公式文本。XLS 通过 Windows 内容筛选器显示文本 |
| PDF | 使用 Windows 自带的 Windows.Data.Pdf 按页渲染，可翻页、适合宽度及放大查看 |
| 音频 | 格式 / mono/stereo / 采样率 / 源位深信息；QtMultimedia 播放 + mono 单行、stereo 双行波形与播放头 |
| 视频 | QtMultimedia + QVideoWidget，选中后播放器立即就绪但不自动播放，空格直接开始播放；进度、时间、音量 / 静音、全屏 |
| 其他 | 显示元信息 + 「用系统默认程序打开」 |

The waveform ruler uses decoded duration and available label width. Stereo lanes are marked L/R; a separate playback cursor leaves peak colors unchanged as it moves.

包内文档与音视频共用可取消的后台提取和会话缓存。Office Open XML 只用内置 7-Zip 读取相关 XML 部件，每个部件最多 12 MiB，正文预览最多约 25 万字符，每张工作表显示前 500 行、64 列内的单元格。只读内容预览不运行宏、重算公式或还原 Word 印刷排版。PDF 每次只渲染所选页面，最长渲染边界为 1600×2200 像素；切换文件或关闭标签即释放文档。

波形解码与分声道峰值计算在低优先级工作线程执行。Windows 的 Qt FFmpeg 播放通过 QAudioBufferOutput 向 QAudioSink 供给设备格式的 PCM，起播先积累约 64 毫秒，首个数据包已达到阈值时等下一包再启动，极短音效在结束标记到达时直接送出。有声视频按相同缓冲时间呈现画面，纯视频直接交给 QVideoWidget。包内媒体尚在提取时按空格会记住播放意图，再按一次可取消。

同一媒体重播或定位时保留 QAudioBufferOutput，清空旧 PCM 并丢弃定位前排队的回调。切换素材或重建设备输出时，先解绑并销毁旧 QAudioBufferOutput，再绑定新输出。磁盘文件和缓存命中的包内文件都能立即切换，连续播放 A → B → A 并原地重播 A 时，每次都应输出对应素材的音频。有声视频收到当前文件的有效首帧后即记录显示尺寸，即使与上一文件分辨率相同，播完也应保留重播能力。

**波形实现**：用 `QAudioDecoder` 解出交错 PCM 后按每个声道分别计算峰值桶，mono 绘制单行，stereo 按 L/R 绘制双行；峰值数据按文件哈希缓存，长音频的每个声道分别做多级降采样。预览按需从源包提取单个文件到临时目录并做 LRU 缓存。信息栏固定显示容器格式，声道数与采样率由源文件头或解码格式补齐；WAV 位深直接读取 RIFF/WAVE 头，不能用解码后可能被扩展为 32-bit / float 的 PCM 格式冒充源位深。

**视频实现**：识别 mp4 / mov / m4v / mkv / avi / wmv / mpg / mpeg / m2ts / mts / webm，实际编码能力以随 PySide6 分发的 Qt FFmpeg 后端为准；无法解码时显示原因并允许交给系统打开。选中磁盘视频后异步设置媒体 source，按空格开始播放；包内视频默认不超过 512 MB 时在后台提取，超限需明确点击后提取。画面在 UI 线程呈现。信息栏只在画面尺寸或时长变化时刷新。切换节点以请求 token 隔离迟到结果，避免旧任务覆盖当前预览。

**打开与播放**：双击文件项、或右键菜单首项「打开」，用系统默认程序打开；`ARCHIVE_ENTRY` 先解压到会话暂存区再打开，失败弹警告。目标树与预览面板内按空格播放 / 暂停音频或视频预览（`WidgetWithChildrenShortcut`，文本输入控件自行消费空格，不被抢键）；视频全屏时按 Esc 退出。

---

## 7. 核心功能设计

### 7.1 引擎层

- 获取 7-Zip 时，`tools/fetch_vendor.py` 按 `config/sources.json` 校验官方 26.06 x64 安装器的 SHA-256。优先用现有内置引擎解包，首次获取可用本机 7-Zip 或 Bandizip。`tools/verify_7zip.py` 和 `tools/verify_bundle.py` 分别核对开发目录与打包目录的 `7z.exe`、`7z.dll`、`License.txt` 摘要；
- 构建时校验：`7z.exe i` 输出中必须存在 `Rar` / `Rar5` 解码器；
- RAR 能力边界：RAR4 / RAR5 作为只读源包参与导入、预览提取、用户解压、树拖出物化和 zip / 7z 合并导出；7-Zip 不提供 RAR 编码器，因此界面不提供 RAR 输出，源 RAR 永不改写；
- 列表解析：`7z l -slt -sccUTF-8`，解析为结构化条目；
- 路径安全：路径经清单文件或 `--` 传递，规避中文、空格、引号转义问题；超长路径加 `\\?\` 前缀；
- 执行模型：耗时操作在 QThread worker 中执行，可取消，进度实时回报；
- 错误模型：统一 `ArchiveError`，携带原始 7-Zip 输出，由 UI 转成本地化提示。

**用户解压流程**：源包列表仅显示压缩包图标和标题，不展开内部条目，不显示类型与大小列；包内浏览与预览统一由目标结构树承担。源包列表支持完整压缩包多选解压，文件菜单、主工具栏、源包面板按钮和右键菜单共用「解压所选到…」（`Ctrl+Shift+E`）。单个完整包写入 `<目标>/<包名>/`；单包部分条目直接保留包内相对结构；跨源包选择始终按包名分目录，同名包稳定追加 `_2` / `_3`。同时选择父目录与子项时只执行父目录。

解压前按 Windows 大小写不敏感语义预检目标：普通同名文件统一选择「跳过已有 / 覆盖已有 / 取消」，默认跳过；文件/目录类型冲突与包内大小写折叠冲突直接中止。任务在独立 QThread 中逐包执行并聚合进度，可取消；失败或取消后保留已经写入的部分结果并明确提示。目标目录记忆在 `extract/last_dir`，不递归展开包中包，不改变目标树或源压缩包。

### 7.2 目标树数据模型（核心设计）

目标树是**纯虚拟结构**，文件节点只记录来源引用，不在磁盘复制数据。拖拽、改名、删除均为零成本操作，支持无限次调整。

节点来源四态：

| 类型 | 含义 |
| --- | --- |
| `VIRTUAL_DIR` | 用户新建的虚拟文件夹 |
| `ARCHIVE_ENTRY` | 来自某个源压缩包内部条目（源包 ID + 包内路径） |
| `DISK_FILE` | 来自磁盘散文件（右键「添加到当前合并会话」或资源管理器拖入） |
| `DISK_DIR` | 来自磁盘文件夹；会在导出预检时递归展开为文件映射，实际内容仍从原目录实时复制 |

### 7.3 导入语义

- 拖入压缩包后在目标树中以「包名文件夹」占一层，包内结构原样保留；
- 右键可「摊平到当前目录」或「摊平到指定深度」；
- 同一路径的压缩包重复导入时直接选中已有项，不产生重复树；
- 支持多选批量拖入；
- 支持从源包列表把完整压缩包拖入目标树；包内文件 / 文件夹在目标结构树中整理；
- 支持资源管理器拖入散文件与整个文件夹。
- 拖放落点覆盖整个窗口与源包面板，一次可拖入多个压缩包；
- 「添加压缩包」对话框从上次使用的目录开始（`import/last_dir`）。读取目录期间，Esc、关闭窗口和点击取消都请求中止。工作线程结束后再关闭并释放进度窗。

**Direct drag export:** Windows tree drags use a small standard-library `IDataObject` / `IDropSource` adapter around native OLE `DoDragDrop`. Private `application/x-zipmerge-*` formats preserve existing in-app source import and target-node movement. `QueryGetData` and `EnumFormatEtc` only describe supported formats; they never extract files. The first actual `GetData(CF_HDROP)` request materializes the complete selection through the existing cancellable worker and returns a UTF-16 file list only after success. No empty placeholder files, cursor polling or early incomplete URL list is exposed. The progress window is nonmodal and does not activate; the source window is disabled during preparation and restored afterward. Reentrant or failed/cancelled requests return failure instead of incomplete paths. Windows supplies the format enumerator and Shell copy engine. Only Copy is offered to external consumers; private target-tree payloads retain their existing move behavior. Successful files remain in session `drag-exports/generation-*` directories and identical selections reuse the cache until session close. Whole source archives retain their wrapper; partial selections retain their selected structure; cross-source names use `_2` / `_3`; target selections use the current visible names. Non-Windows/offscreen Qt uses lazy complete URLs without placeholders. Native Shell copy and ABI regressions passed; the user also confirmed a fresh-session first external drop succeeds with complete content. Exhaustive Explorer folder/desktop target combinations remain outside the verified coverage.

Windows 文件夹可能在光标进入时就索取完整文件。首次拖出大文件时，用户可在准备进度结束前松开鼠标，无需再拖一次。准备期间只暂存当前 OLE 捕获窗口的最后一次按住移动和首次松键消息，交还原拖放循环处理。目标已收到松键时不重复投放。取消、失败或捕获窗口改变时不得向其他窗口转发消息。

### 7.4 目标树操作

新建文件夹、重命名、删除、剪切 / 复制 / 粘贴、跨目录拖拽、多选批量移动、重排顺序；约 50 步撤销 / 重做栈；每行显示来源包角标，右键可「在源包中定位」，选中所属压缩包，不展开包内条目。

- 目标树标题和操作按钮下方显示文件夹、文件总数与「已选 N 项」。空间足够时计数并排，空间不足时将「已选 N 项」整体放到下一行。选中的文件或文件夹各计一项，同时选中的后代归入已选父目录；清空选择时显示 0。
- 多选后批量删除 / 剪切 / 复制：右键点已选中项不塌缩选区，操作作用于整个选中集；空白处右键先清空选区回到根，新建文件夹落在根；
- 拖入、粘贴、移动、摊平或单项重命名使同一目录出现同名文件时，按 Windows 大小写不敏感语义统计本次全部冲突并只提示一次；可选「覆盖旧文件」或「重命名新文件」（`name_1.ext`），取消则整次操作不生效，覆盖与重命名都必须可撤销；
- 双击或右键「打开」用系统默认程序打开（打包内条目先解压到暂存区）；重命名保留 F2 与右键菜单；
- 空格播放 / 暂停音频预览；
- 目标模型刷新（导入 / 拖放）后按节点 uid 还原展开状态与当前项；源包列表按源包 ID 还原选择、当前项与滚动位置。

**Batch rename:** F2 edits one selected target name. Ctrl+F2, the target panel button and the target context menu open the same batch preview. Only explicitly selected nodes participate, including a folder and its child when both are selected. Source archives and local originals are never renamed.

- Find/replace applies ordered literal, first/last N, X-through-N and before/after delimiter rules. A delimiter rule uses its first occurrence and preserves the delimiter. Extensions are protected by default, including recognized compound archive extensions.
- Insert text, a sequence, or file information at the beginning, at a one-based character position, or before the extension. Sequences support a start value, prefix/suffix, decimal padding, Chinese ordinary/financial numerals and lowercase/uppercase letters. File information comes from the target parent, original archive stem, or extension.
- Manual editing uses complete names. Pasting a text column fills included rows downward. Rows can be excluded and restored; numbering follows preview order (tree order or ascending/descending original name). Only the active tab contributes changes.
- Preview and execution validate the final sibling names together. Invalid Windows names and case-insensitive collisions block the entire operation until corrected or excluded. Swaps and case-only edits are supported. Apply creates one undo step; cancel makes no changes.

### 7.5 会话与多标签

`QTabWidget` 多标签，每个标签一个独立 `MergeSession`（源包集合 + 目标树 + 临时目录 + 撤销栈）。可同时推进多个项目，标签间互不影响。会话按窗口内单调递增的序号命名。悬停显示会话名和导出目标。

非空会话尚未正式导出，或当前树版本、输出目标、压缩参数与上次正式导出不同，标签名后显示星号。撤销回已导出的版本时取消标记。生成临时包不替代正式导出。关闭标签或退出时合并列出受影响会话，默认取消，可选择放弃修改或依次导出。全部成功前不释放任何待关闭会话，取消或失败可继续编辑。

主实例为每个有未导出修改的标签保存本机恢复记录。编辑停止 2 秒或持续编辑 30 秒触发后台写入，保存在当前用户 `AppLocalDataLocation/Recovery`。版本化 JSON 只包含来源引用、状态摘要、目标树与顺序、命名与输出参数、加密标记。写入独立候选，落盘后替换，保留上一代有效记录。来源内容、密码、预览、撤销历史和临时包均排除在快照之外。

异常退出后逐标签提供「恢复」「稍后处理」「丢弃」。损坏时尝试上一代。恢复前核对来源，缺失可重新定位，变化或目录基线尚未就绪时要求确认。加密输入需重新解锁，加密输出需重新设置密码或明确确认关闭加密。恢复的标签重新分配暂存区，保留未导出标记。正常关闭或明确放弃时清理对应记录。

### 7.6 导出流程

1. 导入时记录来源的文件身份、大小和高精度修改时间。磁盘目录在后台按相对路径建立基线。导出前后台展开清单，发现变化时提示受影响路径，确认刷新后保留原目标位置和改名，重新检查来源和冲突。
2. 对同名、文件与目录冲突确认整体策略和逐项选择。保留确认时的会话修订、来源快照、映射和输出状态。保护所有已打开标签的源包及本次引用的磁盘文件。命中受保护输入时只可递增版本、另存或取消。
3. 按卷检查暂存与输出空间。为本次操作创建独立暂存区，预建空目录。按源包去重批量提取，按目标清单分配文件。同一条目的前几份复制，最后一份同卷移动。散文件分块复制。外拖和剪贴板复用该落地逻辑。
4. 在输出目录创建唯一候选包。打包后执行 7-Zip 全包测试，再核对路径、类型、空目录、大小、可用的 CRC 和加密标记。资源管理器快速压缩使用同样的验证步骤。
5. 提交前复查取消、来源、会话修订、受保护输入和目标身份。已确认的普通旧包采用原子替换，空闲名称采用禁止覆盖的提交方式。提交成功后报告 100%。失败或取消时清理本次候选，保留旧交付包和上一次有效的临时包。

**参数默认**：格式 `zip`（可选 `7z`），压缩级别标准（5）。素材类内容多已压缩，级别对体积影响有限。可选输出密码（默认关闭，仅保留在当前会话内存；7z 输出同时加密文件名）。目标文件已存在时先确认，确认后仍先生成全新候选包再原子替换，绝不向旧包增量追加。默认输出目录跟随首个源包所在目录（`export/output_dir_auto`）；手动输入或浏览选择只关闭当前会话的自动跟随。在设置页指定目录后，全局默认关闭自动跟随，新会话采用新默认值。

**磁盘占用说明**　暂存需求按冲突处理后各目标文件的展开大小求和。候选包按展开大小加 1%、每条目 1 KiB 和 64 KiB 固定开销估算。同卷相加，异卷分别检查。确定不足时阻止写入，估算偏紧或查询失败时提示。已有交付包占用已计入当前可用空间。

**临时交付模式**：沿用当前命名模板、格式、压缩级别、冲突处理与进度流程，但忽略普通输出目录，写入当前会话 `deliveries\generation-*\<客户可见文件名>`。卡片用本地文件 URL 与 `CopyAction` 拖到聊天、邮件、网盘或资源管理器；拖放后不自动删除。目标树、命名、格式或级别变化后旧卡片标为过期并禁止拖出，重新生成成功前保留旧文件，避免打断外部应用读取。

Generation cleanup compares canonical resolved paths on both sides, so Windows 8.3 aliases in `%TEMP%` cannot cause the newly committed archive to be mistaken for an older generation and deleted.

**不保留**：权限、软链接、包中包的递归展开（嵌套压缩包按普通文件处理）。

### 7.7 命名模板

- 字段：项目名 / 需求名 / 内容标识 / 日期 / 版本；
- 默认模板：`{项目名}_{需求名}_{内容标识}_{日期}_{版本}`；
- The read-only date shows the current local day in `YYYYMMDD` format. Its icon-only button uses a 24 px calendar check/cancel icon, an action tooltip and a keyboard-accessible checked state. It controls whether the date placeholder contributes to the filename. Historical fixed dates are ignored.
- The version dropdown offers None, `v1`–`v10`, `Demo`, `Final`, and Custom. None omits the version; Custom enables text entry inside the same dropdown without moving adjacent fields. The arrow stays available. Both modes request enough width for ten full-width characters plus the arrow, and may shrink when space is limited. Typing a preset name does not select that preset. The default is `v1`; unrecognized legacy version labels open as custom text.
- 实时预览生成的完整文件名；
- 非法字符 `\ / : * ? " < > |` 自动替换为 `_`；
- 字段与模板经 QSettings 记忆上次输入；
- 内容标识留空时，按源包名中的 SFX / VO 等关键词给出建议值，用户可覆盖；
- 输出目录已存在同名文件时提示递增版本号。

示例产出：`项目xxx_需求名_SFX&VO_20260910_v1.zip`

**模板库**：命名模板 + 五个命名字段可另存为模板、切换、重命名、删除，或把当前设置写回所选模板；模板只含命名相关字段，不含格式 / 级别 / 输出目录。

模板选择框按字体度量为 `（自定义）` 预留完整宽度。下拉菜单先列出自定义和已保存的模板，并勾选当前项。分隔线下依次为「另存为模板…」「保存当前设置到模板」「重命名模板…」「删除模板」。后两项在选中已保存的模板时可用。紧邻选择框右侧的齿轮打开「编辑命名模板」，用于调整导出文件名的字段组合。

Storage: `export/templates` retains the naming fields, date mode (today/off), and version mode (preset/none/custom) and value. The current scalar settings use the same modes. Templates never store a literal date; legacy fixed dates resolve to today.

### 7.8 设置页

设置窗口使用 Windows 原生关闭键。左侧依次为系统集成、临时目录、常规、预览、密码、快捷键、使用说明、更新、问题反馈和关于。齿轮默认打开系统集成，「帮助」菜单可直达相应页面。鼠标或方向键可切换分组。各页保留滚动位置和正在编辑的设置，右下角固定「取消」「保存」。

设置侧栏参照 FrameNote 0.9.6。默认宽 160，图标为 17 × 17 的 Lucide 线性矢量，距选项左侧 13，与文字相距 10。正文用 14 Regular，标题用 19 SemiBold，拉丁与中文分别使用 Inter 和 Noto Sans SC。默认字号、舒适密度下每项高 41，选中底色高 37，相邻底色之间留 4。紧凑密度收紧内边距，字号放大时按文字高度增加行高。

**系统集成**

- 设为默认打开方式：两个入口（打开系统「打开方式」对话框 / 跳转系统「默认应用」设置页）+ 一键撤销；
- 关联格式勾选清单；
- 自定义后缀增删（完全系统级注册）；
- 添加到会话、打开、解压三个右键菜单可独立开关。另有「解压到此处时，为仅含散文件的压缩包创建同名文件夹」选项，默认开启。

**临时目录**

- 位置（默认 `%TEMP%\ZipMerge`）；
- 当前占用查看；
- 手动清空；
- 随标签关闭自动清理开关。

**常规**

- 默认输出格式、默认压缩级别、默认输出目录；
- 界面字体与字号、界面密度；
- 主题模式与强调色；
- 布局模式。

**预览**

- 文本大小上限、图片解码尺寸上限、波形缓存上限、包内视频自动加载上限（默认 512 MB）。

**密码**

- 是否在本会话内记住输入的密码（默认关）。
- Both normal import and Extract Here request a password when listing fails due to encryption **or** a successful listing contains encrypted members. The cancellable import worker tests a small encrypted member with bundled 7-Zip before accepting a password; listing public filenames alone is insufficient. Wrong passwords can be retried, cancellation is silent, and verified per-source passwords remain in session memory for extraction, preview, drag materialization and export. The optional remember setting controls prefilling the next prompt, never disk persistence. The read-only temporary archive inspector continues to list only, without adding a decryption test.

**快捷键与使用说明**

- 快捷键按任务分组，可搜索操作名或直接录入按键查找。点击操作行可增加、替换、移除键盘或鼠标组合。冲突时显示已占用该键位的操作。每组和整页都有恢复默认值入口。
- 编辑面板内的「确定」暂存键位。设置窗口的「保存」使键位应用到现有和新建会话，「取消」或关闭窗口会丢弃草稿。
- 使用说明从一个 SFX／VO 交付示例开始，依次介绍添加素材、整理、预览和导出。操作提示使用当前键位草稿，保存后与工作区同步。

**更新、问题反馈与关于**

- 更新页可手动检查 GitHub Releases，显示当前版本、检查结果和可用新版。启动检查开关随全局保存生效。内置更新记录可离线切换版本，默认选择当前版本，缺少时选最新记录；切换后正文回到顶部。短窗口改用整页滚动。
- 反馈页打开 ZipMerge 的 GitHub Issues。可将本次运行的临时包诊断记录保存为本机 JSON 文件，打开日志目录并自行选择是否随反馈提交。
- 关于页展示正式应用图标、用途、当前版本、Windows x64 平台及作者 MEI，并提供 GitHub 项目主页入口。

---

## 8. Windows 系统集成

全部使用 **HKCU**，无需管理员权限。

### 8.1 文件关联

- 安装器完成文件复制后调用 `ZipMerge.exe --install-context-menus`。首次安装由 `ShellIntegration` 注册打包、添加到会话、打开和解压四类命令，并写入一次性引导标记。覆盖安装时按原有关联范围与菜单设置更新命令和组件路径。
- 安装后首次正常启动分两步询问：是否登记全部受支持格式、是否前往系统页面将 ZipMerge 设为默认压缩软件；拒绝格式关联不影响默认右键菜单；
- `HKCU\Software\Classes\ZipMerge.Archive` 作为 ProgID，含 `DefaultIcon`（指向 `<安装目录>\_internal\assets\icons\ZipMergeArchive.ico`）与 `shell\open\command`（指向 `<安装目录>\ZipMerge.exe`）；
- 对每个启用格式，向 `HKCU\Software\Classes\.<ext>\OpenWithProgids` 写入 `ZipMerge.Archive`；
- **不修改扩展名默认值**，因此不会抢占 Bandizip 等现有默认程序；
- 注册 `HKCU\Software\RegisteredApplications` 中的 `ZipMerge` 指向 `HKCU\Software\ZipMerge\Capabilities`（含 `FileAssociations` 列表），使 ZipMerge 出现在系统「默认应用」页。**缺少这一步，系统设置页里根本找不到本工具。**

### 8.2 自定义后缀

新增 `.xxx` 时同时写入：

- `OpenWithProgids`；
- `SystemFileAssociations\.xxx\shell` 下的右键项；
- `Capabilities\FileAssociations`；
- 程序内的格式识别表。

移除时反向清理。全程只进候选，不抢默认。

### 8.3 资源管理器右键菜单

Explorer Add to Current Merge Session: register `ZipMerge.AddToSession` under both `HKCU\Software\Classes\*\shell` and `HKCU\Software\Classes\Directory\shell`, using the same `--add-to-session` command and existing preference. Upgrade initialization repairs a missing directory verb when enabled; disabling the preference and uninstalling remove both keys. Folder inputs are imported as disk directories through the existing session path.

资源管理器右键打包支持一个或多个文件和文件夹。单选 `Sounds/voice.wav` 会在文件旁创建 `Sounds.zip`。单选 `Sounds` 文件夹会在其旁创建 `Sounds.zip`，将文件夹内容放在 ZIP 根层。

多选会生成一个 ZIP，保留每个所选文件夹及其内容，使用第一项所在目录的位置和名称。第一项位于卷根时，使用其主文件名。同一卷不同位置的文件保留相对共同父目录的路径。跨卷时使用各项自身名称，重名冲突交由 7-Zip 报错。Windows 11 的「显示更多选项」预览当前可用的 ZIP 名称，重名顺延为 `_2`、`_3`。整个选择共用一个可取消的 7-Zip 进度窗口，失败或取消会清理临时 ZIP。


| 菜单项 | 注册位置 | 出现范围 |
| --- | --- | --- |
| 打包为〈文件名〉 | `AllFilesystemObjects/shell/ZipMerge.CompressHere` | 单选或多选文件、文件夹 |
| 添加到当前合并会话 | `HKCU\Software\Classes\*\shell\ZipMerge.AddToSession` | 所有文件类型 |
| 用 ZipMerge 打开 | 各受支持扩展名的 `SystemFileAssociations\.<ext>\shell\ZipMerge.Open` | 仅压缩包文件 |
| 解压到此处 | 各受支持扩展名的 `SystemFileAssociations\.<ext>\shell\ZipMerge.ExtractHere` | 单选压缩包 |
| 解压到单独目录 | AllFilesystemObjects 下的 ZipMerge.ExtractSeparate | 多选压缩包 |
| 解压到统一目录 | AllFilesystemObjects 下的 ZipMerge.ExtractUnified | 多选压缩包 |
| 解压到... | AllFilesystemObjects 下的 ZipMerge.ExtractTo | 单选或多选压缩包 |

系统集成设置里的「解压菜单」统一控制四个解压命令。原生菜单检查整个选择，支持混选不同压缩格式，包括用户登记的自定义后缀。选区含普通文件或目录时隐藏批量解压。

「解压到单独目录」在每个包旁建立以包名命名的目录，包含嵌套目录的包也按此处理。「解压到统一目录」把所选内容直接合并到右键焦点包旁的同名目录。命名采用资源管理器传入的选择首项，去掉扩展名，保留包内相对路径。

「解压到...」默认填入焦点包所在目录，支持输入或浏览路径。单选直接写入所选目录。多选默认每包建同名目录，也可以选择合并到所选目录。同一目标下的同名包分目录时依次追加 _2、_3。合并时遇到同名文件，在写盘前统一选择跳过、覆盖或取消。跳过保留先写入的文件，覆盖保留后写入的文件；目录与文件同名或目标命中所选源包时停止。

「解压到此处」独立运行 `--extract-here "%1"`。非空压缩包仅含根层文件时，默认解压到压缩包旁的同名目录。设置 → 系统集成 → 右键菜单可关闭此行为。含显式目录或嵌套路径的包直接按原结构解压。沿用解压前的路径类型与已有文件冲突检查，默认跳过已有文件，用户可选择覆盖。加密包现场询问密码，执行过程可取消。

同一个解压窗口从读取压缩包目录开始显示。读目录与检查目标路径在后台执行，可取消。计划直接使用包内清单，按目录缓存路径状态。开始解压后显示 7-Zip 报告的百分比、已处理条目数及当前条目。文件数、总大小和压缩包大小来自清单，已处理大小、平均速度及剩余时间按百分比估算。使用内置 7-Zip 的默认 CPU 线程分配。

右键解压的每次任务在返回前，须等待本次工作线程退出，在界面线程销毁本次进度窗及进度条动画。成功、跳过、取消、预检失败和坏包报错都遵循这个顺序。清理不得提前派发其他窗口的延迟销毁事件。

右键菜单的 `Icon` 指向随包分发的应用图标 `assets/icons/ZipMerge.ico`（绝对路径），仅在 ico 缺失时回退到 exe；ProgID `DefaultIcon` 独立指向 `assets/icons/ZipMergeArchive.ico`。源码运行时 exe 是 python.exe，直接指向它只会显示 Python 的图标。

### 8.4 单实例机制

右键「添加到当前合并会话」的前提：ZipMerge 全局只有一个进程。

- 具名管道：QLocalServer 使用 `ZipMerge.SingleInstance`；
- 第二次启动时连接已运行实例，发送 JSON 参数（文件路径列表 + 动作 `open` / `addToSession`）后退出；
- 已运行实例按动作处理：`open` 在活动标签打开这些包；`addToSession` 写入活动标签的目标树，无活动标签时新建一个。

### 8.5 注册表布局汇总

| 用途 | 键路径 |
| --- | --- |
| ProgID | `HKCU\Software\Classes\ZipMerge.Archive` |
| 打开方式候选 | `HKCU\Software\Classes\.<ext>\OpenWithProgids` |
| 默认应用页可见性 | `HKCU\Software\RegisteredApplications` + `HKCU\Software\ZipMerge\Capabilities` |
| 右键（所有文件） | `HKCU\Software\Classes\*\shell\ZipMerge.AddToSession` |
| 右键（仅压缩包） | `HKCU\Software\Classes\SystemFileAssociations\.<ext>\shell\ZipMerge.Open` |
| 右键解压（仅压缩包） | `HKCU\Software\Classes\SystemFileAssociations\.<ext>\shell\ZipMerge.ExtractHere` |
| 多选及自选目录解压 | `HKCU\Software\Classes\AllFilesystemObjects\shell` 下的 ExtractSeparate、ExtractUnified、ExtractTo 三个 ZipMerge 命令，见 8.3 |
| 程序设置 | `HKCU\Software\ZipMerge`（QSettings） |

### 8.6 临时目录

- 默认 `%TEMP%\ZipMerge`，按会话分子目录；
- 每张标签页关闭时清理该会话的临时文件；
- 程序启动时扫除上次残留；
- 设置内可改位置、查看占用、手动清空。
- 临时交付包位于会话 `deliveries` 子目录；关闭标签或退出程序时始终清理，不受「随标签关闭自动清理」开关影响，异常退出残留由下次启动兜底。

### 8.7 卸载清理

- 卸载时优先调用 `ZipMerge.exe --unregister-all` 清除全部注册项；
- 若程序文件已被删除，则直接删除已知的 HKCU 注册表键路径，保证无残留。

---

## 9. 项目结构

```
ZipMerge/
  main.py                  # 入口 + --extract-here / --unregister-all + 启动参数解析
  run.bat                  # 开发期双击启动
  requirements.txt         # PySide6, Pillow（均已安装）
  PLAN.md                  # 本文件
  MEMORY.md                # 架构决策、平台约束、验证状态、已知死路
  AGENTS.md                # 项目规则
  config/
    sources.json           # 外部资产下载地址与校验哈希
  tools/
    fetch_vendor.py        # 下载并校验 7-Zip、图标字体、Inter 和 Noto Sans SC
    verify_7zip.py         # 校验 7z.exe 的编解码器清单
  vendor/7zip/             # 7z.exe, 7z.dll, license.txt
  assets/fonts/            # FluentSystemIcons-Regular.ttf, NotoSansSC, 码点表
  assets/icons/            # 应用图标、压缩包文件图标与高分辨率母版
  src/zipmerge/
    engine/sevenzip.py     # subprocess 封装 + -slt 解析
    core/                  # 会话、目标树、导入、导出、冲突、模板
    platform/              # winreg 关联 / 后缀 / 右键菜单、系统主题与强调色
    ipc/                   # 单实例服务与客户端
    ui/design/             # 令牌、QSS、图标字形、DWM 效果、动效
    ui/                    # 主窗口、标签、源包面板、目标树、预览（含波形）、导出栏、设置页
    util/                  # 路径、临时目录、设置
  installer/zipmerge.iss   # Inno Setup 脚本
  tests/                   # unittest（标准库）
```

---

## 10. 接口与数据结构

```python
list_entries(archive, password=None) -> list[ArchiveEntry]
extract_entries(archive, paths, out_dir, password=None) -> None
create_archive(out_path, fmt, src_dir, level=5, password=None) -> None
test_archive(archive, password=None) -> bool

ArchiveEntry(path, size, packed_size, is_dir, mtime, crc, encrypted)

TargetNode(name, kind, source, children)
SourceRef(kind, archive_path | disk_path, entry_path, source_id)

ExportPlan(root, mappings, conflicts)
Conflict(target_path, existing, incoming)
```

**服务类**

- `Settings`：QSettings 封装；
- `ShellIntegration`：注册、撤销、状态查询走同一入口，保证设置页与实际注册不会不一致；
- `ThemeService`：系统主题与强调色读取、变更监听。

**错误模型**：统一 `ArchiveError`（含原始 7-Zip 输出），UI 层转成本地化提示。

---

## 11. 打包与分发

**Interface language (0.1.11+).** Settings → General defaults to the Windows display language preference list. Match Simplified Chinese, Traditional Chinese (including Taiwan, Hong Kong and Macao), or English; use English if none match. An explicit selection overrides Windows on the next launch. Translate application text and Qt standard buttons; preserve user filenames, archive contents, passwords and naming-template tokens. The installer has its own language settings.

**Help and release history (0.1.15+).** Help contains a usage guide, update actions, an offline release history and a dedicated About dialog with the version, author and official project link. The update offer displays the verified changelog as plain text before download. On the first primary GUI launch after a version increase, show the current version’s bundled notes once, independently of the network or auto-check preference. Setup reads the previous executable version before replacement so upgrades from pre-0.1.15 builds are recognized. First installation, same-version reinstall and rollback do not by themselves announce an upgrade. Release history reads the versioned Markdown files in docs/releases.

**客户端签名更新**

- Windows x64 正式版使用 Meidios.Update.v1。客户端内置产品标识 `zipmerge`、平台 `windows-x64`、渠道 `stable` 与安装包名 `ZipMerge-Setup-{version}.exe`。PaidPlan 已在本地登记免费产品。MIT 开源、免登录、无试用期和设备数限制。未配置时保留离线更新记录，停用检查与下载，显示原因。GitHub 仍提供项目页与手动分发入口。
- `core/update_config.py` 的 `UPDATE_CONFIG` 仅在构建时绑定，字段对应 `UpdatePolicy`。将独立核对过的更新公钥、HTTPS 基址、安装包字节上限、支持的主版本和 0.x 许可开关写入正式构建。不得从偏好、命令行或远程响应覆盖。更新范围 0.x 和 1.x，开启 `includeZeroMajor`，大小上限 256 MiB。
- 设置提供自动选择、腾讯云、GitHub。自动模式独立验证两个来源，取最高受支持版本。同版本安装包的长度或摘要不同则停止更新。传输失败仅允许用另一条已验签、同版同包的来源从零重试。用户取消后不切换。单选来源时只检查该来源。
- 腾讯云使用独立 COS 路径 `/zipmerge/updates/`。GitHub 使用 `Meidios/ZipMerge` 最新正式 Release，正文尾部的 HTML 注释携带同一份签名清单的 Base64，标签必须与已签版本一致。旧版不具备该签名时仍可手动下载。两条通道都不能使用无签名数据发起应用内下载。
- 两端清单都不允许重定向。GitHub 安装包只接受由固定版本路径发起的一次 302 交接，限定 HTTPS、GitHub 发行 CDN、仓库 ID 1437910067 和资产路径。新请求不再跳转，不记录临时链接。腾讯云安装包始终禁止跳转。
- 客户端与独立探针共用下载逻辑。Qt 为腾讯云安装包选中 HTTP 代理时，后台线程通过该代理建立 CONNECT 隧道，用 Python 标准库校验 TLS 证书与主机名，分块读取。队列最多缓存 64 块，每块最多 64 KiB。Qt 主线程按序消费，取消、超时或关闭后丢弃后续数据。安装包空闲超时 30 秒，单次请求总时限 120 秒。代理在建立隧道时要求认证则交由 Qt 处理。清单、GitHub、直连、其他代理类型及自定义代理工厂沿用 Qt 网络栈。
- 从腾讯云固定基址获取 `latest.json`，最多 65536 字节，拒绝重定向。检查规范 UTF-8 JSON、单个 LF、产品、渠道、平台、版本范围、文件名、长度及摘要。Windows CNG 验证 P-256 签名后按数字段比较版本。同版、旧版、验签失败、清单不存在与网络错误分别处理。安装包路径由宿主按 `releases/{version}/{file}` 拼接。
- 主窗口在首次引导后按偏好自动检查，每进程最多一次。启动检查只提示可用版本，遵守跳过记录，不自动下载或安装。手动检查不受启动开关和跳过记录影响。自动模式有来源检查失败时显示来源及错误。更改来源使未确认的旧目标与迟到的回调失效。

**Windows 安装版一键更新**

1. 标题栏、帮助菜单和设置页共用一个任务。点击更新胶囊、手动发现新版或重试时显示当前版本、目标版本、平台、大小和已验签的纯文本说明。选择「立即更新」后自动完成下载至重启的流程。已复核的缓存包显示「重启更新」。设置页发起时说明将关闭设置并放弃未保存的偏好。「稍后」、Esc、外部点击和跳过均不启动安装包下载。
2. 每轮先取得并验证新清单。按产品、渠道、版本隔离安装包，先复核应用缓存，也兼容有对应版本记录的旧固定文件名。用户确认后可复用下载目录中的同名包，长度与 SHA-256 一致才复制到应用缓存，不改写、删除或执行用户原件。标题栏和设置页按实收字节显示进度，设置页可取消。关闭设置不终止任务。
3. 写盘队列最多 32 块，满时暂停读取。工作线程流式计算摘要，写入随机临时文件，核对长度和 SHA-256，刷盘、写入 Windows 互联网来源标记后原子替换，再复核磁盘内容。失败清理本次临时文件。取消、非法响应、摘要不符或本地写入失败均不换源。
4. 安装前复验签名、包内容、当前用户安装位置和宿主版本。复制独立的 `ZipMergeUpdater.exe` 到应用更新缓存并核对副本。助手锁定清单和安装包，校验目标版本、清单摘要与签名、安装包摘要及版本资源，准备完成才发出 READY。源码和非安装版不启动安装程序。
5. 单独保存全部标签、活动页、编辑状态和导出草稿，沿用无密码恢复记录。保存成功后主动中断导入扫描、文件统计、预览与可取消的前台任务，异步等待任务退出。保存、停止各限时 30 秒。保存失败、工作区变化、取消、超时或助手退出均中止交接，恢复编辑和未完成的扫描。普通关窗仍使用导出或放弃确认，确认期间变更工作区需重新确认。
6. 恢复索引持久化且主窗口接受关闭时才提交。助手最多等待提交 120 秒，收到取消或管道断开则退出。提交后等待宿主正常退出及同一安装位置的其他实例退出，再次校验后在原目录运行当前用户 Inno 安装程序。禁止强关其他程序和自动重启系统。安装成功并核实新版后清理本次安装包和清单，启动新版。安装失败保留缓存，原版本仍可用时尝试重新打开。
7. 启动时按索引恢复工作区。加密内容需重新输入密码，源文件缺失、变化或原扫描未完成时要求重新定位或确认。旧版恢复时提示更新未完成。新版确认升级后按版本清理助手副本并补偿清理被占用的文件，每次重试前重新核对缓存版本，避免误删其他版本。

**独立更新验收**

- 配置更新源后，`tools/build_release.py` 构建主程序时同时构建独立控制台程序。可单独运行 `python tools/build_update_probe.py`。完整归档在 `build/artifacts/zipmerge/python/<版本>/`，同版拒绝覆盖。不将验收程序放入客户端安装包。无正式更新源时常规构建明确跳过独立程序，单独验收返回非零。
- `MeidiosUpdateProbe.exe` 仅接受 `--meidios-update-probe-info` 或 `--meidios-update-probe`。前者离线报告真实版本，后者共用客户端网络、验签、版本判断和摘要校验逻辑。同版不下载，升级只校验数据流，不保存或启动安装包。

- **打包**：PyInstaller onedir（非 onefile，启动更快、无临时解包），排除 `QtWebEngine*`、`Qt3D*`、`QtQuick/QML`、`QtPdf`、`QtNetworkAuth` 和 GPL/商业许可的 `QtVirtualKeyboard` 等未用模块；关联的孤立 PDF、虚拟键盘插件也排除。安装后体积预期 120–180 MB。
- **发布许可**：`tools/prepare_release_legal.py` 按 `config/sources.json` 固定版本和哈希准备完整许可、对应源码与实际 FFmpeg 构建记录；`_internal/legal/` 必须随包分发，安装根目录另附 MIT 与许可入口。`verify_bundle.py` 校验声明和 FFmpeg DLL 哈希，禁止误收排除模块；同一 GitHub Release 提供许可 ZIP、对应源码 7z 和 SHA-256 校验和。
- **正式发布**　向发布分支推送时，GitHub Actions 只构建和验证。发布机签发更新清单并完成 COS 验收后，回读同版本签名清单和安装包，连同正式构建配套的许可、源码和摘要上传到 GitHub 草稿。核对附件和正文后公开。禁止覆盖已公开版本。
- **安装器**：Inno Setup 产出 `ZipMerge-Setup-x.y.z.exe`；
- **安装范围**：`%LOCALAPPDATA%\Programs\ZipMerge`，写 HKCU，全程免 UAC；
- **安装器职责**：放置文件与快捷方式，隐藏调用 `ZipMerge.exe --install-context-menus`，再以 `SHChangeNotify` + Windows 自带 `ie4uinit.exe` 通知 Shell 并重建当前用户图标缓存；实际 HKCU 写入仍全部由程序内 `ShellIntegration` 统一管理；
- **首次启动**：仅当安装器写入待引导标记时显示两步提示；便携/源码运行与之后普通启动保持静默。格式关联只登记候选；若用户要求设为默认但尚未登记，先登记全部受支持格式，再打开 Windows「默认应用」页由用户确认；
- **升级**时保留 QSettings、关联范围和右键菜单开关。安装器仍检查正在运行的 ZipMerge，安装后刷新命令路径和图标缓存。
- **卸载**：调用 `--unregister-all` 清理注册项，删除文件与快捷方式。

---

## 12. 测试与验收

### 12.1 单元测试

- `7z l -slt` 输出解析（中文名、目录项、加密标志）；
- 目标树移动 / 改名 / 删除 / 摊平 / 复制粘贴；
- 冲突检测与三种策略；
- 命名模板拼接、非法字符替换、版本递增、关键词建议；
- 设计令牌与 QSS 生成的键完整性；
- 注册表键生成与撤销（在临时 HKCU 子树中构造与清理）；
- 单实例参数 JSON 序列化。
- 临时交付包 generation 生命周期、过期状态、单文件 URL MIME 与仅复制拖放。
- 解压选择归一化、跨包输出分目录、同名包后缀、目标冲突预检、覆盖 / 跳过与后台取消。
- 源包 / 目标树拖出结构、父子去重、目录物化、中文路径、空目录、大小写冲突、取消清理与多条目 MIME。
- 验证 GIF 动图启动、切换停止与尺寸限制，以及源包列表模型重置后的选择恢复与整包操作。检查模板选择框宽度、下拉管理操作和相邻的编辑齿轮。

### 12.2 集成测试

脚本构造样本包（zip / 7z / tar.gz、中文文件名与中文目录名、深层嵌套、空文件夹、重名文件、带密码包）→ 导入 → 整理 → 导出 → 用 7z 重新列表并逐项比对文件集合与 SHA256；使用 libarchive 固定哈希样本验证 RAR4 / RAR5 的列表、完整性测试、目录/空目录识别、解压、拖出物化与合并导出；加密包密码流程；散文件与散文件夹节点导出；中文名临时 ZIP / 7z 的生成、解包与标签关闭清理；中文 ZIP 与带密码 7z 的整包 / 子集 / 多包解压、长目标路径及覆盖策略实测；源包列表整包和目标结构树所选条目分别拖到 Windows 资源管理器并核对落地结构与内容。

### 12.3 外观验收

- 深色 / 浅色 / 跟随系统三态切换正确且无样式残留；
- 系统强调色变化后界面同步；
- 窗口位置/大小、最大化状态、两套布局、全部分割比例及面板显隐在正常关闭后恢复；损坏几何配置不影响启动；
- 布局切换与密度切换；
- 系统关闭动画时无动效；
- 窗口圆角与 Mica 生效，不支持时降级正常；
- Windows 实窗用鼠标打开并关闭设置，再拖动主窗口，依次操作原生按钮。在普通和最大化状态下分别检查实际接收输入的窗口与按钮命中区域。
- 170% / 200% DPI 下无错位与图标模糊。

### 12.4 音频预览验收

WAV 信息栏能准确显示 `WAV · mono/stereo · 44.1/48kHz · 16/24bit · 文件大小`；其他格式显示能可靠取得的格式、声道与采样率，不臆造源位深。mono 绘制单行波形，stereo 的 L/R 峰值独立并绘制为上下双行，播放头贯穿全部声道且同步；wav / mp3 / flac / ogg 可解码，长音频（> 30 分钟）不卡顿，异常 / 损坏文件给出提示而非崩溃。

### 12.4.1 视频预览验收

选中磁盘或已提取的包内视频只设置媒体 source，不自动播放且不得阻塞主界面；无需点击额外按钮，直接按空格即可开始播放。中文文件名 H.264/AAC MP4 从磁盘与中文名 zip / 7z 中均能显示有效画面；播放、暂停、拖动、音量、静音、全屏和 Esc 正常。超过自动提取阈值的包内视频不自行提取；切换文件会停止旧媒体并取消旧提取任务。MOV / AVI / MKV 做容器烟雾测试，损坏文件或不支持编码显示错误并可用系统默认程序打开。

### 12.5 系统集成验收

验收首次安装时，检查单选、多选和混选时各右键命令的适用范围及首次引导。格式关联和默认应用的四种选择组合均须验证，其中「设为默认」进入 Windows 确认页面。核对打开方式候选、系统默认应用列表、「显示更多选项」中的菜单名称与实际执行结果。撤销及卸载应清除对应键。覆盖安装保留用户关闭的菜单并刷新图标。

### 12.6 中文编码验收

导出包分别用 Windows 资源管理器、7-Zip、Bandizip 打开确认无乱码。zip 文件名默认按 UTF-8 写入；若实测资源管理器出现乱码，则提供「兼容旧系统」开关并记录结论。

### 12.7 长路径与大体量

超 260 字符路径与多 GB 素材下验证导出与预览不崩。

Temporary archive preview: the delivery card opens a dedicated read-only Qt window. A background worker uses bundled 7-Zip to list the actual generated ZIP/7z and displays names, directories, file sizes, and counts. Output passwords remain in session memory and are supplied to listing encrypted 7z headers. There is no external default-handler call, session import, extraction, file execution, editing, or drag export from this window. Stale/missing output remains unavailable; listing errors appear in the inspector, and closing it cancels an active listing before destroying the worker.

### 12.8 手动端到端

用 `项目xxx_SFX_20260910_Demo_V1.zip` 与 `0910项目xxx_vo_demo.7z` 跑完整流程，确认产出符合 `项目xxx_需求名_SFX&VO_20260910_V1.zip`；完成一次安装 → 使用 → 卸载全周期验收。

临时交付另做一次 Windows 拖出验收：生成后拖到资源管理器与至少一个真实发送客户端，确认复制动作、文件名与内容正确；关闭标签后临时源包删除，已复制到外部的文件保留。

Tree drag acceptance covers whole archives, partial directories, multiple sources, renamed target structures and cancellation during slow preparation. Native format queries/enumeration and private in-app payload reads must not materialize files. An actual external CF_HDROP request must receive complete files on its first successful return, with copy-only semantics and cache reuse. Verify cold-cache physical drops to both an Explorer folder and the desktop; programmatic Shell copy alone does not close that acceptance item. GIF 用包内与磁盘多帧样本确认自动播放、缩放及切换后停止。

### 12.9 RAR 验收边界

RAR4 / RAR5 单卷普通包已用真实固定样本自动回归。加密 RAR、多卷 RAR、恢复记录和损坏分卷仍需补充合法可分发的真实样本；遇到当前 7-Zip 解码器不支持的 RAR 特性时，应显示 `ArchiveError`，不得崩溃或改写源包。

---

## 13. 假设与默认值

- 默认输出格式 `zip`、压缩级别标准（5）、输出不加密；
- 默认主题跟随系统、强调色跟随系统、密度舒适；
- 首次启动布局：按窗口宽度自动选三栏或两栏；
- 多标签写入规则：右键命令写入当前活动标签，无活动标签时新建；同一包在不同标签互不影响，不做跨标签去重；
- 只从压缩包、散文件、文件夹导入；目标树始终为虚拟结构；
- 运行期不新增任何第三方 Python 依赖；
- 开发期使用 7-Zip 26.06、Fluent UI System Icons、Inter、Noto Sans SC 和标题栏 SVG。下载源与许可文件一并入库，构建脚本校验哈希。

---

## 14. 风险与待验证项

| 项 | 说明 | 处理 |
| --- | --- | --- |
| 默认打开方式无法静默设置 | 系统硬约束 | 已设计为「注册 + 引导确认」，需在验收中实测用户操作路径 |
| zip 中文文件名兼容性 | utf-8 与本地代码页的历史差异 | 默认 UTF-8，实测乱码则加兼容开关 |
| RAR 特殊特性 | RAR4 / RAR5 单卷普通包已通过；加密、多卷与恢复记录未覆盖 | 依赖内置 7-Zip 只读解码；补充合法固定样本后加入回归，不提供 RAR 写入 |
| 磁盘空间 | 候选体积取决于压缩率，其他进程也会写盘 | 提交前验证，保留原交付包。直接解压遇错提示已落地文件 |
| 来源检测 | 首次目录扫描以读到的状态为准，原地改写且保留大小、身份和时间可能漏检 | 读取和提交阶段复查，成品与清单比对 |
| 会话恢复 | 崩溃前最后几秒或写入失败时可能有未保存修改 | 以最近一次有效快照为准，重新确认来源和加密 |
| 7-Zip 授权 | 7z.exe / 7z.dll 为 LGPL | 随包分发 license.txt，安装包附带第三方许可说明 |
| DWM Mica 兼容性 | 旧系统 / 虚拟机不支持 | 静默降级纯色背景 |
| 波形解码性能 | 长音频首次解析耗时 | 哈希缓存 + 多级降采样，必要时异步渐进绘制 |

---

## 15. 建议实施顺序

1. **文档与仓库**：初始化 git，写入本方案、`MEMORY.md`、`AGENTS.md`；
2. **引擎层**：7-Zip 资产获取与校验脚本、`list / extract / create / test` 封装、`-slt` 解析 + 单元测试；
3. **设计系统**：令牌表、QSS 生成、图标字形加载、主题服务、DWM 效果、动效工具；
4. **核心模型**：目标树、会话、导入语义、冲突检测、命名模板 + 单元测试；
5. **主界面**：主窗口、标签、源包面板、目标树视图与拖拽交互、撤销栈、导出栏；
6. **预览模块**：文本、图片，再接入音频播放与波形；
7. **导出链路**：暂存区管理、分源提取、结构落地、打包与比对测试；
8. **系统集成**：注册表服务、设置页、单实例与右键联动；
9. **打包安装**：PyInstaller 配置、Inno Setup 脚本、安装卸载与关联注册全周期验收；
10. **端到端验收**：用真实交付场景跑通并记录结论。

---

*本文档为实施规格。实施过程中若与原假设不符，须同步修订本文件并在 `MEMORY.md` 记录调整原因。*
