"""HTML for the phone upload page (Chatbox flow)."""

UPLOAD_PAGE = """<!doctype html>
<html lang="zh-CN"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#15171c">
<link rel="manifest" href="/manifest.webmanifest?token=__TOKEN_URL__">
<link rel="icon" type="image/png" href="/icon-192.png?token=__TOKEN_URL__">
<title>上传图片 · ark-image</title>
<style>
 :root { color-scheme: dark; }
 * { box-sizing: border-box; }
 body { margin:0; padding:24px 18px 60px; font:16px/1.5 -apple-system,
        BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;
        background:#15171c; color:#e7e9ee; }
 h1 { font-size:19px; margin:0 0 4px; }
 p.sub { color:#8b93a3; font-size:13px; margin:0 0 22px; }
 .drop { display:block; border:2px dashed #3a4150; border-radius:14px;
         padding:34px 16px; text-align:center; color:#98a1b3; margin-bottom:16px; }
 .drop.has { border-color:#4b8bf5; color:#c9d6ee; }
 input[type=file] { display:none; }
 button { width:100%; padding:15px; border:0; border-radius:12px;
          font-size:16px; font-weight:600; background:#2f6fed; color:#fff; }
 button:disabled { background:#2a3242; color:#69748a; }
 .msg { margin-top:18px; padding:14px; border-radius:12px; font-size:14px;
        white-space:pre-wrap; word-break:break-all; display:none; }
 .msg.err { background:#3a1e22; color:#ffb4b4; display:block; }
 .msg.ok  { background:#16301f; color:#a8e6bd; display:block; }
 .path { margin-top:10px; padding:12px; border-radius:10px; background:#0e1116;
         border:1px solid #2a3242; font:13px/1.45 ui-monospace,Menlo,monospace;
         color:#9fc2ff; word-break:break-all; cursor:pointer;
         user-select:all; -webkit-user-select:all; }
 .hint { margin-top:8px; font-size:12px; color:#8b93a3; }
 .copy { margin-top:10px; padding:11px; font-size:14px; background:#243044; }
 h2 { font-size:14px; color:#8b93a3; margin:30px 0 10px; font-weight:600; }
 .recent { list-style:none; margin:0; padding:0; }
 .recent li { padding:11px 12px; border-radius:10px; background:#1b1f27;
              margin-bottom:8px; font-size:13px; display:flex; flex-wrap:wrap;
              justify-content:space-between; gap:10px; align-items:center; }
 .recent .path { flex:1 0 100%; margin-top:2px; font-size:12px; }
 .recent .name { min-width:0; flex:1 1 0%; }
 .recent .name b { font-weight:500; display:block; overflow:hidden;
                   text-overflow:ellipsis; white-space:nowrap; }
 .recent span { color:#7d8698; font:12px ui-monospace,monospace; }
 .recent button { width:auto; flex:0 0 auto; white-space:nowrap;
                  padding:7px 12px; font-size:13px; background:#2a3242; }
</style></head><body>
<h1>上传图片</h1>
<p class="sub">选一张照片传到这里，然后回到 Chatbox 说「用刚上传的图」。</p>

<p class="hint" id="installHint" hidden>想更快：在浏览器菜单里选「安装应用 / 添加到主屏幕」，以后在相册里点「分享」→「上传图片」就能直接传，不用打开网页选文件。</p>
<p class="hint" id="appConfig" hidden><a id="appConfigLink" href="#" style="color:#7fb0ff">已安装 Ark 上传 App？点这里自动填入服务器地址和 Token</a></p>

<label class="drop" id="drop">
  <input type="file" id="file" accept="image/*">
  <div id="pick">点击选择照片</div>
</label>
<button id="go" disabled>上传</button>

<div class="msg" id="msg"></div>

<h2>最近上传</h2>
<ul class="recent" id="recent"><li><span>加载中…</span></li></ul>

<script>
const TOKEN = __TOKEN__;
const fileInput = document.getElementById('file');
const drop = document.getElementById('drop');
const pick = document.getElementById('pick');
const go = document.getElementById('go');
const msg = document.getElementById('msg');

function esc(s) {
  return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;')
                  .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

function fmtSize(n) {
  if (n < 1024) return n + ' B';
  if (n < 1024 * 1024) return (n / 1024).toFixed(0) + ' KB';
  return (n / 1048576).toFixed(1) + ' MB';
}

fileInput.addEventListener('change', () => {
  const f = fileInput.files[0];
  if (!f) return;
  pick.textContent = f.name + '  (' + fmtSize(f.size) + ')';
  drop.classList.add('has');
  go.disabled = false;
  uploadFile(f);                 // auto-upload: one tap instead of two
});

function show(html, cls) {
  msg.innerHTML = html;
  msg.className = 'msg ' + cls;
  msg.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}

// Copying on mobile needs care: navigator.clipboard rejects with
// "Document is not focused" inside some webviews, which used to fail silently.
// Fall back to the selection-based API, and if both fail say so instead of
// leaving the button looking dead.
async function copyText(text) {
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch (e) { /* try the legacy path */ }
  try {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.setAttribute('readonly', '');
    ta.style.position = 'fixed';
    ta.style.top = '0';
    ta.style.left = '0';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.focus();
    ta.select();
    ta.setSelectionRange(0, ta.value.length);
    const ok = document.execCommand('copy');
    ta.remove();
    if (ok) return true;
  } catch (e) { /* give up */ }
  return false;
}

function selectForManualCopy(el) {
  try {
    const range = document.createRange();
    range.selectNodeContents(el);
    const sel = window.getSelection();
    sel.removeAllRanges();
    sel.addRange(range);
  } catch (e) {}
}

async function copyFrom(el) {
  const text = el.getAttribute('data-path');
  if (!text) return;
  const label = el.textContent;
  const item = el.closest('li') || msg;
  const pathEl = item.querySelector('.path');

  // Immediate feedback: execCommand can block for many seconds inside some
  // webviews, and a button that never acknowledges the tap reads as broken.
  el.textContent = '复制中…';

  const ok = await Promise.race([
    copyText(text),
    new Promise(r => setTimeout(() => r(false), 1500)),
  ]);

  if (ok) {
    el.textContent = '已复制';
  } else {
    // Reveal the raw path and select it, so a long press offers Copy.
    if (pathEl) {
      pathEl.hidden = false;
      selectForManualCopy(pathEl);
    }
    el.textContent = '长按复制';
  }
  setTimeout(() => { el.textContent = label; }, 3000);
}

// One delegated handler: covers items rendered later and avoids inline
// handlers, whose string escaping previously mangled Windows paths.
document.addEventListener('click', (ev) => {
  const el = ev.target.closest('[data-path]');
  if (!el) return;
  ev.preventDefault();
  if (el.classList.contains('path')) {
    selectForManualCopy(el);
    return;                       // tapping the path itself just selects it
  }
  copyFrom(el);
});

function successHtml(ref) {
  return '<b>上传成功 ✓</b>' +
    '<div class="hint" style="margin-top:8px;font-size:14px;color:#cfe8d8">' +
    '回到 Chatbox，直接说：<b>用刚上传的图，把它……</b></div>' +
    '<div class="path" data-path="' + esc(ref || '') + '">' + esc(ref || '') + '</div>' +
    '<button class="copy" data-path="' + esc(ref || '') + '">复制引用</button>' +
    '<div class="hint">这是给 ark_* 工具用的服务器引用，不是文件路径；助手会自动取最新上传的那张。</div>';
}

async function uploadFile(f) {
  if (!f) return;
  go.disabled = true;
  go.textContent = '上传中…';
  try {
    const r = await fetch('/upload?token=' + encodeURIComponent(TOKEN), {
      method: 'POST',
      headers: { 'Authorization': 'Bearer ' + TOKEN,
                 'Content-Type': f.type || 'application/octet-stream' },
      body: f
    });
    const j = await r.json();
    if (!r.ok || !j.ok) throw new Error(j.error || ('HTTP ' + r.status));
    show(successHtml(j.ref), 'ok');
    loadRecent();
  } catch (e) {
    show('上传失败：' + e.message, 'err');
  } finally {
    go.disabled = false;
    go.textContent = '上传';
  }
}

go.addEventListener('click', () => uploadFile(fileInput.files[0]));

async function loadRecent() {
  try {
    const r = await fetch('/recent?token=' + encodeURIComponent(TOKEN));
    const j = await r.json();
    const ul = document.getElementById('recent');
    if (!j.ok || !j.files.length) {
      ul.innerHTML = '<li><span>还没有上传过图片</span></li>';
      return;
    }
    ul.innerHTML = j.files.map(f =>
      '<li><div class="name"><b>' + esc(f.filename) + '</b><span>' +
      fmtSize(f.bytes) + '</span></div>' +
      '<button data-path="' + esc(f.ref || '') + '">复制</button>' +
      '<div class="path" hidden data-path="' + esc(f.ref || '') + '">' +
      esc(f.ref || '') + '</div></li>'
    ).join('');
  } catch (e) {}
}

// After an Android share-target upload we arrive here with ?uploaded=N.
const params = new URLSearchParams(location.search);
if (params.get('uploaded')) {
  show('<b>已收到分享的图片 ✓</b>' +
    '<div class="hint" style="margin-top:8px;font-size:14px;color:#cfe8d8">' +
    '回到 Chatbox，直接说：<b>用刚上传的图，把它……</b></div>', 'ok');
}

// Make the page installable and show the "add to home screen" hint on phones.
if (!window.matchMedia || !window.matchMedia('(display-mode: standalone)').matches) {
  document.getElementById('installHint').hidden = false;
}
// Hand the server URL + upload token to the optional Ark 上传 Android app.
if (/Android/i.test(navigator.userAgent)) {
  document.getElementById('appConfig').hidden = false;
  document.getElementById('appConfigLink').href =
    'arkupload://setup?server=' + encodeURIComponent(location.origin) +
    '&token=' + encodeURIComponent(TOKEN);
}
if ('serviceWorker' in navigator) {
  navigator.serviceWorker.register('/sw.js?token=' + encodeURIComponent(TOKEN), { scope: '/' })
    .catch(() => {});
}

loadRecent();
</script>
</body></html>
"""
