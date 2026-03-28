import json
import re
import time
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlparse, parse_qs, unquote
from urllib.request import Request, urlopen

from .paths import job_dir


class _MetaParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.meta = []
        self.in_jsonld = False
        self._buf = []
        self.jsonld = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag.lower() == 'meta':
            self.meta.append(a)
        if tag.lower() == 'script' and (a.get('type', '').lower() == 'application/ld+json'):
            self.in_jsonld = True
            self._buf = []

    def handle_data(self, data):
        if self.in_jsonld:
            self._buf.append(data)

    def handle_endtag(self, tag):
        if tag.lower() == 'script' and self.in_jsonld:
            blob = ''.join(self._buf).strip()
            if blob:
                self.jsonld.append(blob)
            self.in_jsonld = False
            self._buf = []


def _fetch_html(url: str) -> tuple[str, dict]:
    t0 = time.time()
    req = Request(url, headers={'User-Agent': 'Mozilla/5.0 (compatible; VideoFactoryBot/1.0)'})
    with urlopen(req, timeout=20) as r:
        html = r.read().decode('utf-8', errors='replace')
        final_url = r.geturl()
        status = getattr(r, 'status', 200)
    return html, {
        'source_url': url,
        'final_url': final_url,
        'status': status,
        'elapsed_ms': int((time.time() - t0) * 1000),
    }


def _safe_load_json(s: str):
    try:
        return json.loads(s)
    except Exception:
        return None


def _norm_price_text(price, currency):
    if price is None:
        return None
    p = str(price).strip()
    c = (currency or '').strip()
    return f'{p} {c}'.strip()


def _extract_temu_url_hints(url: str) -> dict:
    q = parse_qs(urlparse(url).query)
    imgs = []
    for k in ('top_gallery_url', 'thumb_url', 'image_url'):
        for v in q.get(k, []):
            if v:
                imgs.append(unquote(v))
    return {'images': imgs}


def _extract_candidates(html: str, base_url: str) -> dict:
    p = _MetaParser()
    p.feed(html)

    title_candidates = []
    price_candidates = []
    currency_candidates = []
    images_candidates = []
    brand_candidates = []

    # <title>
    m_title = re.search(r'<title[^>]*>(.*?)</title>', html, flags=re.I | re.S)
    if m_title:
        v = re.sub(r'\s+', ' ', m_title.group(1)).strip()
        if v:
            title_candidates.append({'value': v, 'source': 'html_title', 'score': 0.4})

    # meta tags
    for m in p.meta:
        key = (m.get('property') or m.get('name') or '').strip().lower()
        val = (m.get('content') or '').strip()
        if not key or not val:
            continue
        if key in {'og:title', 'twitter:title'}:
            title_candidates.append({'value': val, 'source': f'meta:{key}', 'score': 0.7})
        if key in {'product:price:amount', 'og:price:amount', 'price'}:
            price_candidates.append({'value': val, 'source': f'meta:{key}', 'score': 0.8})
        if key in {'product:price:currency', 'og:price:currency', 'currency'}:
            currency_candidates.append({'value': val, 'source': f'meta:{key}', 'score': 0.8})
        if key in {'og:image', 'twitter:image'}:
            images_candidates.append({'value': urljoin(base_url, val), 'source': f'meta:{key}', 'score': 0.8})

    # json-ld
    jsonld_objs = []
    for blob in p.jsonld:
        obj = _safe_load_json(blob)
        if obj is None:
            continue
        if isinstance(obj, list):
            jsonld_objs.extend(obj)
        else:
            jsonld_objs.append(obj)

    def walk(o):
        if isinstance(o, list):
            for x in o:
                yield from walk(x)
        elif isinstance(o, dict):
            yield o
            for v in o.values():
                yield from walk(v)

    for obj in walk(jsonld_objs):
        typ = str(obj.get('@type', '')).lower()
        if 'product' in typ:
            if obj.get('name'):
                title_candidates.append({'value': str(obj['name']).strip(), 'source': 'jsonld:product.name', 'score': 0.95})
            if obj.get('brand'):
                b = obj['brand']
                if isinstance(b, dict):
                    b = b.get('name')
                if b:
                    brand_candidates.append({'value': str(b).strip(), 'source': 'jsonld:product.brand', 'score': 0.9})
            img = obj.get('image')
            if isinstance(img, str):
                images_candidates.append({'value': urljoin(base_url, img), 'source': 'jsonld:product.image', 'score': 0.9})
            elif isinstance(img, list):
                for u in img:
                    if isinstance(u, str):
                        images_candidates.append({'value': urljoin(base_url, u), 'source': 'jsonld:product.image', 'score': 0.9})
            offers = obj.get('offers')
            if isinstance(offers, dict):
                if offers.get('price') is not None:
                    price_candidates.append({'value': str(offers.get('price')).strip(), 'source': 'jsonld:offers.price', 'score': 0.95})
                if offers.get('priceCurrency'):
                    currency_candidates.append({'value': str(offers.get('priceCurrency')).strip(), 'source': 'jsonld:offers.currency', 'score': 0.95})

    # loose price regex fallback (handles many storefront blobs)
    for m in re.finditer(r'"price"\s*[:=]\s*"?([0-9]+(?:[\.,][0-9]{1,2})?)"?', html, flags=re.I):
        price_candidates.append({'value': m.group(1), 'source': 'regex:price', 'score': 0.35})
    for m in re.finditer(r'"priceCurrency"\s*[:=]\s*"([A-Z]{3})"', html, flags=re.I):
        currency_candidates.append({'value': m.group(1), 'source': 'regex:currency', 'score': 0.35})

    # basic img fallback from html src
    for m in re.finditer(r'<img[^>]+src=["\']([^"\']+)["\']', html, flags=re.I):
        u = urljoin(base_url, m.group(1).strip())
        if u:
            images_candidates.append({'value': u, 'source': 'html:img.src', 'score': 0.25})

    return {
        'title_candidates': title_candidates,
        'price_candidates': price_candidates,
        'currency_candidates': currency_candidates,
        'images_candidates': images_candidates,
        'brand_candidates': brand_candidates,
        'jsonld_blobs_count': len(p.jsonld),
        'meta_count': len(p.meta),
    }


