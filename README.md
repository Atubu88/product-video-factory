# Product Video Factory (MVP)

Каркас пайплайна для генерации товарных вертикальных видео по шаблону.

## Цель v1
Сделать **первый рабочий блок FFmpeg**:
- берёт ручные входы (фото/видео, озвучка, тексты)
- строит timeline
- рендерит итоговый ролик 1080x1920 (H.264 + AAC)

## Структура

- `jobs/<job_id>/input` — входные файлы (media/audio/subtitles)
- `jobs/<job_id>/output` — выходные файлы
- `jobs/<job_id>/timeline.json` — покадровый план сцен
- `templates/*.json` — шаблоны длительностей/стилей
- `src/video_factory/` — код

## Быстрый старт

```bash
cd /home/fanfan/projects/product-video-factory
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt

# 1) Создать job
python -m video_factory.cli init-job --job demo_001

# 2) Положить файлы в jobs/demo_001/input/media и (опц.) voiceover.mp3
# 3) Собрать timeline из шаблона
python -m video_factory.cli build-timeline --job demo_001 --template short_30s

# 4) (Опц.) Синтез voiceover из script+timeline через GPT+TTS
# Требуется OPENAI_API_KEY в env
python -m video_factory.cli synth-voiceover --job demo_001 --style "natural spoken Russian" --voice alloy

# 5) QC
python -m video_factory.cli qc --job demo_001

# 6) Рендер
python -m video_factory.cli render --job demo_001
```

## Best practices, заложенные в v1

- Явный `job_id` и folder-per-job
- JSON-контракт между этапами (`template -> timeline -> render`)
- FFmpeg вызывается через явный filtergraph (без магии)
- Предрендер QC (существование файлов, длительности)
- Логи и артефакты в `jobs/<job_id>/output`

## TTS интеграция (13–15 сек на сегмент)

Команда:

```bash
python -m video_factory.cli synth-voiceover --job demo_001 --style "natural spoken Russian" --voice alloy
```

`--voice`:
- при `TTS_PROVIDER=openai` → имя голоса (например `alloy`)
- при `TTS_PROVIDER=elevenlabs` → `voice_id` ElevenLabs

Что получает модуль:
- `jobs/<job>/timeline.json` (длительность и количество сцен)
- `jobs/<job>/script.json` (смыслы сцен: `scenes[].text`)
- ENV:
  - всегда для текста: `OPENAI_API_KEY` (`TEXT_MODEL=gpt-4o-mini`)
  - для озвучки OpenAI: `TTS_PROVIDER=openai`, `TTS_MODEL`, `TTS_VOICE`
  - для озвучки ElevenLabs: `TTS_PROVIDER=elevenlabs`, `ELEVENLABS_API_KEY`, `ELEVENLABS_MODEL_ID`, `ELEVENLABS_VOICE_ID`
  - плюс тайминг-настройки (`SEGMENT_MIN_SEC`, `SEGMENT_MAX_SEC` ...)

Что делает:
1. Для каждой сцены генерирует текст через `gpt-4o-mini` под окно 13–15 сек.
2. Делает TTS (по умолчанию `gpt-4o-mini-tts`).
3. Измеряет реальную длительность (`ffprobe`).
4. Если мимо окна — переписывает текст и повторяет (до 3 раз).
5. В конце склеивает сегменты в один `voiceover.mp3`.

Куда пишет результат:
- Финальный voiceover: `jobs/<job>/input/audio/voiceover.mp3`
- Сегменты: `jobs/<job>/output/tts_segments/*.mp3`
- Отчёт: `jobs/<job>/output/tts_report.json`

Интеграция в полный прогон:

```bash
python -m video_factory.cli run-feed \
  --job demo_001 \
  --feed-url "..." \
  --template short_30s \
  --with-tts \
  --tts-style "natural spoken Russian" \
  --tts-voice alloy
```

## Ограничения v1

- Пока без автопостинга
- Без AI-генерации сценария
- Без CRM-интеграции

Это намеренно: сначала стабильно закрываем монтажный слой.
