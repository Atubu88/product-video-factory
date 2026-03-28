# TTS Segment Pipeline (13–15 sec)

Чистая реализация без костылей:
- GPT-4o-mini: генерирует/переписывает текст под окно длительности
- TTS модель: синтезирует аудио
- ffprobe: измеряет реальную длину
- retry policy: до 3 итераций текста
- fallback: мягкий `atempo` (по умолчанию до ±6%)

## Почему так (best practice)
1. **Контроль по фактической длительности**, а не по символам.
2. **Сначала правка текста**, потом только минимальный DSP fallback.
3. **Явное окно + target** (13–15, цель ~14.2) — стабильнее в проде.
4. **Калибровка на голос/язык** через `TTS_CHARS_PER_SEC`.
5. **Логи попыток** (json output) для дебага и статистики.

## Быстрый старт

```bash
cd tts_pipeline
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env .env
# вставь OPENAI_API_KEY в .env
python segment_tts.py --intent "Короткое вводное сообщение о новом функционале"
```

Результат: JSON с полями `ok`, `final_text`, `audio_path`, `duration`, `attempts`.

## ENV

Смотри `.env.example`.
Минимум: `OPENAI_API_KEY`.

Рекомендуемые модели:
- `TEXT_MODEL=gpt-4o-mini`
- `TTS_MODEL=gpt-4o-mini-tts`
- `TTS_VOICE=alloy` (или любой поддерживаемый)

## Встраивание в проект

Используй как сервисный шаг в твоем пайплайне:

1. `compose_text(intent)`
2. `synthesize(text)`
3. `duration_sec(file)`
4. если мимо окна — `rewrite_to_fit()` и повтор
5. если после retries мимо — `atempo_fix()`

Контракт выхода (пример):

```json
{
  "ok": true,
  "final_text": "...",
  "audio_path": "tts_pipeline/output/segment_try2.mp3",
  "duration": 14.36,
  "attempts": [
    {"try": 1, "duration": 12.91, "text": "...", "audio": "..."},
    {"try": 2, "duration": 14.36, "text": "...", "audio": "..."}
  ]
}
```

## Производственные советы
- Держи **одинаковые voice/model/settings** для предсказуемости.
- Сделай офлайн калибровку `TTS_CHARS_PER_SEC` на 30–50 примерах.
- Храни статистику `predicted vs actual` и авто-подстраивай калибровку.
- Не растягивай `atempo` сильно: лучше перегенерить текст.
