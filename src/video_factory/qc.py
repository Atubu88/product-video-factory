import json
from pathlib import Path
from .paths import job_dir


def run_qc(job_id: str, fail_on_issues: bool = False) -> dict:
    jd = job_dir(job_id)
    timeline_path = jd / 'timeline.json'
    if not timeline_path.exists():
        raise RuntimeError('timeline.json not found. Run build-timeline first.')

    obj = json.loads(timeline_path.read_text(encoding='utf-8'))
    issues = []
    scenes = obj.get('scenes', [])

    if not scenes:
        issues.append({'idx': None, 'kind': 'empty_timeline'})

    prev_end = None
    for s in scenes:
        st, en = float(s['start']), float(s['end'])
        if en <= st:
            issues.append({'idx': s['idx'], 'kind': 'bad_window'})
        if prev_end is not None and st < prev_end - 0.02:
            issues.append({'idx': s['idx'], 'kind': 'overlap'})
        prev_end = en
        if not Path(s['media_path']).exists():
            issues.append({'idx': s['idx'], 'kind': 'missing_media'})

    # Basic script checks for fail-fast pipeline mode
    script_path = jd / 'script.json'
    if not script_path.exists():
        issues.append({'idx': None, 'kind': 'missing_script'})
    else:
        try:
            script = json.loads(script_path.read_text(encoding='utf-8'))
            top = (script.get('top_text') or script.get('title') or '').strip()
            bottom = (script.get('bottom_text') or script.get('price_text') or '').strip()
            if not top:
                issues.append({'idx': None, 'kind': 'missing_top_text'})
            if not bottom:
                issues.append({'idx': None, 'kind': 'missing_bottom_text'})
        except Exception:
            issues.append({'idx': None, 'kind': 'bad_script_json'})

    report = {
        'job_id': job_id,
        'scene_count': len(scenes),
        'issue_count': len(issues),
        'issues': issues
    }

    out = jd / 'output' / 'qc_report.json'
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')

    if fail_on_issues and issues:
        kinds = ', '.join(sorted({x.get('kind', 'unknown') for x in issues}))
        raise RuntimeError(f'QC fail-fast: {len(issues)} issue(s): {kinds}')

    return report
