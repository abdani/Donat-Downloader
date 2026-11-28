<h1 align="center">Donat Downloader</h1>

<p align="center">
  <b>One app for everything you download:</b> video, music, files, torrents and image galleries<br>
  from YouTube and 1,700+ other sites. Just Copy - Notif on tray card, pick a format, done.
</p>

<p align="center">
  🎬 <b>Video</b> MP4 · MKV · WebM up to 4K (H.264, VP9, AV1) &nbsp;·&nbsp; 🎵 <b>Audio</b> MP3 · FLAC · M4A · Opus · WAV<br>
  ✨ <b>New in v1.1:</b> browser extension · torrents · image galleries · any file · link grabber · scheduler
</p>

<p align="center">
  <a href="../../releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/abdani/Donat-Downloader?style=for-the-badge&label=Release&color=F472B6"></a>
  <img alt="Windows 10/11" src="https://img.shields.io/badge/Windows-10%20%7C%2011-0078D4?style=for-the-badge&logo=windows11&logoColor=white">
  <img alt="Python 3.12" src="https://img.shields.io/badge/Python-3.12-3776AB?style=for-the-badge&logo=python&logoColor=white">
  <img alt="Powered by yt-dlp" src="https://img.shields.io/badge/yt--dlp-1%2C700%2B%20sites-F472B6?style=for-the-badge">
  <img alt="MIT License" src="https://img.shields.io/badge/License-MIT-22C55E?style=for-the-badge">
</p>

<p align="center">
  <a href="https://abdani.github.io/Donat-Downloader/"><b>🌐 Homepage</b></a> ·
  <a href="../../releases/latest/download/Donat-Downloader.exe"><b>⬇ Download Donat-Downloader.exe</b></a> ·
  single exe, nothing else to install
</p>

![Donat Downloader: dashboard, downloads and the tray card after copying a link](docs/images/hero.png?v=3)

## Features

