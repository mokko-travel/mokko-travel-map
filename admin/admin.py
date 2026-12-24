#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""mokkoの旅マップ ローカル管理画面。

Macの中だけで動く小さな管理画面です。外部パッケージは使わず、
Python標準ライブラリだけで docs/places.json と scripts/review.json を編集します。
公開サイト（docs/）には入りません。
"""

import datetime
import json
import os
import secrets
import shutil
import subprocess
import sys
import threading
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(os.environ.get("MOKKO_ADMIN_ROOT", Path(__file__).resolve().parent.parent)).resolve()
PLACES_PATH = ROOT / "docs" / "places.json"
REVIEW_PATH = ROOT / "scripts" / "review.json"
BACKUP_DIR = Path(os.environ.get("MOKKO_ADMIN_BACKUP_DIR", ROOT / "admin" / "backups"))
TOKEN = secrets.token_urlsafe(24)
LOCK = threading.Lock()
CONF_VALUES = ("high", "mid", "low", "weak")
EDITABLE = ("name", "gname", "genre", "kind", "pref", "area", "addr", "desc", "lat", "lng", "conf")


def load_json(path, default):
    if not path.exists():
        return default
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def backup(path):
    if not path.exists():
        return None
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    dest = BACKUP_DIR / ("%s.%s.bak" % (path.name, stamp))
    shutil.copy2(str(path), str(dest))
    return str(dest)


def atomic_write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp-admin")
    with tmp.open("w", encoding="utf-8", newline="") as f:
        f.write(text)
    os.replace(str(tmp), str(path))


def save_places(places):
    # 既存形式を維持: 1行JSON、区切り文字なし、末尾改行なし
    atomic_write(PLACES_PATH, json.dumps(places, ensure_ascii=False, separators=(",", ":")))


def save_review(review):
    # 既存形式を維持: indent=1
    atomic_write(REVIEW_PATH, json.dumps(review, ensure_ascii=False, indent=1))


def clean_text(value, limit=2000):
    return str(value or "").strip()[:limit]


def validate_place_fields(data, require_all=True):
    out = {}
    for key in ("name", "gname", "genre", "kind", "pref", "area", "addr", "desc"):
        if key in data:
            out[key] = clean_text(data.get(key), 2000 if key == "desc" else 300)
    if require_all:
        for key in ("name", "pref", "area"):
            if not out.get(key):
                raise ValueError("「%s」を入力してください。" % {"name": "名前", "pref": "都道府県", "area": "市区町村"}[key])
    if "lat" in data or "lng" in data:
        try:
            lat = float(data.get("lat"))
            lng = float(data.get("lng"))
        except (TypeError, ValueError):
            raise ValueError("緯度・経度は数字で入力してください。")
        if not (-90 <= lat <= 90 and -180 <= lng <= 180):
            raise ValueError("緯度・経度の範囲が正しくありません。")
        out["lat"] = round(lat, 5)
        out["lng"] = round(lng, 5)
    elif require_all:
        raise ValueError("緯度・経度を入力してください。")
    conf = clean_text(data.get("conf") or "high", 20)
    if conf not in CONF_VALUES:
        raise ValueError("確かさの選び方が正しくありません。")
    out["conf"] = conf
    if not out.get("gname"):
        out["gname"] = out.get("name", "")
    if not out.get("genre"):
        out["genre"] = "その他"
    if not out.get("kind"):
        out["kind"] = "spot"
    return out


def mark_manual(place, enabled=True):
    if enabled:
        today = datetime.date.today().isoformat()
        place["manual"] = True
        place["checked"] = "手動確認済み（%s 管理画面で確認）" % today


def place_summary(p):
    return {
        "id": p.get("id"), "name": p.get("name", ""), "gname": p.get("gname", ""),
        "genre": p.get("genre", ""), "kind": p.get("kind", ""), "pref": p.get("pref", ""),
        "area": p.get("area", ""), "addr": p.get("addr", ""), "desc": p.get("desc", ""),
        "lat": p.get("lat"), "lng": p.get("lng"), "conf": p.get("conf", ""),
        "manual": bool(p.get("manual")), "checked": p.get("checked", ""),
        "posts": p.get("posts", []), "videos": p.get("videos", []),
    }


def search_places(query, conf, manual, limit):
    places = load_json(PLACES_PATH, [])
    q = (query or "").strip().lower()
    rows = []
    for p in places:
        if conf and p.get("conf") != conf:
            continue
        if manual == "yes" and not p.get("manual"):
            continue
        if manual == "no" and p.get("manual"):
            continue
        if q:
            hay = " ".join(str(p.get(k, "")) for k in ("name", "gname", "pref", "area", "addr", "desc", "genre"))
            hay += " " + " ".join(str(x.get("t", "")) for x in p.get("posts", []) + p.get("videos", []))
            if q not in hay.lower():
                continue
        rows.append(place_summary(p))
        if len(rows) >= limit:
            break
    return {"total": len(places), "shown": len(rows), "places": rows}


def git_run(args, timeout=120):
    proc = subprocess.run(["git"] + args, cwd=str(ROOT), stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, universal_newlines=True, timeout=timeout)
    return proc.returncode, proc.stdout.strip()


def git_status():
    proc = subprocess.run(["git", "status", "--porcelain", "-z"], cwd=str(ROOT),
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
    if proc.returncode != 0:
        return {"ok": False, "error": proc.stdout.decode("utf-8", "replace").strip() or "git status に失敗しました。"}
    _, stat = git_run(["diff", "--stat", "HEAD"])
    _, branch = git_run(["branch", "--show-current"])
    files = []
    entries = proc.stdout.decode("utf-8", "replace").split("\0")
    i = 0
    while i < len(entries):
        line = entries[i]
        i += 1
        if len(line) < 4:
            continue
        code = line[:2]
        files.append({"status": code.strip() or "変更", "path": line[3:]})
        if "R" in code or "C" in code:
            i += 1  # rename/copy は次の要素が元のパス
    return {"ok": True, "branch": branch, "files": files, "stat": stat, "clean": not files}


def publish(message):
    message = clean_text(message, 200) or "旅マップの場所情報を修正"
    steps = []
    code, out = git_run(["add", "-A"])
    steps.append({"step": "変更をまとめる", "ok": code == 0, "output": out})
    if code != 0:
        return {"ok": False, "steps": steps, "error": out}
    code, staged = git_run(["diff", "--cached", "--name-only"])
    if not staged:
        return {"ok": False, "steps": steps, "error": "公開する変更がありません。先に保存してください。"}
    code, out = git_run(["commit", "-m", message])
    steps.append({"step": "記録する（commit）", "ok": code == 0, "output": out})
    if code != 0:
        return {"ok": False, "steps": steps, "error": out}
    code, out = git_run(["push"], timeout=300)
    steps.append({"step": "GitHubへ送る（push）", "ok": code == 0, "output": out})
    if code != 0:
        return {"ok": False, "steps": steps,
                "error": "記録はできましたが、GitHubへ送れませんでした。ログイン状態やネット接続を確認してください。\n" + out}
    return {"ok": True, "steps": steps, "message": "GitHubへ送りました。数分で公開サイトに反映されます。"}


HTML = r"""<!doctype html>
<html lang="ja"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>mokkoの旅マップ 管理画面</title>
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
<style>
body{font-family:-apple-system,BlinkMacSystemFont,"Hiragino Sans",sans-serif;margin:0;background:#f6f3ec;color:#263238}
header{background:#fff;border-bottom:1px solid #ddd;padding:14px 20px;display:flex;gap:16px;align-items:center;flex-wrap:wrap}
h1{font-size:20px;margin:0}.note{color:#607d8b;font-size:13px}
nav button,.btn{border:1px solid #90a4ae;background:#fff;border-radius:8px;padding:8px 13px;cursor:pointer;font-size:14px}
nav button.active{background:#00695c;color:#fff;border-color:#00695c}.btn.primary{background:#00695c;color:#fff;border-color:#00695c}.btn.danger{color:#b71c1c;border-color:#ef9a9a}
main{padding:16px 20px}.grid{display:grid;grid-template-columns:minmax(300px,430px) 1fr;gap:16px;align-items:start}
.card{background:#fff;border:1px solid #ddd;border-radius:12px;padding:16px;margin-bottom:16px}
input,select,textarea{width:100%;box-sizing:border-box;padding:9px;border:1px solid #b0bec5;border-radius:7px;font-size:15px;background:#fff}
label{display:block;font-size:13px;color:#455a64;margin:11px 0 4px}.row{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.result{padding:10px;border-bottom:1px solid #eceff1;cursor:pointer}.result:hover,.result.sel{background:#e0f2f1}.small{font-size:12px;color:#607d8b}
.badge{display:inline-block;padding:1px 7px;border-radius:99px;background:#eceff1;font-size:12px;margin-right:4px}.manual{background:#fff3e0}
#map{height:330px;border-radius:10px;border:1px solid #b0bec5;background:#e3f2fd}.msg{white-space:pre-wrap;background:#fff8e1;border:1px solid #ffe082;padding:11px;border-radius:8px;display:none;margin-bottom:12px}
pre{white-space:pre-wrap;background:#263238;color:#eceff1;padding:12px;border-radius:8px;overflow:auto}
@media(max-width:900px){.grid{grid-template-columns:1fr}}
</style></head><body>
<header><h1>mokkoの旅マップ 管理画面</h1><span class="note">Macの中だけで動いています。公開サイトには出ません。</span>
<nav><button id="tab-places" class="active" onclick="showTab('places')">場所を直す</button>
<button id="tab-review" onclick="showTab('review')">確認待ち</button>
<button id="tab-publish" onclick="showTab('publish')">公開する</button></nav></header>
<main><div id="msg" class="msg"></div>
<section id="view-places"><div class="grid">
<div class="card"><h2>場所を探す</h2>
<label>名前・地名・キーワード</label><input id="q" placeholder="例：あまてらす、高千穂、札幌">
<div class="row"><div><label>確かさ</label><select id="confFilter"><option value="">すべて</option><option value="high">住所で確定</option><option value="mid">町の中心など推定</option><option value="low">県だけ</option><option value="weak">弱い判定</option></select></div>
<div><label>手で直した場所</label><select id="manualFilter"><option value="">すべて</option><option value="yes">手動確認済みだけ</option><option value="no">まだ手動でない</option></select></div></div>
<p><button class="btn primary" onclick="searchPlaces()">探す</button></p><div id="count" class="small"></div><div id="results"></div></div>
<div class="card"><h2>場所の内容</h2><div id="empty">左から場所を選んでください。</div>
<div id="editor" style="display:none">
<div id="placeMeta" class="small"></div>
<label>名前</label><input id="f_name">
<div class="row"><div><label>都道府県</label><input id="f_pref"></div><div><label>市区町村</label><input id="f_area"></div></div>
<label>住所</label><input id="f_addr">
<label>説明文</label><textarea id="f_desc" rows="4"></textarea>
<div class="row"><div><label>緯度</label><input id="f_lat" inputmode="decimal"></div><div><label>経度</label><input id="f_lng" inputmode="decimal"></div></div>
<div class="row"><div><label>確かさ</label><select id="f_conf"><option value="high">住所で確定</option><option value="mid">町の中心など推定</option><option value="low">県だけ</option><option value="weak">弱い判定</option></select></div>
<div><label>ジャンル</label><input id="f_genre"></div></div>
<label><input type="checkbox" id="f_manual" checked style="width:auto"> 手動確認済みにする（自動更新で動かされません）</label>
<p class="small">地図のピンはドラッグできます。地図をクリックしても位置を移せます。地図が出ない時は緯度・経度を手で入れるか、<a id="gmap" target="_blank" rel="noopener">Googleマップで開く</a>から確認してください。</p>
<div id="map"></div><div id="mapFallback" class="small"></div>
<p><button class="btn primary" onclick="savePlace()">保存する</button></p>
<div id="links" class="small"></div>
</div></div></div></section>
<section id="view-review" style="display:none"><div class="grid">
<div class="card"><h2>確認待ち</h2><p class="small">場所が分からなかった記事・動画です。右で正しい場所を入れて承認すると地図に追加されます。</p><div id="reviewList"></div></div>
<div class="card"><h2>確認して地図に入れる</h2><div id="reviewEmpty">左から選んでください。</div>
<div id="reviewEditor" style="display:none"><div id="reviewMeta" class="small"></div>
<label>追加のしかた</label><select id="r_mode"><option value="new">新しい場所として追加</option><option value="existing">すでにある場所に追加</option></select>
<label>すでにある場所の番号（id）</label><input id="r_existing" placeholder="新しい場所の時は空でOK">
<label>名前</label><input id="r_name">
<div class="row"><div><label>都道府県</label><input id="r_pref"></div><div><label>市区町村</label><input id="r_area"></div></div>
<label>住所</label><input id="r_addr"><label>説明文</label><textarea id="r_desc" rows="3"></textarea>
<div class="row"><div><label>緯度</label><input id="r_lat"></div><div><label>経度</label><input id="r_lng"></div></div>
<label>ジャンル</label><input id="r_genre" value="その他">
<p><button class="btn primary" onclick="approveReview()">この場所で承認する</button>
<button class="btn danger" onclick="rejectReview()">確認待ちから消す</button></p></div></div></div></section>
<section id="view-publish" style="display:none"><div class="card"><h2>公開する</h2>
<p>「保存する」はMacの中のファイルを直すだけです。ここで公開するとGitHubへ送られ、数分でサイトに反映されます。</p>
<button class="btn" onclick="loadGit()">変更を確認する</button><div id="gitBox"></div>
<label>変更の説明（記録に残ります）</label><input id="commitMsg" value="旅マップの場所情報を修正">
<p><button class="btn primary" onclick="publishGit()">公開する</button></p><div id="publishResult"></div></div></section>
</main>
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<script>
const TOKEN="__TOKEN__";let current=null,currentReview=null,map=null,marker=null;
const $=id=>document.getElementById(id);
function msg(t){$("msg").style.display=t?"block":"none";$("msg").textContent=t||""}
async function api(path,opt={}){opt.headers=Object.assign({"Content-Type":"application/json","X-Admin-Token":TOKEN},opt.headers||{});
 const r=await fetch(path,opt);const d=await r.json().catch(()=>({}));if(!r.ok)throw new Error(d.error||("エラー "+r.status));return d}
function esc(s){return String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]))}
function confLabel(c){return {high:"住所で確定",mid:"推定",low:"県だけ",weak:"弱い判定"}[c]||c}
function showTab(n){for(const x of["places","review","publish"]){$("view-"+x).style.display=x===n?"block":"none";$("tab-"+x).classList.toggle("active",x===n)}
 if(n==="review")loadReview();if(n==="publish")loadGit();if(n==="places"&&map)setTimeout(()=>map.invalidateSize(),50)}
async function searchPlaces(){msg("");try{const p=new URLSearchParams({q:$("q").value,conf:$("confFilter").value,manual:$("manualFilter").value,limit:"200"});
 const d=await api("/api/places?"+p);$("count").textContent=`全${d.total}か所中 ${d.shown}件を表示`;
 $("results").innerHTML=d.places.map(x=>`<div class="result" onclick="selectPlace(${x.id},this)"><b>${esc(x.name)}</b><br><span class="small">${esc(x.pref)} ${esc(x.area)}　#${x.id}</span><br><span class="badge">${confLabel(x.conf)}</span>${x.manual?'<span class="badge manual">手動確認済み</span>':""}</div>`).join("")||"<p>見つかりませんでした。</p>"}catch(e){msg(e.message)}}
async function selectPlace(id,el){document.querySelectorAll(".result").forEach(x=>x.classList.remove("sel"));if(el)el.classList.add("sel");
 try{current=await api("/api/place?id="+id);$("empty").style.display="none";$("editor").style.display="block";
 $("placeMeta").textContent=`番号 #${current.id}　${current.checked||""}`;
 for(const k of["name","pref","area","addr","desc","lat","lng","conf","genre"])$("f_"+k).value=current[k]??"";
 $("f_manual").checked=true;updateGmap();initMap();
 $("links").innerHTML=[...(current.posts||[]).map(x=>`<a target="_blank" rel="noopener" href="${esc(x.u)}">ブログ：${esc(x.t)}</a>`),
 ...(current.videos||[]).map(x=>`<a target="_blank" rel="noopener" href="https://www.youtube.com/watch?v=${esc(x.id)}">動画：${esc(x.t)}</a>`)].join("<br>")}catch(e){msg(e.message)}}
function updateGmap(){$("gmap").href=`https://www.google.com/maps/search/?api=1&query=${encodeURIComponent($("f_lat").value+","+$("f_lng").value)}`}
function initMap(){const lat=parseFloat($("f_lat").value),lng=parseFloat($("f_lng").value);
 if(!window.L){$("mapFallback").textContent="地図を読み込めませんでした。緯度・経度の手入力で作業できます。";return}
 if(!map){map=L.map("map").setView([lat,lng],13);L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png",{attribution:"© OpenStreetMap contributors"}).addTo(map);
 marker=L.marker([lat,lng],{draggable:true}).addTo(map);
 const setPos=ll=>{$("f_lat").value=ll.lat.toFixed(5);$("f_lng").value=ll.lng.toFixed(5);updateGmap()};
 marker.on("dragend",()=>setPos(marker.getLatLng()));map.on("click",e=>{marker.setLatLng(e.latlng);setPos(e.latlng)})}
 else{map.setView([lat,lng],Math.max(map.getZoom(),13));marker.setLatLng([lat,lng])}
 setTimeout(()=>map.invalidateSize(),50)}
function formData(prefix){return{name:$(prefix+"_name").value,pref:$(prefix+"_pref").value,area:$(prefix+"_area").value,
 addr:$(prefix+"_addr").value,desc:$(prefix+"_desc").value,lat:$(prefix+"_lat").value,lng:$(prefix+"_lng").value,
 genre:$(prefix+"_genre").value,conf:prefix==="f"?$("f_conf").value:"high"}}
async function savePlace(){if(!current)return;const d=formData("f");d.id=current.id;d.manual=$("f_manual").checked;
 const changes=[];for(const k of["name","pref","area","addr","desc","lat","lng","conf","genre"])
  if(String(current[k]??"")!==String(d[k]??""))changes.push(`${k}: ${current[k]??""} → ${d[k]}`);
 if(!confirm("この内容で保存しますか？\n\n"+(changes.join("\n")||"変更はありません")+(d.manual?"\n手動確認済みにします。":"")))return;
 try{const r=await api("/api/place",{method:"POST",body:JSON.stringify(d)});msg(r.message+"\nバックアップ: "+r.backup);await selectPlace(current.id);searchPlaces()}catch(e){msg(e.message)}}
async function loadReview(){try{const d=await api("/api/review");const rows=[];
 for(const kind of["posts","videos"])for(const [key,v] of Object.entries(d[kind]||{}))
  rows.push(`<div class="result" onclick='selectReview(${JSON.stringify(kind)},${JSON.stringify(key)},this)'><b>${esc(v.title||"(タイトルなし)")}</b><br><span class="small">${kind==="posts"?"ブログ":"動画"}　${esc(v.why||"")}</span></div>`);
 $("reviewList").innerHTML=rows.join("")||"<p>確認待ちはありません。</p>";window._review=d}catch(e){msg(e.message)}}
function selectReview(kind,key,el){document.querySelectorAll("#reviewList .result").forEach(x=>x.classList.remove("sel"));el.classList.add("sel");
 currentReview={kind,key,...window._review[kind][key]};$("reviewEmpty").style.display="none";$("reviewEditor").style.display="block";
 $("reviewMeta").innerHTML=`${kind==="posts"?"ブログ":"動画"}：${esc(currentReview.title||"")}<br>${esc(currentReview.why||"")}`+
 (currentReview.url?`<br><a target="_blank" rel="noopener" href="${esc(currentReview.url)}">記事を開く</a>`:"")+
 (kind==="videos"?`<br><a target="_blank" rel="noopener" href="https://www.youtube.com/watch?v=${esc(key)}">動画を開く</a>`:"");
 $("r_name").value=(currentReview.title||"").replace(/^【.*?】\s*/,"")}
async function approveReview(){if(!currentReview)return;const d=formData("r");d.kind=currentReview.kind;d.key=currentReview.key;
 d.mode=$("r_mode").value;d.existing_id=$("r_existing").value;
 if(!confirm("この場所で承認して地図に追加しますか？"))return;
 try{const r=await api("/api/review/approve",{method:"POST",body:JSON.stringify(d)});msg(r.message);
 $("reviewEditor").style.display="none";$("reviewEmpty").style.display="block";loadReview()}catch(e){msg(e.message)}}
async function rejectReview(){if(!currentReview||!confirm("確認待ちから消しますか？地図には追加されません。"))return;
 try{const r=await api("/api/review/reject",{method:"POST",body:JSON.stringify({kind:currentReview.kind,key:currentReview.key})});
 msg(r.message);$("reviewEditor").style.display="none";$("reviewEmpty").style.display="block";loadReview()}catch(e){msg(e.message)}}
async function loadGit(){try{const d=await api("/api/git/status");
 $("gitBox").innerHTML=d.clean?"<p>変更はありません。</p>":`<p>ブランチ：${esc(d.branch)}</p><ul>${d.files.map(f=>`<li>${esc(f.status)}　${esc(f.path)}</li>`).join("")}</ul><pre>${esc(d.stat||"")}</pre>`}catch(e){msg(e.message)}}
async function publishGit(){if(!confirm("変更をGitHubへ送って公開しますか？"))return;
 try{const d=await api("/api/git/publish",{method:"POST",body:JSON.stringify({message:$("commitMsg").value})});
 $("publishResult").innerHTML=`<pre>${esc(d.message||"")}\n${esc((d.steps||[]).map(s=>s.step+": "+(s.ok?"OK":"失敗")+"\n"+s.output).join("\n"))}</pre>`;loadGit()}
 catch(e){$("publishResult").innerHTML=`<pre>${esc(e.message)}</pre>`}}
$("q").addEventListener("keydown",e=>{if(e.key==="Enter")searchPlaces()});
searchPlaces();
</script></body></html>
"""


class Handler(BaseHTTPRequestHandler):
    server_version = "MokkoAdmin/1.0"

    def log_message(self, fmt, *args):
        sys.stderr.write("[管理画面] %s\n" % (fmt % args))

    def send_json(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length > 1024 * 1024:
            raise ValueError("送信内容が大きすぎます。")
        raw = self.rfile.read(length) if length else b"{}"
        return json.loads(raw.decode("utf-8") or "{}")

    def check_token(self):
        return secrets.compare_digest(self.headers.get("X-Admin-Token", ""), TOKEN)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed.query)
        try:
            if parsed.path == "/":
                body = HTML.replace("__TOKEN__", TOKEN).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            elif parsed.path == "/api/places":
                limit = max(1, min(500, int(query.get("limit", ["200"])[0])))
                self.send_json(search_places(query.get("q", [""])[0], query.get("conf", [""])[0],
                                             query.get("manual", [""])[0], limit))
            elif parsed.path == "/api/place":
                pid = int(query.get("id", ["-1"])[0])
                places = load_json(PLACES_PATH, [])
                if not (0 <= pid < len(places)) or places[pid].get("id") != pid:
                    raise ValueError("その場所が見つかりません。")
                self.send_json(place_summary(places[pid]))
            elif parsed.path == "/api/review":
                review = load_json(REVIEW_PATH, {"posts": {}, "videos": {}})
                review.setdefault("posts", {})
                review.setdefault("videos", {})
                self.send_json(review)
            elif parsed.path == "/api/git/status":
                self.send_json(git_status())
            else:
                self.send_json({"error": "見つかりません。"}, 404)
        except Exception as e:
            self.send_json({"error": str(e)}, 400)

    def do_POST(self):
        if not self.check_token():
            self.send_json({"error": "安全確認に失敗しました。管理画面を開き直してください。"}, 403)
            return
        parsed = urllib.parse.urlparse(self.path)
        try:
            data = self.read_json()
            with LOCK:
                if parsed.path == "/api/place":
                    self.save_place(data)
                elif parsed.path == "/api/review/approve":
                    self.approve_review(data)
                elif parsed.path == "/api/review/reject":
                    self.reject_review(data)
                elif parsed.path == "/api/git/publish":
                    result = publish(data.get("message"))
                    self.send_json(result, 200 if result.get("ok") else 400)
                else:
                    self.send_json({"error": "見つかりません。"}, 404)
        except Exception as e:
            self.send_json({"error": str(e)}, 400)

    def save_place(self, data):
        pid = int(data.get("id"))
        places = load_json(PLACES_PATH, [])
        if not (0 <= pid < len(places)) or places[pid].get("id") != pid:
            raise ValueError("その場所が見つかりません。")
        fields = validate_place_fields(data)
        if not fields.get("gname"):
            fields["gname"] = places[pid].get("gname") or fields["name"]
        bak = backup(PLACES_PATH)
        places[pid].update(fields)
        mark_manual(places[pid], bool(data.get("manual", True)))
        save_places(places)
        self.send_json({"ok": True, "message": "保存しました。公開するには「公開する」タブを使ってください。",
                        "backup": bak, "place": place_summary(places[pid])})

    def approve_review(self, data):
        kind = data.get("kind")
        key = str(data.get("key") or "")
        if kind not in ("posts", "videos") or not key:
            raise ValueError("確認待ちの項目が正しくありません。")
        review = load_json(REVIEW_PATH, {"posts": {}, "videos": {}})
        item = (review.get(kind) or {}).get(key)
        if item is None:
            raise ValueError("その確認待ち項目はもうありません。")
        places = load_json(PLACES_PATH, [])
        bak_places = backup(PLACES_PATH)
        bak_review = backup(REVIEW_PATH)
        if data.get("mode") == "existing":
            pid = int(data.get("existing_id"))
            if not (0 <= pid < len(places)) or places[pid].get("id") != pid:
                raise ValueError("追加先の場所番号が正しくありません。")
            place = places[pid]
        else:
            fields = validate_place_fields(data)
            place = {"id": len(places), "name": "", "gname": "", "genre": "その他", "kind": "spot",
                     "pref": "", "area": "", "lat": 0, "lng": 0, "conf": "high", "day": None,
                     "posts": [], "videos": [], "flags": [], "addr": "", "desc": "", "info": []}
            place.update(fields)
            places.append(place)
            pid = place["id"]
        if kind == "posts":
            entry = {"t": item.get("title", ""), "u": item.get("url", ""), "n": int(key), "d": ""}
            if not any(x.get("n") == entry["n"] for x in place.setdefault("posts", [])):
                place["posts"].append(entry)
        else:
            entry = {"t": item.get("title", ""), "id": key, "p": "", "d": ""}
            if not any(x.get("id") == key for x in place.setdefault("videos", [])):
                place["videos"].append(entry)
        mark_manual(place, True)
        del review[kind][key]
        save_places(places)
        save_review(review)
        self.send_json({"ok": True, "message": "承認して地図データに追加しました（場所番号 #%d）。公開するには「公開する」タブを使ってください。" % pid,
                        "backup": bak_places, "review_backup": bak_review, "place": place_summary(place)})

    def reject_review(self, data):
        kind = data.get("kind")
        key = str(data.get("key") or "")
        review = load_json(REVIEW_PATH, {"posts": {}, "videos": {}})
        if kind not in ("posts", "videos") or key not in (review.get(kind) or {}):
            raise ValueError("その確認待ち項目はもうありません。")
        bak = backup(REVIEW_PATH)
        del review[kind][key]
        save_review(review)
        self.send_json({"ok": True, "message": "確認待ちから消しました。", "backup": bak})


def main():
    if not PLACES_PATH.exists():
        print("docs/places.json が見つかりません: %s" % PLACES_PATH)
        return 1
    preferred = int(os.environ.get("MOKKO_ADMIN_PORT", "8765"))
    server = None
    for port in (preferred, 0):
        try:
            server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
            break
        except OSError:
            continue
    if server is None:
        print("管理画面を起動できませんでした。")
        return 1
    url = "http://127.0.0.1:%d/" % server.server_address[1]
    print("mokkoの旅マップ 管理画面: %s" % url)
    print("終わる時はこの画面で control + C を押してください。")
    if os.environ.get("MOKKO_ADMIN_NO_BROWSER") != "1":
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n管理画面を終了しました。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
