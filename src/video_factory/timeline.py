import json
from pathlib import Path
from .paths import TEMPLATES, job_dir


def build_timeline(job_id: str, template_name: str) -> Path:
    jd = job_dir(job_id)
    template = json.loads((TEMPLATES / f'{template_name}.json').read_text(encoding='utf-8'))
    script = json.loads((jd / 'script.json').read_text(encoding='utf-8'))

    media_files = sorted((jd / 'input' / 'media').glob('*'))
    if not media_files:
        raise RuntimeError('No media files in input/media')

    durations = template['durations_sec']
    scenes_text = script.get('scenes', [])
    scene_defaults = template.get('scene_defaults', {})
    scene_overrides = template.get('scenes_overrides', [])

    timeline = []
    t = 0.0
    for i, dur in enumerate(durations):
        media = media_files[i % len(media_files)]
        txt = scenes_text[i]['text'] if i < len(scenes_text) else ''
        ov = scene_overrides[i] if i < len(scene_overrides) and isinstance(scene_overrides[i], dict) else {}
        timeline.append({
            'idx': i + 1,
            'start': round(t, 3),
            'end': round(t + float(dur), 3),
            'duration': float(dur),
            'media_path': str(media),
            'text': txt,
            'effect': ov.get('effect', scene_defaults.get('effect', 'none')),
            'transition_out': ov.get('transition', scene_defaults.get('transition', 'cut')),
            'transition_duration': float(ov.get('transition_duration', scene_defaults.get('transition_duration', 0.25)))
        })
        t += float(dur)

    out = {
        'job_id': job_id,
        'template': template_name,
        'layout': template.get('layout', 'fullscreen'),
        'target': template['target'],
        'total_duration': round(t, 3),
        'scenes': timeline
    }

    timeline_path = jd / 'timeline.json'
    timeline_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding='utf-8')
    return timeline_path
