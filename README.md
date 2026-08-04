# video-digest

一个 Claude Code / Cursor Agent Skill：**把视频/播客变成可读的转录文本，再基于它快速总结和问答**——节省时间，快速"看完"一个视频。

贴一个 YouTube / B站 / 播客链接，或一个本地媒体文件，即可获得带时间戳的转录 Markdown，然后让 AI 总结要点、提取关键信息、按时间戳引用回答追问。

## 特性

- **字幕优先**：YouTube/Bilibili 等 30+ 平台（yt-dlp）优先抓取原生字幕，秒级完成，不下载视频
- **Whisper 兜底**：无字幕的视频/播客/本地音频 → Faster-Whisper 本地转录（数据不出机器）
- **统一产物**：所有来源输出同一种带 `[mm:ss]` 时间戳的 Markdown 格式
- **结果缓存**：同一 URL 重复提取秒回，无需重新下载或转录（`--refresh` 强制刷新）
- **模型可选**：`--model tiny|base|small|medium|large` 或本地模型路径，按需权衡速度与准确率
- **跨平台**：macOS / Linux / Windows

## 安装

### 1. 安装 skill

把本仓库的 `video-digest/` 目录拷贝到你的 skill 目录：

```bash
# 个人级（所有项目可用）
mkdir -p ~/.claude/skills
cp -r video-digest ~/.claude/skills/

# 或项目级（仅当前项目）
cp -r video-digest .claude/skills/
```

Cursor 用户放到 `~/.cursor/skills/` 或 `.cursor/skills/` 同理。

### 2. 安装依赖

需要 Python 3.9+、ffmpeg 和两个 pip 包：

```bash
# ffmpeg（三选一）
brew install ffmpeg                                  # macOS
sudo apt install ffmpeg                              # Debian/Ubuntu
winget install Gyan.FFmpeg                           # Windows

# Python 依赖
pip install -r requirements.txt    # yt-dlp + faster-whisper
```

## 使用

```bash
python scripts/extract.py "https://youtu.be/..."          # URL（字幕优先）
python scripts/extract.py ./video.mp4                     # 本地视频/音频
python scripts/extract.py ./notes.txt                     # 已有文本直接分析

# 常用参数
python scripts/extract.py URL --lang zh                   # 提示 Whisper 语言
python scripts/extract.py URL --model small               # 选择转录模型
python scripts/extract.py URL --refresh                   # 忽略缓存重新提取
python scripts/extract.py URL -o out.md                   # 指定输出路径
```

输出默认是当前目录的 `transcript.md`。拿到转录后，直接让 AI 基于它总结要点、回答追问即可。

## 工作原理

```
URL / 本地文件
  ├─ 有平台字幕？ ──→ 抓字幕 → 解析为 Markdown（秒级）
  └─ 无字幕？     ──→ 下载音频 → ffmpeg 归一化 → Whisper 转录
                          ↓
              统一的 transcript.md（[mm:ss] 时间戳）
                          ↓
              对话式分析：总结、要点、按时间戳引用问答
```

详细设计见 [SKILL.md](SKILL.md)（skill 说明书）和 `scripts/`（自包含的提取脚本，无外部依赖，可单独使用）。

## 平台说明

- **抖音**：yt-dlp 要求新鲜 cookie（`--cookies` / `--cookies-from-browser`），且无独立字幕轨道，走 Whisper 转录路径
- 缓存目录：macOS/Linux 在 `~/.cache/video-digest/`，Windows 在 `%LOCALAPPDATA%\video-digest\`，可用环境变量 `VIDEO_TRANSCRIPT_CACHE` 覆盖

## License

Apache-2.0，见 [LICENSE](LICENSE)。