def _pick_best(cands):
    if not cands:
        return None
    return sorted(cands, key=lambda x: float(x.get('score', 0)), reverse=True)[0]


def _uniq_values(cands):
    seen = set()
    out = []
    for c in sorted(cands, key=lambda x: float(x.get('score', 0)), reverse=True):
        v = c.get('value')
        if not v or v in seen:
            continue
        seen.add(v)
        out.append(v)
    return out


def ingest_url(job_id: str, url: str) -> Path:
    jd = job_dir(job_id)
    ingest_dir = jd / 'ingest'
    raw_dir = ingest_dir / 'raw'
    ext_dir = ingest_dir / 'extracted'
    norm_dir = ingest_dir / 'normalized'
    raw_dir.mkdir(parents=True, exist_ok=True)
    ext_dir.mkdir(parents=True, exist_ok=True)
    norm_dir.mkdir(parents=True, exist_ok=True)

    html, fetch_meta = _fetch_html(url)

    (raw_dir / 'http_response.html').write_text(html, encoding='utf-8')
    (raw_dir / 'fetch_meta.json').write_text(json.dumps(fetch_meta, ensure_ascii=False, indent=2), encoding='utf-8')

    extracted = _extract_candidates(html, fetch_meta['final_url'])

    # Domain-specific URL hints (Temu ad links often carry top image in query params)
    final_url = fetch_meta['final_url']
    host = (urlparse(final_url).hostname or '').lower()
    if 'temu.' in host:
        hints = _extract_temu_url_hints(final_url)
        for u in hints['images']:
            extracted['images_candidates'].append({'value': u, 'source': 'temu:url_param', 'score': 0.92})

    (ext_dir / 'candidates.json').write_text(json.dumps(extracted, ensure_ascii=False, indent=2), encoding='utf-8')

    best_title = _pick_best(extracted['title_candidates'])
    best_price = _pick_best(extracted['price_candidates'])
    best_currency = _pick_best(extracted['currency_candidates'])
    best_brand = _pick_best(extracted['brand_candidates'])
    media = _uniq_values(extracted['images_candidates'])[:12]

    title = (best_title or {}).get('value') or 'Product'
    host = (urlparse(fetch_meta['final_url']).hostname or '').lower()
    if 'temu.' in host and (not title or 'temu' in title.lower()):
        slug = urlparse(fetch_meta['final_url']).path.strip('/').split('/')[-1]
        slug = re.sub(r'-g-\d+$', '', slug)
        slug = slug.replace('-', ' ').strip()
        if slug:
            title = slug
    price = (best_price or {}).get('value')
    currency = (best_currency or {}).get('value')
    price_text = _norm_price_text(price, currency) or 'Цена по запросу'

    signal_count = sum([
        1 if best_title else 0,
        1 if best_price else 0,
        1 if best_currency else 0,
        1 if media else 0,
    ])
    confidence = round(signal_count / 4, 2)

    payload = {
        'source_url': fetch_meta['source_url'],
        'final_url': fetch_meta['final_url'],
        'title': title,
        'price': price,
        'currency': currency,
        'price_text': price_text,
        'brand': (best_brand or {}).get('value'),
        'media': media,
        'confidence': confidence,
    }

    decision_log = {
        'picked': {
            'title': best_title,
            'price': best_price,
            'currency': best_currency,
            'brand': best_brand,
        },
        'fallbacks': {
            'title': 'Product' if not best_title else None,
            'price_text': 'Цена по запросу' if not best_price else None,
        }
    }

    report = {
        'status': 'ok' if confidence >= 0.5 else 'partial',
        'confidence': confidence,
        'counts': {
            'title_candidates': len(extracted['title_candidates']),
            'price_candidates': len(extracted['price_candidates']),
            'currency_candidates': len(extracted['currency_candidates']),
            'images_candidates': len(extracted['images_candidates']),
        }
    }

    (norm_dir / 'product_payload.json').write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
    (norm_dir / 'decision_log.json').write_text(json.dumps(decision_log, ensure_ascii=False, indent=2), encoding='utf-8')
    (ingest_dir / 'ingest_report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')

    return norm_dir / 'product_payload.json'
