"""Refresh docs/views.json: YouTube view counts for every video on the map.

The map's 閲覧数順 sort and the small 再生数 in each card read docs/views.json
({videoId: views}); places.json itself carries no view counts.

How counts are gathered, cheapest first:
  1. yt-dlp flat-playlist of the channel's /videos tab (one pass, all videos).
  2. For ids still missing (shorts have no count in the flat listing, and any
     video the tab missed), the watch page's "viewCount", a few at a time.

Existing counts are kept when a fetch fails, so a bad run never wipes the file.
Run: python3 scripts/fetch_views.py [--max-missing N]
"""
import json
import re
import subprocess
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLACES = ROOT / 'docs' / 'places.json'
VIEWS = ROOT / 'docs' / 'views.json'
CHANNEL = 'UCSK8zAlFJLpK4q9ys5LGCbQ'
UA = {'User-Agent': 'Mozilla/5.0 (travel-map views)'}


def from_channel_tab():
    try:
        out = subprocess.run(
            ['yt-dlp', '-i', '--flat-playlist', '--print', '%(id)s %(view_count)s',
             f'https://www.youtube.com/channel/{CHANNEL}/videos'],
            capture_output=True, text=True, timeout=600)
    except Exception as e:
        print('yt-dlp unavailable:', e)
        return {}
    got = {}
    for line in out.stdout.splitlines():
        p = line.split()
        if len(p) == 2 and p[1].isdigit():
            got[p[0]] = int(p[1])
    return got


def from_watch_page(vid):
    try:
        req = urllib.request.Request(f'https://www.youtube.com/watch?v={vid}', headers=UA)
        with urllib.request.urlopen(req, timeout=30) as r:
            buf = b''
            while b'"viewCount"' not in buf:
                chunk = r.read(65536)
                if not chunk:
                    return vid, None
                buf += chunk
        m = re.search(rb'"viewCount":"(\d+)"', buf)
        return vid, int(m.group(1)) if m else None
    except Exception:
        return vid, None


def main():
    max_missing = None
    if '--max-missing' in sys.argv:
        max_missing = int(sys.argv[sys.argv.index('--max-missing') + 1])
    places = json.loads(PLACES.read_text())
    want = [v['id'] for p in places for v in p.get('videos', [])]
    views = json.loads(VIEWS.read_text()) if VIEWS.exists() else {}
    tab = from_channel_tab()
    views.update(tab)
    # shorts never appear in the tab counts, so refresh those (and any other
    # id the tab missed) from their watch pages; old counts survive failures
    missing = [vid for vid in want if vid not in tab]
    if max_missing is not None:
        missing = missing[:max_missing]
    if missing:
        with ThreadPoolExecutor(max_workers=8) as ex:
            for vid, n in ex.map(from_watch_page, missing):
                if n is not None:
                    views[vid] = n
    views = {vid: views[vid] for vid in want if vid in views}
    VIEWS.write_text(json.dumps(views, separators=(',', ':')))
    print(f'views: {len(views)}/{len(want)} videos')


if __name__ == '__main__':
    main()
