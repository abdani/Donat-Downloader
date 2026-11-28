"""Browser extension screenshots for the README/homepage: the extension's Download button over a playing video and
its popup listing the media on that page. Edge with a fresh throwaway profile (never your browser profile), a
Blender open movie (CC BY) on Wikimedia Commons. Donat must be running for the popup's "Connected".
Run from the repo root:  .\\.venv\\Scripts\\python -I tools\\extension_shots.py   then  tools\\hero.py  (combines them)."""
import asyncio, base64, json, os, shutil, subprocess, tempfile, time, urllib.request
import websockets

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, 'docs', 'images')
EXT, EXT_ID = os.path.join(ROOT, 'extension'), 'mphlccedbcgdlbmeljipfephefoblocp'
EDGE = next(p for p in (r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
                        r'C:\Program Files\Microsoft\Edge\Application\msedge.exe') if os.path.exists(p))
PORT, SITE = 9334, 8765
PAGE = f'http://127.0.0.1:{SITE}/'
# a plain page playing Blender open movies (CC BY) straight from Wikimedia: whole files, so the popup lists real
# file names (Commons' own player streams chunk-001.webm pieces)
T = 'https://upload.wikimedia.org/wikipedia/commons/transcoded/'
MOVIES = [('Big Buck Bunny', T + 'c/c0/Big_Buck_Bunny_4K.webm/Big_Buck_Bunny_4K.webm.480p.vp9.webm'),
          ('Sintel', T + 'f/f1/Sintel_movie_4K.webm/Sintel_movie_4K.webm.480p.vp9.webm'),
          ('Elephants Dream', T + 'a/a2/Elephants_Dream_%282006%29.webm/Elephants_Dream_%282006%29.webm.480p.vp9.webm'),
          ('Tears of Steel', T + 'c/cb/Tears_of_Steel_1080p.webm/Tears_of_Steel_1080p.webm.480p.vp9.webm')]
HTML = ('<!doctype html><meta charset="utf-8"><title>Blender Open Movies</title><style>body{margin:0;padding:28px;'
        'background:#141414;color:#eee;font:15px "Segoe UI",sans-serif}h1{font:600 24px "Segoe UI";margin:0 0 18px}'
        '.g{display:grid;grid-template-columns:1fr 1fr;gap:18px}video{width:100%;border-radius:10px;background:#000;'
        'display:block}p{margin:6px 0 0;color:#aaa}</style><h1>Blender Open Movies</h1><div class="g">' +
        ''.join(f'<div><video src="{u}" autoplay muted loop playsinline></video><p>{n}</p></div>' for n, u in MOVIES) +
        '</div>')
import http.server, threading


class Site(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = HTML.encode()
        self.send_response(200); self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(body))); self.end_headers(); self.wfile.write(body)

    def log_message(self, *a):
        pass


threading.Thread(target=http.server.ThreadingHTTPServer(('127.0.0.1', SITE), Site).serve_forever, daemon=True).start()
prof = os.path.join(tempfile.gettempdir(), 'donat_ext_shots')
shutil.rmtree(prof, ignore_errors=True)
browser = subprocess.Popen([EDGE, f'--user-data-dir={prof}', f'--remote-debugging-port={PORT}', f'--load-extension={EXT}',
                            f'--disable-extensions-except={EXT}', '--no-first-run', '--no-default-browser-check',
                            '--window-size=1280,900', '--force-dark-mode', 'about:blank'])


def targets():
    with urllib.request.urlopen(f'http://127.0.0.1:{PORT}/json/list', timeout=5) as r:
        return json.load(r)


