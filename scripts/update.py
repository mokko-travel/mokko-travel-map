"""Add new blog posts and YouTube videos to docs/places.json without any AI.

Runs on GitHub Actions (see .github/workflows/update.yml), or locally:
    python3 scripts/update.py            # update docs/places.json
    python3 scripts/update.py --dry-run  # show what would be added, change nothing

Sources (all free, no keys):
  - Blog:    FC2 RSS gives the newest entry number; every entry after the last one
             already on the map is read from its page.
  - YouTube: the channel's public feed (newest 15 videos and shorts).
  - Position: GSI (国土地理院) address search.

How a place is found, in order:
  1. An address written in the post (住所 / 〒 / a line starting with a prefecture) → exact.
  2. The part of the title in （ ）, e.g. 「ラーメン王来軒　（阿蘇）」 → town centre.
  3. 「旅しよう日本 N日目」 → joined to the place that already has day N.
Only an exact address (conf 'high') is published automatically as a new place.
Anything weaker — a town-centre guess, a prefecture alone, or a name that only
prefix-matches a municipality (「あまてらす鉄道」→「あま市」のような誤判定) — is
written to scripts/review.json for a human to confirm first, never guessed.
Joining a post/video to a place that is already on the map stays automatic,
and a place marked "manual": true is never moved by this script.
"""
import html
import json
import math
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLACES = ROOT / 'docs' / 'places.json'
REVIEW = ROOT / 'scripts' / 'review.json'
CACHE = ROOT / 'scripts' / 'geocode_cache.json'

BLOG = 'https://mokkonotabi1955.blog92.fc2.com'
CHANNEL = 'UCSK8zAlFJLpK4q9ys5LGCbQ'
UA = {'User-Agent': 'Mozilla/5.0 (travel-map updater)'}
DRY = '--dry-run' in sys.argv

PREFS = ('北海道 青森県 岩手県 宮城県 秋田県 山形県 福島県 茨城県 栃木県 群馬県 埼玉県 千葉県 東京都 神奈川県 新潟県 富山県 '
         '石川県 福井県 山梨県 長野県 岐阜県 静岡県 愛知県 三重県 滋賀県 京都府 大阪府 兵庫県 奈良県 和歌山県 鳥取県 島根県 岡山県 '
         '広島県 山口県 徳島県 香川県 愛媛県 高知県 福岡県 佐賀県 長崎県 熊本県 大分県 宮崎県 鹿児島県 沖縄県').split()
PREF_RE = '|'.join(PREFS)
# short forms used in titles: （熊本） → 熊本県
PREF_SHORT = {p[:-1] if p[-1] in '県府' and p != '北海道' else p.replace('都', ''): p for p in PREFS}
PREF_SHORT['北海道'] = '北海道'

# genre by keywords in the title / video category (first match wins)
GENRE_RULES = [
    ('旅日記', r'旅しよう|日目|の旅\s*\d|めぐり\s*\d|ドライブ'),
    ('温泉', r'温泉|湯元|源泉|足湯'),
    ('宿', r'ホテル|旅館|宿|ペンション|民宿|リゾート|お宿|ゲストハウス|ステイ'),
    ('カフェ', r'カフェ|cafe|Cafe|CAFE|珈琲|コーヒー|喫茶|スイーツ|ケーキ|パン|ベーカリー|ジェラート'),
    ('グルメ', r'ラーメン|そば|蕎麦|うどん|寿司|鮨|食堂|レストラン|居酒屋|焼肉|カレー|定食|グルメ|ごはん|旅ごはん|料理|ランチ|バーガー|丼'),
    ('神社・寺', r'神社|神宮|寺|大社|稲荷|八幡|観音|御朱印'),
    ('博物館・美術館', r'美術館|博物館|記念館|資料館|ミュージアム|ギャラリー|展$|展\s|科学館|水族館'),
    ('花・公園', r'花|桜|さくら|公園|庭園|ガーデン|ラベンダー|紅葉|チューリップ|ひまわり|コスモス'),
    ('乗り物', r'電車|列車|鉄道|駅|トロッコ|フェリー|船|飛行機|空港|バス'),
    ('絶景', r'絶景|滝|峡|岬|展望|山$|湖|海岸|渓谷|夕日|朝日|雲海'),
    ('買い物', r'市場|マルシェ|ショップ|雑貨|道の駅|お土産|アウトレット'),
    ('街歩き', r'街|まち|町並み|散策|散歩|通り|商店街'),
]


