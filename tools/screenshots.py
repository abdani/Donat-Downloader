"""README/homepage screenshots of the real app with demo data only: a mix of video, music, files, a torrent and an
image gallery. Runs in a throwaway profile (never this PC's history, settings or clipboard).
Run from the repo root:  .\\.venv\\Scripts\\python -I tools\\screenshots.py   then   tools\\hero.py  for the banners.
Needs the network for thumbnails and one real YouTube extraction (the format panel)."""
import ctypes, ctypes.wintypes as w, importlib.machinery, json, os, shutil, socket, sys, tempfile, threading, time
import urllib.request
from datetime import datetime, timedelta
from types import SimpleNamespace

ctypes.windll.shcore.SetProcessDpiAwareness(2)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, 'docs', 'images')
THEME = sys.argv[1] if len(sys.argv) > 1 else 'Gelap'  # Gelap = dark (all shots), Terang = light (dashboard only)
work = os.path.join(tempfile.gettempdir(), 'donat_shots')
shutil.rmtree(work, ignore_errors=True)
files = os.path.join(work, 'files')
os.makedirs(os.path.join(work, 'roaming', 'DonatDownloader')); os.makedirs(files)
json.dump({'theme': THEME, 'lang': 'English', 'clip': True, 'autoupdate': False, 'cookies': 'Otomatis',
           'folder': r'C:\Users\You\Downloads\Donat Downloader'},
          open(os.path.join(work, 'roaming', 'DonatDownloader', 'settings.json'), 'w'))
os.environ['APPDATA'], os.environ['LOCALAPPDATA'] = os.path.join(work, 'roaming'), os.path.join(work, 'local')
app = importlib.machinery.SourceFileLoader('donat', os.path.join(ROOT, 'donat_downloader.pyw')).load_module()
app.winsound.PlaySound = lambda *a: None
app.App.poll_clip = lambda self, *a: None  # the switch shows on, but this PC's clipboard is never read
app.App.notify = lambda self, *a, **k: None  # no Windows toasts sliding into the pictures
os.makedirs(app.THUMBS, exist_ok=True)


def yt(vid):  # title/channel/thumbnail of a Blender Studio open movie (CC BY)
    o = app.oembed(vid)
    return o.get('title', vid), o.get('author_name', ''), app.fetch_thumb(vid, f'https://i.ytimg.com/vi/{vid}/mqdefault.jpg')


def image(name, url):  # a public-domain picture as a gallery cover (Wikimedia wants a descriptive User-Agent)
    path = os.path.join(app.THUMBS, name)
    req = urllib.request.Request(url, headers={'User-Agent': 'DonatDownloader-screenshots/1.0 (github.com/abdani/Donat-Downloader)'})
    with urllib.request.urlopen(req, timeout=30) as r, open(path, 'wb') as f:
        f.write(r.read())
    return path


EARTH = image('g_earth.jpg', 'https://upload.wikimedia.org/wikipedia/commons/thumb/9/97/'
              'The_Earth_seen_from_Apollo_17.jpg/330px-The_Earth_seen_from_Apollo_17.jpg')  # (standard thumb widths only)
MB = 2 ** 20
# history, oldest first (the newest ends up on top): video, music, archive, torrent, gallery, document, program
H = [('yt', 'aqz-KE-bpKQ', 635, 'MP4 · 2160p', 612.4, 'Video'),
     ('yt', 'eRsGyueVLvQ', 888, 'MP4 · 1080p', 148.9, 'Video'),
     ('file', 'ubuntu-24.04-server-guide.pdf', 'assets.ubuntu.com', 'PDF', 4.8, 'Dokumen'),
     ('yt', 'WhWc3b3KhnY', 464, 'MP3 · 320 kbps', 17.8, 'Musik'),
     ('torrent', 'Big Buck Bunny', 'Torrent', 'TORRENT · 3 files', 276.1, 'Torrent'),
     ('file', 'blender-4.2.3-windows-x64.zip', 'download.blender.org', 'ZIP', 347.2, 'Arsip'),
     ('gallery', 'instagram/nasa', 'www.instagram.com', 'GALLERY · 120 files', 86.4, 'Gambar'),
     ('yt', 'mN0zPOpADL4', 231, 'MP4 · 1080p', 61.2, 'Video'),
     ('file', 'vlc-3.0.21-win64.exe', 'get.videolan.org', 'EXE', 42.1, 'Program'),
     ('yt', 'TLkA0RELQ1g', 654, 'FLAC', 72.5, 'Musik'),
     ('yt', 'UXqq0ZvbOnk', 249, 'MP4 · 720p', 38.4, 'Video')]
