import json
import re
import time
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import Request, urlopen

try:
    from PIL import ImageFont
except Exception:
    ImageFont = None

from .feed import ingest_feed
from .paths import TEMPLATES, job_dir
from .timeline import build_timeline
from .qc import run_qc
from .render import render
from .tts_service import synthesize_job_voiceover


def _safe_name(name: str) -> str:
    name = re.sub(r'[^a-zA-Z0-9._-]+', '_', name or 'img')
    return name.strip('_') or 'img'


def _download(url: str, out: Path, timeout: int = 30):
    req = Request(url, headers={'User-Agent': 'Mozilla/5.0 (compatible; VideoFactoryMedia/1.0)'})
    with urlopen(req, timeout=timeout) as r:
        out.write_bytes(r.read())


def _prepare_media(job_id: str, media_urls: list[str], max_media: int = 8, retries: int = 3) -> tuple[list[Path], list[dict]]:
    jd = job_dir(job_id)
    media_dir = jd / 'input' / 'media'
    media_dir.mkdir(parents=True, exist_ok=True)

    # clean existing files for deterministic output
    for p in media_dir.glob('*'):
        if p.is_file():
            p.unlink()

    saved = []
    report = []
    for i, u in enumerate(media_urls[:max_media], start=1):
        path = urlparse(u).path
        ext = Path(path).suffix.lower() or '.jpg'
        if ext not in {'.jpg', '.jpeg', '.png', '.webp', '.mp4', '.mov'}:
            ext = '.jpg'
        fname = f'{i:02d}_{_safe_name(Path(path).stem)}{ext}'
        out = media_dir / fname

        last_err = None
        ok = False
        for a in range(1, max(1, retries) + 1):
            try:
                _download(u, out, timeout=45)
                saved.append(out)
                report.append({'url': u, 'file': str(out), 'status': 'ok', 'attempt': a})
                ok = True
                break
            except Exception as e:
                last_err = f'{type(e).__name__}: {e}'
                time.sleep(0.8 * a)

        if not ok:
            report.append({'url': u, 'file': str(out), 'status': 'failed', 'error': last_err})

    jd = job_dir(job_id)
    (jd / 'ingest' / 'download_report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    return saved, report


def _clean_title(s: str) -> str:
    s = (s or '').strip()
    s = re.sub(r'\s+', ' ', s)
    # remove common tail junk from feeds/pages
    s = re.sub(r'\s*[-|–—]\s*(temu|amazon|aliexpress|shop|store)\b.*$', '', s, flags=re.I)
    s = s.replace('™', '').replace('®', '')
    return s.strip() or 'Product'


def _text_px_width(s: str, font_px: int = 68) -> int:
    s = (s or '').replace('\n', ' ').strip()
    if not s:
        return 0
    if ImageFont is None:
        # conservative fallback when PIL is unavailable
        return int(len(s) * font_px * 0.58)
    try:
        # common Linux font path used by ffmpeg/drawtext setups
        font = ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf', font_px)
    except Exception:
        return int(len(s) * font_px * 0.58)
    box = font.getbbox(s)
    return max(0, int(box[2] - box[0]))


def _fit_two_lines(text: str, line_max: int = 22, total_max: int = 64, max_px: int = 920, font_px: int = 68) -> str:
    text = re.sub(r'\s+', ' ', (text or '').strip())
    if len(text) > total_max:
        text = text[:total_max].rstrip()

    words = text.split(' ')
    lines = [[], [], []]  # allow up to 3 lines

    overflow = False
    for w in words:
        placed = False
        for i in range(3):
            candidate = (' '.join(lines[i] + [w])).strip()
            if len(candidate) <= line_max:
                lines[i].append(w)
                placed = True
                break
        if not placed:
            # force into last line if everything is full
            lines[2].append(w)
            overflow = True

    line1 = ' '.join(lines[0]).strip()
    line2 = ' '.join(lines[1]).strip()
    line3 = ' '.join(lines[2]).strip()

    # pixel-safe trim
    def trim_to_px(line: str) -> str:
        line = (line or '').strip()
        if not line:
            return line
        while line and _text_px_width(line, font_px=font_px) > max_px:
            if ' ' in line:
                line = line.rsplit(' ', 1)[0].rstrip(' ,.-')
            else:
                line = line[:-1]
        return line.strip()

    line1 = trim_to_px(line1)
    line2 = trim_to_px(line2)
    line3 = trim_to_px(line3)

    if line3:
        if overflow and not line3.endswith('…'):
            line3 = (line3.rstrip(' ,.-') + '…').strip()
        return f"{line1}\n{line2}\n{line3}" if line2 else f"{line1}\n{line3}"

    if line2:
        return f"{line1}\n{line2}"
    return line1


def _build_script_for_product(job_id: str, product: dict, scene_count: int):
    jd = job_dir(job_id)
    raw_title = (product.get('title') or 'Product').strip()
    title = _clean_title(raw_title)
    title_fitted = _fit_two_lines(title)
    price_text = (product.get('price_text') or 'Цена по запросу').strip()
    desc = (product.get('description') or '').strip()

    # short scene lines from description
    chunks = [x.strip() for x in re.split(r'[\n\.!?;]+', desc) if x.strip()]
    scene_lines = chunks[:scene_count]
    while len(scene_lines) < scene_count:
        fillers = [
            'Качество и надежность',
            'Подходит для ежедневного использования',
            'Пиши в директ для заказа',
            'Доставка по Украине'
        ]
        scene_lines.append(fillers[(len(scene_lines)) % len(fillers)])

    script = {
        'title': title,
        'top_text': title_fitted,
        'bottom_text': price_text,
        'scenes': [{'text': t} for t in scene_lines[:scene_count]]
    }
    (jd / 'script.json').write_text(json.dumps(script, ensure_ascii=False, indent=2), encoding='utf-8')


def run_feed_pipeline(
    job_id: str,
    feed_url: str,
    template_name: str,
    product_index: int = 0,
    limit: int = 0,
    product_id: str = '',
    strict_media: int = 0,
    preserve_timeline: bool = False,
    with_tts: bool = False,
    tts_style: str = 'natural spoken Russian',
    tts_voice: str = '',
) -> Path:
    jd = job_dir(job_id)
    t0 = time.time()
    steps = []

    def _mark(name: str, status: str = 'ok', **extra):
        item = {
            'step': name,
            'status': status,
            'at_s': round(time.time() - t0, 3),
        }
        item.update(extra)
        steps.append(item)

    report = {
        'job_id': job_id,
        'feed_url': feed_url,
        'template': template_name,
        'product_id_requested': product_id or None,
        'product_index_requested': int(product_index),
        'strict_media': int(strict_media),
        'preserve_timeline': bool(preserve_timeline),
        'with_tts': bool(with_tts),
        'tts_style': tts_style,
        'tts_voice': tts_voice or None,
        'status': 'running',
        'started_at_epoch_s': round(t0, 3),
    }

    try:
        ingest_feed(job_id, feed_url, limit)
        _mark('ingest_feed', limit=int(limit))

        products = json.loads((jd / 'ingest' / 'normalized' / 'products_payload.json').read_text(encoding='utf-8'))
        report['products_in_feed'] = len(products)
        if not products:
            raise RuntimeError('Feed has no products')

        product = None
        if product_id:
            for p in products:
                if str(p.get('id', '')).strip() == str(product_id).strip():
                    product = p
                    break
            if product is None:
                raise RuntimeError(f'product-id not found in feed: {product_id}')
        else:
            idx = max(0, min(int(product_index), len(products) - 1))
            product = products[idx]

        report['product_selected'] = {
            'id': product.get('id'),
            'title': product.get('title'),
            'price_text': product.get('price_text'),
        }
        _mark('select_product', product_id=str(product.get('id') or ''))

        media_urls = product.get('media') or []
        report['media_urls_count'] = len(media_urls)
        saved, download_report = _prepare_media(job_id, media_urls, max_media=8, retries=3)
        report['media_downloaded_count'] = len(saved)
        report['media_failed_count'] = sum(1 for x in download_report if x.get('status') != 'ok')
        _mark('download_media', ok=int(report['media_downloaded_count']), failed=int(report['media_failed_count']))

        if not saved:
            raise RuntimeError('No media downloaded from selected product')
        if strict_media and len(saved) < int(strict_media):
            raise RuntimeError(f'Media download below strict threshold: got {len(saved)} < required {int(strict_media)}')

        template = json.loads((TEMPLATES / f'{template_name}.json').read_text(encoding='utf-8'))
        scene_count = len(template.get('durations_sec', []))
        report['scene_count_planned'] = scene_count
        _build_script_for_product(job_id, product, scene_count)
        _mark('build_script', scene_count=int(scene_count))

        if not preserve_timeline:
            build_timeline(job_id, template_name)
            report['timeline_rebuilt'] = True
            _mark('build_timeline', mode='rebuilt')
        else:
            report['timeline_rebuilt'] = False
            _mark('build_timeline', mode='preserved')

        run_qc(job_id, fail_on_issues=True)
        report['qc'] = 'passed'
        _mark('qc', status='ok')

        if with_tts:
            voiceover_path = synthesize_job_voiceover(
                job_id,
                style=tts_style,
                voice=(tts_voice or None),
            )
            report['voiceover'] = str(voiceover_path)
            _mark('synth_voiceover', output=str(voiceover_path))

        out = render(job_id)
        _mark('render', output=str(out))
        report['status'] = 'ok'
        report['output'] = str(out)
        return out
    except Exception as e:
        report['status'] = 'failed'
        report['error'] = f'{type(e).__name__}: {e}'
        _mark('failed', status='error', error=report['error'])
        raise
    finally:
        report['duration_s'] = round(time.time() - t0, 3)
        report['steps_count'] = len(steps)
        (jd / 'output').mkdir(parents=True, exist_ok=True)
        (jd / 'output' / 'run_report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        (jd / 'output' / 'run_report_verbose.json').write_text(
            json.dumps({'summary': report, 'steps': steps}, ensure_ascii=False, indent=2),
            encoding='utf-8'
        )
