"""Extract a transcript from a video URL or a local media file.

Self-contained skill script: the heavy lifting lives in the vendored
video_processor.py / transcriber.py in this same directory, so this folder
can be copied anywhere and run without the rest of the app.

Usage:
    python extract.py "https://youtu.be/..." [--lang zh] [-o out.md] [--model base]
    python extract.py ./local.mp4 [-o out.md] [--model small]
    python extract.py ./notes.txt [-o out.md]

Subtitle-first: native platform subtitles (e.g. YouTube) are used when
available; otherwise audio is downloaded and transcribed with Whisper.
--model picks the Whisper model for transcription (tiny/base/small/medium/
large, or a local model path; default: base).

URL results are cached (transcript + title) under ~/.cache/video-digest/
(or $VIDEO_TRANSCRIPT_CACHE), so re-extracting the same URL is instant and
needs no re-download or re-transcription. Use --refresh to bypass the cache.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

from transcriber import Transcriber          # noqa: E402  (sibling module)
from video_processor import VideoProcessor   # noqa: E402  (sibling module)


def _cache_dir() -> Path:
    """用户级缓存目录，可用 VIDEO_TRANSCRIPT_CACHE 覆盖。"""
    override = os.environ.get("VIDEO_TRANSCRIPT_CACHE")
    if override:
        base = Path(override)
    elif sys.platform == "win32":
        # Windows 惯例用 %LOCALAPPDATA%，而不是 ~/.cache
        base = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "video-digest"
    else:
        base = Path.home() / ".cache" / "video-digest"
    base.mkdir(parents=True, exist_ok=True)
    return base


def _cache_paths(url: str, model: str) -> tuple[Path, Path]:
    # model 计入缓存 key：不同转录模型的结果本就不同，避免换模型后命中旧缓存
    key = hashlib.sha256(f"{url}|{model}".encode("utf-8")).hexdigest()[:16]
    return _cache_dir() / f"{key}.md", _cache_dir() / f"{key}.json"


def load_cache(url: str, model: str) -> tuple[str | None, str | None]:
    """命中返回 (markdown, title)，未命中或损坏返回 (None, None)。"""
    md_path, meta_path = _cache_paths(url, model)
    if not md_path.exists() or not meta_path.exists():
        return None, None
    try:
        title = json.loads(meta_path.read_text(encoding="utf-8")).get("title")
        return md_path.read_text(encoding="utf-8"), title
    except (OSError, json.JSONDecodeError):
        return None, None


def save_cache(url: str, md: str, title: str | None, model: str) -> None:
    """缓存 URL 的转录结果，供后续复用。"""
    md_path, meta_path = _cache_paths(url, model)
    try:
        md_path.write_text(md, encoding="utf-8")
        meta_path.write_text(
            json.dumps({"url": url, "title": title}, ensure_ascii=False),
            encoding="utf-8",
        )
    except OSError:
        pass  # 缓存失败不影响主流程


def _wrap_txt(body: str) -> str:
    """Wrap plain text into the same Markdown shape Whisper emits."""
    text = body.strip() or "(empty)"
    return (
        "# Video Transcription\n\n"
        "**Detected Language:**\n**Language Probability:** —\n\n"
        "## Transcription Content\n\n"
        + text
    )


async def extract_from_url(vp: VideoProcessor, url: str, work: Path, lang: str | None, model: str):
    """URL path: subtitles first, then Whisper fallback."""
    sub_md, title, _ = await vp.fetch_subtitles(url, work)
    if sub_md:
        return sub_md, title
    audio, title = await vp.download_and_convert(url, work, prefetched_title=title)
    return await Transcriber(model_size=model).transcribe(audio, language=lang), title


async def extract_from_file(vp: VideoProcessor, path: Path, work: Path, lang: str | None, model: str):
    """Local file path: .txt goes straight through; media is normalized for Whisper."""
    if path.suffix.lower() == ".txt":
        return _wrap_txt(path.read_text(encoding="utf-8", errors="replace")), path.stem
    audio = await vp.normalize_local_media_to_m4a(path, work)
    return await Transcriber(model_size=model).transcribe(audio, language=lang), path.stem


async def main(input_: str, lang: str | None, out: str | None, refresh: bool = False, model: str = "base") -> None:
    dest = Path(out) if out else Path.cwd() / "transcript.md"
    dest.parent.mkdir(parents=True, exist_ok=True)

    if input_.startswith(("http://", "https://")) and not refresh:
        cached_md, cached_title = load_cache(input_, model)
        if cached_md is not None:
            dest.write_text(cached_md, encoding="utf-8")
            print(f"cache hit: {input_}\ntitle: {cached_title}\nsaved: {dest}")
            return

    if not shutil.which("ffmpeg"):
        sys.exit("ffmpeg not found — required for audio extraction. Install with: brew install ffmpeg (macOS) / apt install ffmpeg (Debian/Ubuntu)")

    # 下载/归一化的音频、字幕等中间产物放入临时目录，转录完成后自动清理
    with tempfile.TemporaryDirectory(prefix="video-digest-") as tmp:
        vp = VideoProcessor()
        work = Path(tmp)

        if input_.startswith(("http://", "https://")):
            md, title = await extract_from_url(vp, input_, work, lang, model)
            save_cache(input_, md, title, model)
        else:
            md, title = await extract_from_file(vp, Path(input_), work, lang, model)

        dest.write_text(md, encoding="utf-8")

    print(f"title: {title}\nsaved: {dest}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Extract a transcript from a video URL or local file")
    p.add_argument("input", help="video URL or local file path")
    p.add_argument("--lang", help="Whisper language hint (e.g. zh, en); auto-detected if omitted")
    p.add_argument("-o", "--out", help="output .md path (default: transcript.md in cwd)")
    p.add_argument(
        "--model",
        default="base",
        help="Whisper model: tiny/base/small/medium/large, or a local model path (default: base)",
    )
    p.add_argument(
        "--refresh",
        action="store_true",
        help="ignore the cached transcript for this URL and re-fetch/re-transcribe",
    )
    args = p.parse_args()
    asyncio.run(main(args.input, args.lang, args.out, args.refresh, args.model))