hist, now = [], datetime(2026, 11, 28, 21, 40)
for i, (kind, key, a, fmt, mb, cat) in enumerate(H):
    date = (now - timedelta(hours=5 * (len(H) - i))).strftime('%Y/%m/%d %H:%M')
    if kind == 'yt':
        title, channel, thumb = yt(key)
        url, dur, name = f'https://www.youtube.com/watch?v={key}', a, f'{key}.{fmt.split()[0].lower()}'
    else:
        title, channel, dur, url, name = key, a, 0, f'https://{a}/{key}', key.replace('/', '_')
        thumb = app.tile_file() if kind == 'torrent' else EARTH if kind == 'gallery' else None
    path = os.path.join(files, name)
    open(path, 'wb').close()  # exists -> the full right-click menu
    hist.append({'url': url, 'title': title, 'channel': channel, 'duration': dur, 'fmt': fmt, 'path': path,
                 'size': int(mb * MB), 'date': date, 'thumb': thumb, 'cat': cat})
json.dump(hist, open(os.path.join(app.DATA, 'history.json'), 'w'))

lock = socket.socket(); lock.bind(('127.0.0.1', 0)); lock.listen()
a = app.App(lock)
a.root.geometry('1240x720')  # wide enough that "Torrent · 48 peers · 112 seeds" and "GALLERY · 120 files" fit
# a plain wall behind the window so nothing else of this desktop shows. Its own process: a Toplevel of this app would be
# an owned window, which Windows always keeps above its owner (the app window)
import subprocess
backdrop = subprocess.Popen([sys.executable, '-c', "import tkinter as t; r=t.Tk(); r.configure(bg='#2b2b2b'); "
                             "r.overrideredirect(1); r.geometry(f'{r.winfo_screenwidth()}x{r.winfo_screenheight()}+0+0'); "
                             "r.mainloop()"])  # not topmost: opened last it covers the desktop, the topmost app stays above
time.sleep(1.5)
a.root.attributes('-topmost', True)  # (lifted above the backdrop in main(), once both are on screen)
u, dwm = ctypes.windll.user32, ctypes.windll.dwmapi
from PIL import ImageGrab


def rect(widget):  # visible window bounds without the drop shadow
    h = u.GetParent(widget.winfo_id()) if widget is a.root else u.GetAncestor(widget.winfo_id(), 2)
    r = w.RECT(); dwm.DwmGetWindowAttribute(h, 9, ctypes.byref(r), ctypes.sizeof(r))
    return r.left, r.top, r.right, r.bottom


def grab(name, *widgets, pad=0):
    if not any(x is getattr(a, 'pop', None) for x in widgets):  # a stray card (e.g. a startup notice) stays out
        ui(lambda: getattr(a, 'pop', None) and a.pop.winfo_exists() and a.pop.destroy())
    time.sleep(1.5)  # lazy thumbnails decode after the first paint
    b = [rect(x) for x in widgets]
    box = (min(x[0] for x in b) - pad, min(x[1] for x in b) - pad, max(x[2] for x in b) + pad, max(x[3] for x in b) + pad)
    ImageGrab.grab(box, all_screens=True).save(os.path.join(OUT, name), optimize=True)
    print('saved', name, flush=True)


def ui(fn):  # run on the Tk thread and wait for it
    done = threading.Event(); a.ui(lambda: (fn(), done.set())); done.wait(10)


def wait(cond, secs=120):
    end = time.time() + secs
    while not cond():
        if time.time() > end:
            raise TimeoutError
        time.sleep(.1)


