"""FC2ブログ「Viaggio～旅～」の記事を読み込み、旅マップの中に読みやすい記事ページを作る。

使い方:
  python3 scripts/make_blog.py docs 2234 2233 2232   … 記事番号を指定して作る（お試し用）
作るもの:
  docs/blog/<記事番号>.html … 記事1本ずつのページ
  docs/blog/index.html      … 記事の一覧
写真はFC2に置いてあるものをそのまま表示する（コピーしない）。
"""
import gzip
import html
import json
import math
import os
import time
import re
import sys
import urllib.request
from pathlib import Path

BLOG = 'http://mokkonotabi1955.blog92.fc2.com'
UA = {'User-Agent': 'Mozilla/5.0 (travel-map blog builder)'}
NOT_PHOTOS = ('/3f7d3d97.jpg',)   # ブログ全記事の最後に付いているQRコード画像
ESC = lambda s: html.escape(str(s or ''), quote=True)


def fetch(n):
    with urllib.request.urlopen(urllib.request.Request(f'{BLOG}/blog-entry-{n}.html', headers=UA), timeout=30) as r:
        t = r.read().decode('utf-8', 'replace')
    title = re.search(r'<h3><a [^>]*>(.*?)</a></h3>', t, re.S)
    title = html.unescape(re.sub(r'<[^>]+>', '', title.group(1))).replace('　', ' ').strip() if title else f'記事 {n}'
    a = t.index('<div class="article">') + len('<div class="article">')
    b = t.find('<div class="fc2button-clap"', a)
    body = t[a:b if b > 0 else t.find('<div class="bottom_navi">', a)]
    nav = t[t.find('<div class="bottom_navi">'):][:600]
    m = re.search(r'\[\s*(\d{4})/(\d{2})/(\d{2})', nav)
    cat = re.search(r'blog-category-\d+\.html"[^>]*>([^<]*)</a>', nav)
    return {'n': n, 'title': title, 'blocks': blocks(body),
            'date': f'{m.group(1)}-{m.group(2)}-{m.group(3)}' if m else '', 'cat': (cat.group(1).strip() if cat else '')}


def blocks(src):
    """記事本文を「見出し・文章・写真・動画」の並びに分ける。"""
    s = re.sub(r'<script.*?</script>', '', src, flags=re.S)
    s = re.sub(r'<a [^>]*>\s*(<img [^>]*>)\s*</a>', r'\1', s, flags=re.S)
    s = re.sub(r'<img [^>]*src="([^"]+)"[^>]*>', lambda m: f'\x00IMG\x01{m.group(1)}\x00', s)
    s = re.sub(r'<iframe [^>]*src="[^"]*youtube(?:-nocookie)?\.com/embed/([\w-]{11})[^"]*"[^>]*>.*?</iframe>', lambda m: f'\x00YT\x01{m.group(1)}\x00', s, flags=re.S)
    s = re.sub(r'<span style="font-size:\s*(?:large|x-large|xx-large)[^"]*">(.*?)</span>',
               lambda m: f'\x00H\x01{re.sub(r"<[^>]+>", "", m.group(1))}\x00', s, flags=re.S)
    s = re.sub(r'<a [^>]*href="([^"]+)"[^>]*>(.*?)</a>', lambda m: f'\x00A\x01{m.group(1)}\x01{re.sub(r"<[^>]+>", "", m.group(2))}\x00', s, flags=re.S)
    s = re.sub(r'<br\s*/?>', '\n', s)
    s = re.sub(r'</?(?:div|p)[^>]*>', '\n', s)
    s = re.sub(r'<[^>]+>', '', s)
    out, buf = [], []

    def flush():   # たまった文章を、空行ごとに段落に分ける
        for para in re.split(r'\n[ \t\u3000]*\n', ''.join(buf)):
            para = '\n'.join(l.strip() for l in para.strip('\n').split('\n'))
            if para.strip():
                out.append(('p', para))
        buf.clear()
    for part in re.split(r'(\x00[^\x00]*\x00)', s):
        if not part.startswith('\x00'):
            buf.append(html.unescape(part))
            continue
        kind, *rest = part.strip('\x00').split('\x01')
        if kind == 'A':
            buf.append(f'\x02{rest[0]}\x03{html.unescape(rest[1])}\x04')   # 文中のリンクは文章の一部として残す
            continue
        flush()
        if kind == 'IMG':
            if not (rest[0].endswith(NOT_PHOTOS) or 'fc2.com/image/' in rest[0]):
                out.append(('img', rest[0]))
        elif kind == 'YT':
            out.append(('yt', rest[0]))
        elif kind == 'H' and rest[0].strip():
            out.append(('h', html.unescape(rest[0]).strip()))
    flush()
    # 続けて並んだ写真はまとめる（2枚なら横並び、3枚以上は1枚大きく＋残りを横並び）
    merged = []
    for k, v in out:
        if k == 'img' and merged and merged[-1][0] == 'imgs':
            merged[-1][1].append(v)
        elif k == 'img':
            merged.append(('imgs', [v]))
        else:
            merged.append((k, v))
    return merged


