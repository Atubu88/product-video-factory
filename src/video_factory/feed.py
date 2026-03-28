import json
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.request import Request, urlopen

from .paths import job_dir

G_NS = {'g': 'http://base.google.com/ns/1.0'}


def _txt(node, path):
    x = node.find(path, G_NS)
    return (x.text or '').strip() if x is not None and x.text else ''


def _parse_price(price_text: str):
    if not price_text:
        return None, None
    parts = price_text.split()
    if len(parts) >= 2:
        currency = parts[-1]
        amount = ''.join(parts[:-1]).replace(' ', '')
        return amount, currency
    return price_text, None


def _fetch_xml(url: str) -> str:
    req = Request(url, headers={'User-Agent': 'Mozilla/5.0 (compatible; VideoFactoryFeed/1.0)'})
    with urlopen(req, timeout=30) as r:
        return r.read().decode('utf-8', errors='replace')


def ingest_feed(job_id: str, url: str, limit: int = 0) -> Path:
    jd = job_dir(job_id)
    ingest_dir = jd / 'ingest'
    raw_dir = ingest_dir / 'raw'
    ext_dir = ingest_dir / 'extracted'
    norm_dir = ingest_dir / 'normalized'
    raw_dir.mkdir(parents=True, exist_ok=True)
    ext_dir.mkdir(parents=True, exist_ok=True)
    norm_dir.mkdir(parents=True, exist_ok=True)

    xml_text = _fetch_xml(url)
    (raw_dir / 'feed.xml').write_text(xml_text, encoding='utf-8')

    root = ET.fromstring(xml_text)
    channel = root.find('channel')
    items = channel.findall('item') if channel is not None else []
    if limit and limit > 0:
        items = items[:limit]

    extracted_items = []
    normalized_items = []

    for it in items:
        pid = _txt(it, 'g:id') or _txt(it, 'id')
        title = _txt(it, 'g:title') or _txt(it, 'title')
        desc = _txt(it, 'g:description') or _txt(it, 'description')
        link = _txt(it, 'link')
        brand = _txt(it, 'g:brand')
        product_type = _txt(it, 'g:product_type')
        availability = _txt(it, 'g:availability')
        price_text = _txt(it, 'g:price')
        price, currency = _parse_price(price_text)

        media = []
        main_img = _txt(it, 'g:image_link')
        if main_img:
            media.append(main_img)
        for x in it.findall('g:additional_image_link', G_NS):
            if x.text and x.text.strip():
                media.append(x.text.strip())

        # uniq keep order
        seen = set()
        media_uniq = []
        for m in media:
            if m in seen:
                continue
            seen.add(m)
            media_uniq.append(m)

        extracted_items.append({
            'id': pid,
            'title': title,
            'description': desc,
            'link': link,
            'brand': brand,
            'product_type': product_type,
            'availability': availability,
            'price_raw': price_text,
            'images': media_uniq,
        })

        normalized_items.append({
            'id': pid,
            'source_url': link,
            'title': title or 'Product',
            'price': price,
            'currency': currency,
            'price_text': price_text or 'Цена по запросу',
            'brand': brand or None,
            'description': desc or '',
            'media': media_uniq,
            'availability': availability or None,
            'product_type': product_type or None,
            'confidence': 1.0 if title and media_uniq else 0.7,
        })

    (ext_dir / 'feed_items.json').write_text(json.dumps(extracted_items, ensure_ascii=False, indent=2), encoding='utf-8')
    (norm_dir / 'products_payload.json').write_text(json.dumps(normalized_items, ensure_ascii=False, indent=2), encoding='utf-8')

    # convenience: first product as single payload for current pipeline
    first = normalized_items[0] if normalized_items else {
        'title': 'Product',
        'price_text': 'Цена по запросу',
        'media': [],
        'confidence': 0.0,
    }
    (norm_dir / 'product_payload.json').write_text(json.dumps(first, ensure_ascii=False, indent=2), encoding='utf-8')

    report = {
        'status': 'ok' if normalized_items else 'empty',
        'source': 'feed',
        'feed_url': url,
        'items_total': len(normalized_items),
    }
    (ingest_dir / 'ingest_report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')

    return norm_dir / 'products_payload.json'
