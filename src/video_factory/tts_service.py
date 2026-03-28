import json
import os
import re
import shlex
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import requests
from openai import OpenAI

from .paths import job_dir


@dataclass
class TTSConfig:
    text_model: str = field(default_factory=lambda: os.getenv('TEXT_MODEL', 'gpt-4o-mini'))
    # Enforce ElevenLabs by default to avoid accidental fallback to OpenAI TTS.
    tts_provider: str = field(default_factory=lambda: os.getenv('TTS_PROVIDER', 'elevenlabs').strip().lower())
    # If true, any provider other than elevenlabs will raise an error.
    tts_strict_provider: bool = field(default_factory=lambda: os.getenv('TTS_STRICT_PROVIDER', 'true').strip().lower() == 'true')
    tts_model: str = field(default_factory=lambda: os.getenv('TTS_MODEL', 'gpt-4o-mini-tts'))
    voice: str = field(default_factory=lambda: os.getenv('TTS_VOICE', 'alloy'))
    elevenlabs_api_key: str = field(default_factory=lambda: os.getenv('ELEVENLABS_API_KEY', '').strip())
    elevenlabs_model_id: str = field(default_factory=lambda: os.getenv('ELEVENLABS_MODEL_ID', 'eleven_turbo_v2_5').strip())
    elevenlabs_voice_id: str = field(default_factory=lambda: os.getenv('ELEVENLABS_VOICE_ID', '').strip())
    min_sec: float = field(default_factory=lambda: float(os.getenv('SEGMENT_MIN_SEC', '13')))
    max_sec: float = field(default_factory=lambda: float(os.getenv('SEGMENT_MAX_SEC', '15')))
    target_sec: float = field(default_factory=lambda: float(os.getenv('SEGMENT_TARGET_SEC', '14.2')))
    chars_per_sec: float = field(default_factory=lambda: float(os.getenv('TTS_CHARS_PER_SEC', '10.0')))
    max_retries: int = field(default_factory=lambda: int(os.getenv('TTS_MAX_RETRIES', '3')))
    enable_atempo_fix: bool = field(default_factory=lambda: os.getenv('ENABLE_ATEMPO_FIX', 'true').lower() == 'true')
    max_atempo_delta: float = field(default_factory=lambda: float(os.getenv('MAX_ATEMPO_DELTA', '0.06')))