def text_html(t):
    t = ESC(t)
    t = re.sub(r'\x02(.*?)\x03(.*?)\x04', lambda m: f'<a href="{m.group(1)}" target="_blank" rel="noopener">{m.group(2) or m.group(1)}</a>', t)
    return t.replace('\n', '<br>')


def km(a, b):
    r = math.pi / 180
    x = math.sin((b['lat'] - a['lat']) * r / 2) ** 2 + math.cos(a['lat'] * r) * math.cos(b['lat'] * r) * math.sin((b['lng'] - a['lng']) * r / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(x))


def minimap(p, z=14):
    """国土地理院の地図画像を3×3枚並べ、場所を中心にした小さな地図を作る。"""
    if not (20 <= p['lat'] <= 46 and 122 <= p['lng'] <= 154):
        z = 8   # 海外は国土地理院の細かい地図がないので、広めの地図にする
    n = 2 ** z
    fx = (p['lng'] + 180) / 360 * n
    fy = (1 - math.log(math.tan(math.radians(p['lat'])) + 1 / math.cos(math.radians(p['lat']))) / math.pi) / 2 * n
    tx, ty = int(fx), int(fy)
    px, py = (fx - tx + 1) * 256, (fy - ty + 1) * 256
    imgs = ''.join(f'<img src="https://cyberjapandata.gsi.go.jp/xyz/std/{z}/{tx + dx}/{ty + dy}.png" alt="" loading="lazy" onerror="this.style.visibility=\'hidden\'">'
                   for dy in (-1, 0, 1) for dx in (-1, 0, 1))
    return (f'<a class="mini" href="../index.html#p={p["id"]}" aria-label="{ESC(p["name"])}を旅マップで見る">'
            f'<div class="tiles" style="left:calc(50% - {px:.0f}px);top:calc(50% - {py:.0f}px)">{imgs}</div>'
            f'<span class="pin" aria-hidden="true"></span><span class="attr">出典：国土地理院</span></a>')


HEAD = '''<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<meta name="description" content="{desc}">
<meta property="og:type" content="article">
<meta property="og:title" content="{title}">
<meta property="og:description" content="{desc}">
<meta property="og:image" content="{image}">
<meta name="twitter:card" content="summary_large_image">
<link rel="icon" href="../favicon.svg" type="image/svg+xml">
<script>
if (/github\\.io$/.test(location.hostname)) {{
  const s = document.createElement('script'); s.async = true; s.src = 'https://www.googletagmanager.com/gtag/js?id=G-PKLLYKHV0E'; document.head.appendChild(s);
  window.dataLayer = window.dataLayer || []; window.gtag = function(){{ dataLayer.push(arguments); }};
  gtag('js', new Date()); gtag('config', 'G-PKLLYKHV0E');
}}
</script>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=EB+Garamond:ital,wght@0,400;0,500;1,400&family=Jost:wght@300;400;500&family=Shippori+Mincho:wght@500;700&family=Zen+Kaku+Gothic+New:wght@400;500;700&display=swap" rel="stylesheet">
<link rel="stylesheet" href="blog.css?v={cssv}">
</head>
<body>
<header class="bh">
  <a class="logo" href="../index.html">MOKKO'S TRAVEL MAP<small>VIAGGIO ～旅～</small></a>
  <nav>
    <a href="../index.html">地図</a>
    <a href="./">記事一覧</a>
    <a href="https://www.youtube.com/@mokko7632" target="_blank" rel="noopener">YouTube</a>
    <a class="cta" href="../request.html">ご依頼</a>
  </nav>
</header>
'''