def nf(s):
    return unicodedata.normalize('NFKC', s or '').strip()


def norm(s):
    s = re.sub(r'[（(].*?[)）]', '', nf(s))
    return re.sub(r'[\s・〜~\-、。!！?？「」『』&＆]', '', s).lower()


def get(url, timeout=20):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read().decode('utf-8', 'ignore')


def dist(a, b):
    r = math.pi / 180
    return 6371 * math.hypot((b[1] - a[1]) * r * math.cos((a[0] + b[0]) / 2 * r), (b[0] - a[0]) * r)


try:
    cache = json.loads(CACHE.read_text())
except Exception:
    cache = {}


def geocode(q):
    """GSI address search. Returns (lat, lng, title) or None."""
    q = re.sub(r'\s+', '', nf(q))
    if not q:
        return None
    if q not in cache:
        try:
            r = json.loads(get('https://msearch.gsi.go.jp/address-search/AddressSearch?q=' + urllib.parse.quote(q)))
            time.sleep(0.3)
            cache[q] = [r[0]['geometry']['coordinates'][1], r[0]['geometry']['coordinates'][0], r[0]['properties']['title']] if r else None
        except Exception as e:
            print('  geocode error', q, e)
            return None
    return cache[q]


def genre_of(*texts):
    t = ' '.join(texts)
    for g, rx in GENRE_RULES:
        if re.search(rx, t):
            return g
    return 'その他'


def kind_of(genre):
    return {'旅日記': 'route', 'グルメ': 'food', 'カフェ': 'food', '宿': 'stay'}.get(genre, 'spot')


def day_of(title):
    m = re.search(r'旅しよう日本\s*(\d+)\s*日目', nf(title))
    return int(m.group(1)) if m else None


# ---------------------------------------------------------------- reading a blog post

NOT_PHOTOS = ('/3f7d3d97.jpg',)   # ブログ全記事の最後に付いているQRコード画像


def read_post(n):
    url = f'{BLOG}/blog-entry-{n}.html'
    try:
        t = get(url)
    except Exception as e:
        return None if '404' in str(e) else {'error': str(e)}
    title = html.unescape(re.search(r'<title>(.*?)</title>', t, re.S).group(1)).replace('Viaggio～旅～', '').strip()
    body = re.sub(r'<script.*?</script>', ' ', t.split('<body', 1)[-1], flags=re.S)
    flat = re.sub(r'<[^>]+>', ' ', body)
    m = re.search(r'\[\s*(\d{4})/(\d{2})/(\d{2})\s+\d{2}:\d{2}\s*\]\s*(.*?)\|', flat, re.S)
    text = html.unescape(re.sub(r'<br\s*/?>', '\n', body))
    text = re.sub(r'<[^>]+>', ' ', text)
    text = re.sub(r'[ \t　]+', ' ', text)
    text = re.sub(r'\n\s*\n+', '\n', text)
    first = title.split()[0] if title.split() else title
    s = text.find(first)
    e = text.find('[ ', s + 1) if s >= 0 else -1
    text = text[s:e if e > 0 else s + 4000] if s >= 0 else text[:4000]
    imgs = re.findall(r'src="(https://blog-imgs-\d+\.fc2\.com/[^"]+\.(?:jpg|jpeg|png))"', t, re.I)
    imgs = [u for u in imgs if not u.endswith(NOT_PHOTOS)]  # 記事の最後に付くQRコードなどは写真にしない
    return {'n': n, 'url': url, 'title': nf(title), 'text': nf(text),
            'imgs': list(dict.fromkeys(imgs))[:8],
            'date': f'{m.group(1)}-{m.group(2)}-{m.group(3)}' if m else '', 'cat': nf(m.group(4)) if m else ''}


