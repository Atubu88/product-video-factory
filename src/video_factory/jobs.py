import json
from pathlib import Path
from .paths import job_dir


def init_job(job_id: str) -> Path:
    jd = job_dir(job_id)
    (jd / 'input' / 'media').mkdir(parents=True, exist_ok=True)
    (jd / 'input' / 'audio').mkdir(parents=True, exist_ok=True)
    (jd / 'output').mkdir(parents=True, exist_ok=True)
    (jd / 'ingest' / 'raw').mkdir(parents=True, exist_ok=True)
    (jd / 'ingest' / 'extracted').mkdir(parents=True, exist_ok=True)
    (jd / 'ingest' / 'normalized').mkdir(parents=True, exist_ok=True)

    readme = jd / 'input' / 'README.txt'
    if not readme.exists():
        readme.write_text(
            'Put product images/videos into input/media\n'
            'Optional voiceover: input/audio/voiceover.mp3\n'
            'Optional subtitles: input/audio/subtitles.srt\n',
            encoding='utf-8'
        )

    script = jd / 'script.json'
    if not script.exists():
        script.write_text(json.dumps({
            'title': 'Demo product',
            'scenes': [
                {'text': 'Hook: Why this product matters'},
                {'text': 'Problem your buyer has'},
                {'text': 'How product solves it'},
                {'text': 'Key feature #1'},
                {'text': 'Key feature #2'},
                {'text': 'CTA: Order now'}
            ]
        }, ensure_ascii=False, indent=2), encoding='utf-8')

    return jd
