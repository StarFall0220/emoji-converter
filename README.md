# 表情转换

**把 QQ / 微信表情批量转换成 GIF 的 Windows 桌面工具。**

一个纯本地的 Tkinter + Pillow 小工具：自动发现本机 QQ NT / 微信 3.x 的收藏表情缓存，批量转成标准 GIF，并生成预览图、报告和完整清单。

![界面预览](gui_preview.png)

[![Windows](https://img.shields.io/badge/Windows-10%20%2F%2011%20x64-blue)](#)
[![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](#)
[![Version](https://img.shields.io/badge/release-v1.7.1-3B5BDB)](#)
[![Latest Release](https://img.shields.io/github/v/release/StarFall0220/emoji-converter)](https://github.com/StarFall0220/emoji-converter/releases/latest)

## 功能特性

- **一键批量转换**：PNG / JPG / WebP / BMP / APNG 转 GIF，GIF 原样复制
- **自动探测缓存**：自动列出 QQ NT 收藏表情、QQ NT 系统表情、微信 3.x 收藏表情
- **自定义文件夹**：任意表情目录也能选，目录会记住
- **设置记忆**：自动恢复上次选择的来源、输出目录和四个转换开关
- **后台搜索其他磁盘**：D: / E: 等固定磁盘里寻找 `personal_emoji`、`BaseEmojiSyastems`、`CustomEmotion`
- **读取 QQ 配置路径**：解析 `UserDataInfo.ini` 的 `UserDataSavePath`
- **清晰的主题界面**：云白 + 靛蓝配色，圆角卡片、线性图标、深色文字、薄荷绿点缀
- **高分屏 DPI 感知**：Windows 125% / 150% 缩放下仍保持文字和图形清晰
- **进度与结果**：实时进度条、已转换 / 重复 / 失败 / 不支持统计
- **结果快捷操作**：一键打开输出文件夹、查看预览图、报告和日志
- **保持原始编号顺序**：按来源文件名自然排序（`1、2、10`，不会变成 `1、10、2`），输出编号、预览和报告顺序一致
- **高质量 GIF 编码**：逐帧自适应 255/256 色最优调色板，保持原始分辨率
- **本地优先**：不上传文件、不修改 QQ / 微信缓存目录

## 支持范围

| 来源 | 支持情况 | 说明 |
| --- | --- | --- |
| QQ NT 9.x 收藏表情 | ✅ 支持 | `nt_qq\nt_data\Emoji\personal_emoji` |
| QQ NT 9.x 系统表情 | ✅ 支持 | `nt_qq\nt_data\Emoji\BaseEmojiSyastems`，优先 APNG 动图 |
| 微信 **3.9.x 及更早的 3.x** | ✅ 支持 | `WeChat Files\<wxid>\FileStorage\CustomEmotion` |
| 微信 **4.x** | ❌ 暂无法直接转换 | 数据已加密；界面中已明确标注 |
| 微信表情商店专辑 | ❌ | 加密专有格式 |
| QQ 商店表情 marketface | ❌ | 带混淆，涉及商店内容版权 |
| 系统内置小黄脸 | ❌ | 不是独立图片文件 |
| 带声音的表情 | ⚠️ 仅图片 | GIF 不带声音 |

## 下载安装

请前往 [Releases](https://github.com/StarFall0220/emoji-converter/releases/latest) 下载最新版：

- **安装版**：`emoji-converter-Setup-1.7.1.exe`
  - 中文安装向导，默认安装到当前用户目录 `%LOCALAPPDATA%\Programs\表情转换`
  - 可选创建桌面快捷方式，带开始菜单快捷方式和卸载项
- **绿色版**：`emoji-converter-Portable-1.7.1.zip`
  - 解压后运行 `表情转换\表情转换.exe`
- **源码包**：`emoji-converter-Source-1.7.1.zip`
- 不需要单独安装 Python

> 建议把程序放在有写入权限的普通文件夹中运行；不要放在 `Program Files` 或只读目录。

## 快速开始

1. 双击 `表情转换.exe` 启动程序。
2. 在左侧「常用缓存目录」选择自动探测到的目录，或点击「自定义文件夹」手动选择。
3. 输出目录默认是程序旁边的 `output\`，可点「更改」修改。
4. 点击「开始转换」。
5. 完成后点击「打开输出文件夹」查看结果。

### 输出文件

每次转换会在输出目录生成：

- `*.gif`：转换结果
- `preview.png`：前 120 张的首帧预览拼图
- `report.txt`：中文转换报告
- `manifest.json`：机器可读清单（路径、格式、尺寸、帧数、哈希、状态等）

输出 GIF 的文件名带有按扫描顺序生成的四位编号（如 `prefix_0001_xxxxxxxx.gif`），在资源管理器中按名称排序时会保持同一顺序。

> 排序依据是**来源文件名**：编号命名的小表情包会按 `1、2、10` 的自然顺序输出。QQ / 微信收藏面板里的排列（包括手动“移到最前”）保存在客户端的加密数据库中，缓存文件夹本身不包含这份顺序信息，程序目前不读取该数据库。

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

## 开发

### 环境要求

- Windows 10 / 11 x64
- Python 3.12
- Pillow 10+

```powershell
python -m pip install -r requirements.txt
python sticker_gif_gui.py
```

### 运行测试

```powershell
python -m unittest discover -s tests -q
```

当前覆盖 12 个自动化测试：格式嗅探、透明 PNG 转 GIF、APNG 帧时长、GIF 原样复制、去重、失败不中断、缩略图目录跳过、QQ 系统表情变体筛选、QQ 系统表情变体单份导出、临时文件权限失败快速返回、自然排序和输出编号顺序。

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

生成：`release\表情转换-Setup-1.7.1.exe`

## 项目结构

```text
sticker-to-gif/
├── sticker_gif_gui.py      # Tkinter 桌面界面
├── convert_to_gif.py       # 扫描、格式识别、GIF 转换、去重、并发
├── tests/                  # 自动化测试
├── installer.iss           # Inno Setup 安装脚本
├── app_icon.ico            # 可执行文件/安装程序图标
├── app_icon.png            # 界面内置图标
├── gui_preview.png         # 界面预览图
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
- 程序只读取本地文件，不上传任何文件或账号信息。
