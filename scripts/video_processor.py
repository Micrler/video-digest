import asyncio
import logging
import re
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Optional

import yt_dlp

logger = logging.getLogger(__name__)

# VTT 时间行：MM:SS(.mmm) 或 HH:MM:SS(.mmm)
_VTT_TIMING_RE = re.compile(
    r"(\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d+)?)\s*-->\s*"
    r"(\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d+)?)"
)
# SRT 时间行：HH:MM:SS,mmm（要求完整精度）
_SRT_TIMING_RE = re.compile(
    r"(\d{1,2}:\d{2}:\d{2}[.,]\d+)\s*-->\s*(\d{1,2}:\d{2}:\d{2}[.,]\d+)"
)

class VideoProcessor:
    """视频处理器，使用yt-dlp下载和转换视频"""
    
    def __init__(self):
        self.ydl_opts = {
            'format': 'bestaudio/best',  # 优先下载最佳音频源
            'outtmpl': '%(title)s.%(ext)s',
            'postprocessors': [{
                'key': 'FFmpegExtractAudio',
                # 直接在提取阶段转换为单声道 16k（空间小且稳定）
                'preferredcodec': 'm4a',
                'preferredquality': '192'
            }],
            # 全局FFmpeg参数：单声道 + 16k 采样率 + faststart
            'postprocessor_args': ['-ac', '1', '-ar', '16000', '-movflags', '+faststart'],
            'prefer_ffmpeg': True,
            'quiet': True,
            'no_warnings': True,
            'noplaylist': True,  # 强制只下载单个视频，不下载播放列表
            'retries': 10,  # Python API 不会自动套用 CLI 的下载重试默认值
        }

    async def normalize_local_media_to_m4a(self, input_path: Path, output_dir: Path) -> str:
        """
        将本地上传的音视频转为单声道 16kHz AAC m4a，供 Faster-Whisper 使用（与 yt-dlp 后处理参数对齐）。
        """
        output_dir.mkdir(parents=True, exist_ok=True)
        unique_id = str(uuid.uuid4())[:8]
        out_path = output_dir / f"upload_norm_{unique_id}.m4a"

        cmd = [
            "ffmpeg", "-y", "-nostdin", "-i", str(input_path.resolve()),
            "-vn", "-ac", "1", "-ar", "16000",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
            str(out_path.resolve()),
        ]

        def _run():
            r = subprocess.run(cmd, capture_output=True, text=True)
            if r.returncode != 0:
                err = (r.stderr or r.stdout or "").strip()
                raise Exception(f"FFmpeg 转换失败: {err[:800]}")
            if not out_path.exists():
                raise Exception("FFmpeg 未生成输出文件")

        await asyncio.to_thread(_run)
        return str(out_path)
    
    async def fetch_subtitles(self, url: str, output_dir: Path) -> tuple[Optional[str], Optional[str], Optional[str]]:
        """
        先尝试从平台获取字幕文本，比下载音频快得多。

        Returns:
            (subtitle_markdown, video_title, language_code)
            subtitle_markdown 为 None 表示无可用字幕。
        """
        output_dir.mkdir(exist_ok=True)
        unique_id = str(uuid.uuid4())[:8]
        sub_dir = output_dir / f"subs_{unique_id}"

        try:
            # 1. 快速探测：获取视频信息和字幕可用性，不下载任何内容
            check_opts = {"quiet": True, "no_warnings": True, "noplaylist": True}
            with yt_dlp.YoutubeDL(check_opts) as ydl:
                info = await asyncio.to_thread(ydl.extract_info, url, False)

            video_title = info.get("title", "unknown")
            manual_subs: dict = info.get("subtitles") or {}
            auto_caps: dict = info.get("automatic_captions") or {}

            # 过滤掉 live_chat 等非语音轨道
            manual_langs = [k for k in manual_subs if not k.startswith("live_chat")]
            auto_langs = [k for k in auto_caps if not k.startswith("live_chat")]

            if not manual_langs and not auto_langs:
                logger.info(f"视频无可用字幕: {url}")
                return None, video_title, None

            # 优先手动字幕，其次自动字幕
            prefer_manual = bool(manual_langs)
            candidate_langs = manual_langs if prefer_manual else auto_langs

            # 按优先级选语言：英语 > 简体中文 > 繁体中文 > 其他（取第一个）
            _priority = ["en", "en-orig", "zh-Hans", "zh-Hant", "zh", "ja", "ko", "fr", "de", "es"]
            prefer_lang = next(
                (lang for lang in _priority if lang in candidate_langs),
                candidate_langs[0],
            )
            logger.info(
                f"发现{'手动' if prefer_manual else '自动'}字幕，选用语言: {prefer_lang}"
                f"（候选 {len(candidate_langs)} 种）"
            )

            # 2. 仅下载字幕，跳过音视频
            sub_dir.mkdir(exist_ok=True)
            dl_opts = {
                "writesubtitles": prefer_manual,
                "writeautomaticsub": not prefer_manual,
                "subtitlesformat": "vtt/srt/best",
                "subtitleslangs": [prefer_lang],
                "skip_download": True,
                "outtmpl": str(sub_dir / "sub.%(ext)s"),
                "quiet": True,
                "no_warnings": True,
                "noplaylist": True,
            }
            with yt_dlp.YoutubeDL(dl_opts) as ydl:
                await asyncio.to_thread(ydl.download, [url])

            # 3. 查找下载的字幕文件
            sub_files = list(sub_dir.glob("*.vtt")) + list(sub_dir.glob("*.srt"))
            if not sub_files:
                logger.warning("字幕下载后未找到文件，回退音频模式")
                return None, video_title, None

            sub_file = sub_files[0]

            # 从文件名提取语言代码 (e.g. sub.en.vtt → en)
            stem_parts = sub_file.stem.split(".")
            file_lang = stem_parts[-1] if len(stem_parts) > 1 else prefer_lang

            # 4. 解析字幕文件
            if sub_file.suffix == ".vtt":
                entries = self._parse_vtt(str(sub_file))
            else:
                entries = self._parse_srt(str(sub_file))

            if not entries:
                logger.warning("字幕解析结果为空，回退音频模式")
                return None, video_title, None

            # 5. 格式化为与 Whisper 输出兼容的 Markdown
            formatted = self._format_subtitle_entries(entries, file_lang)
            logger.info(f"字幕获取成功: lang={file_lang}, {len(entries)} 条目")
            return formatted, video_title, file_lang

        except Exception as e:
            logger.warning(f"字幕获取失败（将回退至音频下载）: {e}")
            return None, None, None
        finally:
            if sub_dir.exists():
                try:
                    shutil.rmtree(str(sub_dir))
                except Exception:
                    pass

    # ------------------------------------------------------------------
    # 字幕解析辅助方法
    # ------------------------------------------------------------------

    def _parse_subtitles(
        self,
        filepath: str,
        *,
        timing_re: re.Pattern,
        strip_header: bool,
        decode_entities: bool,
        drop_rolling_duplicates: bool,
    ) -> list:
        """解析字幕文件为去重后的条目列表。

        drop_rolling_duplicates: 过滤 YouTube 自动字幕「滚动追加」的中间状态
        （同一句被拆成多个 cue 逐字追加，只保留每组最终版本）。
        """
        try:
            content = Path(filepath).read_text(encoding="utf-8")
        except OSError as e:
            logger.error(f"读取字幕文件失败: {e}")
            return []

        if strip_header:
            content = re.sub(r"^WEBVTT[^\n]*\n", "", content)

        raw_entries = []
        seen_texts: set = set()

        for block in re.split(r"\n{2,}", content.strip()):
            block = block.strip()
            if not block:
                continue

            lines = block.split("\n")
            timing_idx = next((i for i, l in enumerate(lines) if "-->" in l), -1)
            if timing_idx < 0:
                continue

            match = timing_re.match(lines[timing_idx])
            if not match:
                continue

            start_str = self._normalize_time(match.group(1))
            end_str = self._normalize_time(match.group(2))

            text = " ".join(lines[timing_idx + 1:])
            # 去除 HTML / VTT 内联标签（包括 YouTube 逐字时间码标签）
            text = re.sub(r"<[^>]+>", "", text)
            if decode_entities:
                text = (
                    text.replace("&amp;", "&")
                    .replace("&lt;", "<")
                    .replace("&gt;", ">")
                    .replace("&nbsp;", " ")
                    .replace("&#39;", "'")
                    .replace("&quot;", '"')
                )
            # 合并行内多余空白
            text = re.sub(r"\s+", " ", text).strip()

            if not text or text in seen_texts:
                continue

            seen_texts.add(text)
            raw_entries.append({"start": start_str, "end": end_str, "text": text})

        if not drop_rolling_duplicates:
            return raw_entries

        # 二次去重：若条目 i 的文本是后续条目文本的起始子串，则 i 是中间状态，丢弃；
        # 同时丢弃单字符等噪音条目。
        entries = []
        for i, entry in enumerate(raw_entries):
            text = entry["text"]
            if len(text) < 2:
                continue
            is_intermediate = any(
                raw_entries[j]["text"].startswith(text)
                and len(raw_entries[j]["text"]) > len(text)
                for j in range(i + 1, min(i + 4, len(raw_entries)))
            )
            if not is_intermediate:
                entries.append(entry)

        return entries

    def _parse_vtt(self, filepath: str) -> list:
        """解析 WebVTT 字幕文件。"""
        return self._parse_subtitles(
            filepath,
            timing_re=_VTT_TIMING_RE,
            strip_header=True,
            decode_entities=True,
            drop_rolling_duplicates=True,
        )

    def _parse_srt(self, filepath: str) -> list:
        """解析 SRT 字幕文件。"""
        return self._parse_subtitles(
            filepath,
            timing_re=_SRT_TIMING_RE,
            strip_header=False,
            decode_entities=False,
            drop_rolling_duplicates=False,
        )

    def _normalize_time(self, time_str: str) -> str:
        """将 HH:MM:SS.mmm 或 MM:SS.mmm 统一转为 MM:SS 格式。"""
        time_str = re.sub(r"[.,]\d+$", "", time_str)
        parts = time_str.split(":")
        if len(parts) == 3:
            h, m, s = int(parts[0]), int(parts[1]), int(parts[2])
            return f"{h * 60 + m:02d}:{s:02d}"
        elif len(parts) == 2:
            m, s = int(parts[0]), int(parts[1])
            return f"{m:02d}:{s:02d}"
        return time_str

    def _format_subtitle_entries(self, entries: list, language: str) -> str:
        """将字幕条目格式化为与 Whisper 输出兼容的 Markdown，供下游管道直接使用。"""
        lines = [
            "# Video Transcription",
            "",
            f"**Detected Language:** {language}",
            "**Language Probability:** 1.00",
            "",
            "## Transcription Content",
            "",
        ]
        for entry in entries:
            lines.append(f"**[{entry['start']} - {entry['end']}]**")
            lines.append("")
            lines.append(entry["text"])
            lines.append("")
        return "\n".join(lines)

    async def _probe_duration(self, path: str) -> Optional[float]:
        """用 ffprobe 探测音频时长（秒）；探测失败返回 None。"""
        cmd = [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            path,
        ]
        try:
            r = await asyncio.to_thread(subprocess.run, cmd, capture_output=True, text=True)
            return float(r.stdout.strip()) if r.returncode == 0 and r.stdout.strip() else None
        except (ValueError, OSError):
            return None

    async def _remux(self, src: str, dst: str) -> None:
        """ffmpeg 重封装为单声道 16k m4a。"""
        cmd = [
            "ffmpeg", "-y", "-nostdin", "-i", src,
            "-vn", "-ac", "1", "-ar", "16000",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
            dst,
        ]
        r = await asyncio.to_thread(subprocess.run, cmd, capture_output=True, text=True)
        if r.returncode != 0:
            err = (r.stderr or r.stdout or "").strip()
            raise RuntimeError(f"FFmpeg 重封装失败: {err[:800]}")

    async def download_and_convert(
        self,
        url: str,
        output_dir: Path,
        prefetched_title: Optional[str] = None,
    ) -> tuple[str, str]:
        """
        下载视频并转换为 m4a 格式。

        prefetched_title: 若调用方已通过 fetch_subtitles 探测过视频信息，
        可直接传入视频标题，跳过重复的 extract_info 网络请求。
        """
        output_dir.mkdir(exist_ok=True)

        unique_id = str(uuid.uuid4())[:8]
        output_template = str(output_dir / f"audio_{unique_id}.%(ext)s")

        ydl_opts = self.ydl_opts.copy()
        ydl_opts["outtmpl"] = output_template

        logger.info(f"开始下载视频: {url}")

        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            if prefetched_title:
                # 标题已在 fetch_subtitles 中获取，直接下载，跳过重复探测
                video_title = prefetched_title
                expected_duration = None
                logger.info(f"复用预取标题，跳过 extract_info: {video_title}")
            else:
                info = await asyncio.to_thread(ydl.extract_info, url, False)
                video_title = info.get("title", "unknown")
                expected_duration = info.get("duration") or None
                logger.info(f"视频标题: {video_title}")

            await asyncio.to_thread(ydl.download, [url])

        # 查找生成的音频文件（m4a 优先，兼容其他容器格式）
        audio_file = None
        for ext in ("m4a", "webm", "mp4", "mp3", "wav"):
            candidate = output_dir / f"audio_{unique_id}.{ext}"
            if candidate.exists():
                audio_file = str(candidate)
                break
        if audio_file is None:
            raise RuntimeError("未找到下载的音频文件")

        # 校验时长：与源视频差异过大时尝试一次重封装（修复损坏/不完整下载）
        if expected_duration:
            actual_duration = await self._probe_duration(audio_file)
            if actual_duration and abs(actual_duration - expected_duration) / expected_duration > 0.1:
                logger.warning(
                    f"音频时长异常，期望{expected_duration}s，实际{actual_duration:.2f}s，尝试重封装…"
                )
                fixed_path = str(output_dir / f"audio_{unique_id}_fixed.m4a")
                try:
                    await self._remux(audio_file, fixed_path)
                    fixed_duration = await self._probe_duration(fixed_path)
                    if fixed_duration:
                        audio_file = fixed_path
                        logger.info(f"重封装完成，新时长≈{fixed_duration:.2f}s")
                except Exception as e:
                    logger.error(f"重封装失败：{e}")

        logger.info(f"音频文件已保存: {audio_file}")
        return audio_file, video_title
