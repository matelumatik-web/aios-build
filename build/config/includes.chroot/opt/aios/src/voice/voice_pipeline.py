#!/usr/bin/env python3
"""
AI OS Voice Pipeline
Wake word detection → STT → Agent → TTS
"""
import asyncio
import logging
import os
import signal
import subprocess
import tempfile
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import AsyncGenerator, Callable, Optional

import numpy as np

# ──────────────────────────────────────────────
# Configuration
# ──────────────────────────────────────────────
@dataclass
class VoiceConfig:
    # Wake word
    wake_word: str = "компьютер"
    wake_word_sensitivity: float = 0.5
    use_porcupine: bool = True  # If False, use whisper.cpp VAD

    # STT (whisper.cpp)
    stt_model: str = "base"  # tiny, base, small, medium, large
    stt_language: str = "ru"
    stt_threads: int = 4

    # TTS (piper)
    tts_voice: str = "ru_RU-irina-medium"
    tts_length_scale: float = 1.0
    tts_noise_scale: float = 0.667
    tts_noise_w: float = 0.8

    # Audio
    sample_rate: int = 16000
    channels: int = 1
    chunk_duration_ms: int = 100  # 100ms chunks
    vad_threshold: float = 0.5

    # Paths
    models_dir: Path = Path("/var/lib/aios/models")
    porcupine_keyword: Path = Path("/var/lib/aios/models/porcupine_computer_ru.ppn")
    piper_voice: Path = Path("/var/lib/aios/models/ru_RU-irina-medium.onnx")


CONFIG = VoiceConfig()

logger = logging.getLogger("aios.voice")

# ──────────────────────────────────────────────
# Audio Capture
# ──────────────────────────────────────────────
class AudioCapture:
    def __init__(self, config: VoiceConfig = CONFIG):
        self.config = config
        self.stream = None
        self.running = False

    async def start(self):
        import sounddevice as sd
        self.running = True
        self.stream = sd.InputStream(
            samplerate=self.config.sample_rate,
            channels=self.config.channels,
            dtype='int16',
            blocksize=int(self.config.sample_rate * self.config.chunk_duration_ms / 1000),
            callback=self._callback,
        )
        self.stream.start()
        logger.info("Audio capture started")

    def _callback(self, indata, frames, time, status):
        if status:
            logger.warning(f"Audio status: {status}")
        if self.running and hasattr(self, 'queue'):
            self.queue.put_nowait(indata.copy())

    async def read_chunk(self) -> np.ndarray:
        if not hasattr(self, 'queue'):
            import queue
            self.queue = asyncio.Queue()
        return await self.queue.get()

    async def stop(self):
        self.running = False
        if self.stream:
            self.stream.stop()
            self.stream.close()
        logger.info("Audio capture stopped")


# ──────────────────────────────────────────────
# Wake Word Detection
# ──────────────────────────────────────────────
class WakeWordDetector:
    def __init__(self, config: VoiceConfig = CONFIG):
        self.config = config
        self.detector = None
        self._init_detector()

    def _init_detector(self):
        if self.config.use_porcupine:
            try:
                import pvporcupine
                self.detector = pvporcupine.create(
                    access_key=os.environ.get("PORCUPINE_ACCESS_KEY", ""),
                    keyword_paths=[str(self.config.porcupine_keyword)] if self.config.porcupine_keyword.exists() else None,
                    keywords=["computer"] if not self.config.porcupine_keyword.exists() else None,
                    sensitivities=[self.config.wake_word_sensitivity],
                )
                logger.info("Porcupine wake word detector initialized")
            except Exception as e:
                logger.warning(f"Porcupine failed, falling back to VAD: {e}")
                self.config.use_porcupine = False

    def process(self, audio_chunk: np.ndarray) -> bool:
        if self.config.use_porcupine and self.detector:
            pcm = audio_chunk.flatten().astype(np.int16)
            result = self.detector.process(pcm)
            return result >= 0
        else:
            # Simple VAD-based wake word detection
            energy = np.abs(audio_chunk).mean()
            return energy > self.config.vad_threshold * 1000

    def cleanup(self):
        if self.detector:
            self.detector.delete()