FOOT = '''<footer class="bf">
  <a class="logo" href="../index.html">MOKKO'S TRAVEL MAP</a>
  <p>ブログ「Viaggio～旅～」とYouTube「mokkoの旅チャンネル」の旅の記録</p>
</footer>
<div class="lb" id="lb" hidden><img alt=""></div>
<script>
// 写真を押すと大きく表示／動画は押したときに読み込む（ページを軽くするため）
document.addEventListener('click', e => {
  const lb = document.getElementById('lb'), im = e.target.closest('.photos img');
  if (im) { lb.querySelector('img').src = im.src; lb.hidden = false; document.body.style.overflow = 'hidden'; return; }
  if (e.target.closest('#lb')) { lb.hidden = true; document.body.style.overflow = ''; return; }
  const v = e.target.closest('.yt[data-id]');
  if (v) { e.preventDefault(); v.innerHTML = `<iframe src="https://www.youtube-nocookie.com/embed/${v.dataset.id}?autoplay=1" allow="autoplay; encrypted-media; picture-in-picture" allowfullscreen title="YouTube"></iframe>`; v.removeAttribute('data-id'); }
});
addEventListener('keydown', e => { if (e.key === 'Escape') { document.getElementById('lb').hidden = true; document.body.style.overflow = ''; } });
</script>
<script src="fav.js"></script></body>
</html>
'''


def yt(vid, title=''):
    return (f'<a class="yt" data-id="{vid}" href="https://www.youtube.com/watch?v={vid}" target="_blank" rel="noopener">'
            f'<img src="https://i.ytimg.com/vi/{vid}/hqdefault.jpg" alt="{ESC(title)}" loading="lazy"><span class="play" aria-hidden="true"></span>'
            + (f'<span class="ytt">{ESC(title)}</span>' if title else '') + '</a>')


def fmt_date(d):
    return d.replace('-', '.') if d else ''


