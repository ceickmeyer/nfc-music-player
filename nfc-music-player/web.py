"""Tiny web UI for the jukebox: a radio strip and a tile per album, tap to play. Stdlib only."""
import glob
import hashlib
import io
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
ART_CACHE = os.path.join(HERE, 'cache', 'art')
THUMB = 300
_art_lock = threading.Lock()


def _cache_key(album):
    return hashlib.sha1(album.encode()).hexdigest()[:16]


def _find_art_bytes(folder):
    """Cover image in the folder, else the first embedded picture in the MP3s."""
    images = [p for p in glob.glob(os.path.join(folder, '*'))
              if p.lower().endswith(('.jpg', '.jpeg', '.png'))]
    if images:
        rank = ('cover', 'folder', 'front', 'album', 'f')
        name = lambda p: os.path.basename(p).lower().rsplit('.', 1)[0]
        images.sort(key=lambda p: (rank.index(name(p)) if name(p) in rank else len(rank), p))
        with open(images[0], 'rb') as f:
            return f.read()
    from mutagen.id3 import ID3
    for mp3 in sorted(glob.glob(os.path.join(folder, '*.mp3'))):
        try:
            pics = ID3(mp3).getall('APIC')
            if pics:
                return pics[0].data
        except Exception:
            continue
    return None


