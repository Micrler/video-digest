---
name: video-digest
description: Extract a transcript from a video/podcast URL (YouTube, Bilibili, podcasts, 30+ platforms via yt-dlp) or a local media/text file, then summarize and answer questions about the content. Trigger when the user pastes a video link, says "转录这个视频" / "transcribe/summarize this video", or asks to analyze a video's/podcast's content.
---

# Video Digest

Turn a video/podcast URL or a local media file into a transcript, then analyze it
**conversationally** — summarize, extract key points, answer follow-up questions.
Analysis lives in the conversation, not in hardcoded prompts, so the user can
keep asking (e.g. "他关于 X 具体说了什么", "列出所有具体数字", "和这期视频观点矛盾吗").

## Prerequisites (one-time)

- Python 3.9+ and `ffmpeg` (system tool, not pip):
  - macOS: `brew install ffmpeg`
  - Debian/Ubuntu: `sudo apt install ffmpeg`
  - Windows: `winget install Gyan.FFmpeg` (or grab the build from ffmpeg.org and add it to PATH)
- Install Python deps (from this skill's directory):
  ```bash
  pip install -r requirements.txt
  ```
  Only two real deps: `yt-dlp` (download/subtitles) and `faster-whisper` (transcription).

## How to use

Run the extract script with the URL or file path:

```bash
python scripts/extract.py "https://youtu.be/..." [-o out.md]
python scripts/extract.py ./video.mp4 [-o out.md]
python scripts/extract.py ./notes.txt [-o out.md]
```

- **URL**: subtitle-first. Native platform subtitles (e.g. YouTube) are used when
  available — seconds, no audio download. Otherwise audio is downloaded and
  transcribed with Faster-Whisper.
- **Local media** (`.mp3 .mp4 .m4a .wav .webm .mkv .ogg .flac`): normalized to
  mono 16 kHz with FFmpeg, then Whisper.
- **`.txt`**: treated as existing transcript text; goes straight through.
- `--lang zh|en|...` optionally hints the Whisper language (auto-detected otherwise).
- `--model tiny|base|small|medium|large` picks the Whisper model for transcription
  (default `base`; also accepts a local model path). Only used when there is no
  platform subtitle — subtitle extraction never touches Whisper.
- `--refresh` re-fetches/re-transcribes a URL, ignoring its cached transcript.

### Caching

URL results are cached under `~/.cache/video-digest/` (override with
`$VIDEO_TRANSCRIPT_CACHE`): transcript + title keyed by URL hash. Re-extracting
the same URL hits the cache — instant, no re-download, no re-transcription,
works even without ffmpeg or network. Use `--refresh` to force a fresh copy.

The script prints the video title and saves the transcript (default `transcript.md`
in the current directory). The transcript is a Markdown file with `[mm:ss - mm:ss]`
timestamps — keep it as the working document for this conversation.

## After extraction

1. Read the transcript file.
2. Give a concise summary up front (main thesis + 3–7 key takeaways; ~180–450 words
   unless the user asks for shorter).
3. Then let the user drive: answer follow-up questions, pull quotes, compare points.
   Cite by the `[mm:ss]` timestamps when quoting so the user can jump to the spot.
4. For very long transcripts the file stays on disk; you can re-read specific
   `[start - end]` ranges instead of keeping the whole thing in context.

## Notes for maintainers

- `scripts/video_processor.py` and `scripts/transcriber.py` are **vendored copies**
  of the app's `backend/` modules, so this skill stays self-contained (copy this
  folder anywhere and it works). Re-sync them from `backend/` if the app changes;
  they deliberately must not import anything outside this directory.