def add_imgs(place, imgs):
    """Keep a place's card photos fresh: newest post's photos first, at most 8."""
    if imgs:
        place['imgs'] = list(dict.fromkeys([*imgs, *place.get('imgs', [])]))[:8]


def details(text):
    """Address, phone, hours etc. as the blog writes them at the end of a post."""
    lines = [l.strip() for l in text.split('\n') if l.strip()]
    out = {}
    for l in lines:
        if 'addr' not in out:
            m = re.search(rf'(?:住所[:：]?\s*|〒\s*\d{{3}}-?\d{{4}}\s*)?((?:{PREF_RE})[^\s、。]{{3,40}}?\d[\d\-−ー丁目番地号の]*)', l)
            if m:
                out['addr'] = m.group(1)
        if 'tel' not in out:
            m = re.search(r'(?:TEL|Tel|tel|電話|☎)\s*[:：]?\s*([\d\-−()（） ]{9,16}\d)', l)
            if m:
                out['tel'] = re.sub(r'[−ー‐–]', '-', m.group(1).strip())
        for key, rx in (('hours', r'営業時間\s*[:：]?\s*(.{3,40})'), ('closed', r'定休日\s*[:：]?\s*(.{2,30})'),
                        ('fee', r'(?:入館料|入場料|料金|拝観料)\s*[:：]?\s*(.{2,40})')):
            if key not in out:
                m = re.search(rx, l)
                if m:
                    out[key] = re.split(r'\s(?:TEL|定休日|営業時間|住所)', m.group(1))[0].strip()
    m = re.search(r'(20\d\d)年\s*(\d{1,2})月\s*(\d{1,2})日', text)
    if m:
        out['visited'] = f'{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}'
    return out


def summary(text, title):
    """First sentence or two of the post (no AI rewriting)."""
    body = text.split('\n', 1)[-1]
    body = re.sub(r'\s+', ' ', body).strip()
    head = title_parts(title)[0]
    while head and body.startswith(head):
        body = body[len(head):].strip()
    first = norm(title.split()[0]) if title.split() else ''
    parts = [p for p in re.split(r'(?<=[。！!])', body) if len(p.strip()) > 8 and norm(p) != first]
    s = ''
    for p in parts:
        if len(s) + len(p) > 80:
            break
        s += p.strip()
    return s or (parts[0][:78] + '…' if parts else '')


def title_parts(title):
    """「ラーメン王来軒　　（阿蘇）」 → ('ラーメン王来軒', ['阿蘇'])
    「旅しよう日本 25日目 阿蘇(熊本)〜高千穂」 → (title, ['阿蘇', '熊本'])"""
    t = nf(title)
    pairs = re.findall(r'([^\s〜~・、()（）]{2,8})?\s*[（(]([^（）()]+)[)）]', t)
    # place words written before a bracket first (阿蘇, 高千穂), then the bracket contents (熊本, 宮崎)
    hints = [w for w, _ in pairs if w] + [b.strip() for _, b in pairs]
    m = re.search(r'^(.*?)[\s]*[（(]([^（）()]+)[)）]\s*$', t)
    if m and len(pairs) == 1:
        return m.group(1).strip(), [m.group(2).strip()]
    return t, hints


def muni(rest):
    """'砥部町大南' → '砥部町', '上益城郡山都町大野' → '山都町', '札幌市中央区北1条' → '札幌市中央区'"""
    m = re.match(r'(?:.+?郡)?(.+?[市町村])(.+?区)?', rest)
    return (m.group(1) + (m.group(2) or '')) if m else rest[:10]


