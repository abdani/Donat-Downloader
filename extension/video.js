// A "Download" button over every video the pointer is on (players often lay their controls over the <video>, so the
// pointer position decides, not the element under it), and Alt+click on a link = the browser downloads it itself.
(() => {
  if (window.__donat) return;
  window.__donat = true;
  const t = k => chrome.i18n.getMessage(k);

  addEventListener('click', e => {
    const a = e.target.closest && e.target.closest('a[href]');
    if (a && e.altKey) return void chrome.runtime.sendMessage({alt: a.href});
    if (a && /^magnet:/i.test(a.href) && e.button === 0) {  // a magnet goes to Donat; not running -> as before
      e.preventDefault();
      e.stopPropagation();
      chrome.runtime.sendMessage({magnet: a.href}, r => { if (!(r && r.ok)) location.href = a.href; });
    }
  }, true);
  // the link grabber (context menu / popup): every link as the page shows it now, scripts' links included
  chrome.runtime.onMessage.addListener((m, sender, reply) => {
    if (m.links) reply([...new Set([...document.links].map(a => a.href))]);
  });

  const host = document.createElement('div');
  const root = host.attachShadow({mode: 'closed'});  // the page's CSS can't restyle it, nor its scripts reach it
  root.innerHTML = `<style>
    button{all:initial;position:fixed;z-index:2147483647;display:none;align-items:center;gap:7px;cursor:pointer;
      padding:6px 13px 6px 8px;border-radius:999px;border:1.5px solid #F472B6;background:rgba(28,28,28,.9);color:#fff;
      font:600 13px "Segoe UI",system-ui,sans-serif;box-shadow:0 2px 12px rgba(0,0,0,.45)}
    button:hover{background:#F472B6;color:#1c1c1c}
    svg{width:18px;height:18px;flex:none}</style>
    <button><svg viewBox="0 0 24 24"><circle cx="12" cy="12.6" r="10.6" fill="#C8803E"/><circle cx="12" cy="11.4" r="10.4"
      fill="#F472B6"/><circle cx="12" cy="10.8" r="3.4" fill="#1c1c1c"/><circle cx="7" cy="6.5" r="1" fill="#FDE68A"/>
      <circle cx="17" cy="6.3" r="1" fill="#93C5FD"/><circle cx="18.2" cy="13" r="1" fill="#fff"/></svg><span></span></button>`;
  const btn = root.querySelector('button'), label = root.querySelector('span');
  let video = null, last = 0;

  // a post's own link, as the site writes it: Instagram /p/ and /reel/ (also /<user>/p/…), X /status/, TikTok
  // /@user/video/, Facebook /videos/ /reel/ /watch, YouTube /watch /shorts/, any /posts/
  const POST = /^\/([\w.]+\/)?(p|reel|tv)\/[\w-]+\/?$|\/status\/\d+|^\/@[\w.-]+\/video\/\d+|\/videos?\/\d+|^\/(watch|reel)\b|^\/shorts\/|\/posts\//;

  function permalink(v) {  // a blob: video in a feed -> its own post (the page itself is the whole feed)
    for (let e = v.parentElement; e && e !== document.body; e = e.parentElement) {  // nearest container first
      const links = [...e.querySelectorAll('a[href]')].filter(a => a.host === location.host && POST.test(a.pathname + a.search));
      if (links.length) return (links.find(a => a.querySelector('time')) || links[0]).href;  // the timestamp link, ideally
    }
    return null;
  }

  btn.addEventListener('click', e => {
    e.preventDefault();
    e.stopPropagation();
    const v = video, src = v.currentSrc || v.src;
    chrome.runtime.sendMessage({video: src, frame: location.href, post: /^https?:/.test(src) ? null : permalink(v)}, r => {
      label.textContent = t(r && r.ok ? 'sent' : 'notRunning');
      setTimeout(() => { label.textContent = t('button'); }, 2500);
    });
  }, true);

  function under(x, y) {  // the (visible, big enough) video at this point
    return [...document.querySelectorAll('video')].find(v => {
      const r = v.getBoundingClientRect();
      return r.width >= 160 && r.height >= 90 && x >= r.left && x <= r.right && y >= r.top && y <= r.bottom;
    });
  }

  function place(x, y) {
    const b = btn.getBoundingClientRect();
    const onBtn = video && b.width && x >= b.left && x <= b.right && y >= b.top && y <= b.bottom;
    video = onBtn ? video : under(x, y);
    if (!video) return void (btn.style.display = 'none');
    const parent = document.fullscreenElement || document.documentElement;
    if (host.parentNode !== parent) parent.appendChild(host);
    if (!label.textContent) label.textContent = t('button');
    btn.style.display = 'flex';
    const r = video.getBoundingClientRect();  // anchored by its right edge: no width to measure
    btn.style.right = `${document.documentElement.clientWidth - r.right + 12}px`;
    btn.style.top = `${Math.max(r.top, 0) + 12}px`;
  }

  // placed right in the event, at most every 40 ms: requestAnimationFrame stalls while the browser window is partly
  // covered, which left the button where the video was before the page re-laid out
  addEventListener('mousemove', e => {
    if (e.timeStamp - last < 40) return;
    last = e.timeStamp;
    place(e.clientX, e.clientY);
  }, {capture: true, passive: true});
  addEventListener('pointerdown', e => place(e.clientX, e.clientY), true);  // (a click without a move first)
})();
