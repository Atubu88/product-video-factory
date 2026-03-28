# Architecture v1 (FFmpeg-first)

## Scope
Первый рабочий блок: ручные входы -> timeline -> FFmpeg render -> QC.

## Components
- `init-job`: создаёт изолированное рабочее пространство job.
- `build-timeline`: трансформирует `template + script + media` в `timeline.json`.
- `qc`: проверяет базовую корректность timeline перед рендером.
- `render`: строит scene clips, concat, добавляет voiceover/silence, экспортирует final mp4.

## Data contracts
- `script.json`: бизнес-текст сцен.
- `template.json`: целевые параметры ролика и длительности сцен.
- `timeline.json`: источник истины для рендера.

## Why this design
- Детерминированный pipeline (каждый этап переиспользуемый)
- Прозрачный дебаг (артефакты по job)
- Легко подключить GPT/TTS/publisher на следующих этапах без переписывания render-ядра.

## Next steps (v2)
1. Добавить субтитры (SRT burn-in или sidecar).
2. Добавить TTS-step (`script -> voiceover.mp3`) внутри job.
3. Добавить audio ducking (music under voice).
4. Добавить platform presets (TikTok/IG/YT Shorts).
5. Добавить publish adapters и lead webhooks.
