# Instagram Reels 去水印与剪片尾

一个适用于 macOS 和 Windows 的 Codex Skill。可处理单个视频或文件夹，默认去除换位的 Instagram 图标和账号水印，并剪去已确认的平台片尾。处理脚本在本机运行，保留原片。

## 在 Codex 中安装

在终端运行下面的命令，或让 Codex 代为执行。请先确认来源并查看脚本。建议使用 Node.js 22.20 或更新版本和 Git。

```sh
npx skills add tikpen/reels-skills --skill instagram-watermark-remover -a codex -g
```

如果已经下载并解压本仓库，在包含本文件的目录中也可以运行下面的命令。

```sh
npx skills add . --skill instagram-watermark-remover -a codex -g
```

这会将技能安装到当前用户的 Codex 环境。若已装过同名技能，先确认是否有要保留的本地修改。也可在 Codex 中让 `$skill-installer` 从本仓库的 `skills/instagram-watermark-remover` 目录安装。任选一种方式即可。

## 使用

给 Codex 指定本地视频文件或文件夹，再输入以下任意一句。

```text
$instagram-watermark-remover
$instagram-watermark-remover 批量去水印
$instagram-watermark-remover 去水印，保留片尾
$instagram-watermark-remover 只剪片尾
$instagram-watermark-remover 只检测，不导出
```

## 运行环境

安装 Skill 只会复制技能文件。处理视频还需要 Python 3、NumPy 和 FFmpeg（含 ffprobe 和 libx264）。可以让 Codex 运行本技能的 `--check` 来检查环境。缺依赖时再参考以下步骤。

### macOS

已安装 Homebrew 时可在终端运行所需的命令。

```bash
brew install ffmpeg python
python3 -m venv "$HOME/.venvs/ig-reels"
"$HOME/.venvs/ig-reels/bin/python3" -m pip install numpy
/bin/bash "$HOME/.agents/skills/instagram-watermark-remover/scripts/run.command" --check
```

### Windows

安装 [Python 3](https://www.python.org/downloads/windows/) 后，在 PowerShell 中逐行执行需要的命令。

```powershell
py -3 -m venv "$HOME\.venvs\ig-reels"
& "$HOME\.venvs\ig-reels\Scripts\python.exe" -m pip install numpy
winget install "FFmpeg (Essentials Build)"
```

若没有 winget，可从 [FFmpeg 下载页](https://ffmpeg.org/download.html) 选择 Windows 构建，将 ffmpeg.exe 和 ffprobe.exe 所在目录加入 PATH。重开 PowerShell 后检查。

```powershell
& "$HOME\.agents\skills\instagram-watermark-remover\scripts\run.cmd" --check
```

上述检查路径适用于用 npx 全局安装的情况。若通过其他方式安装，请按实际目录运行对应脚本。

## 输出与限制

- 支持常见的 SDR、固定帧率、竖屏或方形 MP4、MOV、M4V。批量处理只扫描所选文件夹的第一层。
- Mac 默认保存至 `~/Movies/Instagram 成品`，如已有 `~/Desktop/快捷指令/去水印视频/已去片尾` 则优先使用。Windows 保存至 `%USERPROFILE%\Videos\Instagram 成品`。可指定其他目录。
- 未确认平台片尾时保留原结尾。复杂画面可能留下修复痕迹，请复查标有“待复查”的成品。
- 处理脚本不会上传视频。请只处理你有权编辑的内容。

[Skills 命令行说明](https://github.com/vercel-labs/skills) · [Codex Skills 文档](https://developers.openai.com/codex/skills/)
