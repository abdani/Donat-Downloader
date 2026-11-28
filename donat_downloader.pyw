"""Donat Downloader — pengunduh video/musik (YouTube + ~1.700 situs lain via yt-dlp) dan file apa pun (mesin bersegmen
sendiri) untuk Windows 11 (tkinter/Sun Valley)."""
import base64, contextlib, ctypes, ctypes.wintypes, functools, gc, glob, hashlib, io, json, logging, mimetypes, os, queue, re
import secrets, shutil, socket, subprocess, sys
from http.server import BaseHTTPRequestHandler
import threading, time, traceback, urllib.parse, urllib.request, winreg, winsound, zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from importlib import metadata
from types import SimpleNamespace
import xml.etree.ElementTree as ET
import tkinter as tk
from tkinter import filedialog, messagebox, ttk, font as tkfont

import pystray, sv_ttk
from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageTk

APP = 'Donat Downloader'
DATA = os.path.join(os.environ['APPDATA'], 'DonatDownloader')
THUMBS = os.path.join(DATA, 'thumbs')
UPDATES = os.path.join(DATA, 'updates')  # newer yt-dlp (+ yt-dlp-ejs) wheels fetched by the app, used over the bundled copy
CACHE = os.path.join(os.environ.get('LOCALAPPDATA', DATA), 'DonatDownloader', 'cache')  # yt-dlp's (player JS, solvers)
_getaddrinfo = socket.getaddrinfo


def v4_first(*args, **kwargs):
    """IPv4 addresses first, IPv6 kept as the fallback. Connections try addresses one at a time with the full timeout
    (20 s) each: where IPv6 to Google drops out now and then, all 8 YouTube IPv6 addresses timed out before IPv4 was
    tried = 160 s stuck on "Preparing…". On an IPv6-only network IPv4 fails instantly (unreachable), so no cost there."""
    return sorted(_getaddrinfo(*args, **kwargs), key=lambda r: r[0] != socket.AF_INET)


socket.getaddrinfo = v4_first


def vtuple(v): return tuple(int(x) for x in re.findall(r'\d+', v))


def use_updates():
    """Put the newest downloaded wheels ahead of the bundled yt-dlp when they are newer; drop the rest: older updates
    (an update can't delete the wheel the running app has loaded, so it lands next to it) and stale ones (new build)."""
    try:
        bundled = metadata.version('yt-dlp')
    except metadata.PackageNotFoundError:
        bundled = '0'
    wheels = glob.glob(os.path.join(UPDATES, '*.whl'))
    newest = {}  # package -> (version, wheel)
    for w in wheels:
        pkg, ver = os.path.basename(w).split('-')[:2]
        if pkg not in newest or vtuple(ver) > vtuple(newest[pkg][0]):
            newest[pkg] = (ver, w)
    keep = [w for _, w in newest.values()] if vtuple(newest.get('yt_dlp', ('0',))[0]) > vtuple(bundled) else []
    for w in set(wheels) - set(keep):  # nothing is imported yet: nothing locked
        with contextlib.suppress(OSError):
            os.remove(w)
    sys.path[:0] = keep  # zipimport: a pure-python wheel is importable as-is


@functools.lru_cache(64)
def _query_parts(url):
    u = urllib.parse.urlparse(url)
    return u, {k: urllib.parse.urlencode({k: v}, True) for k, v in urllib.parse.parse_qs(u.query).items()}


def fast_query(orig):
    """yt-dlp's YouTube extractor builds ~23,000 caption URLs per video (every auto-translation language x format) from
    a handful of base URLs, re-parsing and re-encoding each one in full: ~3 s of GIL-holding CPU per extraction, which
    also stuttered the UI. Same URLs, with each base URL parsed and encoded once."""
    def update_url_query(*args, **kwargs):
        if len(args) != 2 or kwargs or not isinstance(args[0], str) or not args[1]:
            return orig(*args, **kwargs)
        u, parts = _query_parts(args[0])
        parts = {**parts, **{k: urllib.parse.urlencode({k: v}, True) for k, v in args[1].items()}}
        return urllib.parse.urlunparse(u._replace(query='&'.join(p for p in parts.values() if p)))
    return update_url_query


_ytdl, _ytdl_lock = None, threading.Lock()


def ytdl():
    """yt-dlp, imported on first use (~0.65 s, always from a worker thread) so the window doesn't wait for it."""
    global _ytdl
    with _ytdl_lock:
        if _ytdl is None:
            use_updates()
            try:
                import yt_dlp
            except Exception:  # a broken update must never brick the app: fall back to the bundled yt-dlp
                sys.path[:] = [p for p in sys.path if not p.startswith(UPDATES)]
                for m in [m for m in sys.modules if m.startswith('yt_dlp')]:
                    del sys.modules[m]
                shutil.rmtree(UPDATES, ignore_errors=True)
                import yt_dlp
            # QuickJS re-parses YouTube's 3 MB player for every video (11.8 s); yt-dlp can cache the parsed player
            # (0.7 s after the first video per player version) but ships it off because it never rotates the files
            with contextlib.suppress(Exception):  # ponytail: yt-dlp internal flag; harmless if a later yt-dlp renames it
                from yt_dlp.extractor.youtube.jsc._builtin import ejs
                ejs.EJSBaseJCP._ENABLE_PREPROCESSED_PLAYER_CACHE = True
            with contextlib.suppress(Exception):  # ponytail: patches a module global; a renamed one just isn't sped up
                from yt_dlp.extractor.youtube import _video
                _video.update_url_query = fast_query(_video.update_url_query)
            for old in sorted(glob.glob(os.path.join(CACHE, 'challenge-solver', '*')), key=os.path.getmtime)[:-2]:
                with contextlib.suppress(OSError):  # the rotation: ~4 MB per player version, keep the 2 newest
                    os.remove(old)
            _ytdl = yt_dlp
    return _ytdl

PORT = 51677  # ponytail: fixed localhost port doubles as single-instance lock; change it if another app owns it
# the browser extension (extension/): its ID is fixed by the "key" in its manifest, so only it gets served on PORT
EXT_ORIGIN = 'chrome-extension://mphlccedbcgdlbmeljipfephefoblocp'
EXT_SRC = os.path.join(getattr(sys, '_MEIPASS', os.path.dirname(os.path.abspath(__file__))), 'extension')
YT = re.compile(r'(?:youtube\.com/(?:watch\?(?:\S*&)?v=|shorts/|live/|embed/)|youtu\.be/)([\w-]{11})')
H1 = ('Segoe UI Variable Display Semibold', 16)
THUMB = (60, 34)  # list thumbnails (px at 100%); rows leave 2 px around them
RUN_KEY = r'Software\Microsoft\Windows\CurrentVersion\Run'

HERE = [p for p in (getattr(sys, '_MEIPASS', ''), os.path.dirname(sys.executable)) if p]  # frozen exe / venv Scripts
def find(exe, *first): return shutil.which(exe, path=os.pathsep.join(list(first) + HERE + [os.environ.get('PATH', '')]))
DEV = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'build')


def unpack_tools():
    """ffmpeg + ffprobe (minimal build, build-ffmpeg.sh) and QuickJS (JS runtime for YouTube) ride inside the exe as
    one LZMA zip. Unpacked once per build to LOCALAPPDATA: a onefile exe re-extracts its files on every launch, and
    Windows Defender re-scans every fresh .exe, which cost ~1.2 s per start."""
    z = os.path.join(getattr(sys, '_MEIPASS', DEV), 'tools.zip')
    if not os.path.exists(z):
        return None
    with zipfile.ZipFile(z) as zf:  # build identity from the zip's own CRCs: no need to hash 10 MB on every start
        key = hashlib.sha256(repr([(i.filename, i.CRC, i.file_size) for i in zf.infolist()]).encode()).hexdigest()[:12]
    root = os.path.join(os.environ.get('LOCALAPPDATA', DATA), 'DonatDownloader', 'tools')
    d = os.path.join(root, key)
    if not os.path.exists(os.path.join(d, 'ok')):
        shutil.rmtree(d + '.tmp', ignore_errors=True)
        with zipfile.ZipFile(z) as zf:
            zf.extractall(d + '.tmp')
        open(os.path.join(d + '.tmp', 'ok'), 'w').close()
        shutil.rmtree(d, ignore_errors=True)
        os.replace(d + '.tmp', d)
        for old in glob.glob(os.path.join(root, '*')):  # tools of older builds
            if old != d:
                shutil.rmtree(old, ignore_errors=True)
    return d


TOOLS = unpack_tools()
QJS = find('qjs', *filter(None, [TOOLS, DEV]))
FFMPEG = find('ffmpeg', *filter(None, [TOOLS, os.path.join(DEV, 'ffmpeg-min')]))
URL = re.compile(r'https?://[^\s<>"\']+')
MAGNET = re.compile(r'magnet:\?[^\s<>"\']*xt=urn:bt[im]h:[^\s<>"\']+', re.I)
# copied links that pop up the card as a file (no network on copy); the link box probes any other link (probe())
FILE_EXT = re.compile(r'\.(zip|rar|7z|tar|gz|tgz|xz|bz2|zst|iso|img|bin|exe|msi|msix|appx|apk|xapk|dmg|deb|rpm|appimage|'
                      r'jar|pdf|epub|mobi|docx?|xlsx?|pptx?|odt|ods|csv|mp4|mkv|webm|mov|avi|mp3|m4a|flac|wav|ogg|opus|'
                      r'torrent)$', re.I)
mimetypes.add_type('application/x-bittorrent', '.torrent')  # (not in Windows' registry list: name a served .torrent)
# category subfolders (setting 'sort') and the dashboard filter; the history keeps a download's category with it
CATS = {'Video': 'mp4 mkv webm mov avi m4v flv wmv 3gp', 'Musik': 'mp3 m4a flac wav ogg opus aac wma',
        'Gambar': 'jpg jpeg png gif webp bmp svg avif heic tif tiff', 'Dokumen': 'pdf epub mobi doc docx xls xlsx ppt pptx odt '
        'ods odp csv txt rtf md', 'Program': 'exe msi msix appx apk xapk dmg deb rpm appimage jar',
        'Arsip': 'zip rar 7z tar gz tgz xz bz2 zst iso img cab', 'Torrent': 'torrent'}
EXT_CAT = {e: c for c, exts in CATS.items() for e in exts.split()}
ADDONS = os.path.join(os.environ.get('LOCALAPPDATA', DATA), 'DonatDownloader', 'addons')
ARIA2 = os.path.join(ADDONS, 'aria2c.exe')  # torrent add-on: installed on request from Settings, not inside the exe
ARIA2_ZIP = ('https://github.com/aria2/aria2/releases/download/release-1.37.0/aria2-1.37.0-win-64bit-build1.zip',
             '67d015301eef0b612191212d564c5bb0a14b5b9c4796b76454276a4d28d9b288')  # pinned + sha256-checked: bump both
SEVEN = shutil.which('7z', path=os.pathsep.join([r'C:\Program Files\7-Zip', r'C:\Program Files (x86)\7-Zip']))
AFTER = ('Tidak ada', 'Tidur (sleep)', 'Matikan PC')  # when the whole queue is done
SEEDS = {'Tidak': {'seed-time': '0'}, 'Sampai rasio 1.0': {'seed-ratio': '1.0'},
         'Selama 1 jam': {'seed-time': '60', 'seed-ratio': '0'}}  # aria2 options per seeding choice
TORRENT_MODES = ('Unduh isinya (torrent)', 'Unduhan biasa (file .torrent saja)')
MIN_SPLIT = 1 << 20  # a connection that is done takes over half of a piece only if that piece has 2x this left
NAMES = threading.Lock()  # file downloads claiming their save name
SITES = []  # yt-dlp site extractors (not the catch-all generic one); filled in the background by warm_sites()

CODECS = {'Auto': None, 'H.264 (paling kompatibel)': 'vcodec:h264', 'VP9': 'vcodec:vp9', 'AV1': 'vcodec:av01'}
RES = ('Terbaik', '2160p', '1440p', '1080p', '720p', '480p', '360p')
FORMAT_ROWS = (('Mode', 'kind', ('Video', 'Audio')), ('Resolusi', 'res', RES),
               ('Container', 'container', ('mp4', 'mkv', 'webm')), ('Codec video', 'codec', tuple(CODECS)),
               ('Format audio', 'afmt', ('mp3', 'm4a', 'opus', 'flac', 'wav')),
               ('Bitrate MP3', 'abr', ('320', '256', '192', '128')),
               ('Sematkan thumbnail & metadata', 'embed', None), ('Subtitle Indonesia/Inggris', 'subs', None))
VIDEO_ONLY, AUDIO_ONLY = {'res', 'container', 'codec', 'subs'}, {'afmt', 'abr'}  # fields shown per Mode
def downloads_dir():  # the user's real Downloads folder (Windows lets it be moved, e.g. to D:\)
    with contextlib.suppress(OSError), winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, r'Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders') as k:
        return os.path.expandvars(winreg.QueryValueEx(k, '{374DE290-123F-4565-9164-39C4925E467B}')[0])
    return os.path.join(os.path.expanduser('~'), 'Downloads')


DEFAULTS = {'kind': 'Video', 'res': 'Terbaik', 'container': 'mp4', 'codec': 'Auto', 'afmt': 'mp3', 'abr': '320',
            'embed': True, 'subs': False, 'folder': os.path.join(downloads_dir(), APP),  # created on first download
            'conn': '8', 'parallel': '3', 'clip': True, 'theme': 'Sistem', 'cookies': 'Otomatis', 'autoupdate': True,
            'rate': 'Tanpa batas', 'lang': 'English', 'sort': True, 'extract': False, 'torrent': TORRENT_MODES[0],
            'seed': 'Tidak', 'sched_at': '01:00'}
RATES = {'Tanpa batas': None, '500 KB/s': 500 << 10, '1 MB/s': 1 << 20, '2 MB/s': 2 << 20, '5 MB/s': 5 << 20, '10 MB/s': 10 << 20}
COOKIES_TXT = 'File cookies.txt…'
BROWSERS = ('Otomatis', 'firefox', 'edge', 'chrome', 'helium', 'brave', 'opera', 'vivaldi', COOKIES_TXT)
AUTO = ('Otomatis', 'Tidak')  # 'Tidak' = value saved by older versions
APP_COOKIES = os.path.join(DATA, 'cookies.txt')  # the app's own copy of the YouTube login (youtube.com cookies only)
# Chromium forks yt-dlp doesn't know by name: (base browser, profile folder)
PROFILES = {'helium': ('chrome', os.path.expandvars(r'%LOCALAPPDATA%\imput\Helium\User Data\Default'))}
NAV = (('Dashboard', chr(0xE80F)), ('Unduhan', chr(0xE896)), ('Pengaturan', chr(0xE713)))  # Fluent: Home/Download/Settings
LANGS = ('English', 'Indonesia')
LANG = 'English'  # set from the settings in App.__init__, before any UI is built
# The UI is written in Indonesian; those strings are the keys. Setting values (e.g. 'Terbaik', 'Otomatis') stay
# Indonesian on disk and are only translated for display, so old settings files keep working.
EN = {
    # sidebar, pages, tray
    'Unduhan': 'Downloads', 'Pengaturan': 'Settings', 'Pantau clipboard': 'Watch clipboard',
    'Buka Donat Downloader': 'Open Donat Downloader', 'Keluar': 'Quit',
    # format options and their values
    'Resolusi': 'Resolution', 'Codec video': 'Video codec', 'Format audio': 'Audio format',
    'Sematkan thumbnail & metadata': 'Embed thumbnail & metadata', 'Subtitle Indonesia/Inggris': 'Indonesian/English subtitles',
    'Terbaik': 'Best', 'H.264 (paling kompatibel)': 'H.264 (most compatible)', 'Otomatis': 'Auto',
    'Tanpa batas': 'Unlimited', 'Sistem': 'System', 'Terang': 'Light', 'Gelap': 'Dark', 'File cookies.txt…': 'cookies.txt file…',
    # dashboard
    'Cari': 'Search', 'Judul': 'Title', 'Durasi': 'Duration', 'Ukuran': 'Size', 'Tanggal': 'Date',
    '{} unduhan  ·  {} total  ·  klik 2x untuk memutar, klik kanan untuk opsi':
        '{} downloads  ·  {} total  ·  double-click to play, right-click for options',
    'Buka file': 'Open file', 'Tampilkan di folder': 'Show in folder', 'Salin link': 'Copy link',
    'Unduh lagi (pilih format)…': 'Download again (choose format)…', 'Hapus dari riwayat': 'Remove from history',
    'Hapus file asli…': 'Delete original file…', 'File sudah dipindah atau dihapus:\n{}': 'The file was moved or deleted:\n{}',
    # downloads page
    'Tempel link video/musik (YouTube, TikTok, Instagram, X, …) atau link file apa pun (zip, exe, pdf, …)':
        'Paste a video/music link (YouTube, TikTok, Instagram, X, …) or a link to any file (zip, exe, pdf, …)',
    'ukuran tidak diketahui': 'size unknown', 'Link ini halaman web, bukan file.': 'This link is a web page, not a file.',
    'Unduh': 'Download', 'Potong (opsional)': 'Clip (optional)', 'dari': 'from', 'sampai': 'to',
    'contoh 1:30 — kosongkan untuk video penuh': 'e.g. 1:30 — leave empty for the full video',
    'Jeda': 'Pause', 'Lanjutkan': 'Resume', 'Batalkan': 'Cancel', 'Bersihkan yang selesai': 'Clear finished',
    'atau seret link ke jendela ini': 'or drag a link onto this window', 'Buka folder': 'Open folder',
    'Status': 'Status', 'Progres': 'Progress', 'Kecepatan': 'Speed', 'Sisa': 'Left',
    'Memuat info & format…': 'Loading info & formats…', 'memuat daftar resolusi…': 'loading resolutions…',
    'Gagal memuat: {}': 'Failed to load: {}',
    'Playlist/channel · {} item — Unduh akan meminta konfirmasi': 'Playlist/channel · {} items — Download will ask to confirm',
    'Unduh semua {} item dari playlist/channel ini?\nFile disimpan di subfolder bernama playlist di:\n{}':
        'Download all {} items of this playlist/channel?\nFiles go to a subfolder named after the playlist in:\n{}',
    'Waktu potong tidak dikenali: {}\nContoh: 90, 1:30, atau 1:02:03': 'Clip time not recognised: {}\nExamples: 90, 1:30 or 1:02:03',
    'Waktu "sampai" harus setelah waktu "dari".': 'The "to" time must be after the "from" time.',
    'potong': 'clip', 'akhir': 'end',
    # queue states
    'Menunggu': 'Queued', 'Mulai mengunduh…': 'Download started…', 'Dijeda': 'Paused', 'Menyiapkan…': 'Preparing…',
    'Dibatalkan': 'Cancelled', 'Gagal (klik 2x)': 'Failed (double-click)', 'Gagal: {}': 'Failed: {}', 'Memotong…': 'Clipping…',
    'Memakai login YouTube…': 'Using YouTube login…', 'Mencoba ulang…': 'Retrying…', 'Mengunduh {}': 'Downloading {}',
    'Memproses…': 'Processing…', 'Selesai ✓': 'Done ✓', 'Membatalkan…': 'Cancelling…', 'Menjeda…': 'Pausing…',
    'Buka folder unduhan': 'Open download folder', 'Coba lagi': 'Retry', 'Lihat error': 'View error',
    'Hapus dari daftar': 'Remove from list', '{} · {} unduhan · {}': '{} · {} downloads · {}',
    # notifications, dialogs
    'Selesai: tidak ada file baru': 'Done: no new files', 'Unduhan selesai  ·  {}  ·  {}': 'Download complete  ·  {}  ·  {}',
    '  ·  +{} lagi': '  ·  +{} more', 'Link {} terdeteksi': '{} link detected', 'Playlist/channel {} terdeteksi': '{} playlist/channel detected',
    'Download dengan Donat Downloader': 'Download with Donat Downloader', 'Lihat di Donat Downloader': 'View in Donat Downloader',
    'Tetap berjalan di tray. Salin link YouTube untuk mengunduh.': 'Still running in the tray. Copy a video link to download.',
    '{} unduhan masih berjalan. Jeda dan keluar?\nUnduhan dilanjutkan otomatis saat aplikasi dibuka lagi.':
        '{} downloads still running. Pause them and quit?\nThey continue automatically when the app opens again.',
    'Terjadi error tak terduga. Detail: {}': 'An unexpected error occurred. Details: {}',
    '\n… dan {} lainnya': '\n… and {} more', 'Pindahkan {} file ke Recycle Bin?\n\n{}': 'Move {} file(s) to the Recycle Bin?\n\n{}',
    'Sebagian file tidak bisa dihapus (sedang dipakai aplikasi lain?).': 'Some files could not be deleted (in use by another app?).',
    'Potong': 'Cut', 'Salin': 'Copy', 'Tempel': 'Paste', 'Pilih semua': 'Select all',
    # settings
    'Format default': 'Default format', 'Umum': 'General', 'Koneksi paralel': 'Parallel connections',
    'Unduhan bersamaan*': 'Simultaneous downloads*', 'Login YouTube': 'YouTube login', 'Tema': 'Theme',
    'Batas kecepatan': 'Speed limit', 'Bahasa': 'Language', 'Folder unduhan': 'Download folder', 'Pilih…': 'Browse…',
    'Jalankan saat Windows mulai (langsung ke tray)': 'Start with Windows (straight to the tray)',
    '* berlaku setelah aplikasi dibuka ulang': '* takes effect after restarting the app', 'Pembaruan': 'Updates',
    'Perbarui yt-dlp (mesin unduh YouTube) otomatis saat aplikasi dibuka':
        'Update yt-dlp (the download engine) automatically when the app starts',
    'Memeriksa komponen…': 'Checking components…', 'Periksa sekarang': 'Check now', 'Memeriksa pembaruan…': 'Checking for updates…',
    'Pilih cookies.txt (format Netscape)': 'Choose cookies.txt (Netscape format)',
    'yt-dlp {} diunduh (aktif setelah aplikasi dibuka ulang)': 'yt-dlp {} downloaded (active after restarting the app)',
    'sudah versi terbaru': 'already up to date', 'gagal memeriksa pembaruan: {}': 'update check failed: {}',
    'tidak ada': 'missing', ' (diperbarui)': ' (updated)', '(bawaan exe)': '(built in)',
    'checksum {} tidak cocok': 'checksum of {} does not match',
    'Pemeriksaan dibatalkan': 'Check cancelled', 'Mulai ulang untuk menerapkan': 'Restart to apply',
    'Mengunduh pembaruan… {}': 'Downloading update… {}', 'Menerapkan pembaruan…': 'Applying update…',
    'Ekstensi browser': 'Browser extension', 'Buka folder ekstensi': 'Open extension folder',
    'Helium/Edge/Chrome: buka chrome://extensions (Edge: edge://extensions), nyalakan Developer mode, klik "Load unpacked", '
    'lalu pilih folder ekstensi.': 'Helium/Edge/Chrome: open chrome://extensions (Edge: edge://extensions), turn on '
    'Developer mode, click "Load unpacked" and pick the extension folder.',
    # phase 3: categories, scheduler, archives, galleries, link grabber, torrents
    'Musik': 'Music', 'Gambar': 'Images', 'Dokumen': 'Documents', 'Program': 'Programs',
    'Arsip': 'Archives', 'Torrent': 'Torrents', 'Lainnya': 'Other', 'Semua': 'All', 'Halaman': 'Page',
    'Tidak ada': 'Nothing', 'Tidur (sleep)': 'Sleep', 'Matikan PC': 'Shut down', 'Tidak': 'No',
    'Sampai rasio 1.0': 'Until ratio 1.0', 'Selama 1 jam': 'For 1 hour',
    'Unduh isinya (torrent)': 'Download its content (torrent)',
    'Unduhan biasa (file .torrent saja)': 'Normal download (just the .torrent file)',
    'Banyak link…': 'Many links…', 'Mulai antrean pada jam': 'Start the queue at', 'Setelah semua selesai': 'When all are done',
    'Berkas': 'Files', 'Pisahkan unduhan ke subfolder per jenis (Video, Musik, Dokumen, Program, Arsip, …)':
        'Sort downloads into subfolders by type (Videos, Music, Documents, Programs, Archives, …)',
    'Ekstrak arsip otomatis setelah selesai (.zip, .tar.gz; .7z/.rar jika 7-Zip terpasang)':
        'Extract archives automatically when done (.zip, .tar.gz; .7z/.rar if 7-Zip is installed)',
    'Link .torrent': '.torrent links', 'Seeding setelah selesai': 'Seeding when done',
    'Hapus dukungan torrent': 'Remove torrent support', 'Pasang (± 5 MB)': 'Install (± 5 MB)',
    'aria2 {} terpasang: link magnet dan .torrent diunduh lewat torrent.':
        'aria2 {} installed: magnet and .torrent links download via torrent.',
    'Belum terpasang. Torrent memakai aria2c, program terpisah (± 5 MB) yang diunduh dari rilis resmi aria2 di GitHub. '
    'Unduhan biasa tidak membutuhkannya.': 'Not installed. Torrents use aria2c, a separate program (± 5 MB) downloaded '
    "from the official aria2 release on GitHub. Normal downloads don't need it.",
    '{} torrent masih berjalan. Hentikan dulu.': '{} torrent(s) still running. Stop them first.',
    'Hapus dukungan torrent (aria2c)?\nFile yang sudah diunduh tidak ikut terhapus.':
        'Remove torrent support (aria2c)?\nFiles already downloaded stay.',
    'Mengunduh aria2…': 'Downloading aria2…', 'Dukungan torrent terpasang (aria2 {}).': 'Torrent support installed (aria2 {}).',
    'gagal memasang: {}': 'install failed: {}', 'Dukungan torrent belum terpasang.': 'Torrent support is not installed.',
    'Memasang…': 'Installing…', 'Magnet · mengambil daftar file dari jaringan torrent…':
        'Magnet · getting the file list from the torrent network…',
    'Magnet · pasang dukungan torrent untuk mengunduh': 'Magnet · install torrent support to download',
    'daftar file belum didapat (Unduh tetap bisa: semua file)': 'no file list yet (Download still works: all files)',
    'Magnet · mengambil daftar file… ({} koneksi)': 'Magnet · getting the file list… ({} connections)',
    'File .torrent rusak atau tidak dikenali.': 'Broken or unrecognised .torrent file.',
    'Torrent · {} dari {} file dipilih · {}': 'Torrent · {} of {} files chosen · {}', 'Kosongkan': 'Select none',
    'Galeri {}': '{} gallery', 'Galeri gambar · {} · {} file': 'Image gallery · {} · {} files',
    'Galeri gambar · {} · menghitung… {}': 'Image gallery · {} · counting… {}',
    'Pasang dukungan torrent dulu (tombol "Pasang" di panel ini).':
        'Install torrent support first (the "Install" button in this panel).',
    'Pilih minimal satu file.': 'Choose at least one file.', 'Terjadwal {}': 'Scheduled {}',
    'Mengekstrak…': 'Extracting…', ' · diekstrak': ' · extracted', ' · gagal ekstrak': ' · extract failed',
    'Dukungan torrent belum terpasang: Pengaturan → Torrent → Pasang.':
        'Torrent support is not installed: Settings → Torrents → Install.',
    'Torrent · {} peer · {} seed': 'Torrent · {} peers · {} seeds', 'Torrent · mengambil metadata…': 'Torrent · getting metadata…',
    'TORRENT · {} file': 'TORRENT · {} files', 'Seeding · rasio {}': 'Seeding · ratio {}',
    'Mengambil daftar file…': 'Getting the file list…',
    'Situs membatasi unduhan, menunggu 1 menit…': 'The site limits downloads, waiting 1 minute…', 'GALERI · {} file': 'GALLERY · {} files',
    'Menghentikan seeding…': 'Stopping seeding…', 'Hentikan seeding': 'Stop seeding',
    'Jam tidak dikenali: {}\nContoh: 01:00 atau 23:30': 'Time not recognised: {}\nExamples: 01:00 or 23:30',
    'unduhan baru menunggu sampai {}': 'new downloads wait until {}',
    'Antrean terjadwal dimulai ({} unduhan)': 'Scheduled queue started ({} downloads)',
    'Semua unduhan selesai': 'All downloads are done', 'PC akan {} dalam {} detik.': 'The PC will {} in {} seconds.',
    'tidur': 'sleep', 'dimatikan': 'shut down', 'Sekarang': 'Now',
    'Ambil banyak link': 'Grab many links',
    'Tempel beberapa link, atau alamat sebuah halaman untuk mengambil semua link di dalamnya.':
        'Paste several links, or the address of a page to grab every link on it.',
    'Ambil': 'Grab', 'Saring': 'Filter', 'contoh: zip pdf mp4': 'e.g. zip pdf mp4', 'Jenis': 'Type', 'Situs': 'Site',
    '{} link · {} dipilih': '{} links · {} chosen', 'Unduh {} yang dipilih': 'Download {} chosen',
    'Tidak ada link ditemukan.': 'No links found.', 'Mengambil link…': 'Grabbing links…', 'Gagal mengambil: {}': 'Grab failed: {}',
    '{} link torrent dilewati: pasang dukungan torrent dulu (Pengaturan → Torrent).':
        '{} torrent link(s) skipped: install torrent support first (Settings → Torrents).',
    'Tutup': 'Close', 'Tidak ada gambar ditemukan.': 'No images found.',
    'Situs ini butuh login. Buka halamannya di browser yang sudah login, lalu klik ekstensi Donat → "Kirim halaman ini '
    'ke Donat" (atau klik kanan → "Unduh dengan Donat Downloader"). Belum ada ekstensinya? Pengaturan → Ekstensi browser. ':
    'This site needs a login. Open the page in your signed-in browser, then click the Donat extension → "Send this page '
    'to Donat" (or right-click → "Download with Donat Downloader"). No extension yet? Settings → Browser extension. ',
    'Situs menolak login dari browser Anda (sesi habis?). Login ulang di browser itu, lalu kirim halamannya lagi. ':
    'The site refused the login from your browser (session expired?). Sign in again there, then send the page again. ',
    # errors
    'YouTube meminta login (anti-bot). Login YouTube di browser Anda lalu coba lagi, atau pilih sumbernya di Pengaturan → Umum → Login YouTube. ':
        'YouTube asks for a login (anti-bot). Sign in to YouTube in your browser and try again, or pick the source in Settings → General → YouTube login. ',
    'Cookies browser terkunci karena browser masih terbuka. Tutup browser sepenuhnya, atau pakai "{}" di Pengaturan. ':
        "The browser's cookies are locked because it is still open. Close it completely, or use \"{}\" in Settings. ",
    'YouTube meminta login (anti-bot). Tutup {} sebentar supaya login YouTube-nya bisa dipakai, lalu klik 2x baris ini → Coba lagi.':
        'YouTube asks for a login (anti-bot). Close {} for a moment so its YouTube login can be used, then double-click this row → Retry.',
    'YouTube meminta login (anti-bot). Login YouTube di browser Anda (Firefox/Edge/Chrome/Helium), lalu klik 2x baris ini → Coba lagi.':
        'YouTube asks for a login (anti-bot). Sign in to YouTube in your browser (Firefox/Edge/Chrome/Helium), then double-click this row → Retry.',
}


