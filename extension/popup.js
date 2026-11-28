const $ = id => document.getElementById(id), t = k => chrome.i18n.getMessage(k);
document.querySelectorAll('[data-i18n]').forEach(e => { e.textContent = t(e.dataset.i18n); });

function status(on) {
  $('status').textContent = t(on ? 'on' : 'off');
  $('status').className = on ? 'on' : 'off';
}
chrome.runtime.sendMessage({ping: 1}, r => status(r && r.ok));
chrome.storage.local.get('capture', s => { $('capture').checked = s.capture !== false; });
$('capture').onchange = e => chrome.storage.local.set({capture: e.target.checked});

function size(n) {
  return !n ? '' : n < 1 << 20 ? `${(n / 1024).toFixed(0)} KB` : `${(n / (1 << 20)).toFixed(1)} MB`;
}

function go(url, page, title) {  // to Donat's link box (it opens with the format/file panel)
  chrome.runtime.sendMessage({open: url, page, title}, r => r && r.ok ? window.close() : status(false));
}

chrome.tabs.query({active: true, currentWindow: true}, ([tab]) => {
  $('page').onclick = () => go(tab.url, tab.url, tab.title);
  $('grab').onclick = () => chrome.runtime.sendMessage({grab: tab.id}, r => r && r.ok ? window.close() : status(false));
  chrome.runtime.sendMessage({media: tab.id}, list => {
    $('empty').hidden = list.length > 0;
    for (const m of list.slice().reverse()) {  // newest first
      const li = document.createElement('li');
      li.title = m.url;
      li.innerHTML = '<span class="kind"></span><span class="name"></span><span class="size"></span>';
      li.querySelector('.kind').textContent = t(m.kind);
      li.querySelector('.name').textContent = m.name;
      li.querySelector('.size').textContent = size(m.size);
      li.onclick = () => go(m.url, tab.url, tab.title);
      $('list').appendChild(li);
    }
  });
});