def article_page(a, place, places, imgs, made, prev, nxt, cssv):
    photos = [v for k, v in a['blocks'] if k == 'imgs' for v in v]
    cover = photos[0] if photos else ''
    texts = ' '.join(v for k, v in a['blocks'] if k == 'p')
    desc = (place or {}).get('desc') or re.sub(r'\s+', ' ', re.sub(r'\x02.*?\x03|\x04', '', texts))[:110]
    body, first = [], True
    norm = lambda x: re.sub(r'[\s\u3000（）()]', '', x)
    for i, (k, v) in enumerate(a['blocks']):
        if k == 'h' and i < 2 and norm(v) in norm(a['title']):
            continue   # 記事の最初にある題名の繰り返しは省く
        if k == 'h':
            body.append(f'<h2>{ESC(v)}</h2>')
        elif k == 'p':
            body.append(f'<p>{text_html(v)}</p>')
        elif k == 'yt':
            body.append(f'<div class="ytwrap">{yt(v)}</div>')
        elif k == 'imgs':
            vs = v[1:] if first and cover and v[0] == cover else v   # 表紙に使った1枚目は本文では省く
            first = False
            if not vs:
                continue
            cls = 'one' if len(vs) == 1 else 'two' if len(vs) == 2 else 'many'
            body.append(f'<figure class="photos {cls}">' + ''.join(f'<img src="{ESC(u)}" alt="" loading="lazy">' for u in vs) + '</figure>')
    side = []
    if place:
        rows = ''.join(f'<div><dt>{ESC(k)}</dt><dd>{ESC(v)}</dd></div>' for k, v in place.get('info', []) if k != '訪問日')
        addr = f'<div><dt>住所</dt><dd>{ESC(place.get("addr"))}</dd></div>' if place.get('addr') else ''
        side.append(f'''<section class="place">
      <p class="kicker">この記事の場所</p>
      <h3>{ESC(place["name"])}</h3>
      <p class="where">{ESC(place["pref"])} {ESC(place.get("area"))}</p>
      {minimap(place)}
      <dl>{addr}{rows}</dl>
      <a class="btn" href="../index.html#p={place["id"]}">旅マップで見る</a>
      <a class="btn line" href="https://www.google.com/maps/search/?api=1&query={place["lat"]},{place["lng"]}" target="_blank" rel="noopener">Googleマップで開く</a>
    </section>''')
        vids = place.get('videos') or []
        if vids:
            side.append('<section class="vids"><p class="kicker">この旅の動画</p>' + ''.join(yt(v['id'], v.get('t', '')) for v in vids[:2]) + '</section>')
    near = []
    if place:
        cand = sorted(((km(place, q), q) for q in places if q['id'] != place['id'] and q['posts'] and q.get('lat') is not None), key=lambda x: x[0])[:4]
        for d, q in cand:
            pic = (imgs.get(str(q['id'])) or q.get('imgs') or [''])[0]
            n = max(b['n'] for b in q['posts'])
            href = f'{n}.html' if n in made else next(b['u'] for b in q['posts'] if b['n'] == n)
            ext = '' if n in made else ' target="_blank" rel="noopener"'
            near.append(f'<a class="nc" href="{ESC(href)}"{ext}><span class="ph" style="background-image:url(\'{ESC(pic)}\')"></span>'
                        f'<span class="g">{ESC(q["genre"])}</span><b>{ESC(q["name"])}</b><small>{ESC(q["pref"])} ・ 約{d:.0f}km</small></a>')
    pn = ''
    if prev or nxt:
        pn = '<nav class="pn">' + (f'<a class="prev" href="{prev["n"]}.html"><small>前の記事</small>{ESC(prev["title"])}</a>' if prev else '<span></span>') + \
             (f'<a class="next" href="{nxt["n"]}.html"><small>次の記事</small>{ESC(nxt["title"])}</a>' if nxt else '<span></span>') + '</nav>'
    head = HEAD.format(title=ESC(a['title'] + '｜mokkoの旅マップ'), desc=ESC(desc), image=ESC(cover), cssv=cssv)
    where = f'{ESC(place["pref"])} {ESC(place.get("area"))}' if place else ''
    return head + f'''<article>
  <div class="cover"{f' style="background-image:url(&#39;{ESC(cover)}&#39;)"' if cover else ''}>
    <div class="cv">
      <p class="meta"><span class="cat">{ESC((place or {}).get("genre") or a["cat"])}</span><time>{fmt_date(a["date"])}</time>{f'<span>{where}</span>' if where else ''}</p>
      <h1>{ESC(a["title"])}</h1>
    </div>
  </div>
  <div class="wrap">
    <div class="body">
      {"".join(body)}
      <p class="src">この記事はブログ「Viaggio～旅～」から掲載しています。<a href="{BLOG.replace("http:", "https:")}/blog-entry-{a["n"]}.html" target="_blank" rel="noopener">元の記事を見る</a></p>
    </div>
    <aside class="side">{"".join(side)}</aside>
  </div>
  {f'<section class="near"><h2 class="sec">近くの旅の記録</h2><div class="ncs">{"".join(near)}</div></section>' if near else ''}
  {pn}
</article>
''' + FOOT


