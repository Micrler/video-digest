import asyncio
import logging
from pathlib import Path
from typing import Optional

from faster_whisper import WhisperModel

logger = logging.getLogger(__name__)


class Transcriber:
    """音频转录器，使用 Faster-Whisper 进行语音转文字"""

    def __init__(self, model_size: str = "base"):
        """
        初始化转录器

        Args:
            model_size: Whisper 模型大小 (tiny, base, small, medium, large)
        """
        self.model_size = model_size
        self.model: Optional[WhisperModel] = None
        self.last_detected_language: Optional[str] = None

    def _load_model(self) -> None:
        """延迟加载模型（失败时保留原始异常，便于诊断）"""
        if self.model is None:
            logger.info(f"正在加载 Whisper 模型: {self.model_size}")
            self.model = WhisperModel(self.model_size, device="cpu", compute_type="int8")
            logger.info("模型加载完成")
    
    async def transcribe(self, audio_path: str, language: Optional[str] = None) -> str:
        """
        转录音频文件

        Args:
            audio_path: 音频文件路径
            language: 指定语言（可选，如果不指定则自动检测）

        Returns:
            转录文本（Markdown 格式）
        """
        if not Path(audio_path).exists():
            raise FileNotFoundError(f"音频文件不存在: {audio_path}")

        self._load_model()

        logger.info(f"开始转录音频: {audio_path}")

        def _do_transcribe():
            # faster-whisper 的 segments 是惰性生成器：推理发生在迭代时，
            # 且 info 必须在迭代完成后才能读取。因此在线程内迭代完再返回。
            segments, info = self.model.transcribe(
                audio_path,
                language=language,
                beam_size=5,
                best_of=5,
                temperature=[0.0, 0.2, 0.4],  # 温度递增策略
                # 开启 VAD 与阈值，降低静音/噪音导致的重复
                vad_filter=True,
                vad_parameters={
                    "min_silence_duration_ms": 900,  # 静音检测时长
                    "speech_pad_ms": 300,  # 语音填充
                },
                no_speech_threshold=0.7,  # 无语音阈值
                compression_ratio_threshold=2.3,  # 压缩比阈值，检测重复
                log_prob_threshold=-1.0,  # 日志概率阈值
                # 避免错误累积导致的连环重复
                condition_on_previous_text=False,
            )
            return list(segments), info

        # 推理放入线程池，避免阻塞事件循环
        segments, info = await asyncio.to_thread(_do_transcribe)

        detected_language = info.language
        self.last_detected_language = detected_language  # 保存检测到的语言
        logger.info(f"检测到的语言: {detected_language}")
        logger.info(f"语言检测概率: {info.language_probability:.2f}")

        # 组装转录结果
        transcript_lines = [
            "# Video Transcription",
            "",
            f"**Detected Language:** {detected_language}",
            f"**Language Probability:** {info.language_probability:.2f}",
            "",
            "## Transcription Content",
            "",
        ]

        # 添加时间戳和文本
        for segment in segments:
            start_time = self._format_time(segment.start)
            end_time = self._format_time(segment.end)
            text = segment.text.strip()

            transcript_lines.append(f"**[{start_time} - {end_time}]**")
            transcript_lines.append("")
            transcript_lines.append(text)
            transcript_lines.append("")

        transcript_text = "\n".join(transcript_lines)
        logger.info("转录完成")

        return transcript_text
    
    def _format_time(self, seconds: float) -> str:
        """
        将秒数转换为时分秒格式
        
        Args:
            seconds: 秒数
            
        Returns:
            格式化的时间字符串
        """
        hours = int(seconds // 3600)
        minutes = int((seconds % 3600) // 60)
        seconds = int(seconds % 60)
        
        if hours > 0:
            return f"{hours:02d}:{minutes:02d}:{seconds:02d}"
        else:
            return f"{minutes:02d}:{seconds:02d}"
    
    def get_detected_language(self, transcript_text: Optional[str] = None) -> Optional[str]:
        """
        获取检测到的语言
        
        Args:
            transcript_text: 转录文本（可选，用于从文本中提取语言信息）
            
        Returns:
            检测到的语言代码
        """
        # 如果有保存的语言，直接返回
        if self.last_detected_language:
            return self.last_detected_language
        
        # 如果提供了转录文本，尝试从中提取语言信息
        if transcript_text and "**Detected Language:**" in transcript_text:
            lines = transcript_text.split('\n')
            for line in lines:
                if "**Detected Language:**" in line:
                    lang = line.split(":")[-1].strip()
                    return lang if lang else None
        
        return None