| Feature | Details |
| --- | --- |
| **Copy → download** | Just copy a link (<kbd>Ctrl</kbd>+<kbd>C</kbd>). A notification pops up from the tray automatically. Click **Download with Donat Downloader**, pick a format, done. |
| **1,700+ sites** | YouTube, TikTok, Instagram, X, SoundCloud, Bandcamp and more, via [yt-dlp](https://github.com/yt-dlp/yt-dlp). Playlists and channels go into their own folder. |
| **Any file** | Direct links (zip, exe, iso, pdf…) through Donat's own multi-connection engine |
| **Browser extension** | Chrome, Edge and other Chromium browsers: takes over browser downloads (1 MB and up), adds a **Download** button on videos, lists media playing on the page, right-click menu. <kbd>Alt</kbd>+click keeps a download in the browser. |
| **Torrents** | Magnet links and `.torrent` files: pick the files, optional seeding. Uses the aria2 add-on (± 5 MB), installed from Settings. |
| **Image galleries** | Profiles, albums and posts (Instagram, X, Pinterest, Reddit…) via [gallery-dl](https://github.com/mikf/gallery-dl) |
| **Link grabber** | Collects every link on a page, then tick the ones you want |
| **Scheduler** | Starts the queue at a set time, then sleeps or shuts down the PC when everything is done |
| **Tidy folders** | Sorts files into Video, Music, Images, Documents, Programs and Archives. Can unpack `.zip`/`.tar.gz` (`.7z`/`.rar` with 7-Zip). |
| **Video** | MP4, MKV or WebM, up to 2160p, with H.264, VP9 or AV1 |
| **Audio** | MP3 (128–320 kbps), M4A, Opus, FLAC or WAV |
| **Exact sizes** | The panel shows the real size of the file it will download |
| **Clips** | Download only part of a video, e.g. `1:30` to `2:45` |
| **Speed** | Parallel connections, simultaneous downloads, pause/resume, optional speed limit. The queue survives closing the app, a crash or a shutdown. |
| **History** | Thumbnails and search. Right-click to open, show in folder, copy link, re-download or recycle the file. |
| **Embedding** | Cover art, metadata, optional Indonesian/English subtitles |
| **Tray** | Starts with Windows into the tray, shows progress there, accepts drag-and-dropped links |
| **YouTube login** | Only when YouTube asks: reuses your browser login or a `cookies.txt` file |
| **Look** | Light, dark or system theme, in English or Indonesian |
| **Self-contained** | One ~35 MB exe with FFmpeg, QuickJS, gallery-dl and the browser extension inside. yt-dlp updates itself, checksum-verified. |

## Screenshots

<p align="center">
  <img src="docs/images/downloads.png?v=2" alt="Downloads: a video, an MP3, a zip, a torrent, an image gallery, a PDF and a scheduled exe" width="900"><br>
  <b>One queue for everything</b><br>
  A video, an MP3, a zip, a torrent, an Instagram gallery, a PDF and a program scheduled for 01:00, side by side. Paste a link at the top and choose the format right there.
</p>

<p align="center">
  <img src="docs/images/clipboard-card.png?v=2" alt="Clipboard card" width="480"><br>
  <b>Copied a link?</b><br>
  A card pops up above the tray with the title and thumbnail. One click opens the format panel.
</p>

<p align="center">
  <img src="docs/images/dashboard.png?v=2" alt="History with videos, music, archives, a torrent, a gallery, a PDF and a program" width="900"><br>
  <b>History of every file type</b><br>
  Every finished download with its thumbnail, format, size and date. Double-click to open it, or search by title or channel.
</p>

<p align="center">
  <img src="docs/images/categories.png?v=2" alt="The history filtered by file type" width="900"><br>
  <b>Filter by file type</b><br>
  Show only videos, music, images, documents, programs, archives or torrents.
</p>

<p align="center">
  <img src="docs/images/context-menu.png?v=2" alt="Right-click menu on the history" width="900"><br>
  <b>Right-click menu</b><br>
  Open the file, show it in its folder, copy the link, download it again in another format, or send it to the Recycle Bin.
</p>

<p align="center">
  <img src="docs/images/settings.png?v=2" alt="Settings, General tab" width="900"><br>
  <b>Settings</b><br>
  Connections, simultaneous downloads, speed limit, YouTube login, theme and language. More tabs for formats, updates, the browser extension, files and torrents.
</p>

<p align="center">
  <img src="docs/images/dashboard-light.png?v=2" alt="Dashboard in the light theme" width="900"><br>
  <b>Light theme</b><br>
  Follows Windows, or pick light or dark yourself.
</p>

## Usage

1. Download `Donat Downloader.exe` from [Releases](../../releases/latest) and run it. It needs Windows 10 or 11, 64-bit.
2. Copy a video link (<kbd>Ctrl</kbd>+<kbd>C</kbd>) from your browser or any app. A notification pops up from the tray automatically, so there is no need to open Donat first. Click **Download with Donat Downloader**.
   You can also paste the link into **Downloads**, or drag it onto the window.
3. Pick mode, resolution and format, then press **Download**.

Files are saved to `Downloads\Donat Downloader` by default. You can change the folder in **Settings**.

### Browser extension (optional)

<p align="center">
  <img src="docs/images/extension.png" alt="The extension: a Download button on a video and its popup listing the media on the page" width="900"><br>
  A <b>Download</b> button on every video, the media playing on the page in one list, and browser downloads taken over. Links sent from the browser bring its login along (Instagram stories, private posts).
</p>

1. In Donat, open **Settings → Browser extension → Open extension folder**.
2. In the browser, open `chrome://extensions` (Edge: `edge://extensions`) and turn on **Developer mode**.
3. Click **Load unpacked** and pick that folder.

Donat has to be running. When it isn't, the browser simply downloads files itself as usual.

On the first launch Windows SmartScreen may warn about an unknown publisher, because the exe isn't code-signed. Choose **More info → Run anyway**.

## Build from source

You need Python 3.12 on Windows, and WSL (Ubuntu) for the one-time FFmpeg build.

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\python donat_downloader.pyw          # run from source
.\.venv\Scripts\python donat_downloader.pyw --test   # self-test
.\build.ps1                                          # -> dist\Donat Downloader.exe
.\.venv\Scripts\python -I tools\screenshots.py       # app screenshots with demo data -> docs\images
.\.venv\Scripts\python -I tools\extension_shots.py   # extension screenshots (Edge, throwaway profile)
.\.venv\Scripts\python -I tools\hero.py              # README/homepage banner -> docs\images\hero.png
```

`build.ps1` does the following:
- cross-compiles a minimal FFmpeg with `build-ffmpeg.sh` (only on the first run);
- fetches a pinned, checksum-verified QuickJS;
- bundles everything into a single exe with PyInstaller;
- runs the self-test inside the finished exe.

## Built with

| Component | Purpose | License |
| --- | --- | --- |
| [yt-dlp](https://github.com/yt-dlp/yt-dlp) | Download engine | Unlicense |
| [FFmpeg](https://ffmpeg.org) | Merging, conversion, clips | LGPL 2.1+ (with LAME: LGPL, Opus: BSD) |
| [QuickJS-ng](https://github.com/quickjs-ng/quickjs) | Solves YouTube's JavaScript challenges | MIT |
| [gallery-dl](https://github.com/mikf/gallery-dl) | Image galleries and profiles | GPL-2.0 |
| [aria2](https://github.com/aria2/aria2) | Torrents (optional add-on, fetched from its official release on request, sha256-pinned) | GPL-2.0+ |
| [Sun Valley ttk](https://github.com/rdbende/Sun-Valley-ttk-theme) | Modern look for Tkinter | MIT |
| [Pillow](https://python-pillow.org), [pystray](https://github.com/moses-palmer/pystray), [tkinterdnd2](https://github.com/Eliav2/tkinterdnd2) | Thumbnails, tray icon, drag & drop | MIT-CMU, LGPL-3.0, MIT |
| [curl_cffi](https://github.com/lexiforest/curl_cffi) | Browser impersonation for sites that require it (e.g. TikTok, Dailymotion) | MIT |
| [Python](https://www.python.org) + Tkinter ([Tcl/Tk](https://www.tcl-lang.org)) | The app and its interface | PSF-2.0, Tcl/Tk license (BSD-style) |
| [PyInstaller](https://pyinstaller.org) | Packs everything into the single exe | GPL-2.0 with bootloader exception |

The bundled FFmpeg is built from unmodified sources by [`build-ffmpeg.sh`](build-ffmpeg.sh), without `--enable-gpl`.

## Disclaimer

Download only content you have the right to download, and respect each site's terms of service. The screenshots show Blender Studio open movies (CC BY).

## License

[MIT](LICENSE) © 2026 Dani Abdani