class TTSService:
    def __init__(self, cfg: TTSConfig | None = None):
        self.cfg = cfg or TTSConfig()
        self.client = OpenAI(api_key=os.getenv('OPENAI_API_KEY'))

    def _chars_window(self, min_sec: float, max_sec: float, target_sec: float) -> tuple[int, int, int]:
        min_chars = int(min_sec * self.cfg.chars_per_sec)
        max_chars = int(max_sec * self.cfg.chars_per_sec)
        target_chars = int(target_sec * self.cfg.chars_per_sec)
        return min_chars, max_chars, target_chars

    @staticmethod
    def _clean_text(text: str) -> str:
        return re.sub(r'\s+', ' ', (text or '').strip())

    def resolve_window(self, scene_duration: float) -> tuple[float, float, float]:
        # If timeline scene is outside default segment window,
        # use an adaptive window around actual scene duration.
        if scene_duration < self.cfg.min_sec or scene_duration > self.cfg.max_sec:
            target = max(1.5, float(scene_duration))
            if target <= 6.0:
                min_sec = max(1.0, target * 0.85)
                max_sec = max(min_sec + 0.2, target * 1.15)
            else:
                min_sec = max(1.0, target * 0.92)
                max_sec = max(min_sec + 0.2, target * 1.08)
            return min_sec, max_sec, target
        target = min(max(float(scene_duration), self.cfg.min_sec), self.cfg.max_sec)
        return self.cfg.min_sec, self.cfg.max_sec, target

    def compose_text(self, intent: str, style: str, min_sec: float, max_sec: float, target_sec: float) -> str:
        min_chars, max_chars, target_chars = self._chars_window(min_sec, max_sec, target_sec)
        prompt = (
            'Сгенерируй один цельный текст для озвучки на русском языке. '
            f'Стиль: {style}. '
            f'Длина строго от {min_chars} до {max_chars} символов, цель около {target_chars}. '
            'Без списков, без markdown, без кавычек в начале/конце, без служебных пометок. '
            'Текст должен звучать естественно при чтении вслух.\\n\\n'
            f'Смысл/задача: {intent}'
        )
        rsp = self.client.responses.create(model=self.cfg.text_model, input=prompt, temperature=0.4)
        return self._clean_text(rsp.output_text)

    def rewrite_to_fit(self, text: str, duration: float, min_sec: float, max_sec: float, target_sec: float) -> str:
        min_chars, max_chars, target_chars = self._chars_window(min_sec, max_sec, target_sec)
        action = 'расширь' if duration < min_sec else 'сожми'
        prompt = (
            f'Ниже текст для TTS. Сейчас длительность ~{duration:.2f} сек, допустимо '
            f'{min_sec:.1f}-{max_sec:.1f} сек. {action} текст, сохрани смысл и тон. '
            f'Итоговая длина: {min_chars}-{max_chars} символов, цель {target_chars}. '
            'Верни только итоговый текст.\\n\\n'
            f'ТЕКСТ:\\n{text}'
        )
        rsp = self.client.responses.create(model=self.cfg.text_model, input=prompt, temperature=0.2)
        return self._clean_text(rsp.output_text)

    def _synthesize_openai(self, text: str, out_path: Path, voice: str | None = None):
        with self.client.audio.speech.with_streaming_response.create(
            model=self.cfg.tts_model,
            voice=voice or self.cfg.voice,
            input=text,
            response_format='mp3',
        ) as rsp:
            rsp.stream_to_file(str(out_path))

    def _synthesize_elevenlabs(self, text: str, out_path: Path, voice: str | None = None):
        api_key = self.cfg.elevenlabs_api_key
        voice_id = (voice or self.cfg.elevenlabs_voice_id).strip()
        if not api_key:
            raise RuntimeError('ELEVENLABS_API_KEY is not set')
        if not voice_id:
            raise RuntimeError('ELEVENLABS_VOICE_ID is not set')

        url = f'https://api.elevenlabs.io/v1/text-to-speech/{voice_id}'
        headers = {
            'xi-api-key': api_key,
            'Content-Type': 'application/json',
            'Accept': 'audio/mpeg',
        }
        payload = {
            'text': text,
            'model_id': self.cfg.elevenlabs_model_id,
        }
        r = requests.post(url, headers=headers, json=payload, params={'output_format': 'mp3_44100_128'}, timeout=120)
        if r.status_code >= 400:
            raise RuntimeError(f'ElevenLabs TTS error {r.status_code}: {r.text[:500]}')
        out_path.write_bytes(r.content)

    def synthesize(self, text: str, out_path: Path, voice: str | None = None):
        out_path.parent.mkdir(parents=True, exist_ok=True)
        provider = self.cfg.tts_provider

        if self.cfg.tts_strict_provider and provider != 'elevenlabs':
            raise RuntimeError(
                f"TTS strict mode enabled: provider '{provider}' is blocked. "
                "Set TTS_PROVIDER=elevenlabs."
            )

        if provider == 'openai':
            self._synthesize_openai(text=text, out_path=out_path, voice=voice)
            return
        if provider == 'elevenlabs':
            self._synthesize_elevenlabs(text=text, out_path=out_path, voice=voice)
            return
        raise RuntimeError(f'Unsupported TTS_PROVIDER: {provider}. Use openai or elevenlabs.')

    @staticmethod
    def duration_sec(path: Path) -> float:
        cmd = [
            'ffprobe', '-v', 'error', '-show_entries', 'format=duration',
            '-of', 'default=noprint_wrappers=1:nokey=1', str(path)
        ]
        out = subprocess.check_output(cmd, text=True).strip()
        return float(out)

    def atempo_fix(self, in_path: Path, out_path: Path, current_sec: float, target_sec: float, max_delta: float | None = None) -> bool:
        tempo = current_sec / target_sec
        allowed = self.cfg.max_atempo_delta if max_delta is None else max_delta
        if abs(tempo - 1.0) > allowed:
            return False
        cmd = (
            f"ffmpeg -y -i {shlex.quote(str(in_path))} "
            f"-filter:a atempo={tempo:.4f} {shlex.quote(str(out_path))}"
        )
        subprocess.check_call(cmd, shell=True)
        return True

    def generate_segment(
        self,
        intent: str,
        out_dir: Path,
        seg_name: str,
        style: str,
        min_sec: float,
        max_sec: float,
        target_sec: float,
        voice: str | None = None,
        atempo_max_delta: float | None = None,
    ) -> dict:
        text = self.compose_text(intent=intent, style=style, min_sec=min_sec, max_sec=max_sec, target_sec=target_sec)
        attempts = []

        for i in range(1, self.cfg.max_retries + 1):
            audio_path = out_dir / f'{seg_name}_try{i}.mp3'
            self.synthesize(text=text, out_path=audio_path, voice=voice)
            dur = self.duration_sec(audio_path)

            attempts.append({'try': i, 'duration': dur, 'text': text, 'audio': str(audio_path)})

            if min_sec <= dur <= max_sec:
                return {'ok': True, 'text': text, 'audio': str(audio_path), 'duration': dur, 'attempts': attempts}

            if i < self.cfg.max_retries:
                text = self.rewrite_to_fit(text=text, duration=dur, min_sec=min_sec, max_sec=max_sec, target_sec=target_sec)

        last = attempts[-1]
        fixed = out_dir / f'{seg_name}_final_atempo.mp3'
        if self.cfg.enable_atempo_fix and self.atempo_fix(
            Path(last['audio']),
            fixed,
            last['duration'],
            target_sec,
            max_delta=atempo_max_delta,
        ):
            fixed_dur = self.duration_sec(fixed)
            return {
                'ok': min_sec <= fixed_dur <= max_sec,
                'text': last['text'],
                'audio': str(fixed),
                'duration': fixed_dur,
                'attempts': attempts,
                'note': 'Duration fixed with mild atempo',
            }

        return {
            'ok': False,
            'text': last['text'],
            'audio': last['audio'],
            'duration': last['duration'],
            'attempts': attempts,
            'note': 'Failed to fit duration window',
        }