def row_of(title):
    return next(i for i in a.hist.get_children() if a.history[int(i)]['title'] == title)


def main():
    try:
        time.sleep(2)
        ui(lambda: (a.root.lift(), a.root.focus_force()))
        ui(lambda: (a.show_page('Dashboard'), a.hist.selection_set(row_of('blender-4.2.3-windows-x64.zip'))))
        grab('dashboard.png' if THEME == 'Gelap' else 'dashboard-light.png', a.root)
        if THEME != 'Gelap':
            return
        def ctx():  # right-click on the archive row
            b = a.hist.bbox(row_of('blender-4.2.3-windows-x64.zip')); x, y = 360, b[1] + b[3] // 2
            a.hist.event_generate('<Button-3>', x=x, y=y, rootx=a.hist.winfo_rootx() + x, rooty=a.hist.winfo_rooty() + y)
        ui(ctx); grab('context-menu.png', a.root)
        ui(lambda: a.ctxw.destroy())
        ui(lambda: a.catbox.tk.call('ttk::combobox::Post', a.catbox))  # the file-type filter, opened
        grab('categories.png', a.root)
        ui(lambda: a.catbox.tk.call('ttk::combobox::Unpost', a.catbox))
        # downloads: a YouTube link in the box (real format panel) and every kind of download in the queue
        ui(lambda: (a.show_page('Unduhan'), a.url.set('https://www.youtube.com/watch?v=aqz-KE-bpKQ')))
        wait(lambda: a.p_info is not None)
        queue = [('Sintel - Open Movie by Blender Foundation', 'yt:eRsGyueVLvQ', 'Downloading video', .63, '11.8 MB/s', '00:04', '148.9 MB'),
                 ('Spring - Blender Open Movie', 'yt:WhWc3b3KhnY', 'Downloading audio', .92, '9.6 MB/s', '00:01', '17.8 MB'),
                 ('blender-4.2.3-windows-x64.zip', None, 'Downloading file', .41, '24.6 MB/s', '00:13', '347.2 MB'),
                 ('Big Buck Bunny', 'torrent', 'Torrent · 48 peers · 112 seeds', .27, '6.2 MB/s', '00:35', '276.1 MB'),
                 ('instagram/nasa', 'gallery', 'Downloading 34/120 files', .28, '2.1 MB/s', '', '86.4 MB'),
                 ('ubuntu-24.04-server-guide.pdf', None, 'Done ✓', 1, '', '', '4.8 MB'),
                 ('vlc-3.0.21-win64.exe', None, 'Scheduled 01:00', 0, '', '', '42.1 MB')]
        def fill():
            for title, pic, status, frac, speed, eta, size in reversed(queue):
                t = SimpleNamespace(url=title, end=status.startswith('Done'), pause=False, frac=0, base=None, photo=None)
                t.iid = a.dl.insert('', 0, text=f'  {title}', values=app.cells('', '', '', '', ''))
                a.tasks[t.iid] = t
                if pic:
                    a.set_thumb(t, app.tile_file() if pic == 'torrent' else EARTH if pic == 'gallery' else yt(pic[3:])[2])
                a.row(t, frac=frac, status=status, speed=speed, eta=eta, size=size)
        ui(fill); grab('downloads.png', a.root)
        # copied a link -> the card above the tray (the window steps aside: only the plain backdrop behind the card)
        ui(lambda: (a.root.withdraw(), a.popup('https://www.youtube.com/watch?v=WhWc3b3KhnY', 'YouTube')))
        time.sleep(2.5); grab('clipboard-card.png', a.pop, pad=20)
        ui(lambda: (a.pop.destroy(), a.root.deiconify(), a.root.lift()))
        ui(lambda: (a.show_page('Pengaturan'), a.settings_tab('Umum'))); grab('settings.png', a.root)
    except Exception:
        import traceback; traceback.print_exc()
    finally:
        backdrop.kill()
        a.ui(lambda: (a.icon.stop(), a.root.destroy()))


threading.Thread(target=main, daemon=True).start()
a.root.mainloop()
shutil.rmtree(work, ignore_errors=True)