# Words that may legitimately follow a municipality name in a facility/place name
# (高千穂峡, 札幌駅, 阿蘇山 …). A hiragana continuation is not one of these:
# 「あまてらす鉄道」 must not be read as あま市 + てらす鉄道.
PLACE_SUFFIXES = ('駅', '峡', '山', '川', '湖', '滝', '岬', '海岸', '温泉', '神社', '寺', '城', '橋', '港',
                  '空港', '公園', '高原', '牧場', '動物園', '水族館', '美術館', '博物館', '記念館', '資料館',
                  '道の駅', '鉄道', '列車', 'トロッコ', '展望', '渓谷', '島', '半島', '平野', '盆地', '街道')


def match_is_strong(q, title, pref, area, hints):
    """Is the geocoder result really the place the query names?

    GSI address search happily returns 愛知県あま市 for 「あまてらす鉄道」
    (あま + てらす…). Accept only when the municipality name itself appears
    in the query as a whole word-ish unit, or the prefecture in the hints
    corroborates the result. Prefix-only matches are weak → review.
    """
    if not area:
        return False
    cores = {area, re.sub(r'(市|区|町|村)$', '', area), area.split('市')[0]}
    cores = {c for c in cores if len(c) >= 2}
    if area in q or q in title:
        return True
    for core in cores:
        if q == core:
            return True
        if q.startswith(core):
            rest = q[len(core):]
            if rest[0] in '・〜~ーーの' or rest.startswith(PLACE_SUFFIXES):
                return True
        if core in q and pref and any(h in (pref, pref[:-1]) for h in hints):
            return True          # 都道府県の裏付けがある
    return False


def locate(name, hints, addr):
    """Returns dict(lat,lng,conf,pref,area) or None."""
    if addr:
        g = geocode(addr)
        if g and re.search(r'(市|町|村|区)', g[2]):
            pref = next((p for p in PREFS if g[2].startswith(p)), '')
            return {'lat': round(g[0], 5), 'lng': round(g[1], 5), 'conf': 'high', 'pref': pref,
                    'area': muni(re.sub(rf'^{pref}', '', g[2]))}
    fallback = None
    for q in [*hints, name]:
        q = nf(q)
        if not q or len(q) < 2:
            continue
        q = PREF_SHORT.get(q, q)
        g = geocode(q)
        if not g:
            continue
        pref = next((p for p in PREFS if g[2].startswith(p)), '')
        if not pref:
            continue
        only_pref = g[2] in PREFS
        area = '' if only_pref else muni(re.sub(rf'^{pref}', '', g[2]))
        strong = not only_pref and match_is_strong(q, g[2], pref, area, hints)
        r = {'lat': round(g[0], 5), 'lng': round(g[1], 5),
             'conf': 'low' if only_pref else 'mid' if strong else 'weak', 'pref': pref, 'area': area}
        if strong:
            return r
        # a prefecture alone, or a prefix-only match: keep looking, and if
        # nothing stronger turns up the caller sends it to review.json
        fallback = fallback or r
    return fallback


# ---------------------------------------------------------------- merging

def find_same(P, name, loc, maxd=30):
    best = None
    nn = norm(name)
    for p in P:
        np_ = norm(p['name'])
        if len(nn) < 2 or len(np_) < 2:
            continue
        if not (nn == np_ or (min(len(nn), len(np_)) >= 3 and (nn in np_ or np_ in nn))):
            continue
        d = dist((p['lat'], p['lng']), (loc['lat'], loc['lng']))
        if d <= maxd and (best is None or d < best[0]):
            best = (d, p)
    return best[1] if best else None