def T(s, *args):
    """UI text in the chosen language; args fill the {} slots."""
    s = EN.get(s, s) if LANG == 'English' else s
    return s.format(*args) if args else s


class QUIET:  # yt-dlp logger that swallows output (errors still arrive as exceptions); must be hashable
    debug = info = warning = error = staticmethod(lambda *a, **k: None)


def log(text):  # pythonw/.exe have no console: errors go to DATA/error.log
    with contextlib.suppress(OSError), open(os.path.join(DATA, 'error.log'), 'a', encoding='utf-8') as f:
        f.write(f'--- {datetime.now():%Y-%m-%d %H:%M:%S}\n{text}\n')


def load(name, default):
    try:
        with open(os.path.join(DATA, name), encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save(name, obj):  # write-then-rename: a crash never leaves a half-written history
    path = os.path.join(DATA, name)
    with open(path + '.tmp', 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(path + '.tmp', path)


def human(n):
    for unit in ('B', 'KB', 'MB', 'GB'):
        if n < 1024:
            break
        n /= 1024
    return f'{n:.1f} {unit}'


def clock(s): return time.strftime('%H:%M:%S' if s >= 3600 else '%M:%S', time.gmtime(s))
def errmsg(e):
    msg = re.sub(r'\x1b\[[\d;]*m|^ERROR: ', '', str(e) or type(e).__name__).strip()
    if 'not a bot' in msg:  # YouTube's IP-level bot check: only a logged-in browser session gets past it
        msg = T('YouTube meminta login (anti-bot). Login YouTube di browser Anda lalu coba lagi, '
                'atau pilih sumbernya di Pengaturan → Umum → Login YouTube. ') + msg
    elif 'Could not copy Chrome cookie database' in msg:  # Chromium browsers lock their cookie DB while running
        msg = T('Cookies browser terkunci karena browser masih terbuka. Tutup browser sepenuhnya, '
                'atau pakai "{}" di Pengaturan. ', T(COOKIES_TXT)) + msg
    return msg
def tkvars(values): return {k: (tk.BooleanVar if isinstance(v, bool) else tk.StringVar)(value=v) for k, v in values.items()}
def folder(o): return o['folder'] or DEFAULTS['folder']  # an emptied setting must not mean "current directory"
def cells(*vals): return tuple(f'  {v}' for v in vals)  # Tk 8.6 cells have no padding: align with headings, gap after cut-off text
def category(name): return EXT_CAT.get(os.path.splitext(name)[1][1:].lower(), 'Lainnya')
def save_dir(o, cat): return os.path.join(folder(o), T(cat)) if o.get('sort') else folder(o)  # Video/, Musik/, …


def short_date(s):  # entries saved by older versions read '13 Oct 2026  04:11'
    with contextlib.suppress(ValueError):
        return datetime.strptime(s, '%d %b %Y  %H:%M').strftime('%Y/%m/%d %H:%M')
    return s


def yt_url(text):
    """Clean watch URL of the first YouTube video in `text` (drops tracking/playlist params), else None."""
    m = YT.search(text)
    return m and f"https://{'music' if 'music.youtube.com' in text else 'www'}.youtube.com/watch?v={m.group(1)}"


def warm_sites():  # first suitable() pass compiles ~1750 URL patterns (~0.9 s): do it once, off the UI thread
    sites = [ie for ie in ytdl().extractor.gen_extractor_classes() if ie.ie_key() != 'Generic']
    for i, ie in enumerate(sites):
        ie.suitable('https://warm.invalid/')
        if i % 4 == 3:  # regex compiling holds the GIL: pause often so the UI never stutters (~5 s total, UI unaffected)
            time.sleep(.01)
    SITES[:] = sites


def is_youtube(url):
    """YouTube links keep the app's own login handling (Settings, Auto grabs it only when YouTube asks). Every other site
    sent by the extension uses the browser's cookies: an Instagram story/highlight, a private profile or an X post
    exists only for the signed-in browser (those cookies used to be dropped for all video sites)."""
    return re.search(r'(^|\.)(youtube\.com|youtu\.be|youtube-nocookie\.com)$', urllib.parse.urlparse(url).hostname or '') is not None


def site_of(text):
    """(clean url, site name, is_list) for the first URL in `text` that yt-dlp supports: a single video/track, or a
    playlist/channel (is_list=True: downloaded only after the user confirms in the panel). Feeds etc. -> None."""
    if m := MAGNET.search(text):
        return m.group(), 'torrent', False
    m = URL.search(text)
    if not m:
        return None
    url = yt_url(m.group())
    if url:
        return url, 'youtube', False
    url = m.group()
    if re.match(r'https?://fb\.watch/\w', url):  # Facebook's share short link: yt-dlp follows the redirect
        return url, 'facebook', False
    youtube = re.match(r'https?://([^/]+\.)?(youtube\.com|youtu\.be)/', url)  # any non-video YouTube page is a list
    if youtube and not SITES:  # site patterns still warming up: play safe
        return url, 'youtube', True
    ie = next((ie for ie in SITES if ie.suitable(url)), None)
    if ie and (ie._RETURN_TYPE == 'playlist' or youtube and ie._RETURN_TYPE == 'any'):
        return url, ie.IE_NAME.split(':')[0], True
    if ie and ie._RETURN_TYPE in ('video', 'any') and not youtube:
        return url, ie.IE_NAME.split(':')[0], False
    if FILE_EXT.search(urllib.parse.urlparse(url).path):  # a direct file link: the own engine (get_file) takes it
        return url, 'file', False


def parse_time(text):
    """'90', '1:30' or '1:02:03' -> seconds; '' -> None; anything else -> ValueError."""
    text = text.strip()
    if not text:
        return None
    if not re.fullmatch(r'\d+(:\d{1,2}){0,2}(\.\d+)?', text):
        raise ValueError(text)
    secs = 0.0
    for part in text.split(':'):
        secs = secs * 60 + float(part)
    return secs


def cut_range(cut): return f"{clock(cut[0])}–{clock(cut[1]) if cut[1] is not None else T('akhir')}"  # end None = to the end
def cut_tag(cut): return T('potong') + ' ' + cut_range(cut).replace(':', '.').replace('–', '-')


def cut_file(path, start, end=None):
    """Trim to [start, end] s (end None = to the end) by stream copy (the bundled ffmpeg has no video encoders, and copy
    is lossless): audio is cut on the frame, video from the keyframe at or just before `start`. FLAC is re-encoded
    (losslessly) because a copied FLAC stream keeps the old length in its header. Chapters no longer fit: dropped."""
    root, ext = os.path.splitext(path)
    tmp = f'{root}.cut{ext}'
    try:
        subprocess.run([FFMPEG, '-y', '-v', 'error', '-ss', f'{start:.3f}', '-i', path,
                        *(['-t', f'{end - start:.3f}'] if end is not None else []), '-map', '0', '-c', 'copy',
                        *(['-c:a', 'flac'] if ext.lower() == '.flac' else []), '-map_chapters', '-1', '-map_metadata', '0', tmp],
                       check=True, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        os.replace(tmp, path)
    finally:
        with contextlib.suppress(OSError):
            os.remove(tmp)


def ffmpeg_version(exe):
    try:
        out = subprocess.run([exe, '-version'], capture_output=True, text=True, timeout=30,
                             creationflags=subprocess.CREATE_NO_WINDOW).stdout
    except (OSError, subprocess.SubprocessError, TypeError):
        return None
    m = re.match(r'ffmpeg version n?(\d[\d.]*)', out)
    return m and m.group(1)


def is_leftover(suffix):  # temp files of a download: .part/.ytdl/.f137.mp4 + not-yet-embedded cover/subs
    return bool(re.search(r'\.(part|ytdl|f[\w-]+\.\w+)|\.(webp|jpe?g|png|vtt|srt)$', suffix))


def remove_leftovers(stem, since):
    """Delete a cancelled download's temp files: leftover-looking AND written since the download started (file names
    carry no video id, so an older file of the same title is the user's). Retries: fragment threads may hold a file."""
    def ours(p):
        with contextlib.suppress(OSError):
            return is_leftover(p[len(stem):]) and os.path.getmtime(p) >= since - 2
    for _ in range(5):
        left = [p for p in glob.glob(glob.escape(stem) + '.*') if ours(p)]
        for p in left:
            with contextlib.suppress(OSError):
                os.remove(p)
        if not any(map(os.path.exists, left)):
            return
        time.sleep(1)


def height(label):
    m = re.match(r'\d+', label)
    return int(m.group()) if m else None


def thumb_url(info):  # YouTube's 16:9 mqdefault is small and fast; other sites give whatever they have
    return f"https://i.ytimg.com/vi/{info['id']}/mqdefault.jpg" if info.get('extractor_key') == 'Youtube' else info.get('thumbnail')


def fetch_thumb(key, url):
    """Cache a thumbnail as THUMBS/<key>.jpg; returns its path or None."""
    path = os.path.join(THUMBS, re.sub(r'[^\w-]', '_', key) + '.jpg')
    if not os.path.exists(path) and url:
        tmp = f'{path}.{threading.get_ident()}.tmp'  # per thread: popup and queue may fetch the same video at once
        try:  # (a named client: Wikimedia & co. refuse Python's default User-Agent with 403)
            req = urllib.request.Request(url, headers={'User-Agent': f'Mozilla/5.0 (Windows NT 10.0; Win64; x64) {APP}'})
            with urllib.request.urlopen(req, timeout=20) as r, open(tmp, 'wb') as f:
                shutil.copyfileobj(r, f)
            os.replace(tmp, path)
        except (OSError, ValueError):
            with contextlib.suppress(OSError):
                os.remove(tmp)
            return None
    return path if os.path.exists(path) else None


def oembed(vid):  # title + channel in ~200 ms, without a full yt-dlp extraction
    try:
        with urllib.request.urlopen('https://www.youtube.com/oembed?format=json&url=' +
                                    urllib.parse.quote(f'https://www.youtube.com/watch?v={vid}'), timeout=8) as r:
            return json.load(r)
    except (OSError, ValueError):
        return {}


def res_labels(info):
    """'1080p60 · ~245.3 MB' per available height, best first. The size is what Unduh fetches at that height: yt-dlp
    hands formats sorted worst -> best for the chosen codec/container, so the last video of a height + the best audio
    (not the largest file there: a 388 MB VP9 and a 59 MB AV1 can both be 1080p)."""
    fs, dur = info.get('formats') or [], info.get('duration') or 0
    def size(f): return f.get('filesize') or f.get('filesize_approx') or (f.get('tbr') or 0) * dur * 125
    vids = [f for f in fs if f.get('height') and f.get('vcodec') != 'none']
    if 'youtube' in (info.get('extractor') or '') and any('m3u8' not in (f.get('protocol') or '') for f in vids):
        vids = [f for f in vids if 'm3u8' not in (f.get('protocol') or '')]  # as ydl_opts: YouTube's HLS is skipped
    audio = next((size(f) for f in reversed(fs) if f.get('vcodec') == 'none' and f.get('acodec') not in (None, 'none')), 0)
    best = {f['height']: f for f in vids}  # later = better
    return [f"{h}p{int(f['fps']) if (f.get('fps') or 0) > 30 else ''}" + (f' · ~{human(size(f) + audio)}' if size(f) else '')
            for h, f in sorted(best.items(), reverse=True)]


def ydl_opts(o, hook=None, url=''):
    """Option values (keys as in DEFAULTS) -> yt-dlp params."""
    audio = o['kind'] == 'Audio'
    base = save_dir(o, 'Musik' if audio else 'Video')
    opts = {'outtmpl': os.path.join(base, '%(title)s.%(ext)s'), 'noplaylist': True, 'logger': QUIET,
            'progress_hooks': [hook] if hook else [], 'postprocessors': [],
            # an existing file with the same name is replaced, never trusted: yt-dlp would otherwise skip the download
            # and run the postprocessors on it (a broken leftover = "Invalid data found"). Finished .fNNN parts and
            # .part files still resume (continuedl), so Lanjutkan / 403 retries lose nothing
            'overwrites': True, 'cachedir': CACHE,
            # 'dashy' turns YouTube's plain HTTP streams into ranged fragments, so `conn` parallel connections apply
            'extractor_args': {'youtube': {'formats': ['dashy']}}, 'concurrent_fragment_downloads': int(o['conn'])}
    if o.get('playlist'):  # one subfolder per playlist; a deleted/private item is skipped instead of stopping the rest
        opts.update(outtmpl={'default': os.path.join(base, '%(playlist_title|playlist)s', '%(title)s.%(ext)s'),
                             'pl_thumbnail': ''}, ignoreerrors=True,  # '' = don't save the playlist's own cover
                    overwrites=False)  # re-running a playlist skips what's already there instead of re-downloading all
    if o.get('headers'):  # from the browser extension: e.g. a stream playlist that needs the page's cookies/referer
        opts['http_headers'] = dict(o['headers'])
    if o.get('cut'):  # own file name: the trimmed copy must never overwrite (or be mistaken for) a full download
        opts.update(outtmpl=os.path.join(base, f"%(title)s [{cut_tag(o['cut'])}].%(ext)s"), overwrites=True)
    if RATES.get(o.get('rate')):  # yt-dlp limits each connection separately, so one connection = an exact limit
        opts.update(ratelimit=RATES[o['rate']], concurrent_fragment_downloads=1)
    if QJS:
        opts['js_runtimes'] = {'quickjs': {'path': QJS}}
    if FFMPEG:
        opts['ffmpeg_location'] = FFMPEG
    cookies = o.get('cookies', 'Tidak')  # logged-in session: passes bot checks, age/member-restricted videos
    if cookies.lower().endswith('.txt'):
        opts['cookiefile'] = cookies  # exported cookies.txt: works while the browser is open
    elif cookies not in AUTO:
        opts['cookiesfrombrowser'] = PROFILES.get(cookies, (cookies,))
    if audio:
        opts['format'] = 'ba[ext=m4a]/ba/b' if o['afmt'] == 'm4a' else 'ba/b'
        opts['postprocessors'].append({'key': 'FFmpegExtractAudio', 'preferredcodec': o['afmt'], 'preferredquality': o['abr']})
    else:
        h = height(o['res'])
        opts['format'] = 'bv*+ba/b'
        if re.search(r'youtu\.?be', url):  # YouTube's HLS copies (616 "Premium"…): 2-5x slower than DASH, no size known
            opts['format'] = 'bv*[protocol!*=m3u8]+ba/' + opts['format']  # live streams (HLS only) still fall through
        opts['format_sort'] = [s for s in (CODECS.get(o['codec']), h and f'res:{h}',
                                           {'mp4': 'ext:mp4:m4a', 'webm': 'ext:webm:webm'}.get(o['container'])) if s]
        opts['merge_output_format'] = o['container']
        if o['subs']:
            opts.update(writesubtitles=True, subtitleslangs=['id.*', 'en.*'])
            opts['postprocessors'].append({'key': 'FFmpegEmbedSubtitle'})
    if o['embed']:
        opts['postprocessors'].append({'key': 'FFmpegMetadata', 'add_metadata': True})
        if (o['afmt'] if audio else o['container']) not in ('wav', 'webm'):  # yt-dlp can't embed covers into these
            opts['writethumbnail'] = True
            opts['postprocessors'].append({'key': 'EmbedThumbnail'})
    return opts


def grab_cookies():
    """Copy the YouTube login from the first browser that has one into APP_COOKIES (youtube.com cookies only).
    Returns (path or None, browsers whose cookie DB is locked because they are running)."""
    locked = []
    for name in BROWSERS[1:-1]:
        try:
            jar = ytdl().cookies.extract_cookies_from_browser(*PROFILES.get(name, (name,)), logger=QUIET)
        except Exception as e:  # not installed, locked while running, or undecryptable
            if 'Could not copy' in str(e):
                locked.append(name)
            continue
        yt = [c for c in jar if c.domain.endswith('youtube.com')]
        if any(c.name in ('SAPISID', '__Secure-3PAPISID', 'LOGIN_INFO') for c in yt):
            out = ytdl().cookies.YoutubeDLCookieJar(APP_COOKIES)
            for c in yt:
                out.set_cookie(c)
            out.save()
            return APP_COOKIES, locked
    return None, locked


class UpdateCancelled(Exception):
    pass


def update_ytdlp(step=lambda stage, frac=None: None, cancelled=lambda: False):
    """Fetch the newest yt-dlp + the yt-dlp-ejs version it pins from PyPI into UPDATES (sha256-verified).
    Returns the new version, or None if already current. Takes effect on the next start (see use_updates).
    step(stage, frac) reports 'check' / 'download' (0..1) / 'install'; cancelled() is polled between 64 KB chunks
    and raises UpdateCancelled before anything is written, so a cancel never leaves a half-installed update."""
    def pypi(path):
        with urllib.request.urlopen(f'https://pypi.org/pypi/{path}/json', timeout=20) as r:
            return json.load(r)

    def stop():
        if cancelled():
            raise UpdateCancelled()
    step('check')
    # newest version from the 13 KB release feed: the project JSON lists every release (~1.2 MB, up to a minute)
    with urllib.request.urlopen('https://pypi.org/rss/project/yt-dlp/releases.xml', timeout=20) as r:
        titles = [e.text or '' for e in ET.fromstring(r.read()).iter('title')]
    latest = max((v for v in titles if re.fullmatch(r'\d+(\.\d+)+', v)), key=vtuple)
    if vtuple(latest) <= vtuple(ytdl().version.__version__):
        return None
    stop()
    meta = pypi(f'yt-dlp/{latest}')
    pins = [m.group(1) for r in meta['info'].get('requires_dist') or [] for m in [re.match(r'yt-dlp-ejs==([\w.]+)', r)] if m]
    wheels = [next(u for u in release['urls'] if u['packagetype'] == 'bdist_wheel')
              for release in [meta] + ([pypi(f'yt-dlp-ejs/{pins[0]}')] if pins else [])]
    total, got, files = sum(w['size'] for w in wheels) or 1, 0, []
    for wheel in wheels:
        chunks = []
        with urllib.request.urlopen(wheel['url'], timeout=60) as r:
            while chunk := r.read(1 << 16):
                stop()
                chunks.append(chunk)
                got += len(chunk)
                step('download', got / total)
        data = b''.join(chunks)
        if hashlib.sha256(data).hexdigest() != wheel['digests']['sha256']:  # code we will import: verify it
            raise ValueError(T('checksum {} tidak cocok', wheel['filename']))
        files.append((wheel['filename'], data))
    stop()
    step('install')
    # next to the current update, not over it: Windows locks the wheel this app has loaded (deleting the folder
    # failed silently and the next makedirs raised WinError 183). use_updates keeps the newest at the next start.
    os.makedirs(UPDATES, exist_ok=True)
    for name, data in files:
        path = os.path.join(UPDATES, name)
        if not os.path.exists(path):  # same name = same verified release (e.g. an unchanged yt-dlp-ejs pin, maybe loaded)
            with open(path + '.tmp', 'wb') as f:
                f.write(data)
            os.replace(path + '.tmp', path)  # never a half-written wheel on sys.path
    return latest


def autostart_cmd(): return f'"{sys.executable}" --tray'


def autostart(enable=None):
    """Read (enable=None) or switch the 'start with Windows' Run entry; returns whether it is on.
    Only the built exe writes it: a dev/script run must never re-point the user's startup entry at itself."""
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as k:
        if not getattr(sys, 'frozen', False):
            pass
        elif enable:
            winreg.SetValueEx(k, APP, 0, winreg.REG_SZ, autostart_cmd())
        elif enable is False:
            with contextlib.suppress(FileNotFoundError):
                winreg.DeleteValue(k, APP)
        try:
            return bool(winreg.QueryValueEx(k, APP)[0])
        except FileNotFoundError:
            return False


def extension_dir():
    """Folder to pick in the browser's "Load unpacked". The exe carries the extension and copies it to a fixed place:
    an unpacked extension is loaded from its folder every time the browser starts (the exe's own unpack is temporary)."""
    if not getattr(sys, 'frozen', False):
        return EXT_SRC
    dst = os.path.join(os.environ.get('LOCALAPPDATA', DATA), 'DonatDownloader', 'extension')
    shutil.copytree(EXT_SRC, dst, dirs_exist_ok=True)
    return dst


def reveal(path):  # Explorer with the file selected; just the folder when the file is gone
    if os.path.exists(path):
        subprocess.Popen(f'explorer /select,"{path}"')
    elif os.path.isdir(os.path.dirname(path)):
        os.startfile(os.path.dirname(path))


def power(action):  # after the whole queue is done (AFTER)
    if action == 'Matikan PC':
        subprocess.Popen(['shutdown', '/s', '/t', '0'], creationflags=subprocess.CREATE_NO_WINDOW)
    else:  # (sleeps; a PC with hibernation switched on hibernates instead, as Windows decides)
        ctypes.windll.powrprof.SetSuspendState(0, 0, 0)


def recycle(path):
    """Move a file to the Recycle Bin (undoable, unlike os.remove). Returns True on success."""
    class OP(ctypes.Structure):
        _fields_ = [('hwnd', ctypes.wintypes.HWND), ('wFunc', ctypes.c_uint), ('pFrom', ctypes.c_wchar_p),
                    ('pTo', ctypes.c_wchar_p), ('fFlags', ctypes.c_ushort), ('fAnyOperationsAborted', ctypes.c_int),
                    ('hNameMappings', ctypes.c_void_p), ('lpszProgressTitle', ctypes.c_wchar_p)]
    op = OP(None, 3, os.path.abspath(path) + '\0', None, 0x0040 | 0x0010 | 0x0400 | 0x0004)  # FO_DELETE: undo, quiet
    return ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) == 0 and not os.path.exists(path)


def add_cut(y, o, started=lambda: None):
    """Hook the clip cut into yt-dlp's post-processing. Audio: right after conversion, before cover/metadata are
    embedded (those streams don't survive a copy-cut into m4a/opus). Video: last, so embedded subtitles shift with it."""
    class Cut(ytdl().postprocessor.PostProcessor):
        def run(self, info):
            started()
            cut_file(info['filepath'], *o['cut'])
            return [], info
    pps = y._pps['post_process']  # ponytail: yt-dlp internal list; re-check on a yt-dlp major change
    pps.insert(1 if o['kind'] == 'Audio' else len(pps), Cut(y))


def track_parts(y, t):
    """Before each video downloads, note its parts' expected sizes (video and audio come one after the other),
    so the row shows one size and one 0-100% for the whole file instead of restarting per part."""
    class Plan(ytdl().postprocessor.PostProcessor):
        def run(self, info):
            dur = info.get('duration') or 0
            # (bytes, exact?): an exact size beats yt-dlp's per-fragment guess, which wanders while it downloads
            t.parts = {f.get('format_id'): (f['filesize'], True) if f.get('filesize') else
                       (f.get('filesize_approx') or (f.get('tbr') or 0) * dur * 125, False)
                       for f in info.get('requested_formats') or [info]}
            t.got, t.peak = {}, 0
            return [], info
    y.add_post_processor(Plan(y), when='before_dl')


def history_entry(t, info):
    """History row for one finished video (`info` = yt-dlp result of that video)."""
    dl, o = info['requested_downloads'][0], t.o
    path = dl.get('filepath') or ''
    # a download started from the panel's extraction (process_ie_result) leaves ext/height out of requested_downloads:
    # the video's own fields carry the chosen format then ("MP4 · 240p", not " · ?p")
    ext, h = dl.get('ext') or info.get('ext') or '', dl.get('height') or info.get('height') or '?'
    fmt = (o['afmt'].upper() + (f" · {o['abr']} kbps" if o['afmt'] == 'mp3' else '') if o['kind'] == 'Audio'
           else f"{ext.upper()} · {h}p") + (
        f" · {cut_range(o['cut'])}" if o.get('cut') else '')
    return {'url': info.get('webpage_url') or t.url, 'title': info.get('title') or t.url,
            'channel': info.get('uploader') or info.get('channel') or '', 'duration': info.get('duration') or 0,
            'fmt': fmt, 'path': path, 'size': os.path.getsize(path) if os.path.exists(path) else 0,
            'date': datetime.now().strftime('%Y/%m/%d %H:%M'), 'thumb': fetch_thumb(info.get('id', 'x'), thumb_url(info)),
            'cat': 'Musik' if o['kind'] == 'Audio' else 'Video'}


# ---------- any file (zip, exe, pdf, …): own segmented engine; video/music pages stay with yt-dlp ----------
class Stopped(Exception):  # pause/cancel reached a running file download (its part files stay for a resume)
    pass


def http():
    """curl_cffi (bundled for yt-dlp) speaks with Chrome's TLS fingerprint: CDNs that refuse Python serve it. The file
    itself, never a gzip of it: byte ranges and lengths count the bytes sent (a gzipped CSV read 864 B of 3.8 KB)."""
    from curl_cffi import requests
    return requests.Session(impersonate='chrome', headers={'Accept-Encoding': 'identity'})


def with_ref(url, headers):
    """headers + the site's own address as Referer when none came along: Wikimedia (2026) answers a Chrome-like request
    without one with 403, and a hotlink check accepts its own site."""
    u = urllib.parse.urlparse(url)
    return {'Referer': f'{u.scheme}://{u.netloc}/', **(headers or {})}


def file_name(r):
    """Save-as name: Content-Disposition, else the URL's last path part; Windows-safe; an extension from the type when
    the name has none or a script's (download.php)."""
    cd = r.headers.get('content-disposition') or ''
    m = re.search(r"filename\*\s*=\s*[\w-]*'[^']*'([^;]+)", cd, re.I) or re.search(r'filename\s*=\s*"?([^";]+)', cd, re.I)
    name = urllib.parse.unquote(m.group(1) if m else urllib.parse.urlparse(r.url).path.rsplit('/', 1)[-1])
    root, ext = os.path.splitext(re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', name).strip(' .'))
    ctype = (r.headers.get('content-type') or '').split(';')[0].strip().lower()
    if ext.lower() in ('', '.php', '.asp', '.aspx', '.jsp', '.cgi', '.htm', '.html') and ctype != 'application/octet-stream':
        ext = mimetypes.guess_extension(ctype) or ext  # (untyped bytes keep their name, as in a browser)
    return (root or 'download')[:150] + ext


def looks_random(root):
    """A CDN's made-up name ('AQOXgk5RysvKpse…' from Instagram/Facebook, a hash, a UUID), not one a person picked
    ('blender-4.2.3-windows-x64', 'SuperDownloaderSetup2024x64'): a long run of letters/digits that flips between
    upper case, lower case and digits all the time."""
    run = max(re.findall(r'[A-Za-z0-9]+', root) or [''], key=len)
    flips = sum((a.isdigit(), a.isupper()) != (b.isdigit(), b.isupper()) for a, b in zip(run, run[1:]))
    return len(run) >= 20 and flips / len(run) >= .35 or bool(re.fullmatch(r'[0-9a-fA-F-]{24,}', root))


def page_name(name, title='', referer=''):
    """A gibberish file name -> the page it came from + when ('Stories • Instagram 2026-11-29 00.13.44.mp4');
    any other name stays. title: the browser tab's (sent by the extension), else the page's site."""
    root, ext = os.path.splitext(name)
    label = re.sub(r'\s+', ' ', re.sub(r'[<>:"/\\|?*\x00-\x1f]', ' ', title or '')).strip(' .') or \
        (urllib.parse.urlparse(referer or '').hostname or '').removeprefix('www.')
    if not label or not looks_random(root):
        return name
    return f'{label[:100].strip()} {datetime.now():%Y-%m-%d %H.%M.%S}{ext}'


def probe(url, headers=None):
    """(final url, name, size, ranged, version) of a downloadable file; None for a web page or stream playlist (yt-dlp's
    job). size 0 = unknown; ranged = the server sends pieces (-> split across connections, pause/resume); version =
    ETag/Last-Modified + size (a resume of a file that changed meanwhile starts over). headers: e.g. Cookie, Referer."""
    with http() as s, s.stream('GET', url, headers={**with_ref(url, headers), 'Range': 'bytes=0-'}, timeout=30) as r:
        r.raise_for_status()
        if re.search(r'html|mpegurl|dash\+xml', r.headers.get('content-type') or '', re.I) or \
                re.search(r'\.(m3u8|mpd)$', urllib.parse.urlparse(r.url).path, re.I):
            return None
        m = re.search(r'/(\d+)$', r.headers.get('content-range') or '')
        size = int(m.group(1)) if m else int(r.headers.get('content-length') or 0)
        ranged = r.status_code == 206 and bool(m)
        if (r.headers.get('content-encoding') or 'identity').lower() != 'identity':  # compressed anyway: its length
            size, ranged = 0, False  # and ranges count compressed bytes, the file is the unpacked ones -> one stream
        return r.url, file_name(r), size, ranged, f"{r.headers.get('etag') or r.headers.get('last-modified') or ''}|{size}"


def reserve(folder, name):
    """Free save path for `name` in `folder` ('x.zip', else 'x (1).zip', …), claimed at once by creating its first part
    file: neither an existing file nor a download starting at the same moment ends up with the same name."""
    root, ext = os.path.splitext(os.path.join(folder, name))
    path, i = root + ext, 1
    with NAMES:
        while os.path.exists(path) or glob.glob(glob.escape(path) + '.*.part'):
            path, i = f'{root} ({i}){ext}', i + 1
        open(path + '.0.part', 'wb').close()
    return path


def get_file(url, path, size, ranged, conn, rate, progress, stop, headers=None):
    """Download `url` to `path`. On a ranged server the file is split across `conn` connections; each piece is its own
    '<path>.<start>.part' and ends where the next one starts, so a resume needs nothing but the part files, and a
    connection that is done takes over half of the biggest piece still left (no slow tail on one connection).
    progress(done, total, speed) ~4x a second (total 0 = unknown); stop() -> True raises Stopped. headers as in probe()."""
    def part(s): return f'{path}.{s}.part'
    found = sorted(int(x) for x in (p[len(path) + 1:-5] for p in glob.glob(glob.escape(path) + '.*.part')) if x.isdigit())
    have = {s: os.path.getsize(part(s)) for s in found}
    n = max(1, min(int(conn), size // MIN_SPLIT)) if ranged else 1
    resume = ranged and found[:1] == [0] and any(have.values())
    starts = found if resume else sorted({size * i // n for i in range(n)})
    for s in set(found) - set(starts):
        os.remove(part(s))
    lock, halt, errors, owned, got, t0 = threading.Lock(), threading.Event(), [], set(), [0], time.monotonic()

    def end(s):  # a piece ends where the next one starts (size unknown: wherever the stream ends)
        i = starts.index(s)
        return starts[i + 1] if i + 1 < len(starts) else size or 1 << 62

    done = {}
    for s in starts:  # (re)open every piece; one that ran past its end (crash while joining) is cut back
        done[s] = min(have.get(s, 0), end(s) - s) if resume else 0
        with open(part(s), 'ab') as f:
            f.truncate(done[s])

    def take():  # (under lock) a piece nobody works on yet, else half of the biggest piece still left
        free = [s for s in starts if s not in owned and done[s] < end(s) - s]
        if free:
            s = free[0]
        else:
            left, s = max((end(s) - s - done[s], s) for s in starts)
            if not ranged or left < 2 * MIN_SPLIT:
                return None
            s = s + done[s] + left // 2
            starts.append(s)
            starts.sort()
            done[s] = 0
            open(part(s), 'wb').close()
        owned.add(s)
        return s

    def work():
        nonlocal size
        s, fails = None, 0
        with http() as sess:
            while not halt.is_set() and not stop():
                with lock:
                    if s is None or done[s] >= end(s) - s:
                        s = take()
                    if s is None:
                        return
                    pos, e = s + done[s], end(s)
                try:
                    with sess.stream('GET', url, timeout=30,
                                     headers={**with_ref(url, headers), **({'Range': f'bytes={pos}-{e - 1}'} if ranged else {})}) as r, \
                            open(part(s), 'ab') as f:
                        r.raise_for_status()
                        if ranged and r.status_code != 206:  # the whole file again: writing it here would corrupt it
                            raise RuntimeError(f'HTTP {r.status_code}: server stopped sending pieces')
                        if not ranged:  # the server can't continue: every attempt starts the file over
                            f.truncate(0)
                            done[s] = 0
                        for chunk in r.iter_content():
                            if halt.is_set() or stop():
                                return
                            with lock:
                                room = end(s) - s - done[s]  # a taken-over half shortens this piece meanwhile
                                f.write(chunk[:room])
                                done[s] += min(len(chunk), room)
                                got[0] += min(len(chunk), room)
                            fails = 0
                            if room <= len(chunk):
                                break
                            if rate and (wait := got[0] / rate - (time.monotonic() - t0)) > 0:
                                time.sleep(wait)
                    with lock:
                        size = size or done[s]  # unknown length: the end of the stream is the end of the file
                        if done[s] < end(s) - s and (not ranged or s + done[s] == pos):  # cut short: counts as a failure
                            raise ConnectionError('connection closed early')
                except Exception as err:  # dropped/refused connection: retry with backoff
                    fails += 1
                    with lock:  # servers that cap connections per user refuse the extra ones: those leave their
                        if fails > 5 or fails > 2 and alive[0] > 1:  # piece to the others; only the last one fails it
                            alive[0] -= 1
                            owned.discard(s)
                            if not alive[0]:
                                errors.append(err)
                                halt.set()
                            return True
                    time.sleep(fails)

    def worker():  # `alive` = connections that can still pick up a piece another one left behind
        gave_up = False
        try:
            gave_up = work()
        finally:
            if not gave_up:  # (one that gave up has already left, under the same lock as its decision)
                with lock:
                    alive[0] -= 1
    alive = [n]
    threads = [threading.Thread(target=worker, daemon=True) for _ in range(n)]
    for th in threads:
        th.start()
    last, speed = (t0, sum(done.values())), 0
    while any(th.is_alive() for th in threads):
        time.sleep(.25)
        with lock:
            d = sum(done.values())
        now = time.monotonic()
        speed, last = .7 * speed + .3 * (d - last[1]) / (now - last[0]), (now, d)
        progress(d, size, speed)
    if errors:
        raise errors[0]
    if stop():
        raise Stopped
    if sum(done.values()) != size:
        raise RuntimeError(f'incomplete: {sum(done.values())} of {size} bytes')
    progress(size, size, 0)  # joining the pieces of a big file takes a moment: "Processing…"
    with open(part(0), 'ab') as out:
        for s in starts[1:]:
            with open(part(s), 'rb') as f:
                shutil.copyfileobj(f, out, 1 << 20)
    for s in starts[1:]:
        os.remove(part(s))
    os.replace(part(0), path)
    return path


def file_entry(url, path):  # history row for a finished file download
    return {'url': url, 'title': os.path.basename(path), 'channel': urllib.parse.urlparse(url).hostname or '',
            'duration': 0, 'fmt': os.path.splitext(path)[1][1:].upper(), 'path': path, 'size': os.path.getsize(path),
            'date': datetime.now().strftime('%Y/%m/%d %H:%M'), 'thumb': None, 'cat': category(path)}


ARCHIVE = re.compile(r'\.(tar\.gz|tar\.bz2|tar\.xz|tgz|tar|zip|7z|rar)$', re.I)


def extract(path):
    """Unpack an archive into a new folder next to it, named after it (never into an existing one). zip/tar with the
    stdlib (zip skips '..' paths, tar uses the 'data' filter: nothing lands outside the folder), 7z/rar with 7-Zip if
    installed. Returns the folder, or None if this isn't an archive it can open."""
    m = ARCHIVE.search(path)
    if not m or m.group(1).lower() in ('7z', 'rar') and not SEVEN:
        return None
    dest = base = path[:m.start()]
    i = 1
    while os.path.exists(dest):
        dest, i = f'{base} ({i})', i + 1
    if m.group(1).lower() in ('7z', 'rar'):  # (7-Zip drops '..' and absolute paths itself)
        subprocess.run([SEVEN, 'x', '-y', '-bso0', f'-o{dest}', path], check=True, capture_output=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    else:  # (unpack_archive passes `filter` on to tar only: the zip unpacker doesn't take it)
        shutil.unpack_archive(path, dest, **({} if m.group(1).lower() == 'zip' else {'filter': 'data'}))
    return dest


# ---------- torrents: the aria2c add-on (a separate program, fetched on request), driven over its JSON-RPC ----------
def bdecode(b, i=0):
    """(value, end) of the bencoded value at b[i] (.torrent files): int, bytes, list or dict (bytes keys)."""
    c = b[i:i + 1]
    if c == b'i':
        j = b.index(b'e', i)
        return int(b[i + 1:j]), j + 1
    if c in (b'l', b'd'):
        out, i = [], i + 1
        while b[i:i + 1] != b'e':
            v, i = bdecode(b, i)
            out.append(v)
        return (dict(zip(out[::2], out[1::2])) if c == b'd' else out), i + 1
    j = b.index(b':', i)
    return b[j + 1:j + 1 + int(b[i:j])], j + 1 + int(b[i:j])


def torrent_files(data):
    """(name, [(path, size, padding?)]) of a .torrent, in the torrent's own order (aria2's select-file counts it)."""
    info = bdecode(data)[0][b'info']
    name = info[b'name'].decode('utf-8', 'replace')
    if b'files' not in info:
        return name, [(name, info[b'length'], False)]
    return name, [('/'.join(p.decode('utf-8', 'replace') for p in f[b'path']), f[b'length'], b'p' in f.get(b'attr', b''))
                  for f in info[b'files']]


def magnet_name(url):
    return urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get('dn', ['magnet'])[0]


class Aria2:
    """aria2c as a hidden background process with JSON-RPC on a random local port + secret token; it ends with this
    app (--stop-with-process). Call it like aria2('aria2.tellStatus', gid)."""
    def __init__(self):
        s = socket.socket()
        s.bind(('127.0.0.1', 0))
        self.port = s.getsockname()[1]
        s.close()
        self.secret = secrets.token_hex(16)
        self.proc = subprocess.Popen(
            [ARIA2, '--enable-rpc', f'--rpc-listen-port={self.port}', f'--rpc-secret={self.secret}', '--quiet=true',
             # (no global --seed-time: aria2 stops seeding at whichever limit comes first, so each download sets its own)
             f'--stop-with-process={os.getpid()}', '--file-allocation=none', '--auto-file-renaming=false',
             '--bt-save-metadata=false', '--rpc-save-upload-metadata=false',  # (else a <hash>.torrent in every folder)
             # (no --dht-file-path: pointed at a file of ours, aria2 for Windows found no peers at all for a magnet)
             '--max-concurrent-downloads=16'],
            creationflags=subprocess.CREATE_NO_WINDOW)

    def __call__(self, method, *params):
        body = json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': [f'token:{self.secret}', *params]}).encode()
        for i in range(100):  # just started: the port opens within ~0.2 s
            try:
                with urllib.request.urlopen(f'http://127.0.0.1:{self.port}/jsonrpc', body, timeout=15) as r:
                    return json.load(r)['result']
            except urllib.error.HTTPError as e:  # aria2's own error (bad gid, …)
                raise RuntimeError(json.load(e).get('error', {}).get('message') or str(e)) from None
            except urllib.error.URLError:
                if self.proc.poll() is not None or i == 99:
                    raise
                time.sleep(.1)


_aria, _aria_lock = None, threading.Lock()


def aria2():
    """The running aria2c (started on first use, again if it died)."""
    global _aria
    with _aria_lock:
        if _aria is None or _aria.proc.poll() is not None:
            _aria = Aria2()
        return _aria


def install_aria2(step=lambda frac: None):
    """Fetch the pinned aria2 release (sha256-checked) and put aria2c.exe into ADDONS. Returns its version line."""
    chunks, got = [], 0
    with urllib.request.urlopen(ARIA2_ZIP[0], timeout=60) as r:
        total = int(r.headers.get('content-length') or 0)
        while chunk := r.read(1 << 16):
            chunks.append(chunk)
            got += len(chunk)
            step(got / total if total else None)
    data = b''.join(chunks)
    if hashlib.sha256(data).hexdigest() != ARIA2_ZIP[1]:  # a program we will run: verify it
        raise ValueError(T('checksum {} tidak cocok', 'aria2'))
    os.makedirs(ADDONS, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        exe = next(n for n in z.namelist() if n.endswith('/aria2c.exe'))
        with open(ARIA2 + '.tmp', 'wb') as f:
            f.write(z.read(exe))
    os.replace(ARIA2 + '.tmp', ARIA2)
    return aria2_version()


def aria2_version():
    try:
        out = subprocess.run([ARIA2, '--version'], capture_output=True, text=True, timeout=20,
                             creationflags=subprocess.CREATE_NO_WINDOW).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.match(r'aria2 version ([\d.]+)', out)
    return m and m.group(1)


def torrent_tile(w, h):
    """The torrent indicator: purple tile with a magnet, used as the row's thumbnail in queue and history."""
    s = 4
    im = Image.new('RGBA', (w * s, h * s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((0, 0, w * s - 1, h * s - 1), radius=6 * s, fill='#7C3AED')
    m, cx, cy = h * s * .30, w * s / 2, h * s * .46  # magnet: a thick U, light tips
    lw = m * .55
    d.arc((cx - m, cy - m, cx + m, cy + m), 0, 180, fill='#FFFFFF', width=round(lw))
    for x in (cx - m, cx + m - lw):
        d.rectangle((x, cy - m * .9, x + lw, cy), fill='#FFFFFF')
        d.rectangle((x, cy - m * .9, x + lw, cy - m * .5), fill='#FDE68A')
    return im.resize((w, h), Image.LANCZOS)


def tile_file():  # the torrent tile as a file, for history rows (they reference thumbnails by path)
    path = os.path.join(THUMBS, 'torrent-tile.png')
    if not os.path.exists(path):
        os.makedirs(THUMBS, exist_ok=True)  # main() makes it, but the self-test (fresh profile) doesn't go through main
        torrent_tile(128, 72).save(path)
    return path


# ---------- image galleries/profiles: gallery-dl (Instagram, X, Pixiv, Imgur, Reddit, …) ----------
GDL_SKIP = ('directlink', 'ytdl', 'generic', 'recursive', 'noop', 'test')  # catch-alls: a plain file stays a file
GALLERY_PEEK = 200  # the panel counts a gallery's files up to this many (a whole profile can take minutes to list)
_gdl_lock = threading.Lock()  # ponytail: gallery-dl's config is process-global: one gallery job at a time


class StopGallery(Exception):
    pass


def gallery_site(url):
    """gallery-dl's site name for an image gallery/profile/post link, else None (worker thread: first call imports)."""
    from gallery_dl import extractor
    with contextlib.suppress(Exception):
        ex = extractor.find(url)
        return ex.category if ex and ex.category not in GDL_SKIP else None


def cookie_dict(header):
    return dict(p.strip().split('=', 1) for p in (header or '').split(';') if '=' in p)


def gallery_job(url, o, headers, on_url, download=False, on_wait=None):
    """Run gallery-dl over `url` with Donat's folder/login/speed settings: download=False only lists the files.
    on_url(job, file url) after each file (raise StopGallery to end early); on_wait() when the site rate-limits (429:
    gallery-dl waits a minute, politely). Returns (job, errors logged)."""
    from gallery_dl import config, exception, job
    errors = []

    class Catch(logging.Handler):
        def emit(self, record):
            msg = record.getMessage()
            if record.levelno >= logging.ERROR:
                errors.append(msg)
            elif on_wait and msg.startswith(("'429", '429')):
                on_wait()

    class Job(job.DownloadJob if download else job.SimulationJob):
        def handle_url(self, u, kw):
            try:
                if download:
                    super().handle_url(u, kw)
                on_url(self, u)
            except StopGallery:
                raise exception.StopExtraction() from None
    with _gdl_lock:
        config.clear()
        config.set((), 'base-directory', save_dir(o, 'Gambar'))
        config.set(('output',), 'mode', 'null')  # (it prints each path; the windowed exe has no stdout to print to)
        cookies = o.get('cookies', 'Otomatis')  # the page's login from the extension first, else the setting's browser
        if headers and headers.get('Cookie'):
            config.set(('extractor',), 'cookies', cookie_dict(headers['Cookie']))
        elif cookies.lower().endswith('.txt'):
            config.set(('extractor',), 'cookies', cookies)
        elif cookies not in AUTO:
            config.set(('extractor',), 'cookies', list(PROFILES.get(cookies, (cookies,))))
        if RATES.get(o.get('rate')):
            config.set(('downloader',), 'rate', str(RATES[o['rate']]))
        h = Catch(logging.WARNING)
        logging.getLogger().addHandler(h)
        try:
            j = Job(url)
            j.run()
        finally:
            logging.getLogger().removeHandler(h)
    return j, errors


def gallery_dir(job, o):  # the gallery's folder under Donat's, as gallery-dl names it ('instagram/nasa')
    p = job.pathfmt and job.pathfmt.realdirectory.removeprefix('\\\\?\\')  # (Windows long-path form: relpath refuses it)
    return os.path.relpath(p, save_dir(o, 'Gambar')).replace('\\', '/').strip('/.') if p else ''


def fetch_torrent_file(url, headers=None):
    """The bytes of a .torrent link (checked to be one)."""
    with http() as s:
        r = s.get(url, headers=with_ref(url, headers), timeout=30)
        r.raise_for_status()
    if len(r.content) > 50 << 20:
        raise ValueError('.torrent > 50 MB')
    torrent_files(r.content)  # not a torrent -> raises
    return r.content


def gallery_error(errors, o=None):
    msg = errors[-1] if errors else T('Tidak ada gambar ditemukan.')
    # most sites hide profiles/stories from logged-out visitors (Instagram: a redirect to its home or login page)
    if re.search(r'auth|login|cookie|not be found|private|redirect to home', msg, re.I):
        if ((o or {}).get('headers') or {}).get('Cookie'):  # the extension sent the browser's login: the site refused it
            msg = T('Situs menolak login dari browser Anda (sesi habis?). Login ulang di browser itu, lalu kirim halamannya '
                    'lagi. ') + msg
        else:  # a copied link carries no login; one sent by the extension carries the browser's cookies for that site
            msg = T('Situs ini butuh login. Buka halamannya di browser yang sudah login, lalu klik ekstensi Donat → "Kirim halaman ini '
                    'ke Donat" (atau klik kanan → "Unduh dengan Donat Downloader"). Belum ada ekstensinya? Pengaturan → Ekstensi browser. ') + msg
    return msg


def page_links(url, headers=None):
    """Every link on a web page (href/src, made absolute, de-duplicated, in page order): for the link grabber."""
    with http() as s:
        r = s.get(url, headers=headers or {}, timeout=30)
        r.raise_for_status()
        html = r.text[:5 << 20]
    seen = {}
    for m in re.finditer(r'''(?:href|src)\s*=\s*["']([^"'#][^"']*)["']''', html, re.I):
        link = urllib.parse.urljoin(r.url, m.group(1).replace('&amp;', '&').strip())
        if (re.match(r'https?://', link) or MAGNET.match(link)) and link != r.url:
            seen.setdefault(link, None)
    return list(seen)


def light_system():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize') as k:
            return winreg.QueryValueEx(k, 'AppsUseLightTheme')[0] == 1
    except OSError:
        return True


def glyph(ch, size, color):
    """Segoe Fluent Icons glyph as an image (MDL2 font on Windows 10)."""
    try:
        font = ImageFont.truetype('SegoeIcons.ttf', size)
    except OSError:
        font = ImageFont.truetype('segmdl2.ttf', size)
    im = Image.new('RGBA', (size + 4, size + 4))
    ImageDraw.Draw(im).text((im.width / 2, im.height / 2), ch, font=font, fill=color, anchor='mm')
    return im


def donut(size):
    """App icon drawn at runtime (pink-glazed donut), so there are no asset files to ship."""
    s = size * 4  # draw big, downscale = smooth edges
    im = Image.new('RGBA', (s, s))
    d = ImageDraw.Draw(im)
    d.ellipse((s * .04, s * .1, s * .96, s * .96), fill='#C8803E')
    d.ellipse((s * .06, s * .04, s * .94, s * .86), fill='#F472B6')
    for x, y, c in ((.3, .22, '#FDE68A'), (.68, .2, '#93C5FD'), (.78, .5, '#FFFFFF'), (.22, .52, '#86EFAC'), (.52, .72, '#FDE68A')):
        d.ellipse((s * (x - .04), s * (y - .04), s * (x + .04), s * (y + .04)), fill=c)
    d.ellipse((s * .36, s * .32, s * .64, s * .56), fill=(0, 0, 0, 0))
    return im.resize((size, size), Image.LANCZOS)


def no_full_redraw(root):
    """Tk registers its window classes (TkTopLevel, TkChild) with CS_HREDRAW|CS_VREDRAW, so every resize step repaints
    EVERY widget (~1.2 ms each: a 100-widget page took ~120 ms per step = laggy drag-resize). Without the flags Windows
    repaints only what moved or was uncovered (~10 ms). Class-wide: covers widgets created later too."""
    u = ctypes.windll.user32
    u.GetClassLongPtrW.restype = u.SetClassLongPtrW.restype = ctypes.c_size_t
    u.GetClassLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
    u.SetClassLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_size_t]
    root.update_idletasks()
    for h in (u.GetParent(root.winfo_id()), root.winfo_id()):  # TkTopLevel wrapper, TkChild
        u.SetClassLongPtrW(h, -26, u.GetClassLongPtrW(h, -26) & ~0x3)  # GCL_STYLE &= ~(CS_HREDRAW | CS_VREDRAW)


def appear(w):
    """Show a window that was created invisible (alpha 0): laid out, placed and painted first, visible a frame later all
    at once -- no white flash, no frame at Tk's default spot. Painting means Windows' WM_PAINTs handled (update(), not
    just update_idletasks: revealed earlier, a page switch made while invisible showed half-redrawn for ~60 ms); run
    from a timer, so the update() never nests inside the caller (e.g. pump working through its queue)."""
    def go():
        if w.winfo_exists():
            w.update()
        if w.winfo_exists():
            w.attributes('-alpha', 1)
            u, h = ctypes.windll.user32, ctypes.windll.user32.GetParent(w.winfo_id())  # Tk leaves it layered at
            u.SetWindowLongW(h, -20, u.GetWindowLongW(h, -20) & ~0x80000)  # alpha 1: off (WS_EX_LAYERED)
    w.update_idletasks()
    w.after(15, go)


class App:
    def __init__(self, lock):
        global LANG
        self.lock = lock
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('Donat.Downloader')
        with contextlib.suppress(OSError):  # Windows notifications: "Donat Downloader" + donut, not the raw ID and no icon
            ico = os.path.join(DATA, 'donat.ico')
            if not os.path.exists(ico):
                donut(256).save(ico, sizes=[(16, 16), (32, 32), (48, 48), (256, 256)])
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r'Software\Classes\AppUserModelId\Donat.Downloader') as k:
                winreg.SetValueEx(k, 'DisplayName', 0, winreg.REG_SZ, APP)
                winreg.SetValueEx(k, 'IconUri', 0, winreg.REG_SZ, ico)
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
        self.root = root = tk.Tk()
        root.attributes('-alpha', 0)  # invisible until built, themed and painted (show): no white flash, no half-drawn frames
        no_full_redraw(root)
        tray = '--tray' in sys.argv  # started with Windows: straight to the tray
        if tray:
            root.withdraw()
        root.report_callback_exception = self.crash
        self.scale = root.winfo_fpixels('1i') / 96
        self.q, self.imgs, self.tasks, self.pop, self.hinted, self.crashed = queue.Queue(), {}, {}, None, tray, False
        self.hist_rows, self.own_copy, self.loaded, self.url_job, self.p_info = 0, '', None, None, None
        self.ctxw, self.icons = None, {}  # open context menu, menu icons
        self.p_count, self.p_file = 0, None  # link box: playlist/channel items (0 = single video); probe() of a file
        self.link_headers = {}  # url -> Cookie/Referer/User-Agent the extension sent along (files and plain pages)
        self.link_titles = {}  # url -> title of the browser tab it came from (names CDN files with gibberish names)
        self.p_tor = self.p_gal = None  # link box: a torrent's (data, files, choices) / an image gallery's (site, count)
        self.sched_due, self.was_pending, self.grabw = None, False, None  # queue start time; "all done" edge; grabber
        self.upd_job, self.upd_ready, self.upd_base = None, False, ''  # yt-dlp update: running job, restart pending
        self.cfg = {**DEFAULTS, **load('settings.json', {})}
        LANG = self.cfg['lang'] if self.cfg['lang'] in LANGS else 'English'
        self.v = tkvars(self.cfg)
        self.history = load('history.json', [])
        self.pool = ThreadPoolExecutor(int(self.cfg['parallel']))
        self.logo, self.icon_img = ImageTk.PhotoImage(donut(self.px(34))), ImageTk.PhotoImage(donut(64))
        root.iconphoto(True, self.icon_img)  # -default: only the class icon (dialogs, cards)...
        root.iconphoto(False, self.icon_img)  # ...the taskbar reads this window's own icon (WM_SETICON): else Tk's feather
        root.title(APP)
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        w, h = min(self.px(1120), sw - self.px(40)), min(self.px(700), sh - self.px(90))  # fits 150% laptops too
        root.geometry(f'{w}x{h}+{(sw - w) // 2}+{max(0, (sh - h) // 2 - self.px(20))}')
        root.minsize(min(self.px(900), w), min(self.px(560), h))
        root.protocol('WM_DELETE_WINDOW', self.hide)
        root.bind_class('TEntry', '<Button-3>', self.entry_menu)
        self.autostart = tk.BooleanVar(value=autostart() and autostart(True))  # re-point at this exe if it moved
        self.autostart.trace_add('write', lambda *_: autostart(self.autostart.get()))
        self.build()
        self.apply_theme()
        for var in self.v.values():
            var.trace_add('write', self.save_settings)
        self.v['theme'].trace_add('write', self.apply_theme)
        self.v['lang'].trace_add('write', self.lang_changed)
        self.url.trace_add('write', self.url_changed)

        self.icon = pystray.Icon('donat', donut(64), APP, pystray.Menu(
            pystray.MenuItem(T('Buka Donat Downloader'), lambda: self.ui(self.show), default=True),
            pystray.MenuItem(T('Pantau clipboard'), lambda: self.ui(lambda: self.v['clip'].set(not self.v['clip'].get())),
                             checked=lambda _: self.cfg['clip']),
            pystray.MenuItem(T('Keluar'), lambda: self.ui(self.quit))))
        handlers = self.icon._message_handlers  # ponytail: pystray 0.19 internals; re-check on a pystray upgrade
        key = next(k for k, f in handlers.items() if f == self.icon._on_notify)
        on_notify = handlers[key]
        handlers[key] = lambda w, l: (self.ui(self.show) if l == 0x405 else None, on_notify(w, l))[1]  # NIN_BALLOONUSERCLICK
        threading.Thread(target=self.icon.run, daemon=True).start()
        threading.Thread(target=self.listen, args=(lock,), daemon=True).start()
        # site patterns are only needed when a non-YouTube link is copied: compile them after the window has settled
        root.after(1500, lambda: threading.Thread(target=warm_sites, daemon=True).start())
        self.check_update(startup=True)
        self.clip_seq = ctypes.windll.user32.GetClipboardSequenceNumber()  # no popup for what was copied before launch
        self.saved_q = load('queue.json', [])
        for s in self.saved_q:  # last session's unfinished downloads (oldest first: the newest row ends up on top)
            self.enqueue(s['url'], s['o'], saved=s)
        self.pump()
        self.poll_clip()
        if not tray:
            self.show()

    # ---------- plumbing ----------
    def px(self, n): return round(n * self.scale)
    def ui(self, fn, *a, **kw): self.q.put((fn, a, kw))  # worker/tray threads -> Tk thread
    def opts(self): return {k: v.get() for k, v in self.v.items()}

    def pump(self):  # 50 ms while downloads run, 250 ms when idle (fewer wake-ups for a tray app)
        busy = not self.q.empty() or any(not t.end for t in self.tasks.values())
        self.root.after(50 if busy else 250, self.pump)
        while not self.q.empty():
            fn, a, kw = self.q.get_nowait()
            fn(*a, **kw)
        self.save_queue()
        self.sched_tick()

    def sched_tick(self):
        """The queue's start time, and the after-everything action once no download is left to finish."""
        if self.sched_due and datetime.now() >= self.sched_due:
            self.sched_on.set(False)
            self.sched_toggle()
        pending = any(not t.end for t in self.tasks.values())
        if self.was_pending and not pending and self.after_done.get() != AFTER[0]:
            self.power_countdown(self.after_done.get())
        self.was_pending = pending

    def sched_toggle(self):
        """On: downloads added from now on wait for the time (today, or tomorrow if it has passed). Off (or the time
        came): every waiting one starts."""
        if self.sched_on.get():
            m = re.fullmatch(r'\s*(\d{1,2})[:.](\d{2})\s*', self.v['sched_at'].get())
            if not m or int(m[1]) > 23 or int(m[2]) > 59:
                self.sched_on.set(False)
                return messagebox.showwarning(APP, T('Jam tidak dikenali: {}\nContoh: 01:00 atau 23:30', self.v['sched_at'].get()))
            self.v['sched_at'].set(f'{int(m[1]):02d}:{m[2]}')
            now = datetime.now()
            due = now.replace(hour=int(m[1]), minute=int(m[2]), second=0, microsecond=0)
            self.sched_due = due if due > now else due + timedelta(days=1)
            self.sched_note.configure(text=T('unduhan baru menunggu sampai {}', self.sched_due.strftime('%H:%M')))
            return
        self.sched_due = None
        self.sched_note.configure(text='')
        waiting = [t for t in self.tasks.values() if t.sched and not t.end]
        for t in waiting:
            t.sched = t.pause = False
            self.row(t, status=T('Menunggu'))
            self.pool.submit(self.run, t)
        if waiting:
            self.notify(T('Antrean terjadwal dimulai ({} unduhan)', len(waiting)))

    def power_countdown(self, action, secs=60):
        """Everything is done: sleep/shut down after a visible countdown that can be cancelled. Once only: the
        choice resets, so the next batch never powers the PC off unasked."""
        self.after_done.set(AFTER[0])
        w = tk.Toplevel(self.root)
        w.attributes('-alpha', 0)  # (appear: shown once built)
        w.title(APP)
        w.attributes('-topmost', True)
        w.resizable(False, False)
        f = ttk.Frame(w, padding=self.px(18))
        f.pack(fill='both', expand=True)
        ttk.Label(f, text=T('Semua unduhan selesai'), style='Head.TLabel').pack(anchor='w')
        msg = ttk.Label(f, wraplength=self.px(340))
        msg.pack(anchor='w', pady=(self.px(6), self.px(14)))
        btns = ttk.Frame(f)
        btns.pack(fill='x')
        left, job = [secs], [None]

        def tick():
            if left[0] <= 0:
                w.destroy()
                return power(action)
            msg.configure(text=T('PC akan {} dalam {} detik.', T('tidur' if action == AFTER[1] else 'dimatikan'), left[0]))
            left[0] -= 1
            job[0] = w.after(1000, tick)

        def cancel():
            w.after_cancel(job[0])
            w.destroy()
        ttk.Button(btns, text=T('Batalkan'), style='Accent.TButton', command=cancel).pack(side='left', fill='x', expand=True)
        ttk.Button(btns, text=T('Sekarang'), command=lambda: (left.__setitem__(0, 0), w.after_cancel(job[0]), tick())).pack(
            side='left', fill='x', expand=True, padx=(self.px(8), 0))
        w.protocol('WM_DELETE_WINDOW', cancel)
        self.titlebar(w)
        tick()
        self.show()
        w.lift()
        appear(w)

    def save_queue(self):
        """Unfinished downloads -> queue.json whenever that list changes, so a quit, crash or shutdown loses nothing:
        the next start lists them again and continues those that were running (part files resume)."""
        q = [{'url': t.url, 'o': t.o, 'stem': t.stem, 'started': t.started, 'version': t.version, 'run': not t.pause,
              'title': self.dl.item(t.iid, 'text').strip()} for t in self.tasks.values() if not t.end]
        if q != self.saved_q:
            save('queue.json', q)
            self.saved_q = q

    def crash(self, *exc):  # UI-thread errors: log instead of failing silently
        log(''.join(traceback.format_exception(*exc)))
        if not self.crashed:
            self.crashed = True
            self.notify(T('Terjadi error tak terduga. Detail: {}', os.path.join(DATA, 'error.log')))

    def listen(self, lock):
        """PORT: a second launch connects and hangs up (-> show this window); the browser extension posts JSON here.
        Only the extension's own Origin is served: a web page can't make the browser hand Donat links."""
        app = self

        class Handler(BaseHTTPRequestHandler):
            timeout = 10  # a connection that never sends doesn't hold its thread forever

            def handle_one_request(self):
                self.raw_requestline = self.rfile.readline(65537)
                self.close_connection = True  # one request per connection (a kept-alive one would close "empty")
                if not self.raw_requestline:
                    return app.ui(app.show)
                if not self.parse_request():
                    return
                self.close_connection = True
                try:  # read before answering, even a refusal: closing on unread bytes resets the connection
                    body = self.rfile.read(max(0, min(int(self.headers.get('Content-Length') or 0), 1 << 20)))
                except ValueError:
                    return self.reply(400, {'ok': False})
                if self.command != 'POST' or self.headers.get('Origin') != EXT_ORIGIN:
                    return self.reply(403, {'ok': False})
                try:
                    msg = json.loads(body)
                except ValueError:
                    return self.reply(400, {'ok': False})
                self.reply(200, app.from_browser(self.path, msg if isinstance(msg, dict) else {}))

            def reply(self, code, obj):
                body = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        def serve(conn, addr):
            with conn:
                with contextlib.suppress(OSError):
                    Handler(conn, addr, None)
        with contextlib.suppress(OSError):  # closed by restart()
            while True:
                threading.Thread(target=serve, args=lock.accept(), daemon=True).start()

    def from_browser(self, path, msg):
        """A message from the extension (HTTP thread) -> its reply. /add: url + mode 'download' (a download the
        browser started: taken only if Donat can fetch it itself, else the browser keeps it) or 'open' (link box)."""
        url, h = msg.get('url'), msg.get('headers')
        if path == '/ping':
            return {'ok': True}
        headers = {k: v for k, v in (h.items() if isinstance(h, dict) else ())  # only what a download needs
                   if k in ('Cookie', 'Referer', 'User-Agent') and isinstance(v, str) and not re.search(r'[\r\n]', v)}
        if path == '/grab':  # every link of a page (context menu / popup) -> the link grabber
            links = msg.get('links')
            links = [u for u in links[:5000] if isinstance(u, str) and (re.match(r'https?://\S+$', u) or MAGNET.fullmatch(u))] \
                if isinstance(links, list) else []
            if not links:
                return {'ok': False}
            self.ui(self.grab, links, headers, msg.get('page') if isinstance(msg.get('page'), str) else '')
            return {'ok': True}
        if path != '/add' or not isinstance(url, str) or not (re.match(r'https?://\S+$', url) or MAGNET.fullmatch(url)):
            return {'ok': False}
        title = msg.get('title')  # the tab's title: names a file whose own name is gibberish (CDN media)
        title = re.sub(r'[\x00-\x1f]', ' ', title)[:200].strip() if isinstance(title, str) else ''
        if msg.get('mode') == 'download' and not url.startswith('magnet:'):
            try:
                f = probe(url, headers)
            except Exception:
                return {'ok': False}
            if not f:
                return {'ok': False}
            # a .torrent opens in the link box: content or the plain file, which files, seeding
            self.ui(self.open_link if f[1].lower().endswith('.torrent') else self.take_download, url, headers, title)
        else:
            self.ui(self.open_link, url, headers, title)
        return {'ok': True}

    def take_download(self, url, headers, title=''):
        self.enqueue(url, dict(self.opts(), file=True, headers=headers, page_title=title))

    def open_link(self, url, headers, title=''):  # from the extension: like a copied link -> link box + its panel
        self.link_headers[url] = None if is_youtube(url) else headers
        self.link_titles[url] = title
        self.loaded = None  # the same link again (e.g. it failed when copied, without a login): load it anew, now signed in
        self.prefill(url)

    def notify(self, msg):
        with contextlib.suppress(Exception):  # tray may not be up yet; a missed toast is harmless
            self.icon.notify(msg, APP)

    def save_settings(self, *_):
        self.cfg = self.opts()
        save('settings.json', self.cfg)
        self.icon.update_menu()

    def titlebar(self, win):  # dark/light Windows 11 title bar to match the theme
        win.update_idletasks()
        ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.windll.user32.GetParent(win.winfo_id()), 20,
                                                   ctypes.byref(ctypes.c_int(self.dark)), 4)

    def menu(self, e, items):
        """Windows 11-style context menu: rounded borderless popup in the theme's colours, Fluent icons, hover rows.
        items: (icon glyph, label, action or None) or None for a separator; items without an action are hidden."""
        shown = []  # hide what doesn't apply, and the separators that would be left dangling
        for it in items:
            if it is None:
                if shown and shown[-1] is not None:
                    shown.append(None)
            elif it[2]:
                shown.append(it)
        if shown and shown[-1] is None:
            shown.pop()
        if self.ctxw and self.ctxw.winfo_exists():
            self.ctxw.destroy()
        bg, hover, line, fg = self.menu_colors
        self.ctxw = w = tk.Toplevel(self.root, bg=line)
        w.attributes('-alpha', 0)  # (appear: at the pointer, painted -- not a frame at Tk's default spot first)
        w.overrideredirect(True)
        w.attributes('-topmost', True)
        f = tk.Frame(w, bg=bg, padx=self.px(4), pady=self.px(4))
        f.pack(padx=1, pady=1)

        def close(*_):
            if w.winfo_exists():
                w.destroy()
            self.root.unbind_all('<ButtonPress>')
            self.root.unbind('<FocusOut>')
            self.root.unbind_all('<Escape>')

        def click(e):  # any click in the app outside the menu closes it
            if not str(e.widget).startswith(str(w)):
                close()

        def lost_focus(e):  # the app was left (another window clicked): close once focus is really gone
            self.root.after(1, lambda: self.root.focus_get() is None and close())
        for it in shown:
            if it is None:
                tk.Frame(f, bg=line, height=1).pack(fill='x', padx=self.px(6), pady=self.px(4))
                continue
            row = tk.Label(f, text=f'{it[1]}        ', image=self.ico(it[0]), compound='left', anchor='w', bg=bg, fg=fg,
                           font=('Segoe UI', 10), padx=self.px(4))
            row.pack(fill='x')
            row.bind('<Enter>', lambda e, r=row: r.configure(bg=hover))
            row.bind('<Leave>', lambda e, r=row: r.configure(bg=bg))
            row.bind('<ButtonRelease-1>', lambda e, a=it[2]: (close(), a()))
        w.update_idletasks()
        x = min(e.x_root, w.winfo_screenwidth() - w.winfo_reqwidth() - 4)
        y = e.y_root if e.y_root + w.winfo_reqheight() < w.winfo_screenheight() - 40 else e.y_root - w.winfo_reqheight()
        w.geometry(f'+{x}+{y}')
        with contextlib.suppress(Exception):  # Windows 11 rounded corners (DWMWA_WINDOW_CORNER_PREFERENCE = round small)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.windll.user32.GetParent(w.winfo_id()), 33,
                                                       ctypes.byref(ctypes.c_int(3)), 4)
        # no focus_force (window activation cost ~30 ms per open): close on outside click, Esc, or leaving the app
        self.root.bind_all('<ButtonPress>', click)
        self.root.bind_all('<Escape>', close)
        self.root.bind('<FocusOut>', lost_focus)
        appear(w)

    def ico(self, ch):  # Fluent glyph for menus, cached per theme
        key = (ch, self.dark)
        if key not in self.icons:
            im = Image.new('RGBA', (self.px(30), self.px(28)))  # icon + air: gives the roomy Windows 11 row height
            g = glyph(ch, self.px(14), '#e6e6e6' if self.dark else '#1c1c1c')
            im.paste(g, ((im.width - g.width) // 2, (im.height - g.height) // 2), g)
            self.icons[key] = ImageTk.PhotoImage(im)
        return self.icons[key]

    def entry_menu(self, e):  # right-click in any text box
        w = e.widget
        w.focus_set()
        self.menu(e, [('\ue8c6', T('Potong'), lambda: w.event_generate('<<Cut>>')),
                      ('\ue8c8', T('Salin'), lambda: w.event_generate('<<Copy>>')),
                      ('\ue77f', T('Tempel'), lambda: w.event_generate('<<Paste>>')), None,
                      ('\ue8b3', T('Pilih semua'), lambda: w.select_range(0, 'end'))])

    def apply_theme(self, *_):
        theme = self.v['theme'].get()
        self.dark = theme == 'Gelap' or (theme == 'Sistem' and not light_system())
        sv_ttk.set_theme('dark' if self.dark else 'light')
        for name in tkfont.names():  # sv_ttk sizes fonts in pixels, which ignore Windows display scaling; points don't
            f = tkfont.nametofont(name)
            if name.startswith('SunValley') and f.cget('size') < 0:
                f.configure(size=max(8, int(-f.cget('size') * .75 + .5) - 1))  # -1 pt: compact
        s = ttk.Style()
        bg, fg, hover, line, accent = (('#1c1c1c', '#fafafa', '#2d2d2d', '#383838', '#57c8ff') if self.dark else
                                            ('#fafafa', '#1c1c1c', '#ebebeb', '#dcdcdc', '#005fb8'))  # sv_ttk palette
        field, field_hover = ('#262626', '#2f2f2f') if self.dark else ('#ffffff', '#f3f3f3')
        s.layout('TCombobox', [('Flat.field', {'sticky': 'nswe', 'children': [('Combobox.arrow', {'side': 'right', 'sticky': 'ns'}),
            ('Combobox.padding', {'sticky': 'nswe', 'children': [('Combobox.textarea', {'sticky': 'nswe'})]})]})])
        s.configure('TCombobox', bordercolor=line, lightcolor=field, darkcolor=field, padding=(self.px(8), self.px(2), 0, self.px(2)))
        s.map('TCombobox', fieldbackground=[('hover', field_hover), ('', field)],
              lightcolor=[('hover', field_hover), ('', field)], darkcolor=[('hover', field_hover), ('', field)])
        s.layout('TEntry', [('Flat.field', {'sticky': 'nswe', 'children': [('Entry.padding', {'sticky': 'nswe', 'children': [
            ('Entry.textarea', {'sticky': 'nswe'})]})]})])
        s.configure('TEntry', fieldbackground=field, bordercolor=line, lightcolor=field, darkcolor=field, padding=(self.px(8), self.px(4)))
        s.map('TEntry', bordercolor=[('focus', accent), ('', line)], lightcolor=[('focus', accent), ('', field)])
        s.configure('Head.TLabel', font='SunValleyBodyStrongFont')
        # Buttons + scrollbars: flat elements too. sv_ttk's stretched images cost 7-11 ms each on every repaint, which
        # made window resizing crawl (Unduhan page: ~270 ms per step); these draw in ~2 ms.
        btn, btn_hover, btn_down = ('#2d2d2d', '#383838', '#262626') if self.dark else ('#fbfbfb', '#f0f0f0', '#e6e6e6')
        acc_fg, acc_hover, acc_down = ('#000000', '#4cbcf2', '#43a9da') if self.dark else ('#ffffff', '#1a6dc0', '#0b56a0')
        for name in ('TButton', 'Accent.TButton'):
            s.layout(name, [('Flat.field', {'sticky': 'nswe', 'children': [('Button.padding', {'sticky': 'nswe', 'children': [
                ('Button.label', {'sticky': 'nswe'})]})]})])
        for name, base, edge, text, hov, down in (('TButton', btn, line, fg, btn_hover, btn_down),
                                                  ('Accent.TButton', accent, accent, acc_fg, acc_hover, acc_down)):
            s.configure(name, fieldbackground=base, bordercolor=edge, lightcolor=base, darkcolor=base, foreground=text,
                        padding=(self.px(12), self.px(4)), anchor='center')
            states = [('pressed', down), ('active', hov), ('', base)]
            s.map(name, fieldbackground=states, lightcolor=states, darkcolor=states, foreground=[('', text)])
        thumb, thumb_hover = ('#4d4d4d', '#6b6b6b') if self.dark else ('#c4c4c4', '#a6a6a6')
        s.layout('Vertical.TScrollbar', [('DD.trough', {'sticky': 'ns', 'children': [('DD.thumb', {'expand': '1', 'sticky': 'nswe'})]})])
        s.configure('Vertical.TScrollbar', troughcolor=bg, background=thumb, bordercolor=bg, lightcolor=thumb, darkcolor=thumb,
                    arrowsize=self.px(8), gripcount=0)
        s.map('Vertical.TScrollbar', background=[('active', thumb_hover)], lightcolor=[('active', thumb_hover)],
              darkcolor=[('active', thumb_hover)])
        self.sep.configure(bg=line)
        for f in self.plain:
            f.configure(bg=bg)
        # sv_ttk's 9-slice images tile a tiny centre: a full-width nav button repainted in ~300 ms and a big table in
        # ~37 ms (every progress tick). Flat elements for those two keep hover and progress updates instant.
        s.layout('Treeview', [('Flat.field', {'sticky': 'nswe', 'children': [('Treeview.padding', {'sticky': 'nswe', 'children': [
            ('Treeview.treearea', {'sticky': 'nswe'})]})]})])
        s.layout('Treeview.Heading', [('Flat.border', {'sticky': 'nswe', 'children': [('Treeheading.padding', {'sticky': 'nswe', 'children': [
            ('Treeheading.image', {'side': 'right', 'sticky': ''}), ('Treeheading.text', {'sticky': 'we'})]})]})])
        s.layout('Treeview.Item', [('Treeitem.padding', {'sticky': 'nswe', 'children': [  # flat list: no expander gap
            ('Treeitem.image', {'side': 'left', 'sticky': ''}), ('Treeitem.text', {'sticky': 'nswe'})]})])
        s.configure('Treeview.Heading', background=hover, relief='flat', borderwidth=0, padding=(self.px(8), self.px(3)))
        s.map('Treeview.Heading', background=[('active', hover)])
        s.layout('Nav.Toolbutton', [('Flat.border', {'sticky': 'nswe', 'children': [('Toolbutton.padding', {'sticky': 'nswe', 'children': [
            ('Toolbutton.label', {'sticky': 'nswe'})]})]})])
        s.configure('Treeview', rowheight=self.px(THUMB[1] + 4), bordercolor=line, lightcolor=line, darkcolor=line)
        s.configure('Treeview.Item', padding=(self.px(2), 0, 0, 0))  # thumbnails 2 px off the edge, as above/below
        s.configure('Files.Treeview', rowheight=self.px(24))  # checklists (torrent files, link grabber): no thumbnails
        s.configure('Nav.Toolbutton', anchor='w', padding=(self.px(12), self.px(8)), font=('Segoe UI Variable Text', 10),
                    background=bg, borderwidth=0, relief='flat')
        s.map('Nav.Toolbutton', background=[('selected', hover), ('active', hover)], foreground=[('selected', accent)])
        s.configure('Sub.TLabel', foreground='#a0a0a0' if self.dark else '#5c5c5c')
        self.menu_colors = ('#2c2c2c', '#3a3a3a', '#454545', '#f2f2f2') if self.dark else ('#f9f9f9', '#e9e9e9', '#e0e0e0', '#1c1c1c')
        self.nav_imgs = []
        for b, ch in self.nav:
            normal, selected = (ImageTk.PhotoImage(glyph(ch, self.px(16), c)) for c in (fg, accent))
            b.configure(image=(normal, 'selected', selected))
            self.nav_imgs += [normal, selected]
        self.titlebar(self.root)

    def photo(self, path, w=THUMB[0], h=THUMB[1]):
        key = (path, w, h)
        if key not in self.imgs:
            try:
                im = Image.open(path)
                im.draft('RGB', (self.px(w) * 2, self.px(h) * 2))  # JPEG decodes straight at reduced size
                self.imgs[key] = ImageTk.PhotoImage(ImageOps.fit(im.convert('RGB'), (self.px(w), self.px(h))))
            except (OSError, AttributeError, ValueError):  # missing/corrupt thumbnail -> no image
                return ''
        return self.imgs[key]

    def show(self):
        self.root.deiconify()
        if self.root.attributes('-alpha') < 1:  # first show: every page and settings tab is laid out and painted once
            page, tab = self.page.get(), self.set_tab  # while still invisible (no first-visit lag), then it appears whole
            self.show_page('Pengaturan')  # (each switch lays out and paints what it shows)
            for name in self.set_tabs:
                self.settings_tab(name)
            for name in self.pages:
                self.show_page(name)
            self.settings_tab(tab)
            self.show_page(page)
            self.titlebar(self.root)  # (dark title bar before the first visible frame)
            appear(self.root)
        # called from the tray, a second launch or the browser extension: Windows won't hand the focus to a background
        # app (lift alone only flashes the taskbar), but a brief topmost still puts the window in front of the browser
        self.root.attributes('-topmost', True)
        self.root.lift()
        self.root.focus_force()
        self.root.after(300, lambda: self.root.attributes('-topmost', False))

    def hide(self):
        self.root.withdraw()
        if not self.hinted:
            self.hinted = True
            self.notify(T('Tetap berjalan di tray. Salin link YouTube untuk mengunduh.'))

    def quit(self):
        active = [t for t in self.tasks.values() if not t.end and not t.pause]
        if active and not messagebox.askyesno(APP, T('{} unduhan masih berjalan. Jeda dan keluar?\n'
                                                     'Unduhan dilanjutkan otomatis saat aplikasi dibuka lagi.', len(active))):
            return False
        self.save_queue()  # (as running: they continue next time)
        for t in active:  # paused, not cancelled: their part files stay for that
            t.pause = True
        # PORT shut at once: while the process winds down (pausing downloads) the extension must already be refused,
        # so the browser keeps its downloads instead of handing them to an app that is leaving (also frees it for restart)
        self.lock.close()
        self.icon.stop()
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.root.destroy()
        return True

    def lang_changed(self, *_):  # the whole UI is built in one language: restart to switch
        self.save_settings()  # (may run before the save trace: the new process must read the new language)
        self.root.after_idle(lambda: messagebox.askyesno(  # after this variable's other traces: they touch widgets
            APP, 'Mulai ulang aplikasi sekarang untuk mengganti bahasa?\nRestart the app now to change the language?')
            and self.restart())

    def restart(self):
        if self.quit():  # (quit frees the single-instance port for the new process)
            # PyInstaller >= 6.9: without this the new exe counts as a sub-process of this one and shares its unpacked
            # _MEI folder, which this process deletes as it exits -> "Can't find a usable tk.tcl" in the new one
            subprocess.Popen([sys.executable] if getattr(sys, 'frozen', False) else [sys.executable, os.path.abspath(__file__)],
                             env={**os.environ, 'PYINSTALLER_RESET_ENVIRONMENT': '1'})

    # ---------- layout ----------
    def build(self):
        root = self.root
        # the big containers that stretch with the window are plain tk frames (a colour fill): a ttk frame repaints
        # through a window-sized bitmap, ~3 ms each per resize step (5 of them made drag-resizing ~20 fps)
        self.plain = []

        def plain(parent, **kw):
            f = tk.Frame(parent, **kw)
            self.plain.append(f)
            return f
        self.plain_frame = plain
        side = plain(root, padx=self.px(10), pady=self.px(14))
        side.pack(side='left', fill='y')
        self.sep = tk.Frame(root, width=1)  # a plain 1 px line: ttk.Separator's image cost ~7 ms per repaint (resizing)
        self.sep.pack(side='left', fill='y')
        main = plain(root)
        main.pack(side='left', fill='both', expand=True)
        main.rowconfigure(0, weight=1)
        main.columnconfigure(0, weight=1)

        brand = ttk.Frame(side)
        brand.pack(anchor='w', padx=self.px(6), pady=(0, self.px(14)))
        ttk.Label(brand, image=self.logo).pack(side='left', padx=(0, self.px(8)))
        names = ttk.Frame(brand)  # one column: the credit starts exactly where "Downloader" does
        names.pack(side='left')
        ttk.Label(names, text='Donat\nDownloader', font=('Segoe UI Variable Display Semibold', 11)).pack(anchor='w')
        ttk.Label(names, text='By : Dani Abdani', style='Sub.TLabel', font=('Segoe UI', 8)).pack(anchor='w')
        self.page, self.pages, self.nav = tk.StringVar(value='Dashboard'), {}, []
        for name, icon in NAV:
            b = ttk.Radiobutton(side, text=f'   {T(name)}', value=name, variable=self.page, style='Nav.Toolbutton',
                                compound='left', takefocus=False, command=self.show_page)
            b.pack(fill='x', pady=1)
            self.nav.append((b, icon))
            self.pages[name] = plain(main, padx=self.px(16), pady=self.px(12))
        ttk.Checkbutton(side, text=T('Pantau clipboard'), variable=self.v['clip'], style='Switch.TCheckbutton').pack(side='bottom', anchor='w')

        # Dashboard = history
        p = self.pages['Dashboard']
        top = ttk.Frame(p)
        top.pack(fill='x')
        ttk.Label(top, text='Dashboard', font=H1).pack(side='left')
        self.search = tk.StringVar()
        self.search.trace_add('write', self.filter_history)
        ttk.Entry(top, textvariable=self.search, width=30).pack(side='right')
        ttk.Label(top, text=T('Cari')).pack(side='right', padx=self.px(8))
        self.cats = ('Semua', *CATS, 'Lainnya')
        self.catbox = ttk.Combobox(top, values=[T(c) for c in self.cats], state='readonly', width=11)
        self.catbox.current(0)
        self.catbox.bind('<<ComboboxSelected>>', self.filter_history)
        self.catbox.pack(side='right', padx=(0, self.px(12)))
        self.catbox.event_generate('<<ThemeChanged>>')
        self.stats = ttk.Label(p, style='Sub.TLabel')
        self.stats.pack(anchor='w', pady=(0, self.px(6)))
        self.hist = self.tree(p, 320, (('channel', 'Channel', 130), ('dur', 'Durasi', 64), ('fmt', 'Format', 104),
                                       ('size', 'Ukuran', 76), ('date', 'Tanggal', 118)))
        self.hist.configure(yscrollcommand=self.visible_thumbs)
        def context(e):
            row = self.hist.identify_row(e.y)
            if not row:
                return
            if row not in self.hist.selection():
                self.hist.selection_set(row)
            exists = any(os.path.exists(h['path']) for h in self.h_sel())
            self.menu(e, [('\ue8e5', T('Buka file'), self.h_open if exists else None),
                          ('\ue838', T('Tampilkan di folder'), self.h_reveal),
                          ('\ue8c8', T('Salin link'), self.h_copy),
                          ('\ue896', T('Unduh lagi (pilih format)…'), lambda: self.prefill(self.h_sel()[0]['url'])), None,
                          ('\ue711', T('Hapus dari riwayat'), self.h_delete),
                          ('\ue74d', T('Hapus file asli…'), self.h_delete_files if exists else None)])
        self.hist.bind('<Button-3>', context)
        self.hist.bind('<Double-1>', lambda e: self.h_open())
        self.hist.bind('<Delete>', lambda e: self.h_delete())
        self.refresh_history()

        # Unduhan = link box (+ its format panel) + queue
        p = self.pages['Unduhan']
        ttk.Label(p, text=T('Unduhan'), font=H1).pack(anchor='w')
        ttk.Label(p, text=T('Tempel link video/musik (YouTube, TikTok, Instagram, X, …) atau link file apa pun (zip, exe, pdf, …)'),
                  style='Sub.TLabel').pack(anchor='w')
        self.url_row = row = ttk.Frame(p)
        row.pack(fill='x', pady=self.px(8))
        self.url = tk.StringVar()
        self.entry = ttk.Entry(row, textvariable=self.url, font=('Segoe UI', 10))
        self.entry.pack(side='left', fill='x', expand=True)
        self.entry.bind('<Return>', lambda e: self.submit())
        ttk.Button(row, text=T('Unduh'), style='Accent.TButton', width=10, command=self.submit).pack(side='left', padx=(self.px(8), 0))
        ttk.Button(row, text=T('Banyak link…'), command=lambda: self.grab()).pack(side='left', padx=(self.px(8), 0))
        self.panel = ttk.Frame(p)  # shown while a link is in the box
        self.p_thumb = ttk.Label(self.panel)
        self.p_thumb.grid(row=0, column=0, sticky='nw', padx=(0, self.px(12)))
        head = ttk.Frame(self.panel)
        head.grid(row=0, column=1, sticky='nw')
        self.p_title = ttk.Label(head, style='Head.TLabel', wraplength=self.px(640))
        self.p_title.pack(anchor='w')
        self.p_sub = ttk.Label(head, style='Sub.TLabel')
        self.p_sub.pack(anchor='w')
        self.panel.columnconfigure(1, weight=1)  # spare width goes right of the title, not to the thumbnail column
        self.p_form = ttk.Frame(self.panel)
        self.p_form.grid(row=1, column=0, columnspan=2, sticky='w', pady=(self.px(6), 0))
        self.p_cut = ttk.Frame(self.panel)  # optional clip range (single videos only)
        self.p_cut.grid(row=2, column=0, columnspan=2, sticky='w', pady=(self.px(4), 0))
        self.cut_from, self.cut_to = tk.StringVar(), tk.StringVar()
        ttk.Label(self.p_cut, text=T('Potong (opsional)')).pack(side='left', padx=(0, self.px(10)))
        ttk.Label(self.p_cut, text=T('dari')).pack(side='left')
        ttk.Entry(self.p_cut, textvariable=self.cut_from, width=9).pack(side='left', padx=self.px(6))
        ttk.Label(self.p_cut, text=T('sampai')).pack(side='left')
        ttk.Entry(self.p_cut, textvariable=self.cut_to, width=9).pack(side='left', padx=self.px(6))
        ttk.Label(self.p_cut, text=T('contoh 1:30 — kosongkan untuk video penuh'), style='Sub.TLabel').pack(side='left')
        self.p_extra = ttk.Frame(self.panel)  # torrent choices / install offer (built per link)
        self.p_extra.grid(row=3, column=0, columnspan=2, sticky='we', pady=(self.px(6), 0))
        acts = ttk.Frame(p)
        acts.pack(side='bottom', fill='x', pady=(self.px(8), 0))
        sched = ttk.Frame(p)  # queue start time + what to do once everything is done
        sched.pack(side='bottom', fill='x', pady=(self.px(8), 0))
        self.sched_on, self.after_done = tk.BooleanVar(value=False), tk.StringVar(value=AFTER[0])  # (per session only)
        ttk.Checkbutton(sched, text=T('Mulai antrean pada jam'), variable=self.sched_on, command=self.sched_toggle).pack(side='left')
        ttk.Entry(sched, textvariable=self.v['sched_at'], width=6).pack(side='left', padx=self.px(6))
        self.sched_note = ttk.Label(sched, style='Sub.TLabel')
        self.sched_note.pack(side='left')
        box = ttk.Combobox(sched, values=[T(a) for a in AFTER], state='readonly', width=16)
        box.current(0)
        box.bind('<<ComboboxSelected>>', lambda e: self.after_done.set(AFTER[box.current()]))
        self.after_done.trace_add('write', lambda *_: box.current(AFTER.index(self.after_done.get())))
        box.pack(side='right')
        box.event_generate('<<ThemeChanged>>')  # (sv_ttk sets a combobox's font only on theme change)
        ttk.Label(sched, text=T('Setelah semua selesai')).pack(side='right', padx=self.px(8))
        ttk.Button(acts, text=T('Jeda'), command=self.pause_sel).pack(side='left')
        ttk.Button(acts, text=T('Lanjutkan'), command=self.resume_sel).pack(side='left', padx=(self.px(8), 0))
        ttk.Button(acts, text=T('Batalkan'), command=self.cancel_sel).pack(side='left', padx=(self.px(8), 0))
        ttk.Button(acts, text=T('Bersihkan yang selesai'), command=self.clear_done).pack(side='left', padx=self.px(8))
        ttk.Label(acts, text=T('atau seret link ke jendela ini'), style='Sub.TLabel').pack(side='left')
        ttk.Button(acts, text=T('Buka folder'), command=lambda: os.startfile(self.mkfolder())).pack(side='right')
        self.dl = self.tree(p, 300, (('status', 'Status', 140), ('prog', 'Progres', 70), ('speed', 'Kecepatan', 96),
                                     ('eta', 'Sisa', 64), ('size', 'Ukuran', 84)))
        self.dl.bind('<Double-1>', lambda e: self.open_task(self.dl.focus()))
        self.dl.bind('<Button-3>', self.dl_menu)
        self.dl.bind('<Delete>', lambda e: self.dl_remove())

        # Pengaturan: one tab per section (a row of buttons, the open one in accent): nothing to scroll
        p = self.pages['Pengaturan']
        root.bind_class('TCombobox', '<MouseWheel>', lambda e: 'break')  # the wheel never flips a dropdown's value
        ttk.Label(p, text=T('Pengaturan'), font=H1).pack(anchor='w')
        bar = ttk.Frame(p)
        bar.pack(anchor='w', pady=(self.px(10), self.px(18)))
        body = plain(p)  # the tabs share one grid cell: the new one is raised over the old (no empty frame)
        body.pack(fill='both', expand=True)
        body.columnconfigure(0, weight=1)
        self.set_tabs = {}

        def section(title):  # its tab button + its frame (only the open tab's frame is mapped)
            b = ttk.Button(bar, text=T(title), command=lambda: self.settings_tab(title))
            b.pack(side='left', padx=(0, self.px(6)))
            f = ttk.Frame(body, padding=(0, 0, self.px(12), 0))
            self.set_tabs[title] = (b, f)
            return f
        f1 = section('Format default')
        self.form(f1, self.v, FORMAT_ROWS, cols=2, pady=5)
        f2 = section('Umum')
        self.form(f2, self.v, (('Koneksi paralel', 'conn', ('1', '2', '4', '8', '12', '16')),
                               ('Unduhan bersamaan*', 'parallel', ('1', '2', '3', '4', '6')),
                               ('Login YouTube', 'cookies', BROWSERS), ('Tema', 'theme', ('Sistem', 'Terang', 'Gelap')),
                               ('Batas kecepatan', 'rate', tuple(RATES)), ('Bahasa', 'lang', LANGS)), cols=2, pady=5)
        self.v['cookies'].trace_add('write', self.pick_cookies)
        ttk.Label(f2, text=T('Folder unduhan')).grid(row=3, column=0, sticky='w', pady=self.px(5))
        row = ttk.Frame(f2)
        row.grid(row=3, column=1, columnspan=3, sticky='w', pady=self.px(5))
        ttk.Entry(row, textvariable=self.v['folder'], width=48).pack(side='left')
        ttk.Button(row, text=T('Pilih…'), command=lambda: self.v['folder'].set(
            filedialog.askdirectory(initialdir=self.mkfolder()) or self.v['folder'].get())).pack(side='left', padx=self.px(8))
        ttk.Checkbutton(f2, text=T('Jalankan saat Windows mulai (langsung ke tray)'), variable=self.autostart).grid(
            row=4, column=0, columnspan=4, sticky='w', pady=self.px(5))
        ttk.Label(f2, text=T('* berlaku setelah aplikasi dibuka ulang'), style='Sub.TLabel').grid(row=5, column=0, columnspan=4, sticky='w')
        f3 = section('Pembaruan')
        ttk.Checkbutton(f3, text=T('Perbarui yt-dlp (mesin unduh YouTube) otomatis saat aplikasi dibuka'),
                        variable=self.v['autoupdate']).pack(anchor='w', pady=self.px(5))
        row = ttk.Frame(f3)
        row.pack(fill='x', pady=(self.px(6), 0))
        self.upd = ttk.Label(row, style='Sub.TLabel', text=T('Memeriksa komponen…'), wraplength=self.px(640))  # long errors wrap
        self.upd.pack(side='left')
        self.upd_btn = ttk.Button(row, text=T('Periksa sekarang'), width=22, command=self.update_button)
        self.upd_btn.pack(side='right')
        self.upd_bar = ttk.Progressbar(row, length=self.px(160), maximum=1.0)  # packed only while working
        f4 = section('Ekstensi browser')
        row = ttk.Frame(f4)
        row.pack(fill='x')
        ttk.Label(row, text=T('Helium/Edge/Chrome: buka chrome://extensions (Edge: edge://extensions), nyalakan Developer '
                              'mode, klik "Load unpacked", lalu pilih folder ekstensi.'),
                  style='Sub.TLabel', wraplength=self.px(500)).pack(side='left')
        ttk.Button(row, text=T('Buka folder ekstensi'), width=22,
                   command=lambda: os.startfile(extension_dir())).pack(side='right')
        f5 = section('Berkas')
        ttk.Checkbutton(f5, text=T('Pisahkan unduhan ke subfolder per jenis (Video, Musik, Dokumen, Program, Arsip, …)'),
                        variable=self.v['sort']).pack(anchor='w', pady=self.px(5))
        ttk.Checkbutton(f5, text=T('Ekstrak arsip otomatis setelah selesai (.zip, .tar.gz; .7z/.rar jika 7-Zip terpasang)'),
                        variable=self.v['extract']).pack(anchor='w', pady=self.px(5))
        f6 = section('Torrent')
        row = ttk.Frame(f6)
        row.pack(fill='x')
        self.tor_note = ttk.Label(row, style='Sub.TLabel', wraplength=self.px(500))
        self.tor_note.pack(side='left')
        self.tor_btn = ttk.Button(row, width=22, command=self.torrent_addon)
        self.tor_btn.pack(side='right')
        self.tor_bar = ttk.Progressbar(row, length=self.px(160), maximum=1.0)  # packed only while installing
        f7 = ttk.Frame(f6)
        f7.pack(fill='x', pady=(self.px(6), 0))
        self.form(f7, self.v, (('Link .torrent', 'torrent', TORRENT_MODES), ('Seeding setelah selesai', 'seed', tuple(SEEDS))),
                  cols=1, width=30, pady=5)  # (one per line: the long choice stays readable in a small window)
        self.torrent_state()
        for f in (f1, f2):  # same label columns -> both sections' fields line up
            f.columnconfigure(0, minsize=self.px(150))
            f.columnconfigure(2, minsize=self.px(185))
        for f in (f1, f2, f7):  # a small window narrows the dropdowns a bit; a big one leaves the room on the right
            f.columnconfigure((1, 3), weight=1)
            f.columnconfigure(4, weight=1000)
        self.settings_tab('Format default')
        self.show_page('Dashboard')
        try:  # drop a link (dragged from the browser) anywhere on the window: OLE hands drops over child
            from tkinterdnd2 import TkinterDnD, DND_TEXT  # widgets to their nearest registered parent
            TkinterDnD._require(root)
            for w in (side, main):  # (tk.Tk itself lacks tkinterdnd2's methods; these two frames cover the window)
                w.drop_target_register(DND_TEXT)
                w.dnd_bind('<<Drop>>', self.dropped)
        except Exception:  # optional nicety: the app works without it
            log('drag & drop unavailable\n' + traceback.format_exc())

    def dropped(self, e):
        m = URL.search(e.data or '')
        if m:
            self.prefill(m.group())
        return e.action

    def settings_tab(self, name):
        self.set_tab = name
        new = self.set_tabs[name][1]
        new.grid(row=0, column=0, sticky='new')  # (as show_page: the new tab painted on top before the old one goes)
        new.tkraise()
        for n, (b, f) in self.set_tabs.items():
            b.configure(style='Accent.TButton' if n == name else 'TButton')
        new.update_idletasks()
        for n, (b, f) in self.set_tabs.items():
            if f is not new:
                f.grid_remove()

    def show_page(self, name=None):
        """Map only the visible page: sv_ttk draws alpha-blended images, so every mapped widget costs paint time."""
        self.page.set(name or self.page.get())
        new = self.pages[self.page.get()]
        new.grid(row=0, column=0, sticky='nsew')  # the new page first, on top and painted, then the old one goes:
        new.tkraise()  # hiding first showed an empty page for a frame (a visible flicker on every switch)
        new.update_idletasks()
        for p in self.pages.values():
            if p is not new:
                p.grid_remove()

    def tree(self, parent, title_w, cols):
        f = self.plain_frame(parent)
        f.pack(fill='both', expand=True)
        t = ttk.Treeview(f, columns=[c[0] for c in cols])
        t.heading('#0', text=T('Judul'), anchor='w')
        # every column stretchable: Tk only lets a separator move if a stretchable neighbour can give/take the width
        t.column('#0', width=self.px(title_w), minwidth=self.px(120))
        for key, text, w in cols:
            t.heading(key, text=T(text), anchor='w')
            t.column(key, width=self.px(w), minwidth=self.px(40))
        t.sb = sb = ttk.Scrollbar(f, command=t.yview)
        t.configure(yscrollcommand=sb.set)
        t.pack(side='left', fill='both', expand=True)
        sb.pack(side='right', fill='y')
        return t

    def form(self, parent, v, rows, cols=1, width=24, pady=2):
        """Label + readonly combobox pairs, `cols` per line, then the checkboxes. Only fields that apply are shown:
        Audio hides resolution/container/codec/subtitles, Video hides the audio ones, bitrate only for mp3.
        `rows` may be a list changed later (e.g. real resolutions); returns the redraw function."""
        made, traces = [], []

        def shown(key):
            audio = 'kind' in v and v['kind'].get() == 'Audio'  # (forms without a Mode field: torrent choices)
            return not (key in VIDEO_ONLY and audio or key in AUDIO_ONLY and not audio or key == 'abr' and v['afmt'].get() != 'mp3')

        def draw(*_):
            while made:
                made.pop().destroy()
            while traces:
                var, tid = traces.pop()
                var.trace_remove('write', tid)
            combos = [r for r in rows if r[2] and shown(r[1])]
            checks = [r for r in rows if not r[2] and shown(r[1])]
            for i, (label, key, values) in enumerate(combos):
                r, c = divmod(i, cols)
                made.append(ttk.Label(parent, text=T(label)))
                made[-1].grid(row=r, column=c * 2, sticky='w', pady=self.px(pady), padx=(self.px(20) if c else 0, self.px(10)))
                box = ttk.Combobox(parent, values=[T(x) for x in values], state='readonly', width=width)
                box.set(T(v[key].get()))  # shows the translation; the variable keeps the stored (Indonesian) value
                box.bind('<<ComboboxSelected>>', lambda e, b=box, k=key, vals=values: v[k].set(vals[b.current()]))
                traces.append((v[key], v[key].trace_add('write', lambda *_, b=box, k=key: b.winfo_exists() and b.set(T(v[k].get())))))
                made.append(box)
                box.grid(row=r, column=c * 2 + 1, sticky='w')
                box.event_generate('<<ThemeChanged>>')  # sv_ttk sets the combobox font only on theme change
            first = -(-len(combos) // cols)
            for i, (label, key, _) in enumerate(checks):
                r, c = divmod(i, cols)
                made.append(ttk.Checkbutton(parent, text=T(label), variable=v[key]))
                made[-1].grid(row=first + r, column=c * 2, columnspan=2, sticky='w', pady=self.px(pady))
        draw()
        if any(r[1] in VIDEO_ONLY | AUDIO_ONLY for r in rows):
            v['kind'].trace_add('write', draw)
            v['afmt'].trace_add('write', draw)
        return draw

    def pick_cookies(self, *_):
        if self.v['cookies'].get() == COOKIES_TXT:
            self.v['cookies'].set(filedialog.askopenfilename(title=T('Pilih cookies.txt (format Netscape)'),
                                                             filetypes=[('cookies.txt', '*.txt')]) or 'Otomatis')

    def mkfolder(self):
        path = folder(self.opts())
        os.makedirs(path, exist_ok=True)
        return path

    def update_button(self):  # one button: check / cancel the running check / restart to apply a downloaded update
        if self.upd_job:
            self.upd_job.cancel = True
            self.upd_idle(T('Pemeriksaan dibatalkan'))
        elif self.upd_ready:
            self.restart()
        else:
            self.check_update()

    def upd_idle(self, note=''):
        self.upd_job = None
        self.upd_bar.stop()
        self.upd_bar.pack_forget()
        self.upd_btn.configure(text=T('Mulai ulang untuk menerapkan' if self.upd_ready else 'Periksa sekarang'))
        self.upd.configure(text=self.upd_base + (f'  —  {note}' if note else '') if self.upd_base else note)

    def upd_step(self, job, stage, frac=None):  # UI thread; reports from a cancelled job are ignored
        if job is not self.upd_job:
            return
        if stage == 'download':
            self.upd_bar.stop()
            self.upd_bar.configure(mode='determinate', value=frac)
            self.upd.configure(text=T('Mengunduh pembaruan… {}', f'{frac:.0%}'))
        else:
            self.upd_bar.configure(mode='indeterminate')
            self.upd_bar.start(12)
            self.upd.configure(text=T('Memeriksa pembaruan…' if stage == 'check' else 'Menerapkan pembaruan…'))

    def check_update(self, startup=False):
        """yt-dlp update check (startup: only if auto-update is on; button: always), cancellable, with progress.
        Failures keep the working version. ffmpeg and QuickJS are inside the exe and change only with a new build."""
        check = not startup or self.cfg['autoupdate']
        job = SimpleNamespace(cancel=False)
        if check:
            self.upd_job = job
            self.upd_btn.configure(text=T('Batalkan'))
            self.upd_bar.pack(side='right', padx=self.px(10))
            self.upd_step(job, 'check')

        def work():
            msg, new = '', None
            if check:
                try:
                    new = update_ytdlp(lambda stage, frac=None: self.ui(self.upd_step, job, stage, frac), lambda: job.cancel)
                    msg = T('yt-dlp {} diunduh (aktif setelah aplikasi dibuka ulang)', new) if new else T('sudah versi terbaru')
                except UpdateCancelled:
                    return
                except Exception as e:  # offline / PyPI hiccup
                    msg = T('gagal memeriksa pembaruan: {}', errmsg(e)[:80])
            ff = ffmpeg_version(FFMPEG) if FFMPEG else T('tidak ada')
            updated = T(' (diperbarui)') if ytdl().__file__.startswith(UPDATES) else ''
            base = f"yt-dlp {ytdl().version.__version__}{updated}  ·  ffmpeg {ff}  ·  QuickJS  {T('(bawaan exe)')}"
            self.ui(self.upd_done, job, base, msg, bool(new), check)
            if new or (msg and not startup):
                self.notify(msg)
        threading.Thread(target=work, daemon=True).start()

    def upd_done(self, job, base, msg, new, checked):
        self.upd_base = base
        if checked and job is not self.upd_job:  # cancelled meanwhile
            return
        self.upd_ready = self.upd_ready or new
        self.upd_idle(msg)

    # ---------- torrent add-on (aria2c) ----------
    def torrent_state(self, note=''):
        def work():
            ver = os.path.exists(ARIA2) and aria2_version()
            self.ui(self.torrent_shown, ver, note)
        threading.Thread(target=work, daemon=True).start()

    def torrent_shown(self, ver, note):
        self.tor_bar.pack_forget()
        self.tor_btn.state(['!disabled'])
        self.tor_ok = bool(ver)
        self.tor_btn.configure(text=T('Hapus dukungan torrent' if ver else 'Pasang (± 5 MB)'))
        self.tor_note.configure(text=(T('aria2 {} terpasang: link magnet dan .torrent diunduh lewat torrent.', ver) if ver else
                                      T('Belum terpasang. Torrent memakai aria2c, program terpisah (± 5 MB) yang diunduh dari '
                                        'rilis resmi aria2 di GitHub. Unduhan biasa tidak membutuhkannya.')) +
                                (f'  —  {note}' if note else ''))
        if self.p_tor and self.p_tor.get('wait'):  # the link box was offering the install: redraw it
            self.loaded = None
            self.load_url()

    def torrent_addon(self):
        if getattr(self, 'tor_ok', False):
            busy = [t for t in self.tasks.values() if t.o.get('bt') and (not t.end or t.seeding)]
            if busy:
                return messagebox.showwarning(APP, T('{} torrent masih berjalan. Hentikan dulu.', len(busy)))
            if not messagebox.askyesno(APP, T('Hapus dukungan torrent (aria2c)?\nFile yang sudah diunduh tidak ikut terhapus.')):
                return
            with _aria_lock:
                if _aria and _aria.proc.poll() is None:
                    _aria.proc.kill()
                    _aria.proc.wait(5)
            with contextlib.suppress(OSError):
                os.remove(ARIA2)
            return self.torrent_state()
        self.tor_btn.state(['disabled'])
        self.tor_bar.configure(mode='determinate', value=0)
        self.tor_bar.pack(side='right', padx=self.px(10))
        self.tor_note.configure(text=T('Mengunduh aria2…'))

        def work():
            try:
                ver = install_aria2(lambda frac: frac is not None and self.ui(self.tor_bar.configure, value=frac))
                self.ui(self.torrent_state)
                self.notify(T('Dukungan torrent terpasang (aria2 {}).', ver))
            except Exception as e:
                self.ui(self.torrent_state, T('gagal memasang: {}', errmsg(e)[:120]))
        threading.Thread(target=work, daemon=True).start()

    # ---------- clipboard -> popup ----------
    def poll_clip(self):
        self.root.after(300, self.poll_clip)
        seq = ctypes.windll.user32.GetClipboardSequenceNumber()
        if seq == self.clip_seq:  # cheap check; the text is read only when the clipboard actually changed
            return
        if not ctypes.windll.user32.IsClipboardFormatAvailable(13):  # CF_UNICODETEXT: images/files aren't links
            self.clip_seq = seq
            return
        try:
            text = self.root.clipboard_get()
        except tk.TclError:  # another app holds the clipboard open: retry next tick
            return
        if not SITES and URL.search(text) and not yt_url(text):  # site list still warming up: look again next tick
            return
        self.clip_seq = seq
        hit = len(text) < 2000 and self.v['clip'].get() and text != self.own_copy and site_of(text)
        if hit:
            self.popup(*hit)

    def card(self, title, sub, buttons, thumb=None):
        """Bottom-right notification card (link copied / download finished), with the Windows notification sound.
        buttons: (text, action) pairs, the first one accented. Returns (title, sub, thumb label, re-place)."""
        if self.pop and self.pop.winfo_exists():
            self.pop.destroy()
        self.pop = w = tk.Toplevel(self.root, bg=self.menu_colors[2])
        w.attributes('-alpha', 0)  # (appear: placed and painted first)
        w.overrideredirect(True)
        w.attributes('-topmost', True)
        f = ttk.Frame(w, padding=self.px(14))  # flat frame + 1 px border: sv_ttk's image card cost ~25 ms to paint
        f.pack(fill='both', expand=True, padx=1, pady=1)
        top = ttk.Frame(f)
        top.pack(fill='x')
        ttk.Label(top, text='  Donat Downloader', image=self.logo, compound='left', style='Sub.TLabel').pack(side='left')
        ttk.Button(top, text='✕', width=3, command=w.destroy).pack(side='right')
        body = ttk.Frame(f)
        body.pack(fill='x', pady=self.px(10))
        pic = ttk.Label(body, image=self.photo(thumb, 128, 72) if thumb else '')
        pic.pack(side='left')
        info = ttk.Frame(body)
        info.pack(side='left', padx=self.px(12), anchor='n')
        head = ttk.Label(info, text=title if len(title) < 90 else title[:87] + '…', wraplength=self.px(230),
                         font=('Segoe UI Semibold', 10))
        head.pack(anchor='w')
        foot = ttk.Label(info, text=sub, style='Sub.TLabel', wraplength=self.px(230))
        foot.pack(anchor='w', pady=(self.px(4), 0))
        btns = ttk.Frame(f)
        btns.pack(fill='x')
        for i, (text, action) in enumerate(buttons):
            ttk.Button(btns, text=text, style='TButton' if i else 'Accent.TButton', command=lambda a=action: (w.destroy(), a())).pack(
                side='left', fill='x', expand=True, padx=(self.px(8) if i else 0, 0))

        def place():  # bottom-right corner of the work area, above the taskbar
            w.update_idletasks()
            r = ctypes.wintypes.RECT()
            ctypes.windll.user32.SystemParametersInfoW(48, 0, ctypes.byref(r), 0)
            w.geometry(f'{self.px(440)}x{w.winfo_reqheight()}+{r.right - self.px(452)}+{r.bottom - w.winfo_reqheight() - self.px(12)}')
        place()
        with contextlib.suppress(Exception):  # Windows 11 rounded corners
            ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.windll.user32.GetParent(w.winfo_id()), 33,
                                                       ctypes.byref(ctypes.c_int(2)), 4)
        close = w.after(15000, w.destroy)

        def hover(inside):  # pointer on the popup keeps it open; leaving gives a few more seconds
            nonlocal close
            w.after_cancel(close)
            if not inside:
                close = w.after(5000, w.destroy)
        w.bind('<Enter>', lambda e: hover(True))
        w.bind('<Leave>', lambda e: hover(False))
        winsound.PlaySound('Notification.Default', winsound.SND_ALIAS | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        appear(w)
        return head, foot, pic, place

    def popup(self, url, site, is_list=False):  # a supported link was copied
        head, foot, pic, place = self.card(url, T('Playlist/channel {} terdeteksi' if is_list else 'Link {} terdeteksi', site),
                                           [(T('Lihat di Donat Downloader' if is_list else 'Download dengan Donat Downloader'),
                                             lambda: self.prefill(url))])

        def meta(vid):  # YouTube: thumbnail + title in ~0.2 s (other sites show the link until the panel loads it)
            path, o = fetch_thumb(vid, f'https://i.ytimg.com/vi/{vid}/mqdefault.jpg'), oembed(vid)
            self.ui(lambda: pic.winfo_exists() and (pic.configure(image=self.photo(path, 128, 72)),
                    head.configure(text=o.get('title', url)), foot.configure(text=o.get('author_name', '')), place()))
        if m := YT.search(url):
            threading.Thread(target=meta, args=(m.group(1),), daemon=True).start()

    # ---------- link box + format panel ----------
    def prefill(self, url):  # popup "Opsi…" / history "Unduh lagi": open the link box with its format panel
        self.show()
        self.show_page('Unduhan')
        self.url.set(url)
        self.entry.focus_set()

    def url_changed(self, *_):  # debounce typing/pasting
        if self.url_job:
            self.root.after_cancel(self.url_job)
        self.url_job = self.root.after(350, self.load_url)

    def load_url(self):
        """A link in the box -> show the format panel at once, then fill in real resolutions/sizes when extracted."""
        text = self.url.get().strip()
        links = list(dict.fromkeys(re.findall(r'''magnet:\?[^\s<>"']+|https?://[^\s<>"']+''', text)))
        if len(links) > 1:  # several links pasted at once: the link grabber lists them
            self.url.set('')
            return self.grab(links)
        url = yt_url(text) or text
        if not (re.match(r'https?://\S+$', url) or MAGNET.fullmatch(url)):
            self.loaded = self.p_tor = self.p_gal = self.p_file = None
            return self.panel.pack_forget()
        if url == self.loaded:
            return
        self.loaded, self.p_info, self.p_file, self.p_tor, self.p_gal = url, None, None, None, None
        for w in self.p_extra.winfo_children():
            w.destroy()
        self.pv = tkvars(self.opts())
        if 'music.youtube.com' in url:
            self.pv['kind'].set('Audio')
        for w in self.p_form.winfo_children():
            w.destroy()
        self.p_rows = list(FORMAT_ROWS)
        self.p_draw = self.form(self.p_form, self.pv, self.p_rows, cols=4, width=13)  # video: all 4 dropdowns on one row
        self.p_thumb.configure(image='')
        self.p_count = 0  # > 0 once the link turns out to be a playlist/channel
        self.cut_from.set('')
        self.cut_to.set('')
        self.p_form.grid()  # (a file link hid them)
        self.p_cut.grid()
        self.p_title.configure(text=T('Memuat info & format…'))
        self.p_sub.configure(text=url)
        self.panel.pack(fill='x', pady=(0, self.px(8)), after=self.url_row)
        m = YT.search(url)
        if m:  # title + thumbnail in ~0.2 s via oEmbed, while the full format list (seconds) loads
            def meta(vid=m.group(1)):
                o, path = oembed(vid), fetch_thumb(vid, f'https://i.ytimg.com/vi/{vid}/mqdefault.jpg')
                self.ui(lambda: self.loaded == url and not self.p_thumb.cget('image') and (
                    self.p_thumb.configure(image=self.photo(path, 128, 72)), self.p_title.configure(text=o.get('title', url)),
                    self.p_sub.configure(text=f"{o.get('author_name', '')}  ·  {T('memuat daftar resolusi…')}")))
            threading.Thread(target=meta, daemon=True).start()

        headers = self.link_headers.get(url)  # (sent along by the browser extension)
        page_title = self.link_titles.get(url, '')
        o = {**self.opts(), 'headers': headers}  # Tk vars: UI thread
        opts = {**ydl_opts(o), 'extract_flat': 'in_playlist'}

        def work():
            try:
                if url.startswith('magnet:'):
                    return self.ui(self.fill_torrent, url, None, None)
                hit, f = site_of(url), None
                if not hit or hit[1] == 'file':  # not a known video site: an image gallery, or a file behind any link
                    site = None if hit else gallery_site(url)
                    if site:
                        return self.gallery_preview(url, site, o)
                    try:
                        f = probe(url, headers)
                        if f:  # (the name the download will get: fetch_file applies the same rule)
                            f = (f[0], page_name(f[1], page_title, (headers or {}).get('Referer')), *f[2:])
                    except Exception:
                        if hit:  # a file link that fails is the real error; a page may still be yt-dlp's
                            raise
                if f and f[1].lower().endswith('.torrent'):
                    return self.ui(self.fill_torrent, url, f, fetch_torrent_file(f[0], headers))
                if f:
                    return self.ui(self.fill_file, url, f)
                try:
                    with ytdl().YoutubeDL(opts) as y:
                        info = y.extract_info(url, download=False)
                        jar = list(y.cookiejar)  # its stream links only work with this session's cookies
                except Exception:  # e.g. an Instagram/X post or profile with photos: yt-dlp only takes videos
                    site = gallery_site(url)
                    if not site:
                        raise
                    return self.gallery_preview(url, site, o)
                if info.get('entries') is not None:
                    info['entries'] = list(info['entries'])
                    if not info['entries'] and (site := gallery_site(url)):  # a profile with no videos: its photos
                        return self.gallery_preview(url, site, o)
                self.ui(self.fill_panel, url, info, fetch_thumb(info['id'], thumb_url(info)), jar)
            except Exception as e:  # thread boundary: show the failure instead of dying silently
                msg = errmsg(e)
                self.ui(lambda: self.loaded == url and (  # (also replaces a gallery's "counting…" line)
                    self.p_title.configure(text=T('Gagal memuat: {}', msg[:400])),
                    self.p_sub.configure(text=urllib.parse.urlparse(url).hostname or url)))
        threading.Thread(target=work, daemon=True).start()

    def fill_panel(self, url, info, path, jar=()):
        if url != self.loaded:  # the box changed meanwhile
            return
        self.p_info = (info, jar, time.monotonic())  # Unduh reuses it: the download starts without re-extracting (~5 s)
        self.p_thumb.configure(image=self.photo(path, 128, 72))
        self.p_title.configure(text=info.get('title') or url)
        if info.get('entries') is not None:
            self.p_count = len(list(info['entries'])) or 1
            self.p_sub.configure(text=T('Playlist/channel · {} item — Unduh akan meminta konfirmasi', self.p_count))
            self.p_cut.grid_remove()
        else:
            self.p_rows[:] = [(l, k, ('Terbaik', *res_labels(info)) if k == 'res' else vals) for l, k, vals in self.p_rows]
            self.p_draw()
            self.p_sub.configure(text=f"{info.get('uploader') or ''}  ·  {clock(info.get('duration') or 0)}")

    def fill_file(self, url, f):  # a plain file: name + size, no format/clip options
        if url != self.loaded:
            return
        self.p_file = f
        self.p_form.grid_remove()
        self.p_cut.grid_remove()
        self.file_img = ImageTk.PhotoImage(glyph('', self.px(56), '#e6e6e6' if self.dark else '#1c1c1c'))
        self.p_thumb.configure(image=self.file_img)
        self.p_title.configure(text=f[1])
        self.p_sub.configure(text=f"{human(f[2]) if f[2] else T('ukuran tidak diketahui')}  ·  {urllib.parse.urlparse(f[0]).hostname}")

    def fill_torrent(self, url, f, data):
        """A magnet or .torrent link: its content through the add-on (which files, seeding) or, for a .torrent link, the
        plain file as a normal download. Without the add-on: the plain file, or the offer to install it."""
        if url != self.loaded:
            return
        self.p_form.grid_remove()
        self.p_cut.grid_remove()
        self.tile_img = ImageTk.PhotoImage(torrent_tile(self.px(128), self.px(72)))
        self.p_thumb.configure(image=self.tile_img)
        ok = os.path.exists(ARIA2)
        mode = tk.StringVar(value=(self.v['torrent'].get() if ok else TORRENT_MODES[1]) if f else TORRENT_MODES[0])
        self.p_tor = pt = {'data': data, 'files': [], 'sel': set(), 'mode': mode, 'seed': tk.StringVar(value=self.v['seed'].get()),
                           'wait': not ok, 'name': magnet_name(url) if not f else f[1]}
        x = self.p_extra
        for w in x.winfo_children():
            w.destroy()
        if f:  # a .torrent link: what it points to, or just the file
            r = ttk.Frame(x)
            r.pack(anchor='w')
            for i, m in enumerate(TORRENT_MODES):
                b = ttk.Radiobutton(r, text=T(m), value=m, variable=mode)
                b.pack(side='left', padx=(0, self.px(18)))
                if i == 0 and not ok:
                    b.state(['disabled'])
        if not ok:
            r = ttk.Frame(x)
            r.pack(anchor='w', pady=(self.px(6), 0))
            ttk.Label(r, text=T('Dukungan torrent belum terpasang.'), style='Sub.TLabel').pack(side='left')
            b = ttk.Button(r, text=T('Pasang (± 5 MB)'))
            b.configure(command=lambda: (b.state(['disabled']), b.configure(text=T('Memasang…')), self.torrent_addon()))
            b.pack(side='left', padx=self.px(10))
        else:
            r = ttk.Frame(x)
            r.pack(anchor='w', pady=(self.px(6), 0))
            self.form(r, pt, (('Seeding setelah selesai', 'seed', tuple(SEEDS)),), width=18)
            pt['list'] = ttk.Frame(x)
            pt['list'].pack(fill='x', pady=(self.px(6), 0))
        self.p_title.configure(text=pt['name'])
        if data:
            self.torrent_listed(url, data)
        elif ok:  # a magnet: the file list comes from peers (metadata only, a few seconds)
            self.p_sub.configure(text=T('Magnet · mengambil daftar file dari jaringan torrent…'))
            threading.Thread(target=self.torrent_meta, args=(url,), daemon=True).start()
        else:
            self.p_sub.configure(text=T('Magnet · pasang dukungan torrent untuk mengunduh'))

    def torrent_meta(self, url):  # worker: a magnet's metadata through aria2 (bt-metadata-only), for the file list
        tmp = os.path.join(CACHE, 'meta', secrets.token_hex(4))
        rpc, gid, msg = aria2(), None, T('daftar file belum didapat (Unduh tetap bisa: semua file)')
        os.makedirs(tmp, exist_ok=True)  # (aria2 writes the metadata .torrent only into a folder that exists)
        try:
            gid = rpc('aria2.addUri', [url], {'bt-metadata-only': 'true', 'bt-save-metadata': 'true', 'dir': tmp})
            end = time.monotonic() + 90
            while time.monotonic() < end and self.loaded == url:
                st = rpc('aria2.tellStatus', gid, ['status', 'infoHash', 'errorMessage', 'connections'])
                if st['status'] == 'complete':
                    with open(os.path.join(tmp, st['infoHash'] + '.torrent'), 'rb') as f:
                        return self.ui(self.torrent_listed, url, f.read())
                if st['status'] == 'error':
                    msg = st.get('errorMessage') or msg
                    break
                self.ui(lambda c=st['connections']: self.loaded == url and self.p_sub.configure(
                    text=T('Magnet · mengambil daftar file… ({} koneksi)', c)))
                time.sleep(1)
            self.ui(lambda: self.loaded == url and self.p_sub.configure(text=f'Magnet · {msg}'))
        except Exception as e:
            self.ui(lambda m=errmsg(e): self.loaded == url and self.p_sub.configure(text=f'Magnet · {m[:150]}'))
        finally:
            with contextlib.suppress(Exception):
                if gid:
                    rpc('aria2.forceRemove', gid)
            with contextlib.suppress(Exception):
                rpc('aria2.removeDownloadResult', gid)
            threading.Timer(3, shutil.rmtree, (tmp, True)).start()  # (once aria2 has let go of the folder)

    def torrent_listed(self, url, data):
        """The torrent's files as a checklist (click a row to (un)tick it); everything is ticked to begin with."""
        pt = self.p_tor
        if url != self.loaded or not pt:
            return
        try:
            name, files = torrent_files(data)
        except Exception:
            return self.p_sub.configure(text=T('File .torrent rusak atau tidak dikenali.'))
        pt.update(data=data, files=files, name=name, sel={i for i, f in enumerate(files) if not f[2]})
        self.p_title.configure(text=name)
        shown = [i for i, f in enumerate(files) if not f[2]]  # (padding files are an internal detail)

        def summary():
            self.p_sub.configure(text=T('Torrent · {} dari {} file dipilih · {}', len(pt['sel']), len(shown),
                                        human(sum(files[i][1] for i in pt['sel']))))
        if 'list' not in pt:  # add-on missing: no choices to make
            return summary()
        box = pt['list']
        for w in box.winfo_children():
            w.destroy()
        tv = ttk.Treeview(box, columns=('size',), show='tree', height=min(len(shown), 6), style='Files.Treeview',
                          selectmode='none')
        tv.column('#0', width=self.px(560))
        tv.column('size', width=self.px(90), anchor='e')
        for i in shown:
            tv.insert('', 'end', iid=str(i), text=f'  ☑  {files[i][0]}', values=(human(files[i][1]),))

        def tick(i, on):
            (pt['sel'].add if on else pt['sel'].discard)(i)
            tv.item(str(i), text=f"  {'☑' if on else '☐'}  {files[i][0]}")

        def click(e):
            row = tv.identify_row(e.y)
            if row:
                tick(int(row), int(row) not in pt['sel'])
                summary()
        tv.bind('<Button-1>', click)
        tv.pack(side='left', fill='x', expand=True)
        if len(shown) > 6:
            sb = ttk.Scrollbar(box, command=tv.yview)
            tv.configure(yscrollcommand=sb.set)
            sb.pack(side='left', fill='y')
        btns = ttk.Frame(box)
        btns.pack(side='left', anchor='n', padx=(self.px(10), 0))
        for text, on in ((T('Pilih semua'), True), (T('Kosongkan'), False)):
            ttk.Button(btns, text=text, width=12, command=lambda on=on: ([tick(i, on) for i in shown], summary())).pack(
                pady=(0, self.px(6)))
        summary()

    def gallery_preview(self, url, site, o):  # worker: count a gallery's files (up to GALLERY_PEEK) for the panel
        n, first = [0], [None]
        self.ui(self.fill_gallery, url, site, 0)

        def on_url(job, u):
            n[0] += 1
            first[0] = first[0] or u
            if n[0] % 5 == 0:
                self.ui(self.fill_gallery, url, site, n[0])
            if n[0] >= GALLERY_PEEK or self.loaded != url:
                raise StopGallery
        job, errors = gallery_job(url, o, o.get('headers'), on_url)
        if not n[0]:
            raise RuntimeError(gallery_error(errors, o))
        thumb = first[0] and re.search(r'\.(jpe?g|png|webp)(\?|$)', first[0], re.I) and \
            fetch_thumb('g_' + hashlib.sha1(first[0].encode()).hexdigest()[:16], first[0])
        self.ui(self.fill_gallery, url, site, n[0], gallery_dir(job, o), thumb, True)

    def fill_gallery(self, url, site, n, title=None, thumb=None, done=False):
        if url != self.loaded:
            return
        self.p_gal = {'site': site, 'count': n if done and n < GALLERY_PEEK else None}
        self.p_form.grid_remove()
        self.p_cut.grid_remove()
        if thumb:
            self.p_thumb.configure(image=self.photo(thumb, 128, 72))
        elif not self.p_thumb.cget('image'):
            self.gal_img = ImageTk.PhotoImage(glyph('', self.px(56), '#e6e6e6' if self.dark else '#1c1c1c'))
            self.p_thumb.configure(image=self.gal_img)
        self.p_title.configure(text=title or T('Galeri {}', site))
        self.p_sub.configure(text=T('Galeri gambar · {} · {} file', site, f'{n}+' if n >= GALLERY_PEEK else n) if done else
                             T('Galeri gambar · {} · menghitung… {}', site, n))

    # ---------- downloads ----------
    def submit(self):  # link box: Enter / Unduh -> uses the format panel's choices
        text = self.url.get().strip()
        url = yt_url(text) or text
        if not (url and url == self.loaded):  # Enter before the panel loaded
            hit = site_of(url)
            if hit and (hit[2] or hit[1] == 'torrent' and not os.path.exists(ARIA2)):  # a playlist/channel never skips
                return self.load_url()  # the panel's confirmation; a magnet without the add-on: it offers the install
            self.quick(url)
            return self.url.set('')
        hdr = self.link_headers.get(url)
        if self.p_tor:
            return self.submit_torrent(url, hdr)
        if self.p_gal:
            self.enqueue(url, dict(self.opts(), gallery=True, count=self.p_gal['count'], headers=hdr))
            return self.url.set('')
        if self.p_file:
            self.enqueue(url, dict(self.opts(), file=True, headers=self.link_headers.get(url),
                                   page_title=self.link_titles.get(url, ''), file_name=self.p_file[1]))  # (as shown)
            return self.url.set('')
        o = {k: x.get() for k, x in self.pv.items()}
        o['headers'] = self.link_headers.get(url)
        if self.p_count:
            if not messagebox.askyesno(APP, T('Unduh semua {} item dari playlist/channel ini?\n'
                                              'File disimpan di subfolder bernama playlist di:\n{}', self.p_count, folder(o))):
                return
            o['playlist'] = True
        else:
            try:
                start, end = parse_time(self.cut_from.get()), parse_time(self.cut_to.get())
            except ValueError as e:
                return messagebox.showwarning(APP, T('Waktu potong tidak dikenali: {}\nContoh: 90, 1:30, atau 1:02:03', e))
            if start is not None or end is not None:
                start = start or 0
                if end is not None and end <= start:
                    return messagebox.showwarning(APP, T('Waktu "sampai" harus setelah waktu "dari".'))
                o['cut'] = (start, end)
        p = self.p_info
        self.enqueue(url, o, p[:2] if p and not self.p_count and time.monotonic() - p[2] < 1800 else None)
        self.url.set('')

    def submit_torrent(self, url, hdr):
        pt = self.p_tor
        if pt['mode'].get() == TORRENT_MODES[1]:  # the plain .torrent file, as any other file
            self.enqueue(url, dict(self.opts(), file=True, headers=hdr))
            return self.url.set('')
        if pt['wait']:
            return messagebox.showinfo(APP, T('Pasang dukungan torrent dulu (tombol "Pasang" di panel ini).'))
        shown = [i for i, f in enumerate(pt['files']) if not f[2]]
        if shown and not pt['sel']:
            return messagebox.showwarning(APP, T('Pilih minimal satu file.'))
        o = dict(self.opts(), bt=True, seed=pt['seed'].get(), headers=hdr, title=pt['name'])
        if pt['data'] and not url.startswith('magnet:'):  # (a magnet keeps its trackers: added as the magnet again)
            o['tdata'] = base64.b64encode(pt['data']).decode()  # (not 'torrent': that's the setting opts() carries)
        if len(pt['sel']) < len(shown):
            o['select'] = sorted(i + 1 for i in pt['sel'])  # aria2 counts files from 1, in the torrent's order
        self.enqueue(url, o)
        self.url.set('')

    def quick(self, url):
        o = self.opts()
        if 'music.youtube.com' in url:
            o['kind'] = 'Audio'
        kind = (site_of(url) or ('', ''))[1]
        o['file'] = kind == 'file'
        if kind == 'torrent' or kind == 'file' and re.search(r'\.torrent$', urllib.parse.urlparse(url).path, re.I) and \
                o['torrent'] == TORRENT_MODES[0] and os.path.exists(ARIA2):  # (else a .torrent is a plain file)
            o.update(bt=True, file=False, title=magnet_name(url) if kind == 'torrent' else None)
        o['headers'] = self.link_headers.get(url)
        self.enqueue(url.strip(), o)

    def enqueue(self, url, o, info=None, saved=None):
        """saved: an unfinished download from queue.json (last session): it continues if it was running then."""
        if not url:
            return
        t = SimpleNamespace(url=url, o=o, cancel=False, end=False, last=0, stem=None, path=None, err=None, base=None, frac=0,
                            started=0, pause=False, running=False, info=info, parts={}, got={}, peak=0, version=None,
                            sched=False, seeding=False)
        if saved:
            t.stem, t.started, t.version, t.pause = saved['stem'], saved['started'], saved['version'], not saved['run']
        elif self.sched_on.get():  # waits for the queue's start time (sched_tick)
            t.pause = t.sched = True
        t.iid = self.dl.insert('', 0, text=f"  {saved['title'] if saved else o.get('title') or url}",
                               values=cells(self.paused_label(t) if t.pause else T('Menunggu'), '', '', '', ''))
        self.tasks[t.iid] = t
        if o.get('bt'):  # torrent indicator: the purple magnet tile is the row's thumbnail (progress fills over it)
            t.base = torrent_tile(self.px(THUMB[0]), self.px(THUMB[1]))
            self.row(t, frac=0)
            self.dl.set(t.iid, 'prog', '')
        m = YT.search(url)
        if m:
            def work():
                self.ui(self.set_thumb, t, fetch_thumb(m.group(1), f'https://i.ytimg.com/vi/{m.group(1)}/mqdefault.jpg'))
            threading.Thread(target=work, daemon=True).start()
        if t.sched:
            return self.show_page('Unduhan')
        if saved:  # quietly back in the list; it continues only if it was running when the app closed
            if not t.pause:
                self.pool.submit(self.run, t)
            return
        self.pool.submit(self.run, t)
        if self.root.state() == 'withdrawn':
            self.notify(T('Mulai mengunduh…'))
        else:
            self.show_page('Unduhan')

    def paused_label(self, t): return T('Terjadwal {}', self.v['sched_at'].get()) if t.sched else T('Dijeda')

    def run(self, t):  # worker thread
        if t.pause and not t.cancel:  # paused while still queued
            return self.ui(self.row, t, status=self.paused_label(t))
        t.running = True
        try:
            if t.cancel:
                raise Stopped
            self.ui(self.row, t, status=T('Menyiapkan…'))
            t.started = t.started or time.time()  # a resumed download keeps its start (cleanup age check)
            if t.o.get('bt'):
                entries = [self.fetch_torrent(t)]
            elif t.o.get('gallery'):
                entries = [self.fetch_gallery(t)]
            elif t.o.get('file'):
                entries = [self.fetch_file(t)]
            else:
                info = self.fetch(t)
                # a playlist/channel URL yields several videos; anything without a download (skipped) isn't history
                done = [e for e in (info.get('entries') or [info]) if e and e.get('requested_downloads')]
                entries = [history_entry(t, e) for e in done]
            t.end, t.path = True, entries[0]['path'] if entries else None
            return self.ui(self.finish, t, entries)
        except Exception as e:  # thread boundary: every failure lands on the row
            err = errmsg(e)
        finally:
            t.running = False
        if t.pause and not t.cancel:  # .part/.ytdl files stay: Lanjutkan resumes from there
            gc.collect()  # drop the traceback so yt-dlp's file handles close
            return self.ui(self.row, t, status=T('Dijeda'), speed='', eta='')
        t.end = True
        if t.cancel:
            gc.collect()  # outside `except`: frees the traceback so yt-dlp's open .part handle closes before cleanup
            if t.stem:
                remove_leftovers(t.stem, t.started)
            self.ui(self.row, t, status=T('Dibatalkan'), prog='', speed='', eta='')
        else:
            t.err = err
            log(f'{t.url}\n{err}')
            self.ui(self.row, t, status=T('Gagal (klik 2x)'), prog='', speed='', eta='')
            self.notify(T('Gagal: {}', err[:120]))

    def fetch(self, t):
        """Download, recovering once from each of:
        - HTTP 403 (YouTube invalidating stream URLs under load): re-extract and resume;
        - YouTube's bot check in Otomatis mode: retry with the user's YouTube login taken from their browser.
        Cookies are only used when YouTube demands them, so the account isn't exposed to every download."""
        o, retried, hint = t.o, set(), None
        while True:
            try:
                with ytdl().YoutubeDL(ydl_opts(o, lambda d: self.hook(t, d), t.url)) as y:
                    track_parts(y, t)
                    if o.get('cut'):
                        add_cut(y, o, lambda: self.ui(self.row, t, status=T('Memotong…')))
                    if t.info:  # the format panel's extraction: starts at once instead of extracting again
                        info, jar = t.info
                        for c in jar:
                            y.cookiejar.set_cookie(c)
                        return y.process_ie_result(dict(info), download=True)
                    return y.extract_info(t.url, download=True)
            except ytdl().utils.DownloadError as e:
                msg = str(e)
                if t.cancel or t.pause:
                    raise
                if t.info:  # its stream links may have expired: extract fresh (finished parts still resume)
                    t.info = None
                elif 'HTTP Error 403' in msg and '403' not in retried:
                    retried.add('403')
                elif 'not a bot' in msg and o['cookies'] in AUTO and 'bot' not in retried:
                    retried.add('bot')
                    self.ui(self.row, t, status=T('Memakai login YouTube…'))
                    path, locked = grab_cookies()
                    if locked and not path:  # a running Chromium browser keeps its cookies locked
                        hint = T('YouTube meminta login (anti-bot). Tutup {} sebentar supaya login YouTube-nya '
                                 'bisa dipakai, lalu klik 2x baris ini → Coba lagi.', ' / '.join(locked))
                    path = path or (APP_COOKIES if os.path.exists(APP_COOKIES) else None)  # last captured login
                    if not path:
                        raise RuntimeError(hint or T('YouTube meminta login (anti-bot). Login YouTube di browser Anda '
                                                     '(Firefox/Edge/Chrome/Helium), lalu klik 2x baris ini → Coba lagi.')) from None
                    o = dict(o, cookies=path)
                elif 'not a bot' in msg and hint:
                    raise RuntimeError(hint) from None
                else:
                    raise
            gc.collect()  # release the failed attempt's .part handles so the retry can resume/rename them
            self.ui(self.row, t, status=T('Mencoba ulang…'))

    def fetch_file(self, t):  # worker thread: a plain file with the own engine; returns its history entry
        headers = t.o.get('headers')  # (Cookie/Referer of the page the link came from)
        f = probe(t.url, headers)
        if not f:
            raise RuntimeError(T('Link ini halaman web, bukan file.'))
        url, name, size, ranged, version = f
        name = t.o.get('file_name') or page_name(name, t.o.get('page_title'), (headers or {}).get('Referer'))
        if not t.stem:  # first run; a resume keeps its name and part files (t.stem = the file; cancel cleans its parts)
            d = save_dir(t.o, category(name))
            os.makedirs(d, exist_ok=True)
            t.stem = reserve(d, name)
        elif t.version and t.version != version:  # changed on the server since the pause: old pieces would mix two files
            for p in glob.glob(glob.escape(t.stem) + '.*.part'):
                open(p, 'wb').close()  # emptied (the name stays claimed): get_file starts over
        t.version = version
        self.ui(self.row, t, title=os.path.basename(t.stem), status=T('Mengunduh {}', 'file'))

        def progress(done, total, speed):
            self.ui(self.row, t, status=T('Mengunduh {}', 'file') if done < total or not total else T('Memproses…'),
                    frac=done / total if total else None, speed=f'{human(speed)}/s' if speed else '',
                    eta=clock((total - done) / speed) if speed and total > done else '', size=human(total or done))
        get_file(url, t.stem, size, ranged, t.o['conn'], RATES.get(t.o.get('rate')), progress, lambda: t.cancel or t.pause,
                 headers)
        entry = file_entry(t.url, t.stem)
        if t.o.get('extract') and ARCHIVE.search(t.stem):
            self.ui(self.row, t, status=T('Mengekstrak…'))
            try:
                if extract(t.stem):
                    entry['fmt'] += T(' · diekstrak')
            except Exception as e:  # a broken/password archive: the download itself is fine
                log(f'extract {t.stem}\n{e!r}')
                entry['fmt'] += T(' · gagal ekstrak')
        return entry

    def fetch_torrent(self, t):  # worker thread: a magnet/.torrent's content through the aria2c add-on
        if not os.path.exists(ARIA2):
            raise RuntimeError(T('Dukungan torrent belum terpasang: Pengaturan → Torrent → Pasang.'))
        o, rpc = t.o, aria2()
        d = save_dir(o, 'Torrent')
        os.makedirs(d, exist_ok=True)
        opts = {'dir': d, **SEEDS.get(o.get('seed'), SEEDS['Tidak'])}
        if o.get('select'):
            opts['select-file'] = ','.join(map(str, o['select']))
        if RATES.get(o.get('rate')):
            opts['max-download-limit'] = str(RATES[o['rate']])
        data = base64.b64decode(o['tdata']) if o.get('tdata') else \
            None if t.url.startswith('magnet:') else fetch_torrent_file(t.url, o.get('headers'))
        # (a paused/reopened torrent is simply added again: aria2 continues from its .aria2 control file)
        gid = rpc('aria2.addTorrent', base64.b64encode(data).decode(), [], opts) if data else rpc('aria2.addUri', [t.url], opts)
        st, seeding = {}, False
        try:
            while True:
                st = rpc('aria2.tellStatus', gid)
                if st.get('followedBy'):  # a magnet's metadata arrived: the download itself goes on under a new id
                    with contextlib.suppress(Exception):
                        rpc('aria2.removeDownloadResult', gid)
                    gid = st['followedBy'][0]
                    continue
                if t.cancel or t.pause:
                    raise Stopped
                if st['status'] in ('error', 'removed'):
                    raise RuntimeError(st.get('errorMessage') or f"aria2: {st['status']} {st.get('errorCode', '')}")
                info = st.get('bittorrent', {}).get('info')
                total, done, speed = int(st['totalLength']), int(st['completedLength']), int(st['downloadSpeed'])
                # the chosen files are complete: with seeding on aria2 stays active (sharing) instead of 'complete'
                seeding = st['status'] == 'active' and info and total and done >= total and o.get('seed', 'Tidak') != 'Tidak'
                if st['status'] == 'complete' or seeding:
                    break
                status = T('Torrent · {} peer · {} seed', st['connections'], st.get('numSeeders', '0')) if info else \
                    T('Torrent · mengambil metadata…')
                total = total if info else 0  # (a magnet's metadata phase counts the ~60 KB .torrent: not the download)
                self.ui(self.row, t, title=info and info.get('name'), status=status, frac=done / total if total else 0,
                        speed=f'↓ {human(speed)}/s' if speed else '', size=human(total) if total else '',
                        eta=clock((total - done) / speed) if speed and total > done else '')
                time.sleep(.5)
        except BaseException:
            self.torrent_stop(t, gid, st)
            raise
        files = [f for f in st['files'] if f.get('selected') == 'true']
        name = st.get('bittorrent', {}).get('info', {}).get('name') or o.get('title') or magnet_name(t.url)
        path = os.path.normpath(files[0]['path'] if len(files) == 1 else os.path.join(st['dir'], name))
        if seeding:  # done downloading: the row moves on to "Seeding" while the queue goes on
            t.seeding = True
            threading.Thread(target=self.seed_watch, args=(t, gid), daemon=True).start()
        else:
            with contextlib.suppress(Exception):
                rpc('aria2.removeDownloadResult', gid)
        return {'url': t.url, 'title': name, 'channel': 'Torrent', 'duration': 0, 'fmt': T('TORRENT · {} file', len(files)),
                'path': path, 'size': sum(os.path.getsize(f['path']) for f in files if os.path.exists(f['path'])),
                'date': datetime.now().strftime('%Y/%m/%d %H:%M'), 'thumb': tile_file(), 'cat': 'Torrent'}

    def torrent_stop(self, t, gid, st):
        """Take a stopped torrent out of aria2 (its files stay for Lanjutkan); a cancelled one also loses the files it
        wrote (only ones written since it started: a file that was already there is the user's) and its control file."""
        rpc = aria2()
        with contextlib.suppress(Exception):
            rpc('aria2.forceRemove', gid)
            for _ in range(50):  # files are closed once aria2 reports it removed
                if rpc('aria2.tellStatus', gid, ['status'])['status'] == 'removed':
                    break
                time.sleep(.1)
            rpc('aria2.removeDownloadResult', gid)
        if not t.cancel or not st.get('files'):
            return
        name = st.get('bittorrent', {}).get('info', {}).get('name')
        paths = [os.path.normpath(f['path']) for f in st['files'] if f.get('path')]
        top = os.path.join(st['dir'], name) if name else None
        for p in paths + [p + '.aria2' for p in paths] + ([top + '.aria2'] if top else []):
            with contextlib.suppress(OSError):
                if os.path.getmtime(p) >= t.started - 2:
                    os.remove(p)
        if top and os.path.isdir(top):  # folders the torrent made, now empty
            for root, _, _ in sorted(os.walk(top), key=lambda w: -len(w[0])):
                with contextlib.suppress(OSError):
                    os.rmdir(root)

    def seed_watch(self, t, gid):  # worker: a finished torrent sharing back until its seeding limit, or Batalkan
        rpc = aria2()
        with contextlib.suppress(Exception):
            while not t.cancel:
                st = rpc('aria2.tellStatus', gid, ['status', 'uploadSpeed', 'uploadLength', 'completedLength'])
                if st['status'] != 'active':
                    break
                ratio = int(st['uploadLength']) / max(int(st['completedLength']), 1)
                self.ui(self.row, t, status=T('Seeding · rasio {}', f'{ratio:.2f}'),
                        speed=f"↑ {human(int(st['uploadSpeed']))}/s", eta='')
                time.sleep(1)
            if t.cancel:
                rpc('aria2.forceRemove', gid)
                time.sleep(.5)
            rpc('aria2.removeDownloadResult', gid)
        t.seeding = False
        self.ui(self.row, t, status=T('Selesai ✓'), speed='', eta='')

    def fetch_gallery(self, t):  # worker thread: every file of an image gallery/profile through gallery-dl
        o, files, made, got, t0 = t.o, [], [], [0], time.monotonic()
        total = o.get('count')  # (None: the panel stopped counting at GALLERY_PEEK, or was skipped)

        def on_url(job, u):
            if t.cancel or t.pause:
                raise StopGallery
            p = job.pathfmt.path
            if not p or not os.path.exists(p) or p in files:  # (a failed file: gallery-dl logs it, the rest go on)
                return
            files.append(p)
            if os.path.getmtime(p) >= t.started - 2:
                made.append(p)
            got[0] += os.path.getsize(p)
            if len(files) == 1:
                self.ui(self.set_thumb, t, p)
            n, secs = len(files), time.monotonic() - t0
            self.ui(self.row, t, title=gallery_dir(job, o) or None,
                    status=T('Mengunduh {}', f'{n}/{total} file' if total else f'{n} file'),
                    frac=min(n / total, 1) if total else None, speed=f'{human(got[0] / secs)}/s' if secs > 1 else '',
                    eta='', size=human(got[0]))
        self.ui(self.row, t, status=T('Mengambil daftar file…'))
        job, errors = gallery_job(t.url, o, o.get('headers'), on_url, download=True, on_wait=lambda: self.ui(
            self.row, t, status=T('Situs membatasi unduhan, menunggu 1 menit…'), speed='', eta=''))
        if t.cancel:  # what this run wrote goes; files that were already there (an earlier run) stay
            for p in made:
                with contextlib.suppress(OSError):
                    os.remove(p)
            base, d = save_dir(o, 'Gambar'), os.path.dirname(made[0]) if made else ''
            while d.startswith(base + os.sep):  # the gallery's own folders, if now empty (never Donat's folder itself)
                with contextlib.suppress(OSError):
                    os.rmdir(d)
                d = os.path.dirname(d)
        if t.cancel or t.pause:
            raise Stopped
        if not files:
            raise RuntimeError(gallery_error(errors, o))
        where = os.path.commonpath(files) if len(files) > 1 else os.path.dirname(files[0])
        thumb = None
        with contextlib.suppress(Exception):  # history thumbnail: a small copy of the first picture
            im = Image.open(files[0])
            im.draft('RGB', (256, 144))
            thumb = os.path.join(THUMBS, 'g_' + hashlib.sha1(where.encode()).hexdigest()[:16] + '.jpg')
            ImageOps.fit(im.convert('RGB'), (256, 144)).save(thumb, quality=85)
        site = urllib.parse.urlparse(t.url).hostname or ''
        return {'url': t.url, 'title': gallery_dir(job, o) or os.path.basename(where), 'channel': site, 'duration': 0,
                'fmt': T('GALERI · {} file', len(files)), 'path': where, 'size': got[0],
                'date': datetime.now().strftime('%Y/%m/%d %H:%M'), 'thumb': thumb if thumb and os.path.exists(thumb) else None,
                'cat': 'Gambar'}

    def hook(self, t, d):  # yt-dlp progress, worker thread
        if t.cancel or t.pause:
            raise ytdl().utils.DownloadCancelled()
        t.stem = re.sub(r'(\.f[\w-]+)?\.\w+$', '', d['filename'])  # 'Judul [id].f137.mp4' -> 'Judul [id]'
        now = time.monotonic()
        if d['status'] == 'downloading' and now - t.last < .25:
            return
        t.last = now
        fid, fin = d['info_dict'].get('format_id'), d['status'] == 'finished'
        cur = d.get('total_bytes') or d.get('total_bytes_estimate') or 0
        if fid in t.parts:  # whole video: finished parts' real sizes + this one's + estimates of those still to come
            got = (d.get('total_bytes') if fin else 0) or d.get('downloaded_bytes') or 0  # "already there": no downloaded_bytes
            size, exact = t.parts[fid]
            t.got[fid] = (got, got if fin else size if exact else cur or size)
            done = sum(g[0] for g in t.got.values())
            total = sum(t.got.get(f, (0, s))[1] for f, (s, _) in t.parts.items())
        else:  # subtitles etc.
            done, total = d.get('downloaded_bytes') or 0, cur
        busy = d['status'] == 'downloading' or done < total  # a finished video part with the audio still to come
        frac = t.peak = max(done / total if total and busy else 1, t.peak)  # estimates wobble; the bar never goes back
        speed = d.get('speed') if d['status'] == 'downloading' else None
        part = 'audio' if d['info_dict'].get('vcodec') == 'none' else 'video'
        i, n = d['info_dict'].get('playlist_index'), d['info_dict'].get('n_entries')
        part += f' {i}/{n}' if i and n else ''
        self.ui(self.row, t, title=d['info_dict'].get('title'), status=T('Mengunduh {}', part) if busy else T('Memproses…'),
                frac=frac, speed=f'{human(speed)}/s' if speed else '',
                eta=clock((total - done) / speed) if speed and total > done else '', size=human(total))

    def set_thumb(self, t, path):
        try:
            t.base = ImageOps.fit(Image.open(path).convert('RGBA'), (self.px(THUMB[0]), self.px(THUMB[1])))
        except (OSError, AttributeError, ValueError):
            return
        self.row(t, frac=t.frac)

    def row(self, t, title=None, frac=None, **vals):
        if not self.dl.exists(t.iid):
            return
        if title:
            self.dl.item(t.iid, text=f'  {title}')
        if frac is not None:
            t.frac = frac = min(frac, 1)  # size estimates can undershoot
            vals['prog'] = f'{frac:.0%}'
            if t.base:  # translucent green fill over the lower half of the thumbnail
                ov = Image.new('RGBA', t.base.size)
                ImageDraw.Draw(ov).rectangle((0, ov.height // 2, round(ov.width * frac), ov.height), fill=(34, 197, 94, 150))
                t.photo = ImageTk.PhotoImage(Image.alpha_composite(t.base, ov))
                self.dl.item(t.iid, image=t.photo)
        for k, val in vals.items():
            self.dl.set(t.iid, k, cells(val)[0])
        self.tray_tip()

    def tray_tip(self):  # tray icon hover text: overall progress of running downloads
        active = [t for t in self.tasks.values() if not t.end and not t.pause]
        tip = T('{} · {} unduhan · {}', APP, len(active), f'{sum(t.frac for t in active) / len(active):.0%}') if active else APP
        if tip != self.icon.title:
            self.icon.title = tip

    def finish(self, t, entries):
        for e in entries:
            self.history.append(e)
            self.add_row(len(self.history) - 1)
        save('history.json', self.history)
        self.filter_history()
        self.row(t, status=T('Selesai ✓'), frac=1, speed='', eta='', size=human(sum(e['size'] for e in entries)))
        if not entries:  # everything was skipped (e.g. already downloaded)
            return self.notify(T('Selesai: tidak ada file baru'))
        e = entries[0]
        sub = T('Unduhan selesai  ·  {}  ·  {}', e['fmt'], human(e['size'])) + (T('  ·  +{} lagi', len(entries) - 1) if len(entries) > 1 else '')
        self.card(e['title'], sub, [(T('Buka folder'), lambda: reveal(e['path'])), (T('Buka file'), lambda: os.startfile(e['path']))],
                  thumb=e['thumb'])

    def cancel_sel(self):
        for iid in self.dl.selection():
            t = self.tasks[iid]
            if t.seeding:  # a finished torrent: Batalkan stops its seeding, the files stay
                t.cancel = True
                self.row(t, status=T('Menghentikan seeding…'))
            if t.end:
                continue
            t.cancel = True
            if t.pause and not t.running:  # nothing running to notice the flag: clean up the kept partial files here
                t.end = True
                if t.stem:
                    threading.Thread(target=remove_leftovers, args=(t.stem, t.started), daemon=True).start()
                self.row(t, status=T('Dibatalkan'), prog='')
            else:
                self.row(t, status=T('Membatalkan…'))

    def pause_sel(self):
        for iid in self.dl.selection():
            t = self.tasks[iid]
            if not t.end and not t.pause:
                t.pause = True
                self.row(t, status=T('Menjeda…' if t.running else 'Dijeda'), speed='', eta='')

    def resume_sel(self):
        for iid in self.dl.selection():
            t = self.tasks[iid]
            if t.pause and not t.end and not t.cancel:
                t.pause = t.sched = False  # (a scheduled one starts now)
                if not t.running:  # (still running = the pause hadn't landed yet: it just carries on)
                    self.row(t, status=T('Menunggu'))
                    self.pool.submit(self.run, t)

    def clear_done(self):
        for iid, t in list(self.tasks.items()):
            if t.end:
                self.dl.delete(iid)
                del self.tasks[iid]

    def open_task(self, iid):
        t = self.tasks.get(iid)
        if t and t.path and os.path.exists(t.path):
            os.startfile(t.path)
        elif t and t.err and messagebox.askretrycancel(APP, t.err, icon='error'):
            self.retry(t)

    def retry(self, t):
        self.dl.delete(t.iid)
        del self.tasks[t.iid]
        self.enqueue(t.url, t.o)

    def dl_menu(self, e):
        row = self.dl.identify_row(e.y)
        if row and row not in self.dl.selection():
            self.dl.selection_set(row)
        ts = [self.tasks[i] for i in self.dl.selection() if i in self.tasks]
        files = [t.path for t in ts if t.path and os.path.exists(t.path)]
        running, ended = [t for t in ts if not t.end], [t for t in ts if t.end]
        failed = [t for t in ended if not t.path]
        paused = [t for t in running if t.pause]
        self.menu(e, [('\ue8e5', T('Buka file'), (lambda: [os.startfile(f) for f in files]) if files else None),
                      ('\ue838', T('Tampilkan di folder'), lambda: reveal(files[0])) if files else
                      ('\ue838', T('Buka folder unduhan'), lambda: os.startfile(self.mkfolder())),
                      ('\ue8c8', T('Salin link'), (lambda: self.copy_text('\n'.join(t.url for t in ts))) if ts else None), None,
                      ('\ue769', T('Jeda'), self.pause_sel if len(paused) < len(running) else None),
                      ('\ue768', T('Lanjutkan'), self.resume_sel if paused else None),
                      ('\ue711', T('Batalkan'), self.cancel_sel if running else None),
                      ('\ue71a', T('Hentikan seeding'), self.cancel_sel if any(t.seeding for t in ts) else None),
                      ('\ue72c', T('Coba lagi'), (lambda: [self.retry(t) for t in failed]) if failed else None),
                      ('\ue783', T('Lihat error'), (lambda: messagebox.showerror(APP, failed[0].err)) if failed and failed[0].err else None),
                      None,
                      ('\ue74d', T('Hapus dari daftar'), self.dl_remove if ended else None),
                      ('\ue74d', T('Hapus file asli…'), (lambda: self.delete_files(files)) if files and not running else None)])

    def dl_remove(self):  # finished/failed rows only; a running download is cancelled first
        for iid in self.dl.selection():
            if iid in self.tasks and self.tasks[iid].end:
                self.dl.delete(iid)
                del self.tasks[iid]

    def delete_files(self, paths):
        """Recycle-Bin the files after confirmation; drop their history entries and finished rows. True if done."""
        names = '\n'.join(os.path.basename(p) for p in paths[:5]) + (T('\n… dan {} lainnya', len(paths) - 5) if len(paths) > 5 else '')
        if not messagebox.askyesno(APP, T('Pindahkan {} file ke Recycle Bin?\n\n{}', len(paths), names), icon='warning'):
            return False
        gone = {p for p in paths if recycle(p)}
        if len(gone) < len(paths):
            messagebox.showwarning(APP, T('Sebagian file tidak bisa dihapus (sedang dipakai aplikasi lain?).'))
        if gone:
            self.history = [h for h in self.history if h['path'] not in gone]
            save('history.json', self.history)
            self.refresh_history()
            for iid, t in list(self.tasks.items()):
                if t.path in gone:
                    self.dl.delete(iid)
                    del self.tasks[iid]
        return True

    # ---------- link grabber ----------
    def grab(self, links=(), headers=None, page=''):
        """Many links at once (pasted, or every link of a page) as a checklist: files, torrents and videos come ticked,
        plain pages not. The filter narrows the list (e.g. "zip pdf"); a click on a row (un)ticks it."""
        if self.grabw and self.grabw.winfo_exists():
            self.grabw.destroy()
        self.show()
        w = self.grabw = tk.Toplevel(self.root)
        w.attributes('-alpha', 0)  # (appear: shown once built)
        w.title(T('Ambil banyak link'))
        w.transient(self.root)
        ww, wh = self.px(860), self.px(560)
        w.geometry(f'{ww}x{wh}+{self.root.winfo_rootx() + (self.root.winfo_width() - ww) // 2}+'
                   f'{self.root.winfo_rooty() + max(0, (self.root.winfo_height() - wh) // 2)}')
        f = ttk.Frame(w, padding=self.px(16))
        f.pack(fill='both', expand=True)
        ttk.Label(f, text=T('Ambil banyak link'), font=H1).pack(anchor='w')
        ttk.Label(f, text=T('Tempel beberapa link, atau alamat sebuah halaman untuk mengambil semua link di dalamnya.'),
                  style='Sub.TLabel').pack(anchor='w')
        top = ttk.Frame(f)
        top.pack(fill='x', pady=self.px(8))
        src = tk.StringVar(value=page)
        ent = ttk.Entry(top, textvariable=src, font=('Segoe UI', 10))
        ent.pack(side='left', fill='x', expand=True)
        ttk.Button(top, text=T('Ambil'), command=lambda: fetch()).pack(side='left', padx=(self.px(8), 0))
        mid = ttk.Frame(f)
        mid.pack(fill='x', pady=(0, self.px(6)))
        ttk.Label(mid, text=T('Saring')).pack(side='left')
        flt = tk.StringVar()
        ttk.Entry(mid, textvariable=flt, width=26).pack(side='left', padx=self.px(8))
        ttk.Label(mid, text=T('contoh: zip pdf mp4'), style='Sub.TLabel').pack(side='left')
        count = ttk.Label(mid, style='Sub.TLabel')
        count.pack(side='right')
        bottom = ttk.Frame(f)
        bottom.pack(side='bottom', fill='x', pady=(self.px(10), 0))
        box = ttk.Frame(f)
        box.pack(fill='both', expand=True)
        tv = ttk.Treeview(box, columns=('kind', 'host'), style='Files.Treeview', selectmode='none')
        tv.heading('#0', text=T('Link'), anchor='w')
        tv.heading('kind', text=T('Jenis'), anchor='w')
        tv.heading('host', text=T('Situs'), anchor='w')
        tv.column('#0', width=self.px(500))
        tv.column('kind', width=self.px(110))
        tv.column('host', width=self.px(170))
        sb = ttk.Scrollbar(box, command=tv.yview)
        tv.configure(yscrollcommand=sb.set)
        tv.pack(side='left', fill='both', expand=True)
        sb.pack(side='right', fill='y')
        rows, order = {}, []  # iid -> [url, ticked, kind, label]

        def show_row(i):
            url, on, _, label = rows[i]
            tv.item(i, text=f"  {'☑' if on else '☐'}  {label}")

        def visible():
            words = flt.get().lower().split()
            return [i for i in order if not words or any(x in (rows[i][0] + ' ' + rows[i][2]).lower() for x in words)]

        def refresh(*_):
            vis = visible()
            tv.set_children('', *vis)
            n = sum(rows[i][1] for i in vis)
            count.configure(text=T('{} link · {} dipilih', len(vis), n))
            go.configure(text=T('Unduh {} yang dipilih', n))
        flt.trace_add('write', refresh)

        def click(e):
            i = tv.identify_row(e.y)
            if i:
                rows[i][1] = not rows[i][1]
                show_row(i)
                refresh()
        tv.bind('<Button-1>', click)

        def tick_all(on):
            for i in visible():
                rows[i][1] = on
                show_row(i)
            refresh()

        def fill(found):  # [(url, kind, label, ticked)]
            tv.delete(*order)
            order.clear()
            rows.clear()
            for n, (url, kind, label, on) in enumerate(found):
                i = str(n)
                rows[i] = [url, on, kind, label]
                order.append(i)
                tv.insert('', 'end', iid=i, text='', values=(T(kind), urllib.parse.urlparse(url).hostname or 'magnet'))
                show_row(i)
            note.configure(text='' if found else T('Tidak ada link ditemukan.'))
            refresh()

        def classify(urls):  # worker thread: what each link is (site patterns cost ~2 ms per link)
            out = []
            for url in urls:
                hit = site_of(url)
                path = urllib.parse.urlparse(url).path
                kind = ('Torrent' if hit[1] == 'torrent' else category(path) if hit[1] == 'file' else hit[1]) if hit else \
                    category(path) if category(path) != 'Lainnya' else 'Halaman'  # (e.g. a .jpg: a file, not a page)
                label = magnet_name(url) if url.startswith('magnet:') else \
                    urllib.parse.unquote(path.rstrip('/').rsplit('/', 1)[-1]) or urllib.parse.urlparse(url).hostname
                out.append((url, kind, label, kind != 'Halaman'))
            return out

        def fetch():
            text = src.get().strip()
            urls = list(dict.fromkeys(re.findall(r'''magnet:\?[^\s<>"']+|https?://[^\s<>"']+''', text)))
            if not urls:
                return
            note.configure(text=T('Mengambil link…'))

            def work():
                try:
                    found = urls
                    if len(urls) == 1 and not site_of(urls[0]):  # one page address: the links on it
                        found = page_links(urls[0], headers if headers and page and same(urls[0], page) else None)
                    result = classify(found)
                    self.ui(lambda: w.winfo_exists() and fill(result))
                except Exception as e:
                    self.ui(lambda m=errmsg(e): w.winfo_exists() and note.configure(text=T('Gagal mengambil: {}', m[:150])))
            threading.Thread(target=work, daemon=True).start()

        def same(a, b):
            return urllib.parse.urlparse(a).hostname == urllib.parse.urlparse(b).hostname

        def download():
            chosen = [rows[i] for i in visible() if rows[i][1]]
            skipped = 0
            for url, _, kind, _ in chosen:
                hdr = headers if headers and page and same(url, page) else None
                if url.startswith('magnet:') and not os.path.exists(ARIA2):  # (a .torrent link can still be a plain file)
                    skipped += 1
                elif kind == 'Torrent' or kind not in CATS and kind not in ('Lainnya', 'Halaman'):  # magnet / video site
                    self.link_headers[url] = None if is_youtube(url) else hdr  # (hdr: only for the page's own site)
                    self.quick(url)
                else:  # a file (or a page someone ticked: the engine says if it isn't a file)
                    self.enqueue(url, dict(self.opts(), file=True, headers=hdr))
            w.destroy()
            if skipped:
                messagebox.showinfo(APP, T('{} link torrent dilewati: pasang dukungan torrent dulu (Pengaturan → Torrent).', skipped))
        note = ttk.Label(bottom, style='Sub.TLabel')
        note.pack(side='left')
        ttk.Button(bottom, text=T('Tutup'), command=w.destroy).pack(side='right')
        go = ttk.Button(bottom, text=T('Unduh {} yang dipilih', 0), style='Accent.TButton', command=download)
        go.pack(side='right', padx=self.px(8))
        ttk.Button(mid, text=T('Kosongkan'), command=lambda: tick_all(False)).pack(side='right', padx=self.px(8))
        ttk.Button(mid, text=T('Pilih semua'), command=lambda: tick_all(True)).pack(side='right')
        ent.bind('<Return>', lambda e: fetch())
        self.titlebar(w)
        appear(w)
        if links:
            note.configure(text=T('Mengambil link…'))
            threading.Thread(target=lambda: (lambda r: self.ui(lambda: w.winfo_exists() and fill(r)))(classify(links)),
                             daemon=True).start()
        refresh()
        ent.focus_set()

    def copy_text(self, text):
        self.own_copy = text  # our own copy shouldn't trigger the popup
        self.root.clipboard_clear()
        self.root.clipboard_append(text)

    # ---------- history (row iid = index into self.history) ----------
    def refresh_history(self):
        """Rebuild every row (startup, delete). Thumbnails are decoded only for rows on screen (see visible_thumbs)."""
        self.hist.delete(*map(str, range(self.hist_rows)))  # includes rows the search filter detached
        self.hist_rows = 0
        for i in range(len(self.history)):
            self.add_row(i)
        self.filter_history()

    def add_row(self, i):
        h = self.history[i]
        self.hist.insert('', 0, iid=str(i), text=f"  {h['title']}", image=self.imgs.get((h['thumb'], *THUMB), ''),
                         values=cells(h['channel'], clock(h['duration']) if h['duration'] else '', h['fmt'], human(h['size']),
                                      short_date(h['date'])))
        self.hist_rows += 1

    def visible_thumbs(self, first, last):  # yscrollcommand: the view moved/changed -> fill in on-screen thumbnails
        self.hist.sb.set(first, last)
        rows = self.hist.get_children()
        for iid in rows[int(float(first) * len(rows)):int(float(last) * len(rows)) + 2]:
            if not self.hist.item(iid, 'image') and self.history[int(iid)]['thumb']:
                self.hist.item(iid, image=self.photo(self.history[int(iid)]['thumb']))

    def filter_history(self, *_):  # search: re-link matching rows (no rebuild)
        q, cat = self.search.get().lower(), self.cats[max(self.catbox.current(), 0)]
        self.hist.set_children('', *[str(i) for i in range(len(self.history) - 1, -1, -1)
                                     if q in f"{self.history[i]['title']} {self.history[i]['channel']}".lower() and
                                     cat in ('Semua', self.history[i].get('cat') or category(self.history[i]['path']))])
        self.stats.configure(text=T('{} unduhan  ·  {} total  ·  klik 2x untuk memutar, klik kanan untuk opsi',
                                    len(self.history), human(sum(h['size'] for h in self.history))))

    def h_sel(self): return [self.history[int(i)] for i in self.hist.selection()]

    def h_open(self):
        for h in self.h_sel():
            if os.path.exists(h['path']):
                os.startfile(h['path'])
            else:
                messagebox.showwarning(APP, T('File sudah dipindah atau dihapus:\n{}', h['path']))

    def h_reveal(self):
        reveal(self.h_sel()[0]['path'])

    def h_copy(self):
        self.copy_text('\n'.join(h['url'] for h in self.h_sel()))

    def h_delete_files(self):
        self.delete_files([h['path'] for h in self.h_sel() if os.path.exists(h['path'])])

    def h_delete(self):  # removes the entry only; the file stays on disk
        for i in sorted(map(int, self.hist.selection()), reverse=True):
            del self.history[i]
        save('history.json', self.history)
        self.refresh_history()


def filetest():
    """File links + the segmented engine against a local server: '/' sends pieces (ETag = its content), '/cap' too but
    to 2 connections at most, '/auth' too but only with the page's Cookie + Referer, '/plain' ignores Range, '/nolen'
    has no length, '/gz' gzips whatever was asked, '/page' is a web page."""
    import gzip, http.server, tempfile, zlib
    with open(os.path.join(EXT_SRC, 'manifest.json'), encoding='utf-8') as f:  # the key in the manifest = EXT_ORIGIN's ID
        key = base64.b64decode(json.load(f)['key'])
    assert EXT_ORIGIN.endswith(''.join('abcdefghijklmnop'[int(c, 16)] for c in hashlib.sha256(key).hexdigest()[:32]))
    url = 'https://cdn.example.com/a/Setup%201.exe?x=1'
    assert site_of(url) == (url, 'file', False) and not site_of('https://example.com/page.html')
    r = SimpleNamespace(url='https://x.com/dl/get.php?id=1', headers={'content-type': 'application/zip'})
    assert file_name(r) == 'get.zip'
    assert file_name(SimpleNamespace(url='https://x.com/SUMS', headers={'content-type': 'application/octet-stream'})) == 'SUMS'
    r.headers['content-disposition'] = "attachment; filename=\"a b.pdf\"; filename*=UTF-8''L%C3%A4..%2F..%2Fx.pdf"
    assert file_name(r) == 'Lä.._.._x.pdf'  # no way out of the download folder
    data, active = os.urandom(5 * MIN_SPLIT + 12345), [0]
    served = [data]  # what '/' serves now (the test swaps it for a new version of the file)

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == '/cap' and active[0] >= 2:  # a server allowing 2 connections per user
                return self.send_error(503)
            if self.path == '/auth' and (self.headers.get('Cookie') != 'k=v' or not self.headers.get('Referer')):
                return self.send_error(403)
            active[0] += 1
            try:
                self.reply(re.match(r'bytes=(\d+)-(\d*)$', self.headers.get('Range') or ''), served[0])
            finally:
                active[0] -= 1

        def reply(self, m, data):
            ranged = m and self.path in ('/', '/cap', '/auth')
            a, b = (int(m[1]), int(m[2] or len(data) - 1)) if ranged else (0, len(data) - 1)
            out = gzip.compress(data) if self.path == '/gz' else data[a:b + 1]
            self.send_response(206 if ranged else 200)
            self.send_header('Content-Type', 'text/html' if self.path == '/page' else 'application/octet-stream')
            if ranged:
                self.send_header('Content-Range', f'bytes {a}-{b}/{len(data)}')
            if self.path == '/gz':
                self.send_header('Content-Encoding', 'gzip')
            if self.path != '/nolen':
                self.send_header('Content-Length', str(len(out)))
            self.send_header('ETag', f'"{zlib.crc32(data)}"')
            self.send_header('Content-Disposition', 'attachment; filename="tes.bin"')
            self.end_headers()
            with contextlib.suppress(OSError):  # a connection we stop or shorten hangs up mid-way
                self.wfile.write(out)

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base, tmp, quiet = f'http://127.0.0.1:{srv.server_port}', tempfile.mkdtemp(), lambda *a: None

    def parts(p): return glob.glob(glob.escape(p) + '.*.part')

    def body(p):
        with open(p, 'rb') as f:
            return f.read()
    try:
        assert probe(base + '/page') is None
        u, name, size, ranged, version = probe(base + '/')
        assert (name, size, ranged, version) == ('tes.bin', len(data), True, f'"{zlib.crc32(data)}"|{len(data)}')
        assert probe(base + '/plain')[2:4] == (len(data), False) and probe(base + '/nolen')[2:4] == (0, False)
        assert probe(base + '/gz')[2:4] == (0, False)  # gzipped anyway: one stream, unpacked
        p = reserve(tmp, name)
        assert reserve(tmp, name).endswith('tes (1).bin')  # a claimed name is skipped
        calls = [0]

        def halfway():
            calls[0] += 1
            return calls[0] > 40
        try:
            get_file(u, p, size, True, 4, None, quiet, halfway)
            raise AssertionError('not stopped')
        except Stopped:
            pass
        assert len(parts(p)) == 4 and sum(map(os.path.getsize, parts(p))) and not os.path.exists(p)
        get_file(u, p, size, True, 4, None, quiet, lambda: False)  # resume
        assert body(p) == data and not parts(p)
        q = reserve(tmp, name)  # piece 0 done, piece 1 untouched: both connections share piece 1 (taken-over half)
        with open(q + '.0.part', 'wb') as f:
            f.write(data[:size // 2])
        open(f'{q}.{size // 2}.part', 'wb').close()
        assert body(get_file(u, q, size, True, 2, None, quiet, lambda: False)) == data
        for path in ('/plain', '/nolen', '/cap', '/gz'):
            u, name, size, ranged, _ = probe(base + path)
            assert body(get_file(u, reserve(tmp, name), size, ranged, 4, None, quiet, lambda: False)) == data, path
        page = {'Cookie': 'k=v', 'Referer': base + '/page'}  # a link that only works with the page's login
        try:
            probe(base + '/auth')
            raise AssertionError('no 403')
        except Exception as e:
            assert '403' in str(e), e
        u, name, size, ranged, _ = probe(base + '/auth', page)
        assert body(get_file(u, reserve(tmp, name), size, ranged, 4, None, quiet, lambda: False, page)) == data
        # paused at half, then the file changes on the server: the resume must start over, not glue two versions
        me = SimpleNamespace(ui=lambda *a, **k: None, row=None)
        t = SimpleNamespace(url=base + '/', o={'folder': tmp, 'conn': '4'}, stem=reserve(tmp, 'v.bin'), cancel=False, pause=False,
                            version=version)
        with open(t.stem + '.0.part', 'wb') as f:
            f.write(data[:size // 2])
        open(f'{t.stem}.{size // 2}.part', 'wb').close()
        served[0] = os.urandom(len(data))
        App.fetch_file(me, t)
        assert body(t.stem) == served[0] and t.version != version
        served[0] = data
        # PORT (App.listen): a second launch, foreign origins, the header whitelist, browsers' kept-alive connections
        import http.client
        calls = []
        me = SimpleNamespace(ui=lambda fn, *a: calls.append((fn, a)), show='show', take_download='take', open_link='open',
                             grab='grab')
        me.from_browser = lambda path, msg: App.from_browser(me, path, msg)
        door = socket.socket()
        door.bind(('127.0.0.1', 0))
        door.listen()
        threading.Thread(target=App.listen, args=(me, door), daemon=True).start()

        def post(path, msg, origin=EXT_ORIGIN):
            c = http.client.HTTPConnection('127.0.0.1', door.getsockname()[1], timeout=20)  # HTTP/1.1 keep-alive
            c.request('POST', path, json.dumps(msg), {'Origin': origin} if origin else {})
            r = c.getresponse()
            out = r.status, json.loads(r.read())
            c.close()
            return out
        socket.create_connection(door.getsockname()).close()
        for _ in range(50):
            if not calls:
                time.sleep(.05)
        assert calls == [('show', ())], calls
        assert post('/ping', {}, None)[0] == 403 and post('/add', {'url': base + '/'}, 'https://evil.example')[0] == 403
        assert post('/ping', {}) == (200, {'ok': True}) and post('/add', {'url': 'javascript:alert(1)'}) == (200, {'ok': False})
        sent = {'Cookie': 'k=v', 'Referer': base, 'X-Evil': '1', 'User-Agent': 'a\r\nX-Injected: 1'}
        assert post('/add', {'url': base + '/', 'mode': 'download', 'headers': sent}) == (200, {'ok': True})
        assert post('/add', {'url': base + '/page', 'mode': 'download'}) == (200, {'ok': False})  # browser keeps it
        assert post('/add', {'url': 'https://youtu.be/x', 'headers': 'junk', 'title': 'My tab\ntitle'}) == (200, {'ok': True})
        assert all(map(is_youtube, ('https://youtu.be/x', 'https://www.youtube.com/watch?v=x', 'https://music.youtube.com/x')))
        no_login = gallery_error(['"Unauthorized logged out query."'])  # copied link: points to the extension
        refused = gallery_error(['HTTP redirect to home page (https://www.instagram.com/)'], {'headers': {'Cookie': 'a=b'}})
        assert 'extension' in no_login.lower() + T('ekstensi') and no_login.endswith('query."') and \
            refused != no_login and refused.endswith('instagram.com/)') and 'Donat →' not in refused, (no_login, refused)
        assert not any(map(is_youtube, ('https://www.instagram.com/stories/highlights/1/', 'https://x.com/a/status/1',
                                        'https://notyoutube.com/x', 'https://youtube.com.evil.example/x')))
        mag = 'magnet:?xt=urn:btih:7acf8fb590b2060dd9c3146ef770169d593433b0'
        assert post('/add', {'url': mag, 'mode': 'download'}) == (200, {'ok': True})  # a magnet always opens the panel
        assert post('/add', {'url': 'magnet:?dn=x'}) == (200, {'ok': False})
        assert post('/grab', {'links': [base + '/', 'javascript:x', 5, mag], 'page': base}) == (200, {'ok': True})
        assert post('/grab', {'links': 'x'}) == (200, {'ok': False})
        time.sleep(.3)  # (no extra 'show' from the closed keep-alive connections)
        assert calls[1:] == [('take', (base + '/', {'Cookie': 'k=v', 'Referer': base}, '')),
                             ('open', ('https://youtu.be/x', {}, 'My tab title')), ('open', (mag, {}, '')),
                             ('grab', ([base + '/', mag], {}, base))], calls
        # CDN media with gibberish names get the page's name + time; names a person picked stay
        ig = 'AQOXgk5RysvKpseAXDhGjqDfbf_5MvNRQcK7vjciT8C7D3WshuQ9jlytXey_a2SgD5TkS.mp4'
        assert re.fullmatch(r'Stories • Instagram \d{4}-\d\d-\d\d \d\d\.\d\d\.\d\d\.mp4', page_name(ig, 'Stories • Instagram'))
        assert page_name(ig, '', 'https://www.instagram.com/stories/x/').startswith('instagram.com 20')
        assert page_name(ig) == ig  # (nothing better to call it)
        for keep in ('blender-4.2.3-windows-x64.zip', 'SuperDownloaderSetup2024x64.exe', 'Tears_of_Steel_1080p.webm',
                     'IMG_20240101_123456.jpg', 'VID-20231105-WA0001.mp4', 'report: Q3/2026?.pdf'):
            assert page_name(keep, 'Some page') == keep, keep
        assert looks_random('d41d8cd98f00b204e9800998ecf8427e') and looks_random('f81d4fae-7dec-11d0-a765-00a0c91e6bf6')
        door.close()
    finally:
        srv.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)


def phase3test():
    """Categories, archives, magnets/.torrent parsing, galleries' site check, the page link grabber, the extension's
    /grab and magnets, the scheduler's time, and (add-on installed) a real torrent through aria2c from a local
    web seed: full, chosen files only, cancelled (its files go)."""
    import http.server, tarfile, tempfile
    assert with_ref('https://upload.wikimedia.org/a/b.jpg', None) == {'Referer': 'https://upload.wikimedia.org/'}
    assert with_ref('https://x.org/f', {'Referer': 'https://page/'})['Referer'] == 'https://page/'
    real = '\\\\?\\' + os.path.join(save_dir(DEFAULTS, 'Gambar'), 'wikipedia', 'Donat') + os.sep  # (as gallery-dl gives it)
    assert gallery_dir(SimpleNamespace(pathfmt=SimpleNamespace(realdirectory=real)), DEFAULTS) == 'wikipedia/Donat'
    assert category('a/b.MP4') == 'Video' and category('x.tar.gz') == 'Arsip' and category('x.torrent') == 'Torrent'
    assert category('noext') == 'Lainnya' and save_dir({'folder': 'D:\\d'}, 'Video') == 'D:\\d'
    assert save_dir({'folder': 'D:\\d', 'sort': True}, 'Arsip') == os.path.join('D:\\d', T('Arsip'))
    assert ydl_opts(dict(DEFAULTS, folder='D:\\d', kind='Audio'))['outtmpl'].startswith(os.path.join('D:\\d', T('Musik')))
    mag = 'magnet:?xt=urn:btih:7acf8fb590b2060dd9c3146ef770169d593433b0&dn=debian%20netinst&tr=udp%3A%2F%2Fx'
    assert site_of(f'cek {mag} ya') == (mag, 'torrent', False) and magnet_name(mag) == 'debian netinst'
    assert not MAGNET.search('magnet:?dn=no-hash') and gallery_site('https://example.com/a.jpg') is None
    assert gallery_site('https://id.wikipedia.org/wiki/Donat') and gallery_site('https://x.com/NASA/media') == 'twitter'

    def benc(x):
        if isinstance(x, int):
            return b'i%de' % x
        if isinstance(x, (str, bytes)):
            x = x.encode() if isinstance(x, str) else x
            return b'%d:%s' % (len(x), x)
        if isinstance(x, list):
            return b'l' + b''.join(map(benc, x)) + b'e'
        return b'd' + b''.join(benc(k) + benc(v) for k, v in sorted(x.items())) + b'e'
    tmp = tempfile.mkdtemp()
    try:
        # archives: zip and tar.gz unpack into a new folder; '..' entries never land outside it
        z = os.path.join(tmp, 'pak.zip')
        with zipfile.ZipFile(z, 'w') as f:
            f.writestr('in/a.txt', 'a')
            f.writestr('../evil.txt', 'x')
        assert extract(z) == os.path.join(tmp, 'pak') and open(os.path.join(tmp, 'pak', 'in', 'a.txt')).read() == 'a'
        assert extract(z) == os.path.join(tmp, 'pak (1)') and not os.path.exists(os.path.join(tmp, 'evil.txt'))
        tg = os.path.join(tmp, 't.tar.gz')
        with tarfile.open(tg, 'w:gz') as f:
            info = tarfile.TarInfo('../evil2.txt')
            info.size = 1
            f.addfile(info, io.BytesIO(b'x'))
        try:
            extract(tg)
        except Exception:  # the 'data' filter refuses the escaping member
            pass
        assert not os.path.exists(os.path.join(tmp, 'evil2.txt')) and extract(os.path.join(tmp, 'x.pdf')) is None
        # a local site: a page of links + the files of a torrent (served as its web seed)
        files = {'a.bin': os.urandom(1_500_000), 'docs/b.txt': b'donat\n' * 3000}
        for k, v in files.items():
            os.makedirs(os.path.dirname(os.path.join(tmp, 'site', 'pack', k)), exist_ok=True)
            with open(os.path.join(tmp, 'site', 'pack', k), 'wb') as f:
                f.write(v)
        with open(os.path.join(tmp, 'site', 'index.html'), 'w') as f:
            f.write(f'<a href="pack/a.bin">a</a> <a href="/pack/docs/b.txt">b</a> <a href="#top">x</a> '
                    f'<a href="{mag.replace("&", "&amp;")}">m</a> <img src="//cdn.example.com/p.png"> <a href="pack/a.bin">again</a>')

        class Site(http.server.BaseHTTPRequestHandler):  # static files with Range, as a web seed needs
            def do_GET(self):
                p = os.path.join(tmp, 'site', *urllib.parse.unquote(self.path.split('?')[0]).strip('/').split('/'))
                p = os.path.join(p, 'index.html') if os.path.isdir(p) else p
                if not os.path.isfile(p):
                    return self.send_error(404)
                with open(p, 'rb') as f:
                    data = f.read()
                m = re.match(r'bytes=(\d+)-(\d*)$', self.headers.get('Range') or '')
                a, b = (int(m[1]), int(m[2] or len(data) - 1)) if m else (0, len(data) - 1)
                self.send_response(206 if m else 200)
                if m:
                    self.send_header('Content-Range', f'bytes {a}-{b}/{len(data)}')
                self.send_header('Content-Type', 'text/html' if p.endswith('.html') else 'application/octet-stream')
                self.send_header('Content-Length', str(b - a + 1))
                self.end_headers()
                with contextlib.suppress(OSError):
                    self.wfile.write(data[a:b + 1])

            def log_message(self, *a):
                pass
        srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Site)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f'http://127.0.0.1:{srv.server_port}'
        assert page_links(base + '/') == [base + '/pack/a.bin', base + '/pack/docs/b.txt', mag, 'http://cdn.example.com/p.png']
        blob, plen = b''.join(files.values()), 1 << 16
        tor = benc({'info': {'name': 'pack', 'piece length': plen, 'files': [{'length': len(v), 'path': k.split('/')}
                                                                             for k, v in files.items()],
                             'pieces': b''.join(hashlib.sha1(blob[i:i + plen]).digest() for i in range(0, len(blob), plen))},
                    'url-list': [base + '/']})
        assert torrent_files(tor) == ('pack', [('a.bin', len(files['a.bin']), False), ('docs/b.txt', 18000, False)])
        assert torrent_files(benc({'info': {'name': 'one.iso', 'length': 7}})) == ('one.iso', [('one.iso', 7, False)])
        if not os.path.exists(ARIA2):
            print('(torrent add-on not installed: aria2c test skipped)')
            return
        rows = []
        me = SimpleNamespace(ui=lambda fn, *a, **k: rows.append(k), row=None, seed_watch=None)
        me.torrent_stop = lambda *a: App.torrent_stop(me, *a)

        def run(select=None, cancel_after=None, rate=None):
            out = tempfile.mkdtemp(dir=tmp)
            t = SimpleNamespace(url=base + '/pack.torrent', cancel=False, pause=False, started=time.time(), seeding=False,
                                o={**DEFAULTS, 'folder': out, 'sort': False, 'bt': True, 'select': select, 'seed': 'Tidak',
                                   'rate': rate, 'tdata': base64.b64encode(tor).decode()})  # (as opts() gives it)
            if cancel_after:
                threading.Timer(cancel_after, lambda: setattr(t, 'cancel', True)).start()
            try:
                return App.fetch_torrent(me, t), out
            except Stopped:
                return None, out
        e, out = run()
        assert e['title'] == 'pack' and e['fmt'] == T('TORRENT · {} file', 2) and e['size'] == len(blob), e
        assert all(open(os.path.join(out, 'pack', k), 'rb').read() == v for k, v in files.items())
        assert any(str(r.get('status', '')).startswith('Torrent') for r in rows), rows[-3:]
        e, out = run(select=[2])  # only docs/b.txt
        assert e['path'] == os.path.join(out, 'pack', 'docs', 'b.txt') and e['size'] == 18000, e
        assert open(e['path'], 'rb').read() == files['docs/b.txt']
        e, out = run(cancel_after=1, rate='500 KB/s')  # cancelled half way: what it wrote is gone
        assert e is None and not os.listdir(out), os.listdir(out)
        srv.shutdown()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def selftest():
    global LANG
    for k, en in EN.items():  # every translation keeps the same {} slots as its key
        assert k.count('{}') == en.count('{}'), k
    assert T('Unduhan') == 'Downloads' and T('Gagal: {}', 'x') == 'Failed: x' and T('zzz') == 'zzz'
    LANG = 'Indonesia'
    assert T('Unduhan') == 'Unduhan' and T('Gagal: {}', 'x') == 'Gagal: x' and cut_tag((5, None)) == 'potong 00.05-akhir'
    LANG = 'English'
    assert YT.search('https://youtu.be/dQw4w9WgXcQ?si=x').group(1) == 'dQw4w9WgXcQ'
    assert YT.search('https://music.youtube.com/watch?v=dQw4w9WgXcQ&list=RD').group(1) == 'dQw4w9WgXcQ'
    assert YT.search('https://www.youtube.com/watch?feature=share&v=dQw4w9WgXcQ').group(1) == 'dQw4w9WgXcQ'
    assert YT.search('https://youtube.com/shorts/abcdefghijk').group(1) == 'abcdefghijk'
    assert not YT.search('https://example.com/watch?v=dQw4w9WgXcQ')
    assert yt_url('cek ini https://youtu.be/dQw4w9WgXcQ?si=abc keren') == 'https://www.youtube.com/watch?v=dQw4w9WgXcQ'
    assert yt_url('https://music.youtube.com/watch?v=dQw4w9WgXcQ&list=RD') == 'https://music.youtube.com/watch?v=dQw4w9WgXcQ'
    assert not yt_url('halo dunia')
    a = ydl_opts(dict(DEFAULTS, kind='Audio', afmt='wav'))
    assert a['format'] == 'ba/b' and 'writethumbnail' not in a and a['postprocessors'][0]['preferredcodec'] == 'wav'
    v = ydl_opts(dict(DEFAULTS, res='1080p60 · ~200.0 MB', codec='H.264 (paling kompatibel)'))
    assert v['format_sort'] == ['vcodec:h264', 'res:1080', 'ext:mp4:m4a'] and v['merge_output_format'] == 'mp4'
    assert ydl_opts(DEFAULTS)['format_sort'] == ['ext:mp4:m4a']
    assert ydl_opts(dict(DEFAULTS, folder=''))['outtmpl'].startswith(DEFAULTS['folder'])
    assert not {'cookiesfrombrowser', 'cookiefile'} & (set(ydl_opts(DEFAULTS)) | set(ydl_opts(dict(DEFAULTS, cookies='Tidak'))))
    assert ydl_opts(dict(DEFAULTS, cookies='firefox'))['cookiesfrombrowser'] == ('firefox',)
    assert ydl_opts(dict(DEFAULTS, cookies='helium'))['cookiesfrombrowser'][1].endswith(r'Helium\User Data\Default')
    assert ydl_opts(dict(DEFAULTS, cookies=r'C:\x\cookies.txt'))['cookiefile'] == r'C:\x\cookies.txt'
    assert errmsg(Exception('ERROR: [youtube] x: Sign in to confirm you’re not a bot.')).startswith('YouTube asks for a login')
    assert res_labels({'formats': [{'height': 1080, 'vcodec': 'avc1', 'fps': 60, 'filesize': 100 << 20},
                                   {'height': 720, 'vcodec': 'vp9', 'fps': 30},
                                   {'vcodec': 'none', 'acodec': 'opus', 'filesize': 5 << 20}]}) == ['1080p60 · ~105.0 MB', '720p']
    yt = {'extractor': 'youtube', 'duration': 100, 'formats': [  # sorted worst -> best, as yt-dlp hands them
        {'vcodec': 'none', 'acodec': 'opus', 'filesize': 1 << 20}, {'vcodec': 'none', 'acodec': 'mp4a', 'filesize': 2 << 20},
        {'height': 1080, 'vcodec': 'vp9', 'filesize': 300 << 20, 'protocol': 'https'},
        {'height': 1080, 'vcodec': 'av01', 'filesize': 50 << 20, 'protocol': 'https'},
        {'height': 1080, 'vcodec': 'vp09', 'tbr': 4000, 'protocol': 'm3u8_native'}]}
    assert res_labels(yt) == ['1080p · ~52.0 MB'], res_labels(yt)  # the AV1 that gets picked, not the 300 MB / HLS
    assert all(map(is_leftover, ('.f137.mp4', '.mp4.part', '.f251-drc.webm.part-Frag3', '.mp4.ytdl', '.webp', '.en.vtt')))
    assert not any(map(is_leftover, ('.mp4', '.flac', '.mp3', '.f4v', '.mkv', '.m4a')))
    panel = {'requested_downloads': [{'filepath': 'x.mp4'}], 'ext': 'mp4', 'height': 240, 'id': 'x', 'title': 'x'}
    assert history_entry(SimpleNamespace(o=dict(DEFAULTS), url='u'), panel)['fmt'] == 'MP4 · 240p'
    assert short_date('13 Oct 2026  04:11') == '2026/10/13 04:11' and short_date('2026/10/13 04:11') == '2026/10/13 04:11'
    assert vtuple('2026.10.2') > vtuple('2026.9.30') > vtuple('2026.08.19.232813')
    assert autostart_cmd().endswith('--tray')
    assert site_of('https://youtu.be/dQw4w9WgXcQ?si=x') == ('https://www.youtube.com/watch?v=dQw4w9WgXcQ', 'youtube', False)
    warm_sites()
    assert site_of('lihat https://www.tiktok.com/@u/video/7300000000000000000 ya')[1:] == ('TikTok', False)
    assert site_of('https://vimeo.com/76979871')[1:] == ('vimeo', False)
    for lst in ('https://www.youtube.com/playlist?list=PL1234567890', 'https://www.youtube.com/@channel',
                'https://soundcloud.com/artist/sets/album', 'https://www.tiktok.com/@scout2015'):
        assert site_of(lst)[2] is True, lst
    for no in ('https://www.google.com/search?q=x', 'https://github.com/yt-dlp', 'https://www.youtube.com/', 'teks biasa'):
        assert not site_of(no), no
    assert parse_time('90') == 90 and parse_time('1:30') == 90 and parse_time('1:02:03') == 3723 and parse_time(' ') is None
    for bad in ('1:3:4:5', 'abc', '-5', '1:99x'):
        try:
            parse_time(bad)
            raise AssertionError(bad)
        except ValueError:
            pass
    filetest()
    phase3test()
    assert cut_tag((90, 150)) == 'clip 01.30-02.30' and cut_tag((5, None)) == 'clip 00.05-end'
    c = ydl_opts(dict(DEFAULTS, cut=(90, 150)))
    assert c['outtmpl'].endswith('%(title)s [clip 01.30-02.30].%(ext)s') and c['overwrites'] is True
    pl = ydl_opts(dict(DEFAULTS, playlist=True))
    assert '%(playlist_title|playlist)s' in pl['outtmpl']['default'] and pl['ignoreerrors'] is True
    assert ydl_opts(DEFAULTS)['overwrites'] is True and pl['overwrites'] is False
    assert ydl_opts(DEFAULTS, url='https://youtu.be/x')['format'].startswith('bv*[protocol!*=m3u8]+ba/')
    assert ydl_opts(DEFAULTS, url='https://x.com/a')['format'] == 'bv*+ba/b'
    assert socket.getaddrinfo('localhost', 80)[0][0] == socket.AF_INET  # IPv4 first
    ytdl()
    from yt_dlp.extractor.youtube.jsc._builtin import ejs
    assert ejs.EJSBaseJCP._ENABLE_PREPROCESSED_PLAYER_CACHE, 'QuickJS player cache not enabled'
    from yt_dlp.utils import update_url_query as uq
    from yt_dlp.extractor.youtube import _video
    assert _video.update_url_query is not uq, 'caption URL speed-up not applied'
    u = 'https://www.youtube.com/api/timedtext?v=x&ei=a%2Fb&caps=asr&xoaf=5&hl=en&sparams=ip,ipbits&lang=en&kind=asr&xosf=1&e=&kind=b'
    for q in ({'fmt': 'vtt', 'xosf': []}, {'fmt': 'srv3', 'xosf': [], 'tlang': 'id', 'pot': 'a b/+'}, {'lang': ['x', 'y'], 'n': 5}):
        assert _video.update_url_query(u, q) == uq(u, q), q
    # one size and one 0-100% across video + audio parts
    t, rows = SimpleNamespace(cancel=False, pause=False, last=0, parts={'v': (300, False), 'a': (100, True)}, got={}, peak=0), []
    me = SimpleNamespace(row=None, ui=lambda fn, t, **k: rows.append(k))

    def step(fid, status, **d):
        t.last = 0
        App.hook(me, t, {'status': status, 'filename': 'x.f1.mp4', 'info_dict': {'format_id': fid}, **d})
        return rows[-1]['frac'], rows[-1]['size'], rows[-1]['eta']
    assert step('v', 'downloading', downloaded_bytes=150, total_bytes=300, speed=50) == (150 / 400, human(400), '00:05')
    assert step('v', 'finished', downloaded_bytes=320, total_bytes=320)[:2] == (320 / 420, human(420))
    assert step('a', 'downloading', downloaded_bytes=50, total_bytes_estimate=150, speed=10)[:2] == (370 / 420, human(420))
    assert step('a', 'finished', total_bytes=100) == (1, human(420), '') and rows[-1]['status'] == T('Memproses…')
    r = ydl_opts(dict(DEFAULTS, rate='2 MB/s'))
    assert r['ratelimit'] == 2 << 20 and r['concurrent_fragment_downloads'] == 1 and 'ratelimit' not in ydl_opts(DEFAULTS)
    assert QJS, 'qjs.exe missing (exe: --add-binary, dev: run build.ps1 once)'
    assert FFMPEG and ffmpeg_version(FFMPEG), 'ffmpeg missing/broken (exe: --add-binary, dev: build-ffmpeg.sh)'
    if getattr(sys, 'frozen', False):  # the exe must use what it carries, not something on this PC's PATH
        assert TOOLS and FFMPEG.startswith(TOOLS) and QJS.startswith(TOOLS), (TOOLS, FFMPEG, QJS)
    with ytdl().YoutubeDL({'logger': QUIET}) as y:  # curl_cffi present: TikTok/Dailymotion-style sites work
        assert y._get_available_impersonate_targets(), 'no impersonation targets (curl_cffi missing)'
    print('selftest ok')


def main():
    os.makedirs(THUMBS, exist_ok=True)
    lock = socket.socket()
    try:
        lock.bind(('127.0.0.1', PORT))
    except OSError:  # already running: poke that instance so it shows its window
        socket.create_connection(('127.0.0.1', PORT), timeout=2).close()
        return
    lock.listen()
    app = App(lock)
    with contextlib.suppress(ImportError):  # single-file exe: drop the "unpacking" splash once the window is up
        import pyi_splash
        pyi_splash.close()
    app.root.mainloop()


if __name__ == '__main__':
    selftest() if '--test' in sys.argv else main()
