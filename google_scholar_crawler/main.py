import html as html_lib
import json
from urllib.parse import unquote
import re
from datetime import datetime, timezone
from pathlib import Path

import requests
from bs4 import BeautifulSoup

RESULTS_DIR = Path('results')
HISTORY_FILE = RESULTS_DIR / 'gs_history.json'
PREVIOUS_DIR = Path('previous_stats')


def load_json(path: Path):
    if path.exists():
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    return None


def load_previous_data():
    return load_json(PREVIOUS_DIR / 'gs_data.json')


def load_history():
    return load_json(HISTORY_FILE) or load_json(PREVIOUS_DIR / 'gs_history.json') or []


def try_fetch_google_scholar(author_id: str):
    url = f'https://scholar.google.com/citations?user={author_id}&hl=en&pagesize=100'
    html = None

    try:
        from curl_cffi import requests as curl_requests
        response = curl_requests.get(url, impersonate='chrome124', timeout=30)
        if response.status_code == 200 and 'gsc_a_tr' in response.text:
            html = response.text
    except Exception as exc:
        print(f'curl_cffi Scholar fetch failed: {exc}')

    if html is None:
        headers = {
            'User-Agent': (
                'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) '
                'AppleWebKit/537.36 (KHTML, like Gecko) '
                'Chrome/124.0.0.0 Safari/537.36'
            ),
            'Accept-Language': 'en-US,en;q=0.9',
        }
        response = requests.get(url, headers=headers, timeout=30)
        if response.status_code == 200 and 'gsc_a_tr' in response.text:
            html = response.text
        else:
            raise RuntimeError(
                f'Google Scholar blocked or returned unexpected page '
                f'(status={response.status_code}, len={len(response.text)})'
            )

    soup = BeautifulSoup(html, 'html.parser')
    name_ele = soup.select_one('#gsc_prf_in')
    name = name_ele.get_text(strip=True) if name_ele else author_id

    citedby = None
    for row in soup.select('#gsc_rsb_st tbody tr'):
        cells = [c.get_text(strip=True) for c in row.find_all(['th', 'td'])]
        if cells and cells[0].lower().startswith('citations'):
            try:
                citedby = int(cells[1].replace(',', ''))
            except (ValueError, IndexError):
                pass
            break

    if citedby is None or citedby <= 0 or name != 'Yuechun Sun':
        raise RuntimeError('Scholar name or total missing or unexpected; keeping last snapshot')

    publications = {}
    for row in soup.select('#gsc_a_b .gsc_a_tr'):
        title_ele = row.select_one('a.gsc_a_at')
        cite_ele = row.select_one('a.gsc_a_ac')
        if not title_ele:
            continue
        href = title_ele.get('href', '')
        match = re.search(r'citation_for_view=([^&]+)', href)
        if not match:
            continue
        pub_id = unquote(html_lib.unescape(match.group(1)))
        title = html_lib.unescape(title_ele.get_text(' ', strip=True))
        cite_text = cite_ele.get_text(strip=True) if cite_ele else ''
        digits = cite_text.rstrip('*').strip().replace(',', '')
        num_citations = int(digits or '0')
        publications[pub_id] = {
            'author_pub_id': pub_id,
            'num_citations': num_citations,
            'bib': {'title': title},
        }

    if not publications or any(not k.startswith(author_id + ':') for k in publications):
        raise RuntimeError('Missing or incorrect Scholar publications')

    return {
        'name': name,
        'scholar_id': author_id,
        'citedby': citedby,
        'publications': publications,
        'source': 'google_scholar',
        'updated': datetime.now(timezone.utc).isoformat(),
    }


def attach_deltas(author: dict, previous: dict):
    previous = previous or {}
    previous_pubs = previous.get('publications', {})
    previous_paper_stats = previous.get('paper_stats', {})
    previous_total = previous.get('citedby')

    paper_stats = {}
    for pub_id, pub in author['publications'].items():
        citations = pub.get('num_citations', 0) or 0
        prev_citations = None
        if pub_id in previous_paper_stats:
            prev_citations = previous_paper_stats[pub_id].get('num_citations')
        elif pub_id in previous_pubs:
            prev_citations = previous_pubs[pub_id].get('num_citations')
        delta = None if prev_citations is None else citations - (prev_citations or 0)
        paper_stats[pub_id] = {
            'title': pub.get('bib', {}).get('title', ''),
            'num_citations': citations,
            'previous_citations': prev_citations,
            'delta': delta,
        }

    author['paper_stats'] = paper_stats
    author['citedby_delta'] = None if previous_total is None else (author.get('citedby', 0) - previous_total)
    return author


def write_outputs(author: dict):
    RESULTS_DIR.mkdir(exist_ok=True)
    with open(RESULTS_DIR / 'gs_data.json', 'w', encoding='utf-8') as outfile:
        json.dump(author, outfile, ensure_ascii=False)

    shieldio_data = {
        'schemaVersion': 1,
        'label': 'citations',
        'message': f"{author.get('citedby', 0)}",
        'color': '9cf',
        'labelColor': 'f6f6f6',
    }
    with open(RESULTS_DIR / 'gs_data_shieldsio.json', 'w', encoding='utf-8') as outfile:
        json.dump(shieldio_data, outfile, ensure_ascii=False)

    history = load_history()
    history.append({
        'updated': author['updated'],
        'source': author.get('source'),
        'citedby': author.get('citedby', 0),
        'citedby_delta': author.get('citedby_delta'),
        'publications': {
            pub_id: {
                'title': stats['title'],
                'num_citations': stats['num_citations'],
                'delta': stats['delta'],
            }
            for pub_id, stats in author.get('paper_stats', {}).items()
        },
    })
    history = history[-400:]
    with open(HISTORY_FILE, 'w', encoding='utf-8') as outfile:
        json.dump(history, outfile, ensure_ascii=False, indent=2)

    with open(RESULTS_DIR / 'gs_paper_deltas.json', 'w', encoding='utf-8') as outfile:
        json.dump({
            'updated': author['updated'],
            'source': author.get('source'),
            'citedby': author.get('citedby', 0),
            'citedby_delta': author.get('citedby_delta'),
            'papers': author.get('paper_stats', {}),
        }, outfile, ensure_ascii=False, indent=2)


def main():
    author_id = 'FlE8Nb0AAAAJ'
    previous = load_previous_data() or {}
    author = try_fetch_google_scholar(author_id)

    author = attach_deltas(author, previous)
    write_outputs(author)

    print(json.dumps({
        'name': author.get('name'),
        'source': author.get('source'),
        'citedby': author.get('citedby'),
        'citedby_delta': author.get('citedby_delta'),
        'papers': author.get('paper_stats'),
        'note': author.get('note'),
    }, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
