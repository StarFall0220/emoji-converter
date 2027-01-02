# 表情转换

**把 QQ / 微信表情批量转换成 GIF 的 Windows 桌面工具。**

一个纯本地的 Tkinter + Pillow 小工具：自动发现本机 QQ NT / 微信 3.x 的收藏表情缓存，批量转成标准 GIF，并生成预览图、报告和完整清单。QQ NT 收藏会优先读取 QQ 收藏面板的真实顺序。

![界面预览](gui_preview.png)

![转换设置：新增「读取 QQ 收藏面板顺序」](settings_preview.png)

[![Windows](https://img.shields.io/badge/Windows-10%20%2F%2011%20x64-blue)](#)
[![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](#)
[![Version](https://img.shields.io/badge/release-v1.9.0-3B5BDB)](#)
[![Latest Release](https://img.shields.io/github/v/release/StarFall0220/emoji-converter)](https://github.com/StarFall0220/emoji-converter/releases/latest)

## 功能特性

- **一键批量转换**：PNG / JPG / WebP / BMP / APNG 转 GIF，GIF 原样复制
- **自动探测缓存**：自动列出 QQ NT 收藏表情、QQ NT 系统表情、微信 3.x 收藏表情
- **自定义文件夹**：任意表情目录也能选，目录会记住
- **设置记忆**：自动恢复上次选择的来源、输出目录和六个转换开关
- **后台搜索其他磁盘**：D: / E: 等固定磁盘里寻找 `personal_emoji`、`BaseEmojiSyastems`、`CustomEmotion`
- **读取 QQ 配置路径**：解析 `UserDataInfo.ini` 的 `UserDataSavePath`
- **清晰的主题界面**：云白 + 靛蓝配色，圆角卡片、线性图标、深色文字、薄荷绿点缀
- **高分屏 DPI 感知**：Windows 125% / 150% 缩放下仍保持文字和图形清晰
- **进度与结果**：实时进度条、已转换 / 重复 / 失败 / 不支持统计
- **结果快捷操作**：一键打开输出文件夹、查看预览图、报告和日志
- **按 QQ 收藏面板顺序输出**：读取本机 QQ 收藏排序，包含手动“移到最前”后的顺序；输出编号、预览和报告与客户端一致
- **保留文件名自然顺序**：非 QQ 收藏或关闭排序读取时，按来源文件名自然排序（`1、2、10`，不会变成 `1、10、2`）
- **可选超大表情压缩**：勾选后，最长边超过 1024px 或文件超过 1MB 的表情会自动缩小、降色；仍超出时抽帧。默认关闭，不影响小图
- **高质量 GIF 编码**：逐帧自适应 255/256 色最优调色板，保持原始分辨率
- **本地优先**：不上传文件、不修改 QQ / 微信缓存目录

## 支持范围

| 来源 | 支持情况 | 说明 |
| --- | --- | --- |
| QQ NT 9.x 收藏表情 | ✅ 支持 | `nt_qq\nt_data\Emoji\personal_emoji`；支持读取客户端收藏面板顺序 |
| QQ NT 9.x 系统表情 | ✅ 支持 | `nt_qq\nt_data\Emoji\BaseEmojiSyastems`，优先 APNG 动图 |
| 微信 **3.9.x 及更早的 3.x** | ✅ 支持 | `WeChat Files\<wxid>\FileStorage\CustomEmotion` |
| 微信 **4.x** | ❌ 暂无法直接转换 | 数据已加密；界面中已明确标注 |
| 微信表情商店专辑 | ❌ | 加密专有格式 |
| QQ 商店表情 marketface | ❌ | 带混淆，涉及商店内容版权 |
| 系统内置小黄脸 | ❌ | 不是独立图片文件 |
| 带声音的表情 | ⚠️ 仅图片 | GIF 不带声音 |

## 下载安装

请前往 [Releases](https://github.com/StarFall0220/emoji-converter/releases/latest) 下载最新版：

- **安装版**：`emoji-converter-Setup-1.9.0.exe`
  - 中文安装向导，默认安装到当前用户目录 `%LOCALAPPDATA%\Programs\表情转换`
  - 可选创建桌面快捷方式，带开始菜单快捷方式和卸载项
- **绿色版**：`emoji-converter-Portable-1.9.0.zip`
  - 解压后运行 `表情转换\表情转换.exe`
- **源码包**：`emoji-converter-Source-1.9.0.zip`
- 不需要单独安装 Python

> 建议把程序放在有写入权限的普通文件夹中运行；不要放在 `Program Files` 或只读目录。

## 快速开始

1. 双击 `表情转换.exe` 启动程序。
2. 在左侧「常用缓存目录」选择自动探测到的目录，或点击「自定义文件夹」手动选择。
3. 输出目录默认是程序旁边的 `output\`，可点「更改」修改。
4. 点击「开始转换」。
5. 完成后点击「打开输出文件夹」查看结果。

> 选择 QQ NT 收藏表情时，**第一次**转换需要 QQ 正在运行并已登录，程序会读取并安全缓存本机排序密钥（通常约半分钟）。之后即使 QQ 关闭也可读取。可在右上角「转换设置」中关闭「读取 QQ 收藏面板顺序」。

> 如果某些表情在微信/QQ 里提示过大，打开右上角「转换设置」，勾选 **「压缩超大表情」** 后再转换。该开关默认关闭，只有勾选后才会压缩。

### 输出文件

每次转换会在输出目录生成：

- `*.gif`：转换结果
- `preview.png`：前 120 张的首帧预览拼图
- `report.txt`：中文转换报告
- `manifest.json`：机器可读清单（路径、格式、尺寸、帧数、哈希、状态等）

输出 GIF 的文件名带有按扫描顺序生成的四位编号（如 `prefix_0001_xxxxxxxx.gif`），在资源管理器中按名称排序时会保持同一顺序。

> **QQ NT 收藏**优先按 QQ 收藏面板的真实顺序输出（含“移到最前”），包括从本机 `emoji.db` 的收藏排序字段读取后排序；读取失败会在界面明确提示并回退到文件名顺序。
>
> 其他来源（例如微信 3.x 收藏、手动选择的普通文件夹）按**来源文件名**自然排序，小编号会按 `1、2、10` 的顺序输出。微信 3.x 收藏面板顺序目前尚未读取。

命令行转换同样默认尝试读取 QQ 收藏面板顺序；加上 `--filename-order` 可以强制只按来源文件名排序。加上 `--compress-large` 可开启超大表情压缩；图形界面对应的是「转换设置」里的开关。

### 超大表情压缩

在「转换设置」勾选 **「压缩超大表情」** 后，程序使用以下保守兼容目标：

- 最长边不超过 **1024px**
- 单个 GIF 文件不超过 **1MB**

只对超过限制的表情启用压缩；未超过限制的小 GIF 会原样复制，不会重新编码。

压缩时优先保留完整画面和动画帧，依次尝试：

1. 按比例缩小到 1024px 以内（保持原宽高比，不裁切）
2. 减少 GIF 调色板颜色
3. 必要时抽取部分动画帧，并合并显示时长以保持总播放时长

透明背景和循环播放会保留。极端情况下表情可能变成单帧静态图，具体信息可在 `manifest.json` 对应条目的 `compression` 字段和报告中查看。该目标是面向微信/QQ **个人自定义表情** 的保守兼容值，不是微信表情商店的上架素材规范。

## 缓存目录在哪里

### QQ NT

```text
文档\Tencent Files\<QQ号>\nt_qq\nt_data\Emoji\personal_emoji
文档\Tencent Files\<QQ号>\nt_qq\nt_data\Emoji\BaseEmojiSyastems
```

程序还会读取 QQ 配置：

```text
C:\Users\Public\Documents\Tencent\QQ\UserDataInfo.ini
```

找到其中的 `UserDataSavePath` 来自动定位自定义保存位置。

> QQ 收藏表情需要先在 QQ 里打开表情面板并翻到底，让本地缓存加载完成。

### 微信 3.9.x 及更早的 3.x

```text
文档\WeChat Files\<wxid>\FileStorage\CustomEmotion
```

### 自定义位置

如果 QQ / 微信把缓存改到了别的目录，或者自动搜索没找到：

1. 点击「自定义文件夹」手动选择
2. 下次启动程序会自动记住

也可以点击「刷新」重新扫描自动探测位置和其他固定磁盘。

## 常见问题

### 为什么 QQ 收藏表情看起来会卡住？

旧版本在某些不可写的输出目录会反复重试创建临时文件。现在已修复：不可写目录会立即提示，不会再卡住。

### 第一次转换 QQ 收藏时为什么要等半分钟？

QQ 把收藏面板顺序保存在加密的 `emoji.db` 中，解锁密钥只存在于已登录 QQ 的进程内存里。程序只在第一次读取时扫描本机 QQ 进程中的短密钥候选，并用目标数据库验证；**不会解析或保存聊天记录、不会上传、不会修改 QQ 数据目录**。

读取成功后，密钥会用 Windows DPAPI 加密并保存为 `%APPDATA%\StickerGIF\qq_order_key.dpapi`，仅当前 Windows 用户可解密。之后可以直接离线读取收藏顺序。该功能可在「转换设置」中关闭。

如果没有检测到 QQ 或读取失败，转换仍会继续，但会明确提示并回退到文件名自然顺序；不会静默冒充 QQ 面板顺序。

### 为什么提示微信 4.x 暂无法转换？

微信 4.x 使用加密数据库，表情数据无法直接读取。程序目前在缓存列表和「转换设置」中明确标注：

> 微信 4.x 暂无法转换 · 仅支持 3.9.x 及更早的 3.x 版本

请先在微信中手动另存/转发，或使用其他导出方式得到图片后，再用「自定义文件夹」转换。

### 打开输出文件夹报 WinError 5？

新版已改为直接调用 `explorer.exe` 打开文件夹，失败时会把路径复制到剪贴板。

### 转换后画质会变差吗？

- 已经是 GIF 的文件会原样复制，不会二次压缩
- 其他格式转 GIF 时使用逐帧自适应调色板，保持原始分辨率
- GIF 本身最多 256 色，这是格式限制

### 界面里会显示别人的 QQ 号吗？

不会同步任何账号数据。程序只显示当前电脑本地缓存目录名中已有的 QQ 号 / 微信账号目录名，且不会上传。

### 设置保存在哪里？

- 优先进程同目录的 `settings.json`
- 如果该目录不可写，则保存在 `%APPDATA%\StickerGIF\settings.json`

QQ 排序密钥缓存单独保存在 `%APPDATA%\StickerGIF\qq_order_key.dpapi`，使用 Windows DPAPI 加密，不写入 `settings.json`、日志或输出目录。

## 开发

### 环境要求

- Windows 10 / 11 x64
- Python 3.12
- Pillow 10+
- cryptography 41+

```powershell
python -m pip install -r requirements.txt
python sticker_gif_gui.py
```

### 运行测试

```powershell
python -m unittest discover -s tests -q
```

当前覆盖 23 个自动化测试：格式嗅探、透明 PNG 转 GIF、APNG 帧时长、GIF 原样复制、去重、失败不中断、缩略图目录跳过、QQ 系统表情变体筛选、QQ 系统表情变体单份导出、临时文件权限失败快速返回、自然排序和输出编号顺序，以及 QQ 排序数据库解密/WAL 回放、DPAPI 缓存、收藏面板顺序、回退提示、超大表情压缩和抽帧时长合并。

### 构建 Windows 可执行文件

```powershell
python -m pip install pyinstaller
pyinstaller --noconfirm --clean --windowed --onefile --runtime-tmpdir . `
  --name "表情转换" --icon app_icon.ico --add-data "app_icon.png;." sticker_gif_gui.py
```

### 制作安装程序

需要安装 [Inno Setup 6](https://jrsoftware.org/isinfo.php)，然后执行：

```powershell
ISCC.exe installer.iss
```

生成：`release\表情转换-Setup-1.9.0.exe`

## 项目结构

```text
sticker-to-gif/
├── sticker_gif_gui.py      # Tkinter 桌面界面
├── convert_to_gif.py       # 扫描、格式识别、GIF 转换、去重、并发
├── client_order.py         # QQ 收藏面板顺序、emoji.db 解密和本机密钥缓存
├── tests/                  # 自动化测试
├── installer.iss           # Inno Setup 安装脚本
├── app_icon.ico            # 可执行文件/安装程序图标
├── app_icon.png            # 界面内置图标
├── gui_preview.png         # 界面预览图
├── settings_preview.png    # 转换设置预览图（含 QQ 收藏面板顺序开关）
├── 使用说明.txt             # 便携版随附说明
├── run_gui.bat             # 源码方式启动 GUI
├── run.bat                 # 源码方式命令行转换
├── requirements.txt
├── CHANGELOG.md
└── README.md
```

## 更新日志

请查看 [CHANGELOG.md](CHANGELOG.md)。

## 声明

- 本项目是独立开发工具，与腾讯 / 微信 / QQ 官方无关。
- 程序只读取本地表情缓存和读取 QQ 收藏顺序所需的本机数据库资料，不上传任何文件或账号信息。
- 读取 QQ 收藏顺序时，会从本机已登录的 QQ 进程获取数据库密钥候选，只用于解密收藏排序表；密钥以 Windows DPAPI 加密缓存，可在转换设置关闭该功能。