def album_art(music_root, album):
    """Path to a cached 300px JPEG thumbnail, or None if the album has no art."""
    os.makedirs(ART_CACHE, exist_ok=True)
    key = _cache_key(album)
    jpg = os.path.join(ART_CACHE, key + '.jpg')
    none = os.path.join(ART_CACHE, key + '.none')
    if os.path.exists(jpg):
        return jpg
    if os.path.exists(none):
        return None
    with _art_lock:  # one thumbnail at a time keeps the Pi responsive
        if os.path.exists(jpg):
            return jpg
        try:
            import pygame
            data = _find_art_bytes(os.path.join(music_root, album))
            if not data:
                open(none, 'w').close()
                return None
            surf = pygame.image.load(io.BytesIO(data))
            w, h = surf.get_size()
            side = min(w, h)
            # Copy the centre square into a 24-bit surface (smoothscale rejects paletted images)
            square = pygame.Surface((side, side), 0, 24)
            square.blit(surf, (0, 0), ((w - side) // 2, (h - side) // 2, side, side))
            surf = pygame.transform.smoothscale(square, (THUMB, THUMB))
            pygame.image.save(surf, jpg)
            return jpg
        except Exception as e:
            print(f"⚠️  Art for {album}: {e}")
            open(none, 'w').close()
            return None


MOSAIC_PX = 600
_mosaic_lock = threading.Lock()


def shuffle_mosaic(music_root, albums):
    """A grid of album covers (up to 6x6) for the Shuffle tile, cached per album set."""
    import math
    import random
    arts = [(a, p) for a in albums if (p := album_art(music_root, a))]
    side = min(6, math.isqrt(len(arts)))
    if side < 2:
        return None
    key = _cache_key('\n'.join(a for a, _ in arts))
    out = os.path.join(ART_CACHE, f'shuffle-{key}.jpg')
    if os.path.exists(out):
        return out
    with _mosaic_lock:
        if os.path.exists(out):
            return out
        import pygame
        picks = random.Random(key).sample(arts, side * side)  # stable for a given album set
        cell = MOSAIC_PX // side
        canvas = pygame.Surface((cell * side, cell * side), 0, 24)
        for i, (_, path) in enumerate(picks):
            src = pygame.image.load(path)
            rgb = pygame.Surface(src.get_size(), 0, 24)  # smoothscale needs 24/32-bit
            rgb.blit(src, (0, 0))
            canvas.blit(pygame.transform.smoothscale(rgb, (cell, cell)),
                        ((i % side) * cell, (i // side) * cell))
        tmp = out + '.tmp.jpg'
        pygame.image.save(canvas, tmp)
        os.replace(tmp, out)
        for old in glob.glob(os.path.join(ART_CACHE, 'shuffle-*.jpg')):
            if old != out:
                os.remove(old)
        return out


PAGE = r"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="theme-color" content="#111214">
<title>Jukebox</title>
<style>
:root{--bg:#f4f3ef;--fg:#1b1b1d;--muted:#6b6b70;--card:#fff;--line:#00000014;--accent:#d2462f;--bar:#ffffffee}
@media (prefers-color-scheme:dark){:root{--bg:#111214;--fg:#f1f0ec;--muted:#9a9aa0;--card:#1c1d20;--line:#ffffff14;--accent:#ff6a4d;--bar:#18191ced}}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.35 -apple-system,BlinkMacSystemFont,"SF Pro Text",system-ui,sans-serif;padding-bottom:calc(120px + env(safe-area-inset-bottom))}
header{padding:22px 16px 6px;display:flex;align-items:baseline;justify-content:space-between;max-width:1100px;margin:auto}
h1{margin:0;font-size:28px;letter-spacing:-.02em}
#air{font-size:13px;color:var(--muted)}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(140px,1fr));gap:14px;padding:12px 16px;max-width:1100px;margin:auto}
@media (max-width:420px){.grid{grid-template-columns:repeat(2,1fr);gap:12px}}
.tile{all:unset;cursor:pointer;display:block;min-width:0}
.art{aspect-ratio:1;border-radius:10px;overflow:hidden;background:var(--card);box-shadow:0 1px 2px #0002,0 0 0 1px var(--line);position:relative;display:grid;place-items:center;transition:transform .12s}
.tile:active .art{transform:scale(.96)}
.art img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover;display:block;opacity:0;transition:opacity .2s}
.art img.ok{opacity:1}
.art .ini{font-size:38px;font-weight:700;color:#fff;letter-spacing:-.03em}
.tile.on .art{box-shadow:0 0 0 3px var(--accent),0 4px 14px #0003}
.tile.on .art::after{content:"";position:absolute;right:8px;bottom:8px;width:12px;height:12px;border-radius:50%;background:var(--accent);box-shadow:0 0 0 3px #fff}
.tile.all .art::before{content:"";position:absolute;inset:0;z-index:1;background:radial-gradient(circle at 50% 50%,#0007 0 26%,#0000 27%)}
.tile.all .art .sh{position:absolute;z-index:2;width:30%;height:30%;color:#fff;filter:drop-shadow(0 1px 3px #0008)}
.name{margin-top:7px;font-weight:600;font-size:14px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.bar{position:fixed;left:0;right:0;bottom:0;background:var(--bar);backdrop-filter:blur(18px);-webkit-backdrop-filter:blur(18px);border-top:1px solid var(--line);padding:12px 16px calc(12px + env(safe-area-inset-bottom))}
.bar .in{max-width:1100px;margin:auto;display:flex;gap:12px;align-items:center}
.np{flex:1;min-width:0}
.np b{display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.np span{display:block;color:var(--muted);font-size:13px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
button.c{border:0;background:var(--card);color:var(--fg);box-shadow:0 0 0 1px var(--line);border-radius:999px;height:40px;min-width:40px;padding:0 14px;font:600 14px inherit;font-family:inherit;cursor:pointer}
button.c:disabled{opacity:.35}
button.c.stop{background:var(--accent);color:#fff;box-shadow:none}
input[type=range]{width:110px;accent-color:var(--accent)}
h2{font-size:13px;font-weight:700;letter-spacing:.08em;text-transform:uppercase;color:var(--muted);margin:0;padding:18px 16px 0;max-width:1100px;margin:auto}
.radio{display:flex;gap:10px;overflow-x:auto;scroll-snap-type:x proximity;scroll-padding-inline:16px;padding:10px 16px 14px;max-width:1100px;margin:auto;scrollbar-width:none}
.radio::-webkit-scrollbar{display:none}
@media (max-width:699px){.radio{-webkit-mask-image:linear-gradient(90deg,#000 calc(100% - 36px),#0000);mask-image:linear-gradient(90deg,#000 calc(100% - 36px),#0000)}}
@media (min-width:700px){.radio{flex-wrap:wrap;overflow:visible}}
.st{all:unset;cursor:pointer;flex:0 0 auto;width:132px;scroll-snap-align:start;border-radius:14px;padding:12px 12px 11px;background:var(--card);box-shadow:0 0 0 1px var(--line),0 1px 2px #0001;position:relative;transition:transform .12s;--h:200}
.st:active{transform:scale(.96)}
.st::before{content:"";position:absolute;left:0;top:12px;bottom:12px;width:3px;border-radius:0 3px 3px 0;background:hsl(var(--h) 60% 50%)}
.st .fq{font:700 22px/1 ui-rounded,-apple-system,system-ui,sans-serif;letter-spacing:-.02em;font-variant-numeric:tabular-nums;color:hsl(var(--h) 55% 42%)}
@media (prefers-color-scheme:dark){.st .fq{color:hsl(var(--h) 70% 68%)}}
.st .cs{margin-top:6px;font-weight:700;font-size:14px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.st .tg{color:var(--muted);font-size:12px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.st.on{box-shadow:0 0 0 3px var(--accent),0 4px 14px #0003}
.st .live{display:none;position:absolute;top:10px;right:10px;font:700 10px/1 system-ui,sans-serif;letter-spacing:.06em;color:#fff;background:var(--accent);border-radius:4px;padding:3px 5px}
.st.on .live{display:block}
.grid{padding-top:10px}
@media (max-width:520px){input[type=range]{display:none}}
</style></head><body>
<header><h1>Jukebox</h1><div id="air"></div></header>
<section id="radio-sec" hidden><h2>Radio · DC</h2><div class="radio" id="radio"></div></section>
<h2>Albums</h2>
<main class="grid" id="grid"></main>
<div class="bar"><div class="in">
  <div class="np"><b id="np-a">Nothing playing</b><span id="np-s">Tap an album or place a sticker</span></div>
  <input type="range" id="vol" min="0" max="100" aria-label="Volume (also AirPlay)" title="Volume (also AirPlay)">
  <button class="c" id="skip" title="Next track" aria-label="Next track">⏭</button>
  <button class="c stop" id="stop">Stop</button>
</div></div>
<script>
const $=id=>document.getElementById(id);
const post=(u,b)=>fetch(u,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b||{})}).then(r=>r.json()).then(render).catch(()=>{});
function hue(s){let h=0;for(const c of s)h=(h*31+c.charCodeAt(0))%360;return h}
function ini(n){return n.replace(/^the /i,'').split(/\s+/).slice(0,2).map(w=>w[0]).join('').toUpperCase()}
let tiles={},stations={},volDrag=false;
fetch('/api/stations').then(r=>r.json()).then(list=>{
  if(!list.length)return;
  const box=$('radio');$('radio-sec').hidden=false;
  for(const s of list){
    const b=document.createElement('button');b.className='st';b.setAttribute('aria-label','Play '+s.name+' radio');
    b.style.setProperty('--h',hue(s.name));
    const f=document.createElement('div');f.className='fq';f.textContent=s.freq||'📻';
    const c=document.createElement('div');c.className='cs';c.textContent=s.name;
    const t=document.createElement('div');t.className='tg';t.textContent=s.tagline||'';
    const l=document.createElement('span');l.className='live';l.textContent='LIVE';
    b.append(f,c,t,l);b.onclick=()=>post('/api/radio',{station:s.name});
    box.appendChild(b);stations[s.name]=b;
  }
  box.addEventListener('wheel',e=>{if(box.scrollWidth>box.clientWidth&&Math.abs(e.deltaY)>Math.abs(e.deltaX)){box.scrollLeft+=e.deltaY;e.preventDefault()}},{passive:false});
  refresh();
});
fetch('/api/albums').then(r=>r.json()).then(list=>{
  const g=$('grid');
  for(const a of list){
    const b=document.createElement('button');b.className='tile';b.setAttribute('aria-label','Play '+a.name);
    const art=document.createElement('div');art.className='art';
    art.style.background=`linear-gradient(135deg,hsl(${hue(a.name)} 55% 42%),hsl(${(hue(a.name)+40)%360} 60% 28%))`;
    const i=document.createElement('div');i.className='ini';i.textContent=ini(a.name);art.appendChild(i);
    // The img sits in the tile (over the initials) from the start: a lazy image that
    // isn't in the page never loads in Chrome
    const img=document.createElement('img');img.loading='lazy';img.alt='';
    img.onload=()=>img.classList.add('ok');img.onerror=()=>img.remove();
    img.src='/art/'+encodeURIComponent(a.name);art.appendChild(img);
    if(a.all){b.classList.add('all');i.textContent='';art.insertAdjacentHTML('beforeend','<svg class="sh" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M16 3h5v5M4 20 21 3M21 16v5h-5M15 15l6 6M4 4l5 5"/></svg>')}
    const n=document.createElement('div');n.className='name';n.textContent=a.name;
    b.append(art,n);b.onclick=()=>post('/api/play',{album:a.name});
    g.appendChild(b);tiles[a.name]=b;
  }
  refresh();
});
function render(s){
  if(!s||s.error)return;
  for(const [n,t] of Object.entries(tiles))t.classList.toggle('on',!s.radio&&n===s.album);
  for(const [n,t] of Object.entries(stations))t.classList.toggle('on',!!s.radio&&n===s.album);
  $('np-a').textContent=s.album?(s.radio?'📻 '+s.album+(s.freq?' '+s.freq:''):s.album):'Nothing playing';
  const src=s.source==='tag'?'sticker':s.source==='web'?'web':'';
  const what=s.radio?(s.song||s.tagline||'Live radio'):(s.song||'').replace(/\.mp3$/i,'').replace(/\s*\[[^\]]+\]$/,'');
  $('np-s').textContent=s.album?((s.paused?'Paused for AirPlay · ':'')+what+(src?' · '+src:'')):(s.airplay?'AirPlay is playing':'Tap an album or place a sticker');
  $('stop').disabled=!s.album;$('skip').disabled=!s.album||s.paused||!!s.radio;
  if(!volDrag)$('vol').value=Math.round(s.volume*100);
  const air=$('air');air.replaceChildren();
  if(s.airplay){air.append('📱 AirPlay active ');const d=document.createElement('button');d.className='c';d.style.height='28px';d.textContent='Disconnect';d.onclick=()=>post('/api/airplay/disconnect');air.append(d)}
}
function refresh(){fetch('/api/state').then(r=>r.json()).then(render).catch(()=>{})}
setInterval(()=>{if(!document.hidden)refresh()},2500);
document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh()});
$('stop').onclick=()=>post('/api/stop');
$('skip').onclick=()=>post('/api/skip');
const vol=$('vol');vol.oninput=()=>{volDrag=true};vol.onchange=()=>{volDrag=false;post('/api/volume',{volume:vol.value/100})};
</script></body></html>
"""


def make_handler(ctl):
    music_root = ctl.config['usb_mount_path']

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass  # keep the journal quiet

        def _send(self, code, body, ctype='application/json', cache=None):
            if isinstance(body, (dict, list)):
                body = json.dumps(body).encode()
            elif isinstance(body, str):
                body = body.encode()
            self.send_response(code)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(body)))
            if cache:
                self.send_header('Cache-Control', cache)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = urlparse(self.path).path
            if path == '/':
                return self._send(200, PAGE, 'text/html; charset=utf-8')
            if path == '/api/albums':
                return self._send(200, ctl.albums())
            if path == '/api/stations':
                return self._send(200, ctl.station_list())
            if path == '/api/state':
                return self._send(200, ctl.state())
            if path.startswith('/art/'):
                album = unquote(path[5:])
                if album == ctl.SHUFFLE:
                    names = [a['name'] for a in ctl.albums() if not a.get('all')]
                    art = shuffle_mosaic(music_root, names)
                    if not art:
                        return self._send(404, {'error': 'no art'}, cache='no-store')
                    with open(art, 'rb') as f:  # short cache: changes when albums change
                        return self._send(200, f.read(), 'image/jpeg', cache='max-age=600')
                if '/' in album or album.startswith('.') or not os.path.isdir(os.path.join(music_root, album)):
                    return self._send(404, {'error': 'no album'})
                art = album_art(music_root, album)
                if not art:
                    return self._send(404, {'error': 'no art'}, cache='no-store')
                with open(art, 'rb') as f:
                    return self._send(200, f.read(), 'image/jpeg', cache='max-age=86400')
            self._send(404, {'error': 'not found'})

        def do_POST(self):
            path = urlparse(self.path).path
            try:
                n = int(self.headers.get('Content-Length') or 0)
                body = json.loads(self.rfile.read(n) or b'{}') if n else {}
            except Exception:
                body = {}
            if path in ('/api/airplay/start', '/api/airplay/end'):
                if self.client_address[0] != '127.0.0.1':
                    return self._send(403, {'error': 'local only'})
                (ctl.airplay_started if path.endswith('start') else ctl.airplay_ended)()
                return self._send(200, {'ok': True})
            if path == '/api/play':
                if not ctl.web_play(str(body.get('album', ''))):
                    return self._send(404, {'error': 'album not found'})
            elif path == '/api/radio':
                if not ctl.web_play_station(str(body.get('station', ''))):
                    return self._send(404, {'error': 'station not found or mpv missing'})
            elif path == '/api/stop':
                ctl.web_stop()
            elif path == '/api/skip':
                ctl.web_skip()
            elif path == '/api/volume':
                try:
                    ctl.web_volume(float(body.get('volume')))
                except (TypeError, ValueError):
                    return self._send(400, {'error': 'bad volume'})
            elif path == '/api/airplay/disconnect':
                ctl.web_disconnect_airplay()
            else:
                return self._send(404, {'error': 'not found'})
            self._send(200, ctl.state())

    return Handler


def start(ctl, port=80):
    server = ThreadingHTTPServer(('0.0.0.0', port), make_handler(ctl))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True, name='web').start()
    print(f"🌐 Web UI on http://jukebox.local:{port}/")
    return server