# ──────────────────────────────────────────────
# Speech-to-Text (whisper.cpp)
# ──────────────────────────────────────────────
class STTEngine:
    def __init__(self, config: VoiceConfig = CONFIG):
        self.config = config
        self.model_path = config.models_dir / f"ggml-{config.stt_model}.bin"
        self._ensure_model()

    def _ensure_model(self):
        if not self.model_path.exists():
            logger.info(f"Downloading whisper.cpp model: {self.config.stt_model}")
            self.model_path.parent.mkdir(parents=True, exist_ok=True)
            # Would download from huggingface - placeholder
            # In practice: whisper.cpp/models/download-ggml-model.sh

    async def transcribe(self, audio_data: np.ndarray) -> str:
        """Transcribe audio using whisper.cpp"""
        # Save to temp wav file
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
            wav_path = f.name
            with wave.open(wav_path, 'wb') as wf:
                wf.setnchannels(self.config.channels)
                wf.setsampwidth(2)  # 16-bit
                wf.setframerate(self.config.sample_rate)
                wf.writeframes(audio_data.tobytes())

        try:
            # Run whisper.cpp
            cmd = [
                "whisper-cli",  # or whisper.cpp/main
                "-m", str(self.model_path),
                "-f", wav_path,
                "-l", self.config.stt_language,
                "-t", str(self.config.stt_threads),
                "-otxt",
                "-nt",  # no timestamps
            ]
            proc = await asyncio.create_subprocess_exec(
                *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
            stdout, stderr = await proc.communicate()

            if proc.returncode != 0:
                logger.error(f"STT failed: {stderr.decode()}")
                return ""

            # Read output
            txt_path = wav_path.replace(".wav", ".txt")
            if Path(txt_path).exists():
                text = Path(txt_path).read_text().strip()
                Path(txt_path).unlink()
                return text
            return ""

        finally:
            Path(wav_path).unlink(missing_ok=True)


# ──────────────────────────────────────────────
# Text-to-Speech (Piper)
# ──────────────────────────────────────────────
class TTSEngine:
    def __init__(self, config: VoiceConfig = CONFIG):
        self.config = config
        self.voice_path = config.piper_voice
        self._ensure_voice()

    def _ensure_voice(self):
        if not self.voice_path.exists():
            logger.info(f"Piper voice not found: {self.voice_path}")
            # Would download from https://huggingface.co/rhasspy/piper-voices

    async def synthesize(self, text: str) -> Optional[Path]:
        """Synthesize speech to wav file"""
        if not self.voice_path.exists():
            logger.error("Piper voice model not available")
            return None

        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
            wav_path = f.name

        try:
            cmd = [
                "piper",
                "--model", str(self.voice_path),
                "--output_file", wav_path,
                "--length_scale", str(self.config.tts_length_scale),
                "--noise_scale", str(self.config.tts_noise_scale),
                "--noise_w", str(self.config.tts_noise_w),
            ]
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await proc.communicate(text.encode())

            if proc.returncode != 0:
                logger.error(f"TTS failed: {stderr.decode()}")
                Path(wav_path).unlink(missing_ok=True)
                return None

            return Path(wav_path)

        except Exception as e:
            logger.error(f"TTS error: {e}")
            Path(wav_path).unlink(missing_ok=True)
            return None

    async def speak(self, text: str):
        """Synthesize and play audio"""
        wav_path = await self.synthesize(text)
        if wav_path:
            proc = await asyncio.create_subprocess_exec(
                "aplay", str(wav_path),
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await proc.wait()
            wav_path.unlink(missing_ok=True)


# ──────────────────────────────────────────────
# Voice Pipeline
# ──────────────────────────────────────────────
class VoicePipeline:
    def __init__(
        self,
        config: VoiceConfig = CONFIG,
        on_wake: Optional[Callable] = None,
        on_transcript: Optional[Callable[[str], None]] = None,
        on_response: Optional[Callable[[str], None]] = None,
    ):
        self.config = config
        self.on_wake = on_wake
        self.on_transcript = on_transcript
        self.on_response = on_response

        self.capture = AudioCapture(config)
        self.wake_detector = WakeWordDetector(config)
        self.stt = STTEngine(config)
        self.tts = TTSEngine(config)

        self.running = False
        self.listening = False
        self.audio_buffer = []

    async def start(self):
        self.running = True
        await self.capture.start()
        asyncio.create_task(self._run_loop())
        logger.info("Voice pipeline started")

    async def stop(self):
        self.running = False
        await self.capture.stop()
        self.wake_detector.cleanup()
        logger.info("Voice pipeline stopped")

    async def _run_loop(self):
        while self.running:
            try:
                chunk = await self.capture.read_chunk()

                if not self.listening:
                    # Wake word detection mode
                    if self.wake_detector.process(chunk):
                        logger.info("Wake word detected!")
                        self.listening = True
                        self.audio_buffer = []
                        if self.on_wake:
                            await self.on_wake()
                        await self.tts.speak("Слушаю")
                else:
                    # Recording mode - accumulate audio
                    self.audio_buffer.append(chunk)

                    # Simple VAD: stop after silence
                    energy = np.abs(chunk).mean()
                    if energy < self.config.vad_threshold * 500:
                        # Silence detected, process
                        await self._process_utterance()
                        self.listening = False

            except Exception as e:
                logger.error(f"Voice loop error: {e}")
                await asyncio.sleep(0.1)

    async def _process_utterance(self):
        if not self.audio_buffer:
            return

        # Concatenate audio
        audio = np.concatenate(self.audio_buffer, axis=0)

        # Transcribe
        text = await self.stt.transcribe(audio)
        if not text:
            await self.tts.speak("Не расслышал")
            return

        logger.info(f"Transcribed: {text}")
        if self.on_transcript:
            await self.on_transcript(text)

        # Process with agent (would be connected)
        # response = await agent.process(text)
        # For now, echo
        response = f"Вы сказали: {text}"

        if self.on_response:
            await self.on_response(response)

        await self.tts.speak(response)


# ──────────────────────────────────────────────
# CLI
# ──────────────────────────────────────────────
async def main():
    import argparse
    parser = argparse.ArgumentParser(description="AI OS Voice Pipeline")
    parser.add_argument("--test-stt", action="store_true", help="Test STT with microphone")
    parser.add_argument("--test-tts", type=str, help="Test TTS with text")
    parser.add_argument("--daemon", action="store_true", help="Run as daemon")
    args = parser.parse_args()

    pipeline = VoicePipeline()

    if args.test_tts:
        await pipeline.tts.speak(args.test_tts)
        return

    if args.test_stt or args.daemon:
        async def on_wake():
            print("🎤 Wake word detected!")

        async def on_transcript(text):
            print(f"📝 You: {text}")

        async def on_response(text):
            print(f"🤖 AI: {text}")

        pipeline.on_wake = on_wake
        pipeline.on_transcript = on_transcript
        pipeline.on_response = on_response

        await pipeline.start()

        if args.daemon:
            # Keep running
            try:
                while True:
                    await asyncio.sleep(3600)
            except KeyboardInterrupt:
                pass
        else:
            # Test mode - run for 30 seconds
            await asyncio.sleep(30)

        await pipeline.stop()


if __name__ == "__main__":
    asyncio.run(main())