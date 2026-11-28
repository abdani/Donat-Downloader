// Donat Downloader extension: browser downloads, media playing in a tab, the video button and the context menu all
// go to the app at 127.0.0.1:51677 (it only accepts this extension's Origin). App not running -> the browser keeps
// its download as usual.
const APP = 'http://127.0.0.1:51677/';
const MB = 1 << 20;
const skip = new Map();  // url -> time of an Alt+click: the browser downloads that one itself
// tabId -> [{url, kind, size, name}]; mirrored to session storage because the browser stops this worker when idle
const media = chrome.storage.session.get('media').then(r => r.media || {});

async function post(path, msg) {  // -> the app's JSON reply, or null when Donat isn't running
  try {
    const r = await fetch(APP + path, {method: 'POST', body: JSON.stringify(msg || {})});
    return r.ok ? await r.json() : null;
  } catch (e) {
    return null;
  }
}

async function headersFor(url, page) {  // what the browser itself sends: login cookies, the page, its identity
  const h = {'User-Agent': navigator.userAgent};
  const cookies = await chrome.cookies.getAll({url}).catch(() => []);
  if (cookies.length) h.Cookie = cookies.map(c => `${c.name}=${c.value}`).join('; ');
  if (/^https?:/.test(page || '')) h.Referer = page;
  return h;
}

// open = show it in Donat's link box; download = start right away. title: the tab's, names CDN files whose own
// names are gibberish ('AQOXgk5Rysv….mp4' -> 'Stories • Instagram 2026-11-29 00.13.44.mp4')
async function send(url, page, mode = 'open', title = '') {
  return post('add', {url, mode, title, headers: await headersFor(url, page)});
}

// ---- downloads: taken over unless small (< 1 MB), Alt+clicked, turned off, or Donat can't fetch it itself ----
chrome.downloads.onDeterminingFilename.addListener((item, suggest) => {
  take(item).then(taken => taken || suggest());
  return true;  // the filename is suggested asynchronously
});

async function take(item) {
  // the link as clicked, not where it redirected: signed CDN links expire (GitHub's in ~1 h), a resume tomorrow
  // follows the redirect again
  const url = /^https?:/.test(item.url) ? item.url : item.finalUrl;
  const size = item.totalBytes > 0 ? item.totalBytes : item.fileSize;
  const torrent = item.mime === 'application/x-bittorrent' || /\.torrent$/i.test(item.filename || new URL(url).pathname);
  const {capture = true} = await chrome.storage.local.get('capture');
  if (!capture || !/^https?:/.test(url) || item.byExtensionId || (size > 0 && size < MB && !torrent)) return false;
  if ([item.url, url].some(u => Date.now() - (skip.get(u) || 0) < 10000)) return false;
  const r = await send(url, item.referrer, 'download');
  if (!r || !r.ok) return false;  // not running, or a link only this browser session can fetch: browser keeps it
  await chrome.downloads.cancel(item.id).catch(() => {});
  chrome.downloads.erase({id: item.id});
  return true;
}

// ---- media playing in a tab: whole video/audio files and stream playlists (not their segments) ----
chrome.webRequest.onResponseStarted.addListener(d => {
  if (d.tabId < 0 || d.statusCode >= 400) return;
  const h = n => (d.responseHeaders.find(x => x.name.toLowerCase() === n) || {}).value || '';
  const u = new URL(d.url), type = h('content-type').toLowerCase();
  const size = +((h('content-range').match(/\/(\d+)$/) || [])[1] || h('content-length') || 0);
  const stream = /mpegurl|dash\+xml/.test(type) || /\.(m3u8|mpd)$/i.test(u.pathname);
  const file = /^(video|audio)\//.test(type) && size >= MB && !/\.(ts|m4s|aac)$/i.test(u.pathname) &&
      !u.hostname.endsWith('googlevideo.com');  // YouTube's pieces: its video button sends the page instead
  if (!stream && !file) return;
  let name = u.pathname.split('/').pop() || u.hostname;
  try { name = decodeURIComponent(name); } catch (e) {}
  remember(d.tabId, {url: d.url, kind: stream ? 'stream' : type.split('/')[0], size: stream ? 0 : size, name});
}, {urls: ['<all_urls>']}, ['responseHeaders']);

async function remember(tab, m) {
  const all = await media, list = all[tab] = all[tab] || [];
  if (list.some(x => x.url === m.url)) return;
  list.push(m);
  if (list.length > 30) list.shift();
  chrome.storage.session.set({media: all});
  chrome.action.setBadgeBackgroundColor({tabId: tab, color: '#F472B6'});
  chrome.action.setBadgeText({tabId: tab, text: String(list.length)});
}

async function forget(tab) {
  const all = await media;
  delete all[tab];
  chrome.storage.session.set({media: all});
}
chrome.tabs.onUpdated.addListener((tab, change) => change.status === 'loading' && change.url && forget(tab));
chrome.tabs.onRemoved.addListener(forget);

// ---- context menu on links, videos, audio, images and pages ----
chrome.runtime.onInstalled.addListener(() => {
  chrome.contextMenus.create(
      {id: 'donat', title: chrome.i18n.getMessage('menu'), contexts: ['link', 'video', 'audio', 'image', 'page']});
  chrome.contextMenus.create({id: 'donat-grab', title: chrome.i18n.getMessage('grab'), contexts: ['page']});
});
chrome.contextMenus.onClicked.addListener((info, tab) => info.menuItemId === 'donat-grab' ? grab(tab) : menu(info, tab));

function menu(info, tab) {  // a blob: video (YouTube & co.) -> its page, which yt-dlp understands
  const src = /^https?:/.test(info.srcUrl || '') ? info.srcUrl : null;
  return send(info.linkUrl || src || info.frameUrl || info.pageUrl, info.pageUrl, 'open', tab && tab.title);
}

async function grab(tab) {  // every link on the page (as the page shows them now) -> Donat's link grabber
  const links = await chrome.tabs.sendMessage(tab.id, {links: 1}, {frameId: 0}).catch(() => null);
  if (!links) return null;
  return post('grab', {links, page: tab.url, headers: await headersFor(tab.url, tab.url)});
}

// ---- messages from the video button (video.js) and the popup ----
chrome.runtime.onMessage.addListener((m, sender, reply) => {
  const page = sender.tab && sender.tab.url;
  if (m.alt) return void skip.set(m.alt, Date.now());
  // a blob: video (Instagram & co. stream it) -> its post if the button found one, else the page/frame it plays in
  if (m.video) send(/^https?:/.test(m.video) ? m.video : m.post || m.frame, page || m.frame, 'open', sender.tab && sender.tab.title).then(reply);
  else if (m.open) send(m.open, m.page, 'open', m.title).then(reply);
  else if (m.magnet) post('add', {url: m.magnet}).then(reply);
  else if (m.grab) chrome.tabs.get(m.grab).then(grab).then(reply);
  else if (m.media) media.then(all => reply(all[m.media] || []));
  else if (m.ping) post('ping').then(reply);
  return true;  // replies asynchronously
});