INDEX_JS = r"""
(async () => {
  const P = await (await fetch('posts.json?v=CSSV')).json(), $ = id => document.getElementById(id), STEP = 24;
  const esc = s => String(s || '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
  const PREF = '北海道 青森県 岩手県 宮城県 秋田県 山形県 福島県 茨城県 栃木県 群馬県 埼玉県 千葉県 東京都 神奈川県 新潟県 富山県 石川県 福井県 山梨県 長野県 岐阜県 静岡県 愛知県 三重県 滋賀県 京都府 大阪府 兵庫県 奈良県 和歌山県 鳥取県 島根県 岡山県 広島県 山口県 徳島県 香川県 愛媛県 高知県 福岡県 佐賀県 長崎県 熊本県 大分県 宮崎県 鹿児島県 沖縄県'.split(' ');
  const has = new Set(P.map(p => p.pf)), gs = {};
  PREF.filter(v => has.has(v)).concat([...has].filter(v => v && !PREF.includes(v))).forEach(v => $('pf').add(new Option(v, v)));
  P.forEach(p => p.g && (gs[p.g] = (gs[p.g] || 0) + 1));
  Object.keys(gs).sort((a, b) => gs[b] - gs[a]).forEach(v => $('gn').add(new Option(v, v)));
  let list = P, shown = 0;
  const card = p => `<a class="card" href="${p.n}.html"><span class="ph" style="background-image:url('${esc(p.i)}')"></span>
    <span class="tx"><span class="meta">${p.g ? `<span class="cat">${esc(p.g)}</span>` : ''}<time>${esc((p.d || '').replace(/-/g, '.'))}</time></span>
    <b>${esc(p.t)}</b><small>${esc([p.pf, p.a].filter(Boolean).join(' '))}</small><span class="ex">${esc(p.x)}</span></span></a>`;
  const more = () => { $('cards').insertAdjacentHTML('beforeend', list.slice(shown, shown + STEP).map(card).join('')); shown += STEP; $('more').hidden = shown >= list.length; };
  const run = () => {
    const q = $('q').value.trim().toLowerCase().split(/\s+/).filter(Boolean), pf = $('pf').value, g = $('gn').value;
    list = P.filter(p => (!pf || p.pf === pf) && (!g || p.g === g) && q.every(w => [p.t, p.pl, p.pf, p.a, p.x].join(' ').toLowerCase().includes(w)));
    $('count').textContent = list.length + ' 件の記事'; $('cards').innerHTML = ''; shown = 0; more();
  };
  let tm; $('q').addEventListener('input', () => { clearTimeout(tm); tm = setTimeout(run, 200); });
  $('pf').onchange = $('gn').onchange = run; $('more').onclick = more;
  new IntersectionObserver(es => es[0].isIntersecting && !$('more').hidden && more(), {rootMargin: '600px'}).observe($('more'));
  run();
})();
"""

INDEX_BODY = """<main class="list">
  <div class="lh"><p class="kicker">TRAVEL JOURNAL</p><h1>旅の記録</h1><p>ブログ「Viaggio～旅～」の記事を、写真と地図といっしょに。</p></div>
  <div class="tools">
    <input id="q" type="search" placeholder="場所・地名・キーワードで探す" autocomplete="off">
    <select id="pf"><option value="">すべての都道府県</option></select>
    <select id="gn"><option value="">すべてのジャンル</option></select>
  </div>
  <p class="count" id="count"></p>
  <div class="cards" id="cards"></div>
  <button class="more" id="more" hidden>もっと見る</button>
</main>
"""


def index_page(cssv):
    """記事一覧。記事の情報は posts.json から読み、検索・絞り込み・「もっと見る」をページの中で行う（ページを軽くするため）。"""
    head = HEAD.format(title='旅の記録｜mokkoの旅マップ', desc='ブログ「Viaggio～旅～」の旅の記録を、写真と地図で。', image='', cssv=cssv)
    return head + INDEX_BODY + '<script>' + INDEX_JS.replace('CSSV', cssv) + '</script>\n' + FOOT


CACHE_MAX = int(os.environ.get('BLOG_FETCH_MAX', '2500'))   # 1回の実行で新しく読み込む記事の上限