def new_place(P, **kw):
    p = {'id': len(P), 'name': '', 'gname': '', 'genre': 'その他', 'kind': 'spot', 'pref': '', 'area': '', 'lat': 0, 'lng': 0,
         'conf': 'mid', 'day': None, 'posts': [], 'videos': [], 'flags': [], 'addr': '', 'desc': '', 'info': []}
    p.update(kw)
    if p['conf'] == 'low':
        p['flags'] = ['位置はおおよそです']
    P.append(p)
    return p


def main():
    P = json.loads(PLACES.read_text())
    review = json.loads(REVIEW.read_text()) if REVIEW.exists() else {'posts': {}, 'videos': {}}
    seen_posts = {x['n'] for p in P for x in p['posts']} | {int(k) for k in review['posts']}
    seen_vids = {v['id'] for p in P for v in p['videos']} | set(review['videos'])
    by_day = {p['day']: p for p in P if p.get('day')}
    added = []
    review_before = json.dumps(review, ensure_ascii=False, sort_keys=True)
    cache_before = json.dumps(cache, ensure_ascii=False, sort_keys=True)

    def needs_review(kind, key, title, loc):
        cand = f"候補: {loc['pref']}{loc['area']}（確信度 {loc['conf']}）" if loc else '候補なし'
        why = ('場所の候補はあるが確信が持てないため、確認してから地図に入れてください。' + cand
               if loc else '場所を特定できませんでした')
        review[kind][key] = {'title': title, 'why': why}
        print('  needs review', key, title, cand)

    # ---- blog
    rss = get(f'{BLOG}/?xml')
    nums = [int(x) for x in re.findall(r'blog-entry-(\d+)\.html', rss)]
    last = max(nums) if nums else 0
    start = max(seen_posts) + 1 if seen_posts else last
    print(f'blog: newest entry {last}, checking {start}..{last}')
    for n in range(start, last + 1):
        if n in seen_posts:
            continue
        b = read_post(n)
        if b is None:
            continue
        if 'error' in b:
            print('  skip (retry next time)', n, b['error'])
            continue
        name, hint = title_parts(b['title'])
        post = {'t': re.sub(r'\s+', ' ', b['title']), 'u': b['url'], 'n': n, 'd': b['date']}
        d = day_of(b['title'])
        if d and d in by_day:
            by_day[d]['posts'].append(post)
            add_imgs(by_day[d], b.get('imgs'))
            added.append(f'blog {n} → day {d}')
            continue
        info = details(b['text'])
        loc = locate(name, hint, info.get('addr'))
        same = find_same(P, name, loc) if loc and loc['conf'] in ('high', 'mid') else None
        if same:
            same['posts'].append(post)
            add_imgs(same, b.get('imgs'))
            if not same.get('addr') and info.get('addr') and not same.get('manual'):
                same['addr'] = info['addr']
            added.append(f'blog {n} → {same["name"]}')
            continue
        if not loc or loc['conf'] != 'high':
            # 住所で確定したもの以外は、確認してもらってから地図に入れる
            needs_review('posts', str(n), b['title'], loc)
            review['posts'][str(n)]['url'] = b['url']
            continue
        genre = genre_of(b['title'], b['cat'])
        pl = new_place(P, name=name, gname=name, genre=genre, kind=kind_of(genre), day=d, posts=[post],
                       imgs=b.get('imgs', []),
                       addr=info.get('addr', ''), desc=summary(b['text'], b['title']),
                       info=[[k, info[x]] for k, x in (('電話', 'tel'), ('営業時間', 'hours'), ('定休日', 'closed'),
                                                        ('料金', 'fee'), ('訪問日', 'visited')) if info.get(x)],
                       checked='自動追加（ブログ記事の住所・地名から）', **loc)
        if d:
            by_day[d] = pl
        added.append(f'blog {n} → NEW {name} ({loc["pref"]} {loc["area"]}, {loc["conf"]})')

    # ---- YouTube
    feed = ET.fromstring(get(f'https://www.youtube.com/feeds/videos.xml?channel_id={CHANNEL}'))
    ns = {'a': 'http://www.w3.org/2005/Atom', 'yt': 'http://www.youtube.com/xml/schemas/2015',
          'm': 'http://search.yahoo.com/mrss/'}
    for e in feed.findall('a:entry', ns):
        vid = e.find('yt:videoId', ns).text
        if vid in seen_vids:
            continue
        title = nf(e.find('a:title', ns).text)
        desc = nf((e.find('m:group/m:description', ns).text or '')) if e.find('m:group/m:description', ns) is not None else ''
        pub = (e.find('a:published', ns).text or '')[:10]
        short = False
        try:  # a short answers /shorts/ID directly; a normal video redirects
            req = urllib.request.Request(f'https://www.youtube.com/shorts/{vid}', headers=UA, method='HEAD')
            opener = urllib.request.build_opener(type('NoRedirect', (urllib.request.HTTPRedirectHandler,),
                                                      {'redirect_request': lambda *a, **k: None}))
            short = opener.open(req, timeout=15).status == 200
        except Exception:
            pass
        v = {'t': title, 'id': vid, 'p': '', 'd': pub}
        if short:
            v['s'] = 1
        clean = re.sub(r'[A-Za-z][A-Za-z\s\'’&,.!?()\-:]*$', '', title).strip()     # drop the English half
        m = re.match(r'【(.*?)】\s*(.*)', clean)
        cat, rest = (m.group(1), m.group(2)) if m else ('', clean)
        name, hint = title_parts(rest)
        d = day_of(title)
        if d and d in by_day:
            by_day[d]['videos'].append(v)
            added.append(f'video {vid} → day {d}')
            continue
        tags = re.findall(r'[#＃]([^\s#＃]+)', desc)
        loc = locate(name, hint + tags[:1], None)
        same = find_same(P, name, loc) if loc and loc['conf'] in ('high', 'mid') else None
        if same:
            same['videos'].append(v)
            added.append(f'video {vid} → {same["name"]}')
            continue
        if not loc or loc['conf'] != 'high':
            # 動画には住所が無いので、新しい場所は原則として確認待ちになる
            needs_review('videos', vid, title, loc)
            continue
        genre = genre_of(cat, title)
        first = re.split(r'(?<=[。！!\n])', desc)[0].strip() if desc else ''
        new_place(P, name=name, gname=name, genre=genre, kind=kind_of(genre), day=d, videos=[v], tag=cat,
                  desc=first[:80], checked='自動追加（動画タイトルから推定）', **loc)
        added.append(f'video {vid} → NEW {name} ({loc["pref"]} {loc["area"]}, {loc["conf"]})')

    print('\n'.join(added) or 'nothing new')
    if DRY:
        print('(dry run: nothing written)')
        return
    # 1時間ごとに動くので、変更が無い回は何も書き換えない
    # （毎回スタンプを更新すると、変更なしでもコミットと公開が走ってしまう）
    if added:
        for p in P:
            p['posts'].sort(key=lambda x: -x['n'])
        PLACES.write_text(json.dumps(P, ensure_ascii=False, separators=(',', ':')))
        # bump the cache key in the pages so browsers fetch the new data
        stamp = time.strftime('%Y%m%d%H%M')
        for page in ('index.html', 'about.html'):
            f = ROOT / 'docs' / page
            s = re.sub(r'places\.json\?v=[\w]+', f'places.json?v={stamp}', f.read_text())
            s = re.sub(r'UPDATED [A-Z]+ \d+, \d{4}', 'UPDATED ' + time.strftime('%B %-d, %Y').upper(), s)
            f.write_text(s)
    if json.dumps(review, ensure_ascii=False, sort_keys=True) != review_before:
        REVIEW.write_text(json.dumps(review, ensure_ascii=False, indent=1))
    if json.dumps(cache, ensure_ascii=False, sort_keys=True) != cache_before:
        CACHE.write_text(json.dumps(cache, ensure_ascii=False))


if __name__ == '__main__':
    main()