class Tab:  # one DevTools session on a page
    def __init__(self, ws):
        self.ws, self.n = ws, 0

    async def __call__(self, method, **params):
        self.n += 1
        await self.ws.send(json.dumps({'id': self.n, 'method': method, 'params': params}))
        async def reply():
            while True:
                m = json.loads(await self.ws.recv())
                if m.get('id') == self.n:
                    if 'error' in m:
                        raise RuntimeError(f'{method}: {m["error"]}')
                    return m.get('result', {})
        return await asyncio.wait_for(reply(), 40)  # a stuck step fails loudly instead of hanging

    async def js(self, expr):
        r = await self('Runtime.evaluate', expression=expr, awaitPromise=True, returnByValue=True)
        return r.get('result', {}).get('value')

    async def shot(self, name, clip=None, scale=1):
        r = await self('Page.captureScreenshot', format='png', captureBeyondViewport=False,
                       **({'clip': {**clip, 'scale': scale}} if clip else {}))
        open(os.path.join(OUT, name), 'wb').write(base64.b64decode(r['data']))
        print('saved', name, flush=True)


async def main():
    for _ in range(60):
        try:
            page = next(x for x in targets() if x['type'] == 'page'); break
        except Exception:
            time.sleep(.5)
    async with websockets.connect(page['webSocketDebuggerUrl'], max_size=None) as ws:
        tab = Tab(ws)
        await tab('Emulation.setEmulatedMedia', features=[{'name': 'prefers-color-scheme', 'value': 'dark'}])
        await tab('Page.enable')
        await tab('Page.navigate', url=PAGE)
        time.sleep(12)  # the four movies autoplay (muted): the extension sees each file arrive and lists it
        print('playing:', await tab.js("[...document.querySelectorAll('video')].filter(v => !v.paused).length"), 'of',
              await tab.js("document.querySelectorAll('video').length"), flush=True)
        await tab.js("(() => { const v = document.querySelector('video'); v.currentTime = 85;"  # the bunny, not the sky
                     " return new Promise(r => v.addEventListener('seeked', () => r(true), {once: true})); })()")
        time.sleep(2.5)
        box = await tab.js("(() => { const r = document.querySelector('video').getBoundingClientRect();"
                           " return {x: r.x, y: r.y, w: r.width, h: r.height}; })()")
        # hover the first movie: the extension's Download button appears on it
        for dx in (.40, .45, .50):  # a few moves, 0.2 s apart: the button throttles moves to one per 40 ms
            await tab('Input.dispatchMouseEvent', type='mouseMoved', x=box['x'] + box['w'] * dx, y=box['y'] + box['h'] * .5)
            time.sleep(.2)
        time.sleep(1)
        pad = 10
        await tab.shot('extension-button.png', {'x': box['x'] - pad, 'y': box['y'] - pad,
                                                'width': box['w'] + 2 * pad, 'height': box['h'] + 2 * pad}, 2)
    # the popup, opened as a page that asks about the movies tab (as clicking the toolbar icon there would)
    t = next(x for x in targets() if x['type'] == 'page')
    async with websockets.connect(t['webSocketDebuggerUrl'], max_size=None) as ws:
        tab = Tab(ws)
        await tab('Target.createTarget', url='about:blank')
    pop = next(x for x in targets() if x['type'] == 'page' and x['url'] == 'about:blank')
    async with websockets.connect(pop['webSocketDebuggerUrl'], max_size=None) as ws:
        tab = Tab(ws)
        await tab('Page.enable')
        await tab('Page.addScriptToEvaluateOnNewDocument', source=(
            "const q = chrome.tabs.query.bind(chrome.tabs);"
            f"chrome.tabs.query = (_, cb) => q({{url: '{PAGE}*'}}, cb);"))
        await tab('Emulation.setEmulatedMedia', features=[{'name': 'prefers-color-scheme', 'value': 'dark'}])
        await tab('Emulation.setDeviceMetricsOverride', width=340, height=600, deviceScaleFactor=2, mobile=False)
        await tab('Page.navigate', url=f'chrome-extension://{EXT_ID}/popup.html')
        time.sleep(2.5)
        h = await tab.js('document.body.scrollHeight')
        await tab.shot('extension-popup.png', {'x': 0, 'y': 0, 'width': 340, 'height': h}, 1)
        print('media listed:', await tab.js("document.querySelectorAll('#list li').length"),
              '| status:', await tab.js("document.getElementById('status').textContent"))


try:
    asyncio.run(main())
finally:
    browser.kill()
    time.sleep(1)
    shutil.rmtree(prof, ignore_errors=True)