def main():
    """使い方: python3 scripts/make_blog.py docs   … 地図に載っている全記事のページを作る
    一度読み込んだ記事は data/blog-cache.json.gz にまとめて保存し、次からは新しい記事だけを読み込む。"""
    out = Path(sys.argv[1]).resolve()
    cache_f = out.parent / 'data' / 'blog-cache.json.gz'   # 読み込んだ記事をまとめて保存（1ファイル）
    cache_f.parent.mkdir(parents=True, exist_ok=True)
    cache = json.loads(gzip.decompress(cache_f.read_bytes())) if cache_f.exists() else {}
    places = json.loads((out / 'places.json').read_text(encoding='utf-8'))
    imgs = json.loads((out / 'imgs.json').read_text(encoding='utf-8')) if (out / 'imgs.json').exists() else {}
    by_n, dates = {}, {}
    for p in places:
        for b in p['posts']:
            by_n.setdefault(b['n'], p)
            dates[b['n']] = b.get('d', '')
    nums = [int(x) for x in sys.argv[2:]] or sorted(by_n, reverse=True)
    fetched = failed = streak = 0

    def save():
        cache_f.write_bytes(gzip.compress(json.dumps(cache, ensure_ascii=False, separators=(',', ':')).encode('utf-8'), mtime=0))
    for n in nums:
        if str(n) in cache or fetched >= CACHE_MAX:
            continue
        try:
            cache[str(n)] = fetch(n)
            fetched += 1
            streak = 0
        except Exception as e:
            print(f'{n} は読み込めませんでした: {e}')
            failed += 1
            streak += 1
            if streak >= 5:   # 続けて断られるときは、今日はあきらめて次の実行に回す
                print('ブログに続けて断られたので、読み込みを中断します')
                break
            time.sleep(2)
            continue
        if fetched % 100 == 0:
            print(f'{fetched} 本を読み込みました', flush=True)
            save()
        time.sleep(0.3)   # ブログ側に負担をかけないよう少し間をあける
    if fetched:
        save()
    print(f'新しく読み込んだ記事 {fetched} 本、失敗 {failed} 本')
    arts = []
    for a in cache.values():
        # 古い記事の写真は http:// で書かれていて、https のこのサイトでは表示されないので https に直す
        a['blocks'] = [[k, [re.sub(r'^http://(blog-imgs-\d+\.fc2\.com/)', r'https://\1', u) for u in v]] if k == 'imgs' else [k, v] for k, v in a['blocks']]
        if a['n'] in by_n:
            a['date'] = a.get('date') or dates.get(a['n'], '')
            arts.append(a)
    arts.sort(key=lambda a: a['n'], reverse=True)
    made = {a['n'] for a in arts}
    d = out / 'blog'
    d.mkdir(exist_ok=True)
    css = d / 'blog.css'
    cssv = str(css.stat().st_size if css.exists() else 1)
    index = []
    for i, a in enumerate(arts):
        nxt, prev = (arts[i - 1] if i > 0 else None), (arts[i + 1] if i + 1 < len(arts) else None)
        p = by_n.get(a['n']) or {}
        page = article_page(a, p or None, places, imgs, made, prev, nxt, cssv)
        f = d / f'{a["n"]}.html'
        if not f.exists() or f.read_text(encoding='utf-8') != page:
            f.write_text(page, encoding='utf-8')
        photos = [v for k, v in a['blocks'] if k == 'imgs' for v in v]
        index.append({'n': a['n'], 't': a['title'], 'd': a['date'], 'g': p.get('genre', ''), 'pf': p.get('pref', ''), 'a': p.get('area') or '',
                      'pl': p.get('name', ''), 'i': photos[0] if photos else ((imgs.get(str(p.get('id'))) or [''])[0]), 'x': (p.get('desc') or '')[:80]})
    (d / 'posts.json').write_text(json.dumps(index, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    (d / 'made.json').write_text(json.dumps(sorted(made)), encoding='utf-8')
    (d / 'index.html').write_text(index_page(cssv), encoding='utf-8')
    print(f'{len(arts)} 本の記事ページと一覧を作りました')


if __name__ == '__main__':
    main()