def synthesize_job_voiceover(job_id: str, style: str = 'natural spoken Russian', voice: str | None = None) -> Path:
    jd = job_dir(job_id)
    timeline_path = jd / 'timeline.json'
    script_path = jd / 'script.json'

    if not timeline_path.exists():
        raise RuntimeError('timeline.json not found. Build timeline first.')
    if not script_path.exists():
        raise RuntimeError('script.json not found.')

    timeline = json.loads(timeline_path.read_text(encoding='utf-8'))
    script = json.loads(script_path.read_text(encoding='utf-8'))

    scenes = timeline.get('scenes', [])
    script_scenes = script.get('scenes', [])

    out_root = jd / 'output' / 'tts_segments'
    out_root.mkdir(parents=True, exist_ok=True)

    service = TTSService()
    segment_results = []
    concat_lines = []

    for i, scene in enumerate(scenes, start=1):
        scene_text = ''
        if i - 1 < len(script_scenes):
            scene_text = str((script_scenes[i - 1] or {}).get('text', '')).strip()
        if not scene_text:
            scene_text = str(scene.get('text', '')).strip()
        if not scene_text:
            scene_text = f'Сцена {i}: ключевое преимущество товара.'

        scene_duration = float(scene.get('duration', service.cfg.target_sec))
        min_sec, max_sec, target_sec = service.resolve_window(scene_duration)
        adaptive_window = scene_duration < service.cfg.min_sec or scene_duration > service.cfg.max_sec
        seg_name = f'scene_{i:03d}'

        result = service.generate_segment(
            intent=scene_text,
            out_dir=out_root,
            seg_name=seg_name,
            style=style,
            min_sec=min_sec,
            max_sec=max_sec,
            target_sec=target_sec,
            voice=voice,
            atempo_max_delta=(0.50 if adaptive_window else None),
        )
        result['scene_idx'] = i
        result['scene_text_source'] = scene_text
        result['scene_duration_target'] = target_sec
        result['scene_duration_window'] = {'min': min_sec, 'max': max_sec}
        result['adaptive_window'] = adaptive_window
        segment_results.append(result)

        concat_lines.append(f"file '{Path(result['audio']).as_posix()}'")

    concat_file = out_root / 'concat.txt'
    concat_file.write_text('\n'.join(concat_lines), encoding='utf-8')

    voiceover_path = jd / 'input' / 'audio' / 'voiceover.mp3'
    cmd = (
        f"ffmpeg -y -f concat -safe 0 -i {shlex.quote(str(concat_file))} "
        f"-c:a libmp3lame -b:a 128k -ar 24000 -ac 1 {shlex.quote(str(voiceover_path))}"
    )
    subprocess.check_call(cmd, shell=True)

    report = {
        'job_id': job_id,
        'tts_provider': service.cfg.tts_provider,
        'voice': voice or (service.cfg.elevenlabs_voice_id if service.cfg.tts_provider == 'elevenlabs' else service.cfg.voice),
        'text_model': service.cfg.text_model,
        'tts_model': (service.cfg.elevenlabs_model_id if service.cfg.tts_provider == 'elevenlabs' else service.cfg.tts_model),
        'window_sec_default': {'min': service.cfg.min_sec, 'max': service.cfg.max_sec, 'target': service.cfg.target_sec},
        'window_policy': 'adaptive_to_timeline_when_scene_outside_default',
        'segments': segment_results,
        'output_voiceover': str(voiceover_path),
    }
    (jd / 'output' / 'tts_report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')

    return voiceover_path
