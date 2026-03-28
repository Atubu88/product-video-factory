#!/usr/bin/env python3
"""
Segment TTS pipeline:
- creates text with GPT-4o-mini for a strict duration window
- synthesizes audio with a TTS model
- validates real duration via ffprobe
- retries text rewrite, then optional mild atempo correction
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI


@dataclass
class PipelineConfig:
    text_model: str = os.getenv("TEXT_MODEL", "gpt-4o-mini")
    tts_model: str = os.getenv("TTS_MODEL", "gpt-4o-mini-tts")
    voice: str = os.getenv("TTS_VOICE", "alloy")
    min_sec: float = float(os.getenv("SEGMENT_MIN_SEC", "13"))
    max_sec: float = float(os.getenv("SEGMENT_MAX_SEC", "15"))
    target_sec: float = float(os.getenv("SEGMENT_TARGET_SEC", "14.2"))
    chars_per_sec: float = float(os.getenv("TTS_CHARS_PER_SEC", "14.5"))
    max_retries: int = int(os.getenv("TTS_MAX_RETRIES", "3"))
    enable_atempo_fix: bool = os.getenv("ENABLE_ATEMPO_FIX", "true").lower() == "true"
    max_atempo_delta: float = float(os.getenv("MAX_ATEMPO_DELTA", "0.06"))


class SegmentTTSPipeline:
    def __init__(self, cfg: PipelineConfig):
        self.cfg = cfg
        self.client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

    def _char_bounds(self) -> tuple[int, int, int]:
        min_chars = int(self.cfg.min_sec * self.cfg.chars_per_sec)
        max_chars = int(self.cfg.max_sec * self.cfg.chars_per_sec)
        target_chars = int(self.cfg.target_sec * self.cfg.chars_per_sec)
        return min_chars, max_chars, target_chars

    def _clean_text(self, s: str) -> str:
        s = re.sub(r"\s+", " ", s).strip()
        return s

    def compose_text(self, intent: str, style: str = "natural spoken Russian") -> str:
        min_chars, max_chars, target_chars = self._char_bounds()
        prompt = (
            "Сгенерируй один цельный текст для озвучки на русском языке. "
            f"Стиль: {style}. "
            f"Длина строго от {min_chars} до {max_chars} символов, цель около {target_chars}. "
            "Без списков, без markdown, без кавычек в начале/конце, без служебных пометок. "
            "Текст должен звучать естественно при чтении вслух.\n\n"
            f"Смысл/задача: {intent}"
        )
        rsp = self.client.responses.create(
            model=self.cfg.text_model,
            input=prompt,
            temperature=0.4,
        )
        return self._clean_text(rsp.output_text)

    def rewrite_to_fit(self, text: str, duration: float) -> str:
        min_chars, max_chars, target_chars = self._char_bounds()
        if duration < self.cfg.min_sec:
            action = "расширь"
        else:
            action = "сожми"

        prompt = (
            f"Ниже текст для TTS. Сейчас длительность ~{duration:.2f} сек, допустимо "
            f"{self.cfg.min_sec:.1f}-{self.cfg.max_sec:.1f} сек. {action} текст, сохрани смысл и тон. "
            f"Итоговая длина: {min_chars}-{max_chars} символов, цель {target_chars}. "
            "Верни только итоговый текст.\n\n"
            f"ТЕКСТ:\n{text}"
        )
        rsp = self.client.responses.create(
            model=self.cfg.text_model,
            input=prompt,
            temperature=0.2,
        )
        return self._clean_text(rsp.output_text)

    def synthesize(self, text: str, out_path: Path) -> None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with self.client.audio.speech.with_streaming_response.create(
            model=self.cfg.tts_model,
            voice=self.cfg.voice,
            input=text,
            format="mp3",
        ) as response:
            response.stream_to_file(str(out_path))

    @staticmethod
    def duration_sec(path: Path) -> float:
        cmd = [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ]
        out = subprocess.check_output(cmd, text=True).strip()
        return float(out)

    def atempo_fix(self, in_path: Path, out_path: Path, current_sec: float) -> bool:
        target = self.cfg.target_sec
        tempo = current_sec / target
        # ffmpeg: duration_new = duration_old / tempo
        if abs(tempo - 1.0) > self.cfg.max_atempo_delta:
            return False

        cmd = [
            "ffmpeg",
            "-y",
            "-i",
            str(in_path),
            "-filter:a",
            f"atempo={tempo:.4f}",
            str(out_path),
        ]
        subprocess.check_call(cmd)
        return True

    def run(self, intent: str, out_dir: Path, style: str) -> dict:
        text = self.compose_text(intent, style=style)
        attempts = []

        for i in range(1, self.cfg.max_retries + 1):
            audio_path = out_dir / f"segment_try{i}.mp3"
            self.synthesize(text, audio_path)
            dur = self.duration_sec(audio_path)

            attempts.append({"try": i, "duration": dur, "text": text, "audio": str(audio_path)})

            if self.cfg.min_sec <= dur <= self.cfg.max_sec:
                return {
                    "ok": True,
                    "final_text": text,
                    "audio_path": str(audio_path),
                    "duration": dur,
                    "attempts": attempts,
                }

            if i < self.cfg.max_retries:
                text = self.rewrite_to_fit(text, dur)

        # fallback: mild atempo only
        last = attempts[-1]
        fixed_path = out_dir / "segment_final_atempo.mp3"
        if self.cfg.enable_atempo_fix and self.atempo_fix(Path(last["audio"]), fixed_path, last["duration"]):
            fixed_dur = self.duration_sec(fixed_path)
            return {
                "ok": self.cfg.min_sec <= fixed_dur <= self.cfg.max_sec,
                "final_text": last["text"],
                "audio_path": str(fixed_path),
                "duration": fixed_dur,
                "attempts": attempts,
                "note": "Duration fixed with mild atempo.",
            }

        return {
            "ok": False,
            "final_text": last["text"],
            "audio_path": last["audio"],
            "duration": last["duration"],
            "attempts": attempts,
            "note": "Failed to fit duration window within retry policy.",
        }


def main() -> None:
    load_dotenv()

    parser = argparse.ArgumentParser(description="Generate one TTS segment in strict duration window")
    parser.add_argument("--intent", required=True, help="What this segment should say")
    parser.add_argument("--style", default="natural spoken Russian")
    parser.add_argument("--out", default="tts_pipeline/output")
    args = parser.parse_args()

    cfg = PipelineConfig()
    pipeline = SegmentTTSPipeline(cfg)
    result = pipeline.run(intent=args.intent, out_dir=Path(args.out), style=args.style)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
