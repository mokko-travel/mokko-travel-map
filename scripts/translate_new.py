"""新しく地図に加わった場所の名前・説明・地名を、英語・韓国語・中国語（繁体字・簡体字）に訳す。

毎日の自動更新（.github/workflows/update.yml）で update.py のあとに動く。
docs/i18n/places.<言語>.json にまだ無い文だけを、無料の翻訳サービス MyMemory で訳して書き足す。
登録もメールアドレスも不要。1日あたりの無料枠を超えないよう、1回に訳す量に上限をつけている。
訳しきれなかった分は、次の日の更新で続きを訳す。
"""
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / 'docs'
LANGS = {'en': 'en', 'ko': 'ko', 'zh-Hant': 'zh-TW', 'zh-Hans': 'zh-CN'}  # サイトの言語 → 翻訳サービスの言語
FIELDS = ['name', 'area', 'desc']          # 名前と地名を先に、説明はそのあと
DAILY_CHARS = 4000                          # 1回に訳す文字数の上限（言語の数をかけた合計）
API = 'https://api.mymemory.translated.net/get'


def translate(text, tl):
    q = urllib.parse.urlencode({'q': text, 'langpair': f'ja|{tl}'})
    req = urllib.request.Request(f'{API}?{q}', headers={'User-Agent': 'travel-map-updater'})
    with urllib.request.urlopen(req, timeout=30) as r:
        d = json.load(r)
    if d.get('quotaFinished') or str(d.get('responseStatus')) != '200':
        raise RuntimeError(f"翻訳サービスの上限か不具合: {d.get('responseDetails')}")
    out = (d.get('responseData') or {}).get('translatedText') or ''
    if not out or 'MYMEMORY WARNING' in out:
        return None
    if out.strip() == text.strip() and not tl.startswith('zh'):   # 中国語は漢字の地名がそのままでも正しい
        return None
    return out.strip()


def main():
    places = json.loads((DOCS / 'places.json').read_text(encoding='utf-8'))
    files = {l: DOCS / 'i18n' / f'places.{l}.json' for l in LANGS}
    maps = {l: json.loads(f.read_text(encoding='utf-8')) if f.exists() else {} for l, f in files.items()}

    todo = []   # 訳す必要がある日本語の文（重複なし・名前→地名→説明の順）
    for field in FIELDS:
        for p in places:
            s = (p.get(field) or '').strip()
            if s and s not in todo and any(s not in m for m in maps.values()):
                todo.append(s)
    if not todo:
        print('新しく訳す文はありませんでした')
        return

    used, done, changed = 0, 0, set()
    try:
        for s in todo:
            need = [l for l in LANGS if s not in maps[l]]
            if used + len(s) * len(need) > DAILY_CHARS:
                break
            for l in need:
                out = translate(s, LANGS[l])
                used += len(s)
                if out:
                    maps[l][s] = out
                    changed.add(l)
                time.sleep(0.5)
            done += 1
    except Exception as e:  # 上限や通信の失敗。ここまでの分は保存して、残りは次回
        print(f'翻訳を途中で止めました: {e}', file=sys.stderr)

    for l in changed:
        files[l].write_text(json.dumps(maps[l], ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    print(f'{done}/{len(todo)} 件を訳しました（{used}文字）。残りは次回の更新で訳します' if done < len(todo)
          else f'{done} 件をすべて訳しました（{used}文字）')


if __name__ == '__main__':
    main()
