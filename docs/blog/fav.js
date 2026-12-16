(function(){var id=location.pathname.match(/(\d+)\.html/);if(!id)return;id=id[1];
var favs=new Set(JSON.parse(localStorage.getItem('tm-fav-blog')||'[]'));
var h=document.querySelector('h1');if(!h)return;
var b=document.createElement('button');b.type='button';b.setAttribute('aria-label','お気に入り');
b.style.cssText='float:right;border:0;background:none;color:#e8a13a;font-size:26px;cursor:pointer;line-height:1';
var draw=function(){b.textContent=favs.has(id)?'★':'☆'};draw();
b.onclick=function(){favs.has(id)?favs.delete(id):favs.add(id);
localStorage.setItem('tm-fav-blog',JSON.stringify([...favs]));draw()};
h.appendChild(b)})();
