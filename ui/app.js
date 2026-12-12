'use strict';
/* WitAnime Downloader & Media Manager - front-end.
 * Unified downloader UI: source selection, shared search, show workflow,
 * subtitle discovery, storage-aware episode selection, settings and wizard.
 * Connects to Python app_backend.Api via window.pywebview.api.
 */

// ---------------------------------------------------------------------------------------- helpers
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const icon = (n, cls = '') => `<svg class="i ${cls}" aria-hidden="true"><use href="#i-${n}"/></svg>`;
const sleep = ms => new Promise(r => setTimeout(r, ms));
const debounce = (fn, ms) => { let t; const wrapped = (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; wrapped.cancel = () => { clearTimeout(t); t = null; }; return wrapped; };
async function call(name, ...args) {
  try { return await window.pywebview.api[name](...args); }
  catch (e) { return { ok: false, error: 'The program could not be reached (' + (e && e.message || e) + ').' }; }
}
function fmtSize(b) {
  if (!b) return '';
  const u = ['B', 'KB', 'MB', 'GB', 'TB']; let i = 0, v = b;
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return (v >= 100 || i < 2 ? v.toFixed(0) : v.toFixed(1)) + ' ' + u[i];
}
const fmtMB = mb => mb >= 1024 ? (mb / 1024).toFixed(2) + ' GB' : mb.toFixed(1) + ' MB';
const pad2 = n => String(n).padStart(2, '0');
const plural = (n, one, many) => `${n} ${n === 1 ? one : (many || one + 's')}`;
const WIT_RE = /https?:\/\/[^\/\s]+\/(?:watch|episode)\/([^\/?#\s]+)\/(\d+)/;
function parseWitUrl(str) {
  if (!str) return null;
  let u = String(str).trim();
  if (!u) return null;
  if (!/^https?:\/\//i.test(u) && /^(?:www\.)?[a-zA-Z0-9-]+\.[a-zA-Z]{2,}\//i.test(u)) {
    u = 'https://' + u;
  }
  const watchMatch = u.match(/https?:\/\/[^\/\s]+\/(?:watch|episode)\/([^\/?#\s]+)(?:\/(\d+))?/i);
  if (watchMatch) {
    const slug = watchMatch[1];
    const ep = watchMatch[2] ? parseInt(watchMatch[2], 10) : 1;
    return { type: 'watch', url: u, slug, ep, kind: 'anime' };
  }
  const pageMatch = u.match(/https?:\/\/[^\/\s]+\/(anime|movie)\/([^\/?#\s]+)/i);
  if (pageMatch) {
    const kind = pageMatch[1].toLowerCase();
    const slug = pageMatch[2].replace(/\/+$/, '');
    return { type: 'page', url: u, slug, ep: 1, kind };
  }
  if (/^https?:\/\//i.test(u)) {
    return { type: 'unknown_url', url: u };
  }
  return null;
}
const prettySlug = s => String(s || '').replace(/[-_]+/g, ' ').trim().split(/\s+/).map(w => /^[a-z]/.test(w) ? w[0].toUpperCase() + w.slice(1) : w).join(' ');

function toast(msg, kind = '', ms = 4200) {
  const t = document.createElement('div');
  t.className = 'toast ' + kind; t.setAttribute('role', kind === 'err' ? 'alert' : 'status');
  t.innerHTML = icon(kind === 'err' ? 'alert' : kind === 'ok' ? 'circle-check' : 'info') + `<div>${esc(msg)}</div>`;
  $('#toasts').appendChild(t);
  setTimeout(() => t.remove(), ms);
}
const dialogReturnFocus = new WeakMap();
function showDialog(d, returnTo = document.activeElement) {
  if (!d) return;
  if (returnTo && returnTo !== document.body) dialogReturnFocus.set(d, returnTo);
  d.showModal();
  requestAnimationFrame(() => {
    if (!d.open) return;
    const target = d.querySelector('[autofocus], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])');
    if (target && !d.contains(document.activeElement)) target.focus({ preventScroll: true });
  });
}
document.addEventListener('close', e => {
  const d = e.target;
  if (!(d instanceof HTMLDialogElement)) return;
  const target = dialogReturnFocus.get(d);
  dialogReturnFocus.delete(d);
  if (target && target.isConnected && !target.disabled) requestAnimationFrame(() => target.focus({ preventScroll: true }));
}, true);
function confirmDialog({ title, message, ok = 'OK', cancel = 'Cancel', danger = false }) {
  return new Promise(res => {
    const d = $('#dlg');
    $('#dlgTitle').textContent = title; $('#dlgMsg').textContent = message;
    $('#dlgActs').innerHTML = `<button class="btn" id="dlgNo">${esc(cancel)}</button><button class="btn ${danger ? 'danger solid' : 'primary'}" id="dlgYes">${esc(ok)}</button>`;
    const done = v => { d.close(); res(v); };
    $('#dlgNo').onclick = () => done(false); $('#dlgYes').onclick = () => done(true);
    d.oncancel = e => { e.preventDefault(); done(false); };
    showDialog(d); $('#dlgNo').focus();
  });
}

// ---------------------------------------------------------------------------------------- state
const S = {
  screen: 'new', st: {}, meta: { servers: [], browsers: [], naming: { clean: '{show} - S{season:02}E{episode:02}{ext}' } }, source: 'wit',
  destCheck: { wit: null, idx: null },
  idx: { phase: 'idle', cands: [], cand: null, show: null, scope: null, absolute: false, movie: false, versions: [], vid: null,
         eps: [], sel: new Set(), summary: null, hint: '', spec: '', specNote: '', last: null, error: '', total: 0,
         subLangs: [], selTouched: false, loadTok: 0,
         tm: { phase: 'idle', q: '', results: [], ref: null, error: '', tok: 0, helperId: 0, skipped: [], problem: '', related: null, relatedLoading: false, collectionSelected: [], collectionOnly: false } },
  wit: { phase: 'idle', query: '', results: [], total: null, error: '', anime: null, opening: null, tok: 0, eps: [], sel: new Set(), spec: '', specNote: null, hint: 'Examples: 1-12 or 1,3,5-8', last: null, url: '', selTouched: false, related: null, relatedLoading: false, relatedToken: 0 },
  audio: {}, helper: null, handledHelper: 0, cooldowns: {},
  job: null, jobStarted: null, logSeq: 0, logText: '', lastStart: null, unseen: null, openWhy: new Set(), prevStatus: null,
  smartProfile: null, updateInfo: null,
  queue: [], watchlist: [], library: [], libraryCat: 'all', librarySearch: '', libraryMissingOnly: false,
  libraryScanning: false, libraryScanError: '', libraryScanProgress: null, libraryAutoScanAttempted: false, libraryRequestId: 0, libraryTrigger: null, activeMissing: null,
  downloadActionPending: false, downloadActionMode: '',
  saveStatus: { state: 'saved', message: 'Saved' }, saveSeq: 0,
  wizardValidationSeq: 0, wizardValidation: { pending: false, valid: false, path: '' },
  history: { downloadedKeys: new Set(), onDiskKeys: new Set(), batchSize: 7, loading: false, groups: [], search: '', sort: 'recent' },
  subDiscovery: { phase: 'idle', found: false, languages: [], coverage: {}, selectedLangs: [], confirmed: false,
                  skipped: false, error: '', key: '', tok: 0 },
};
const MAIN_SERVERS = () => (S.meta.servers || []).filter(s => !s.experimental).map(s => s.id);
const EXP_SERVERS = () => (S.meta.servers || []).filter(s => s.experimental).map(s => s.id);
const srvLabel = id => ((S.meta.servers || []).find(s => s.id === id) || { label: id }).label;
const namingClean = () => (S.meta.naming && S.meta.naming.clean) || '{show} - S{season:02}E{episode:02}{ext}';
const namingValue = () => (S.st.idx_naming === 'original' ? 'original' : namingClean());

function renderSaveStatus() {
  const el = $('#settingsSaveStatus');
  if (!el) return;
  const state = S.saveStatus || { state: 'saved', message: 'Saved' };
  el.className = 'settings-save-status ' + state.state;
  el.setAttribute('role', state.state === 'error' ? 'alert' : 'status');
  el.innerHTML = state.state === 'error'
    ? `<span>${esc(state.message || 'Could not save settings. Changes may be lost when the program closes.')}</span><button class="btn sm" type="button" data-act="retrysettingssave">Retry</button>`
    : `<span>${esc(state.message || (state.state === 'saving' ? 'Saving…' : 'Saved just now'))}</span>`;
}
function noteSave(r, seq = S.saveSeq) {
  const failed = !r || r.ok !== true || r.saved === false;
  if (seq === S.saveSeq) {
    S.saveStatus = failed
      ? { state: 'error', message: `Couldn’t save settings: ${(r && (r.save_error || r.error)) || 'The settings file could not be written.'} Changes are active for this session but may be lost when the program closes.` }
      : { state: 'saved', message: 'Saved just now' };
    renderSaveStatus();
  }
  return r;
}
let saveInFlight = null;
const saveNow = async () => {
  // Serialize writes. A later edit waits for the current disk write, then saves
  // the newest settings snapshot, so responses cannot reorder persisted state.
  if (saveInFlight) { try { await saveInFlight; } catch { /* call() normally normalizes failures */ } }
  const seq = ++S.saveSeq;
  const snapshot = JSON.parse(JSON.stringify(S.st));
  S.saveStatus = { state: 'saving', message: 'Saving…' }; renderSaveStatus();
  const request = call('save_settings', snapshot);
  saveInFlight = request;
  const r = await request;
  if (saveInFlight === request) saveInFlight = null;
  noteSave(r, seq);
  return r;
};
const saveSoon = debounce(saveNow, 350);
function set(patch) { Object.assign(S.st, patch); saveSoon(); }
const destKey = () => S.source === 'wit' ? 'dir' : 'dir_idx';
const joinPath = (base, name) => {
  const b = String(base || '').replace(/[\\/]+$/, '');
  if (!name) return b;
  return b + (b.includes('\\') ? '\\' : '/') + name;
};

// ---------------------------------------------------------------------------------------- theme
function applyTheme() {
  const t = S.st.theme || 'light';
  const dark = t === 'dark' || (t === 'system' && matchMedia('(prefers-color-scheme: dark)').matches);
  document.documentElement.dataset.theme = dark ? 'dark' : 'light';
}
matchMedia('(prefers-color-scheme: dark)').addEventListener?.('change', applyTheme);

// ---------------------------------------------------------------------------------------- navigation
function go(screen) {
  S.screen = screen;
  $$('.view').forEach(v => v.classList.toggle('active', v.id === 'view-' + screen));
  $$('[data-nav]').forEach(b => {
    const on = b.dataset.nav === screen;
    b.toggleAttribute('aria-current', on);
    if (on) b.setAttribute('aria-current', 'page');
  });
  if (screen === 'downloads') { S.unseen = null; renderDownloads(true); }
  if (screen === 'history') renderHistory();
  if (screen === 'settings') renderSettings();
  if (screen === 'new') renderAll();
  if (screen === 'queue') renderQueue();
  if (screen === 'watchlist') renderWatchlist();
  if (screen === 'library') renderLibrary();
  updateDot();
  const heading = $('#view-' + screen + ' .page-head h1');
  if (heading) { heading.tabIndex = -1; requestAnimationFrame(() => heading.focus({ preventScroll: true })); }
}
function updateDot() {
  const d = $('#dlDot'), j = S.job; let cls = '', show = false;
  if (j && j.status === 'running') { show = true; cls = j.robot_check ? 'warn' : 'pulse'; }
  else if (S.unseen) { show = true; cls = { completed: 'ok', needs_attention: 'warn', failed: 'err', stopped: 'warn' }[S.unseen] || 'ok'; }
  if (d) { d.hidden = !show; d.className = 'dot ' + cls; }
  const qd = $('#queueDot');
  if (qd) qd.hidden = !(S.queue || []).filter(x => x.status === 'pending' || x.status === 'running').length;
  const wd = $('#wlDot');
  if (wd) wd.hidden = !(S.watchlist || []).filter(x => x.has_new).length;
}

// ---------------------------------------------------------------------------------------- source selection
function renderSource() {
  $$('.source-seg-btn[data-source]').forEach(b => {
    const on = b.dataset.source === S.source;
    b.classList.toggle('active', on);
    b.setAttribute('aria-checked', String(on));
    b.tabIndex = on ? 0 : -1;
  });
  const cat = $('#idxCat');
  if (cat) cat.style.display = S.source === 'idx' ? 'inline-block' : 'none';
  const q = $('#mainQuery');
  if (q) q.placeholder = S.source === 'wit'
    ? 'Type an anime title (e.g. Solo Leveling) or paste a link'
    : 'Type a show or movie title (e.g. Breaking Bad) or paste a link';
}
function setSource(src) {
  if (src !== 'wit' && src !== 'idx') return;
  if (src === S.source) return;
  S.source = src;
  set({ source: src });
  setMainFb('');
  renderSource();
  const q = $('#mainQuery');
  if (q) {
    q.value = src === 'wit' ? (S.wit.query || '') : (S.idx.tm.q || S.idx.query || '');
  }
  renderAll();
  checkDest();
  if (q && !hasActiveShow()) q.focus();
}
function hasActiveShow() {
  return S.source === 'wit' ? !!S.wit.anime : !!S.idx.show;
}
function resetShowData(src) {
  if (src === 'wit') {
    Object.assign(S.wit, { anime: null, opening: null, eps: [], sel: new Set(), spec: '', specNote: null, last: null, selTouched: false, related: null, relatedLoading: false, relatedToken: (S.wit.relatedToken || 0) + 1 });
    S.wit.url = '';
  } else {
    Object.assign(S.idx, { phase: 'idle', cands: [], cand: null, show: null, scope: null, versions: [], vid: null,
      eps: [], sel: new Set(), summary: null, spec: '', specNote: '', last: null, error: '', subLangs: [], selTouched: false });
    S.idx.tm.ref = null;
    S.idx.tm.phase = S.idx.tm.results.length ? 'results' : 'idle';
  }
  S.history.downloadedKeys = new Set();
  S.history.onDiskKeys = new Set();
  S.subDiscovery = { phase: 'idle', found: false, languages: [], coverage: {}, selectedLangs: [], confirmed: false,
                     skipped: false, error: '', key: '', tok: 0 };
}
function clearActiveShow(focus = true) {
  resetShowData(S.source);
  $('#showWorkflow').hidden = true;
  $('#mainResults').hidden = false;
  const sub = $('#subDiscoveryBox'); if (sub) sub.innerHTML = '';
  renderSelectedShow();
  renderMainResults();
  renderReview();
  if (focus) { const q = $('#mainQuery'); if (q) q.focus(); }
}

// ---------------------------------------------------------------------------------------- search feedback
function setMainFb(msg, kind = 'info') {
  const el = $('#mainSearchFb');
  if (!el) return;
  if (!msg) { el.style.display = 'none'; el.innerHTML = ''; return; }
  el.style.display = 'block';
  el.className = 'feedback ' + kind;
  el.innerHTML = `${icon(kind === 'err' ? 'alert' : kind === 'warn' ? 'alert' : 'info', 'sm')}<span>${esc(msg)}</span>`;
}
function updateMainSearchButton() {
  const btn = $('#mainSearchBtn'); if (!btn) return;
  const busy = S.source === 'wit'
    ? S.wit.phase === 'searching'
    : (S.idx.tm.phase === 'searching' || !!(S.helper && S.helper.running && S.helper.kind !== 'langs'));
  btn.disabled = busy && S.source !== 'wit';   // WitAnime: stay clickable so a new search can replace a slow one
  btn.innerHTML = busy ? '<span class="spinner"></span>Searching' : `${icon('search', 'sm')}Search`;
  const clear = $('#mainClearSearch'); if (clear) clear.hidden = !($('#mainQuery')?.value || '').trim();
  const results = $('#mainResults'); if (results) results.setAttribute('aria-busy', String(busy));
  const status = $('#mainSearchStatus');
  if (status) {
    const W = S.wit, tm = S.idx.tm, helperBusy = !!(S.helper && S.helper.running && S.helper.kind !== 'langs');
    let message = '';
    if (S.source === 'wit') {
      if (W.phase === 'searching') message = `Searching WitAnime for ${W.query}`;
      else if (W.phase === 'results') message = `${W.results.length} results found for ${W.query}`;
      else if (W.phase === 'none') message = `No results found for ${W.query}`;
      else if (W.phase === 'failed') message = `Search failed: ${W.error}`;
    } else {
      if (helperBusy || tm.phase === 'searching') message = 'Searching 111477 and TMDB';
      else if (!tm.ref && tm.phase === 'results') message = `${tm.results.length} title results found`;
      else if (tm.phase === 'none' || S.idx.phase === 'none') message = 'No matching titles found';
      else if (S.idx.phase === 'failed' || S.idx.error) message = `Search failed: ${S.idx.error}`;
    }
    status.textContent = message;
  }
}

// ---------------------------------------------------------------------------------------- poster caching
const imgCache = new Map();
async function loadPosters() {
  const imgs = $$('img[data-remote]'); let i = 0;
  const worker = async () => {
    while (i < imgs.length) {
      const img = imgs[i++], url = img.dataset.remote; img.removeAttribute('data-remote');
      if (!imgCache.has(url)) {
        const r = await call(img.dataset.kind === 'tmdb' ? 'tmdb_image' : 'wit_image', url);
        imgCache.set(url, r.ok ? r.data : url);
      }
      if (img.isConnected) { img.onerror = () => img.remove(); img.src = imgCache.get(url); }
    }
  };
  await Promise.all([worker(), worker(), worker(), worker()]);
}

// ---------------------------------------------------------------------------------------- main search
async function runMainSearch() {
  const q = ($('#mainQuery').value || '').trim();
  if (!q) {
    setMainFb(S.source === 'wit' ? 'Type an anime name or paste a link to search.' : 'Type a show or movie title, or paste a link.', 'warn');
    $('#mainQuery').focus();
    return;
  }
  setMainFb('');
  if (S.source === 'wit') return witSearch(q);
  return smartFind(q);
}
function renderMainResults() {
  const box = $('#mainResults'); if (!box) return;
  updateMainSearchButton();
  if (hasActiveShow()) { box.hidden = true; box.innerHTML = ''; return; }
  box.hidden = false;
  if (S.source === 'wit') renderWitResults(box); else renderIdxResults(box);
}

// ---------------------------------------------------------------------------------------- WitAnime: search
const WIT_STATUS = { 'مكتمل': 'Completed', 'مستمر': 'Ongoing', 'يعرض حاليا': 'Airing', 'يعرض حالياً': 'Airing' };
function witTitle() {
  const c = witCheck(), A = S.wit.anime;
  return A && c.valid && c.slug === A.slug ? A.title : (A ? A.title : (c.valid ? prettySlug(c.slug) : ''));
}
function witCheck() {
  const url = (S.st.url || S.wit.url || '').trim();
  const m = url.match(WIT_RE);
  return { url, valid: !!m, slug: m && m[1], ep: m && +m[2], title: m && prettySlug(m[1]) };
}
function setWitUrl(url) {
  S.st.url = url || '';
  S.wit.url = url || '';
  set({ url: url || '' });
}
function witCardHtml(c, i) {
  const W = S.wit, busy = W.opening === c.slug;
  return `<button class="acard${busy ? ' busy' : ''}" data-act="witcard" data-i="${i}" aria-label="Select ${esc(c.title)}${c.year ? `, ${esc(c.year)}` : ''}" ${W.opening ? 'disabled' : ''} title="${esc(c.title)}">
    <span class="poster"><span class="ph">${icon('film', 'xl')}</span>${c.poster ? `<img data-remote="${esc(c.poster)}" alt="">` : ''}${c.type ? `<span class="badge">${esc(c.type)}</span>` : ''}${busy ? '<span class="wait"><span class="spinner lg"></span></span>' : ''}</span>
    <span class="ttl">${esc(c.title)}</span>
    <span class="meta">${c.year ? `<span>${esc(c.year)}</span>` : ''}${c.rating ? `<span class="rate">${icon('star', 'sm')}${esc(c.rating)}</span>` : ''}</span></button>`;
}
function witSelectedHtml(a) {
  const st = WIT_STATUS[a.status] || a.status, contiguous = a.last - a.first + 1 === a.count;
  const range = a.count === 1 ? `Episode ${a.first}` : `Episodes ${a.first}–${a.last}${contiguous ? '' : ' (some numbers are missing)'}`;
  const more = a.declared && a.declared > a.count ? ` The site lists ${a.declared} in total; the rest are not published yet.` : '';
  return `<div class="panel wit-sel">
    <div class="poster sm">${icon('film', 'xl')}${a.poster ? `<img data-remote="${esc(a.poster)}" alt="">` : ''}</div>
    <div class="info">
      <div class="top"><div style="min-width:0"><div class="name">${esc(a.title)}</div>${a.alt_title ? `<div class="muted small">${esc(a.alt_title)}</div>` : ''}</div>
        <div style="display:flex;gap:6px">
          <button class="btn ghost sm" data-act="addwatchlistwit">${icon('bookmark', 'sm')}Watchlist</button>
          <button class="btn ghost sm" data-act="witchange">Change anime</button>
        </div>
      </div>
      <div class="pills">${a.type ? `<span class="pill accent">${esc(a.type)}</span>` : ''}${st ? `<span class="pill">${esc(st)}</span>` : ''}${a.info && a.info.year ? `<span class="pill">${esc(a.info.year)}</span>` : ''}${a.rating ? `<span class="pill">${icon('star', 'sm')}${esc(a.rating)}</span>` : ''}${a.info && a.info.studio ? `<span class="pill">${esc(a.info.studio)}</span>` : ''}${(a.genres || []).map(g => `<span class="pill">${esc(g)}</span>`).join('')}</div>
      ${a.synopsis ? `<p class="syn" dir="auto">${esc(a.synopsis)}</p>` : ''}
      <div class="avail">${icon('circle-check', 'sm')}<span><b>${plural(a.count, 'episode')} available</b> &middot; ${range}.${more}</span></div>
    </div></div>`;
}
function renderWitResults(box) {
  const W = S.wit, busy = W.phase === 'searching';
  if (W.error && W.phase !== 'failed') setMainFb(W.error, 'warn');
  if (busy) {
    box.innerHTML = `<div class="panel loading"><span class="spinner lg"></span><div><div style="font-weight:600">Searching WitAnime...</div><div class="muted small">Looking for “${esc(W.query)}”</div></div></div>`;
    return;
  }
  if (W.phase === 'results') {
    const staleNote = W.stale ? `<div class="banner warn" style="margin:0 0 10px"><div class="b-txt"><div class="b-body">These are cached results. The site could not be reached right now.</div></div></div>` : '';
    box.innerHTML = `${staleNote}<div class="muted small" style="margin:0 2px 10px">${plural(W.results.length, 'result')} for “${esc(W.query)}”. Click one to choose it.</div><div class="acards">${W.results.map(witCardHtml).join('')}</div>`;
    loadPosters(); return;
  }
  if (W.phase === 'none') {
    box.innerHTML = `<div class="panel empty"><div class="ico">${icon('search', 'lg')}</div><h3>Nothing found for “${esc(W.query)}”</h3><p>Try fewer words or another spelling.</p></div>`; return;
  }
  if (W.phase === 'failed') {
    box.innerHTML = `<div class="panel empty"><div class="ico">${icon('alert', 'lg')}</div><h3>The search did not work</h3><p>${esc(W.error)}</p><div style="margin-top:14px"><button class="btn" data-act="witretry">${icon('rotate', 'sm')}Try again</button></div></div>`; return;
  }
  box.innerHTML = '';
}
async function witSearch(forced) {
  const W = S.wit, q = typeof forced === 'string' ? forced.trim() : ($('#mainQuery').value || '').trim();
  if (!q) { W.error = 'Type an anime name or paste a link to search.'; W.phase = W.results.length ? 'results' : 'idle'; renderMainResults(); $('#mainQuery').focus(); return; }
  setMainFb('');
  const parsedUrl = parseWitUrl(q);
  if (parsedUrl) {
    if (parsedUrl.type === 'unknown_url') {
      W.phase = 'failed';
      W.error = 'That does not look like a WitAnime link. Please paste a valid WitAnime anime or episode link, or type a title to search.';
      renderMainResults(); return;
    }
    const tok = ++W.tok;
    Object.assign(W, { phase: 'searching', query: q, error: '', results: [], total: null, anime: null, opening: parsedUrl.slug });
    set({ wit_query: q }); renderMainResults();
    const r = await call('wit_open', parsedUrl.kind, parsedUrl.slug);
    if (tok !== W.tok) return;
    W.opening = null;
    if (r.ok && r.anime) {
      const a = r.anime;
      W.anime = a;
      W.phase = 'idle';
      W.eps = (a.episodes && a.episodes.length) ? [...a.episodes] : Array.from({ length: a.count || (a.last - a.first + 1) }, (_, idx) => (a.first || 1) + idx);
      W.sel = new Set(); W.selTouched = false;
      W.spec = ''; W.specNote = null;
      setWitUrl(parsedUrl.type === 'watch' ? parsedUrl.url : a.watch_url);
      await onShowSelected('wit');
      toast(`${a.title}: ${plural(a.count, 'episode')} available.`, 'ok', 3200);
    } else if (parsedUrl.type === 'watch' && parsedUrl.slug) {
      const maxEp = Math.max(parsedUrl.ep || 1, 12);
      const fallbackAnime = { title: prettySlug(parsedUrl.slug), slug: parsedUrl.slug, first: 1, last: maxEp, count: maxEp,
        episodes: Array.from({ length: maxEp }, (_, i) => i + 1), watch_url: parsedUrl.url, info: {}, genres: [] };
      W.anime = fallbackAnime; W.phase = 'idle'; W.eps = fallbackAnime.episodes; W.sel = new Set(); W.selTouched = false;
      W.spec = ''; W.specNote = null;
      setWitUrl(parsedUrl.url);
      await onShowSelected('wit');
      toast(`Loaded link: ${fallbackAnime.title}`, 'ok', 3200);
    } else {
      W.phase = 'failed';
      W.error = (r && r.error) || 'Could not load this anime link. Please check the address or try searching by title.';
      renderMainResults();
    }
    return;
  }
  const tok = ++W.tok;
  Object.assign(W, { phase: 'searching', query: q, error: '', results: [], total: null, anime: null, opening: null });
  set({ wit_query: q }); renderMainResults();
  const r = await call('wit_search', q);
  if (tok !== W.tok) return;
  if (!r.ok) {
    W.phase = 'failed'; W.error = r.error || 'The search could not be completed.';
  } else {
    W.results = r.results || [];
    W.total = r.total;
    if (r.zero_confirmed) W.phase = 'none';
    else if (W.results.length) W.phase = 'results';
    else if (r.status === 'parser_mismatch') { W.phase = 'failed'; W.error = 'The site layout may have changed. Try again later.'; }
    else W.phase = 'none';
    W.stale = !!(r._stale && W.results.length);
  }
  renderMainResults();
}
async function witPick(i) {
  const W = S.wit, c = W.results[i]; if (!c || W.opening) return;
  const tok = ++W.tok; W.opening = c.slug; W.error = ''; renderMainResults();
  const r = await call('wit_open', c.kind, c.slug);
  if (tok !== W.tok) return;
  W.opening = null;
  if (!r.ok) { W.error = r.error || 'Could not open this anime.'; renderMainResults(); toast(W.error, 'err', 6500); return; }
  const a = r.anime; if (!a.poster && c.poster) a.poster = c.poster;
  W.anime = a;
  W.eps = (a.episodes && a.episodes.length) ? [...a.episodes] : Array.from({ length: a.count || (a.last - a.first + 1) }, (_, idx) => (a.first || 1) + idx);
  W.sel = new Set(); W.selTouched = false;
  W.spec = ''; W.specNote = null;
  setWitUrl(a.watch_url);
  await onShowSelected('wit');
  toast(`${a.title}: ${plural(a.count, 'episode')} found.`, 'ok', 3200);
}

// ---------------------------------------------------------------------------------------- 111477: search
const CATS = [['auto', 'Auto (all categories)'], ['tvs', 'TV series'], ['kdrama', 'Korean drama'], ['asiandrama', 'Asian drama'], ['movies', 'Movies'], ['misc', 'Other']];
const tmdbMeta = c => `${c.year ? `<span class="meta-year">${icon('calendar', 'sm')}${esc(c.year)}</span>` : ''}${c.rating ? `<span class="rate meta-rating">${icon('star', 'sm')}${esc(c.rating)}</span>` : ''}`;
function tmdbCardHtml(c, i) {
  return `<button class="acard" data-act="tmdbcard" data-i="${i}" aria-label="Select ${esc(c.title)}${c.year ? `, ${esc(c.year)}` : ''}, ${esc(c.type_label || c.media_type || 'title')}" title="${esc(c.title)}">
    <span class="poster"><span class="ph">${icon(c.media_type === 'movie' ? 'film' : 'tv', 'xl')}</span>${c.poster ? `<img data-remote="${esc(c.poster)}" data-kind="tmdb" alt="">` : ''}<span class="badge">${esc(c.type_label)}</span></span>
    <span class="ttl">${esc(c.title)}</span>
    ${c.original_title ? `<span class="orig" dir="auto">${esc(c.original_title)}</span>` : ''}
    <span class="meta">${tmdbMeta(c)}</span>
    ${c.overview ? `<span class="tdesc" dir="auto">${esc(c.overview)}</span>` : ''}</button>`;
}
function tmdbSelectedHtml(c) {
  return `<div class="panel wit-sel" style="margin-bottom:12px">
    <div class="poster sm">${icon(c.media_type === 'movie' ? 'film' : 'tv', 'xl')}${c.poster ? `<img data-remote="${esc(c.poster)}" data-kind="tmdb" alt="">` : ''}</div>
    <div class="info">
      <div class="top"><div style="min-width:0"><div class="name">${esc(c.title)}</div>${c.original_title ? `<div class="muted small" dir="auto">${esc(c.original_title)}</div>` : ''}</div>
        <button class="btn ghost sm" data-act="tmdbchange">Change title</button></div>
      <div class="pills"><span class="pill accent">${esc(c.type_label)}</span>${c.year ? `<span class="pill">${esc(c.year)}</span>` : ''}${c.rating ? `<span class="pill">${icon('star', 'sm')}${esc(c.rating)}</span>` : ''}</div>
      ${c.overview ? `<p class="syn" dir="auto">${esc(c.overview)}</p>` : ''}
    </div></div>`;
}
const scoreCls = n => n >= 90 ? 'ok' : n >= 75 ? 'accent' : 'warn';
function matchRowHtml(c, i, I) {
  const tmdb = !!I.tm.ref, sub = [c.how, c.files ? plural(c.files, 'file') : ''].filter(Boolean).join(' · ');
  return `<button type="button" class="result" role="radio" tabindex="${I.cand === i ? 0 : -1}" aria-label="Select show folder ${esc(c.name)}${c.files ? `, ${c.files} files` : ''}" aria-checked="${I.cand === i}" data-act="cand" data-i="${i}"><span class="radio"></span>
    <span class="rname"><b title="${esc(c.name)}">${esc(c.name)}</b>${tmdb && sub ? `<small>${esc(sub)}</small>` : ''}</span>
    ${tmdb ? `<span class="pill">${esc(c.kind || 'Folder')}${c.ext ? ' .' + esc(c.ext) : ''}${c.size_label ? ' · ' + esc(c.size_label) : ''}</span>` : ''}
    ${tmdb && c.year ? `<span class="pill">${esc(c.year)}</span>` : ''}
    <span class="pill">${esc(c.category_label)}</span>
    ${tmdb ? `<span class="pill ${scoreCls(c.score)}" title="How well the name fits">${Math.round(c.score)}%</span>` : ''}</button>`;
}
function renderIdxResults(box) {
  const I = S.idx, h = S.helper, tm = I.tm;
  const busy = !!(h && h.running && h.kind !== 'langs');
  if (I.error) setMainFb(I.error, 'warn');
  if (busy) {
    const msg = h.robot_check ? 'A robot check needs you. Solve it in the browser window.' : (h.message || 'Working...');
    const title = h.kind === 'match' ? 'Looking for it on 111477...' : h.kind === 'find' ? 'Searching the site...' : 'Reading the list of episodes...';
    box.innerHTML = `<div class="panel loading"><span class="spinner lg"></span><div style="flex:1;min-width:0"><div style="font-weight:600">${title}</div><div class="muted small" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${h.robot_check ? icon('shield', 'sm') + ' ' : ''}${esc(msg)}</div></div><button class="btn sm" data-act="idxcancel">Cancel</button></div>`;
    return;
  }
  if (tm.phase === 'searching') {
    box.innerHTML = `<div class="panel loading"><span class="spinner lg"></span><div><div style="font-weight:600">Searching TMDB...</div><div class="muted small">Looking for “${esc(tm.q)}”</div></div></div>`; return;
  }
  if (!tm.ref && tm.phase === 'results') {
    box.innerHTML = `<div class="muted small" style="margin:0 2px 10px">${plural(tm.results.length, 'result')} for “${esc(tm.q)}”. Click the right one.</div><div class="acards tmdb">${tm.results.map(tmdbCardHtml).join('')}</div>
      <div class="help" style="margin-top:12px">Not what you are looking for? <button class="linkbtn" data-act="idxclassic">Search folder names for “${esc(tm.q)}” instead</button></div>`;
    loadPosters(); return;
  }
  if (!tm.ref && tm.phase === 'none') {
    box.innerHTML = `<div class="panel empty"><div class="ico">${icon('search', 'lg')}</div><h3>No show found for “${esc(tm.q)}”</h3><p>Try fewer words or another spelling.</p><div style="margin-top:14px"><button class="btn" data-act="idxclassic">Search folder names</button></div></div>`; return;
  }
  if (!tm.ref && tm.phase === 'failed') {
    box.innerHTML = `<div class="panel empty"><div class="ico">${icon('alert', 'lg')}</div><h3>The TMDB search did not work</h3><p>${esc(tm.error)}</p><div style="margin-top:14px"><button class="btn" data-act="tmdbretry">${icon('rotate', 'sm')}Try again</button></div></div>`; return;
  }
  if (I.phase === 'choose' && I.cands.length) {
    const head = tm.ref ? tmdbSelectedHtml(tm.ref) : '';
    const skipped = tm.skipped && tm.skipped.length ? `<div class="muted small" style="margin:4px 2px 8px">Skipped: ${esc(tm.skipped.join(' · '))}</div>` : '';
    box.innerHTML = `${head}${skipped}<div class="muted small" style="margin:0 2px 8px">${plural(I.cands.length, 'match', 'matches')} found. Pick the right one:</div>
      <div class="panel results" id="candidateRadioGroup" role="radiogroup" aria-label="Matching show folders">${I.cands.map((c, i) => matchRowHtml(c, i, I)).join('')}</div>
      <div style="margin-top:12px"><button class="btn primary" data-act="canduse" ${I.cand === null ? 'disabled' : ''}>Use this show</button></div>`;
    if (head) loadPosters();
    return;
  }
  if (I.phase === 'none') {
    const head = tm.ref ? tmdbSelectedHtml(tm.ref) : '';
    box.innerHTML = `${head}<div class="panel empty"><div class="ico">${icon('search', 'lg')}</div><h3>Nothing found</h3><p>No show with that name was found on 111477.</p>${tm.problem ? `<p class="muted small">${esc(tm.problem)}</p>` : ''}</div>`;
    if (head) loadPosters();
    return;
  }
  box.innerHTML = '';
}
function resetIdxChoice() {
  Object.assign(S.idx, { error: '', phase: 'idle', cands: [], cand: null, show: null, vid: null, versions: [], eps: [], sel: new Set(), summary: null, spec: '', specNote: '', selTouched: false });
}
async function smartFind(forced) {
  const q = typeof forced === 'string' ? forced.trim() : ($('#mainQuery').value || '').trim();
  if (!q) { S.idx.error = 'Type a title or paste a link first.'; renderMainResults(); $('#mainQuery').focus(); return; }
  setMainFb('');
  if (/^https?:/i.test(q)) {
    S.idx.tm.tok++; S.idx.tm.ref = null; S.idx.tm.phase = 'idle';
    return startFind(q);
  }
  return tmdbSearch(q);
}
async function startFind(forced) {
  const q = typeof forced === 'string' ? forced.trim() : ($('#mainQuery').value || '').trim();
  if (!q) return;
  const I = S.idx;
  resetIdxChoice();
  I.error = ''; I.phase = 'finding';
  set({ idx_query: q }); renderMainResults();
  const r = await call('idx_find', q, S.st.idx_category || 'auto', S.st.browser || 'auto', !!S.st.show_browser);
  if (!r.ok) { I.phase = 'idle'; I.error = r.error || 'Could not start the search.'; renderMainResults(); toast(I.error, 'err'); }
  else { S.helper = { ...(S.helper || {}), running: true, kind: q.toLowerCase().startsWith('http') ? 'list' : 'find', message: 'Starting...' }; renderMainResults(); }
}
async function tmdbSearch(q) {
  const I = S.idx, tm = I.tm, tok = ++tm.tok;
  if (S.helper && S.helper.running && S.helper.kind === 'match') await call('idx_cancel');
  resetIdxChoice();
  Object.assign(tm, { phase: 'searching', q, ref: null, results: [], error: '', skipped: [], problem: '' });
  set({ idx_query: q }); renderMainResults();
  const r = await call('tmdb_search', q);
  if (tok !== tm.tok) return;
  if (!r.ok) { tm.phase = 'failed'; tm.error = r.error || 'Could not reach TMDB.'; }
  else { tm.results = r.results || []; tm.phase = tm.results.length ? 'results' : 'none'; }
  renderMainResults();
}
async function tmdbPick(i) {
  const I = S.idx, tm = I.tm, c = tm.results[i]; if (!c) return;
  resetIdxChoice(); tm.ref = c; tm.skipped = []; tm.problem = ''; I.phase = 'finding';
  S.helper = { ...(S.helper || {}), running: true, kind: 'match', message: 'Starting...' }; renderMainResults();
  const r = await call('tmdb_pick', c.media_type, c.id, S.st.idx_category || 'auto', false, S.st.browser || 'auto', !!S.st.show_browser);
  if (!r.ok) { I.phase = 'idle'; tm.ref = null; S.helper = null; I.error = r.error || 'Could not start the search.'; renderMainResults(); toast(I.error, 'err'); return; }
  tm.ref = r.ref || c; tm.helperId = r.id; tm.related = null; tm.collectionSelected = [];
  loadTmdbRelated();
}
async function tmdbPickRelated(card) {
  const I=S.idx, tm=I.tm;
  $('#showWorkflow').hidden=true; $('#mainResults').hidden=false;
  const q=$('#mainQuery'); if(q) q.value=card.title||'';
  tm.results=[card]; tm.ref=null; tm.phase='results';
  await tmdbPick(0);
}
async function onHelperResult(res, hid) {
  const I = S.idx; if (!res) return;
  if (res.cancelled) { I.phase = 'idle'; renderMainResults(); return; }
  if (res.kind === 'match') {
    if (!I.tm.ref || I.tm.helperId !== hid) return;
    I.cands = res.candidates || []; I.tm.skipped = res.skipped_labels || []; I.tm.problem = res.problem || '';
    I.cand = I.cands.length ? 0 : null;
    I.phase = I.cands.length ? 'choose' : 'none'; renderMainResults(); return;
  }
  if (res.kind === 'find') {
    I.cands = res.candidates || [];
    if (!I.cands.length) { I.phase = 'none'; renderMainResults(); return; }
    if (I.cands.length === 1 && I.cands[0].score >= 100) { await loadShow(I.cands[0].url); return; }
    I.phase = 'choose'; I.cand = 0; renderMainResults();
  } else if (res.kind === 'list') {
    if (res.error) { I.phase = 'idle'; I.error = 'Could not read that folder. ' + res.error; renderMainResults(); return; }
    I.show = res; I.movie = !!res.movie_mode; I.phase = 'ready'; I.error = '';
    const real = (res.seasons || []).filter(s => s.number >= 1);
    const first = real[0] || (res.seasons || [])[0];
    I.scope = I.movie || !res.seasons || res.seasons.length === 1 ? (first ? first.number : 1) : first.number;
    await onShowSelected('idx');
    await loadScope(I.scope);
  }
}
async function loadShow(url) {
  S.idx.phase = 'loading';
  S.helper = { running: true, kind: 'list', message: 'Starting...' };
  renderMainResults();
  const r = await call('idx_load', url, S.st.browser || 'auto', !!S.st.show_browser);
  if (!r.ok) { S.idx.phase = 'idle'; S.idx.error = r.error; renderMainResults(); toast(r.error, 'err'); }
}

// ---------------------------------------------------------------------------------------- TMDB collections & recommendations
function renderTmdbRelated() {
  const box = $('#tmdbRelatedSection'); if (!box) return;
  if (S.source === 'wit' && S.wit.anime) {
    const W = S.wit, items = (W.related && W.related.items) || [];
    if (W.relatedLoading) {
      box.hidden = false;
      box.innerHTML = `<div class="panel loading related-loading"><span class="spinner"></span><span class="muted small">Finding recommendations…</span></div>`;
      return;
    }
    if (!items.length) { box.hidden = true; box.innerHTML = ''; return; }
    box.hidden = false;
    box.innerHTML = `<section class="panel related-panel"><div class="related-head"><div><div class="related-kicker">${icon('sparkles','sm')} WITANIME PICKS</div><h3>You may also like</h3><p class="muted small">Recommendations for this anime, matched through TMDB. Choose one to search for it on WitAnime.</p></div><div class="related-arrows"><button class="btn icon sm" data-act="recscroll" data-track="witRecTrack" data-dir="-1" aria-label="Scroll recommendations left" title="Scroll left">${icon('chevron-left','sm')}</button><button class="btn icon sm" data-act="recscroll" data-track="witRecTrack" data-dir="1" aria-label="Scroll recommendations right" title="Scroll right">${icon('chevron-right','sm')}</button></div></div><div class="recommendation-track" id="witRecTrack" role="region" aria-label="WitAnime recommendations">${items.slice(0,4).map((m,i)=>`<article class="recommendation-card"><button class="recommendation-poster" data-act="witrecommendopen" data-i="${i}" aria-label="Search WitAnime for ${esc(m.title)}"><span class="poster-ph">${icon('tv','lg')}</span>${m.poster?`<img data-remote="${esc(m.poster)}" data-kind="tmdb" alt="Poster for ${esc(m.title)}">`:''}</button><b title="${esc(m.title)}">${esc(m.title)}</b><div class="meta">${m.year?`<span class="meta-year">${icon('calendar','sm')}${m.year}</span>`:''}${m.rating?`<span class="meta-rating">${icon('star','sm')}${m.rating}</span>`:''}</div><button class="btn ghost sm" data-act="witrecommendopen" data-i="${i}">Search on WitAnime</button></article>`).join('')}</div></section>`;
    loadPosters();
    return;
  }
  const I = S.idx, ref = I.tm.ref || {}, rel = I.tm.related;
  if (S.source !== 'idx' || !I.show || !ref.tmdb_id) { box.hidden = true; box.innerHTML = ''; return; }
  if (I.tm.relatedLoading) { box.hidden = false; box.innerHTML = `<div class="panel loading"><span class="spinner"></span><span class="muted small">Loading TMDB ${ref.media_type === 'movie' ? 'collection' : 'recommendations'}…</span></div>`; return; }
  if (!rel) { box.hidden = true; box.innerHTML = ''; return; }
  if (ref.media_type === 'movie') {
    const movies = rel.movies || [];
    if (!movies.length) { box.hidden = true; box.innerHTML = ''; return; }
    const chosen = new Set(I.tm.collectionSelected || [String(ref.tmdb_id)]);
    const shown = I.tm.collectionOnly ? movies.filter(m => chosen.has(String(m.id))) : movies;
    box.hidden = false;
    box.innerHTML = `<section class="panel related-panel"><div class="related-head"><div><div class="related-kicker">${icon('film','sm')} MOVIE COLLECTION</div><h3>${esc(rel.name || 'Collection')}</h3><p class="muted small">Choose which films you want to keep visible. The current movie is marked.</p></div><div class="related-controls"><button class="btn sm ${!I.tm.collectionOnly ? 'primary' : ''}" data-act="collectionall">All films</button><button class="btn sm ${I.tm.collectionOnly ? 'primary' : ''}" data-act="collectionselected">Selected (${chosen.size})</button></div></div><div class="related-grid">${shown.map(m => `<article class="related-card ${String(m.id)===String(ref.tmdb_id)?'current':''}"><label class="related-check"><input type="checkbox" data-act-change="collectiontoggle" data-id="${m.id}" ${chosen.has(String(m.id))?'checked':''}><span>Include</span></label><button class="related-poster" data-act="relatedopen" data-i="${movies.findIndex(x=>String(x.id)===String(m.id))}"><span class="poster-ph">${icon('film','lg')}</span>${m.poster?`<img data-remote="${esc(m.poster)}" data-kind="tmdb" alt="Poster for ${esc(m.title)}">`:''}${String(m.id)===String(ref.tmdb_id)?'<span class="current-badge">Selected movie</span>':''}</button><b>${esc(m.title)}</b><div class="meta">${m.year?`<span class="meta-year">${icon('calendar','sm')}${m.year}</span>`:''}${m.rating?`<span class="meta-rating">${icon('star','sm')}${m.rating}</span>`:''}</div><button class="btn ghost sm" data-act="relatedopen" data-i="${movies.findIndex(x=>String(x.id)===String(m.id))}">Open movie</button></article>`).join('') || '<p class="muted small">No selected films to show.</p>'}</div></section>`;
  } else {
    const items = rel.items || [];
    if (!items.length) { box.hidden = true; box.innerHTML = ''; return; }
    box.hidden = false;
    box.innerHTML = `<section class="panel related-panel"><div class="related-head"><div><div class="related-kicker">${icon('sparkles','sm')} TMDB PICKS</div><h3>Recommendations</h3><p class="muted small">Top ${items.length} recommendations based on this series.</p></div><div class="related-arrows"><button class="btn icon sm" data-act="recscroll" data-track="tmdbRecTrack" data-dir="-1" aria-label="Scroll recommendations left">${icon('chevron-left','sm')}</button><button class="btn icon sm" data-act="recscroll" data-track="tmdbRecTrack" data-dir="1" aria-label="Scroll recommendations right">${icon('chevron-right','sm')}</button></div></div><div class="recommendation-track" id="tmdbRecTrack" role="region" aria-label="TMDB recommendations">${items.slice(0,4).map((m,i)=>`<article class="recommendation-card"><button class="recommendation-poster" data-act="recommendopen" data-i="${i}" aria-label="Explore ${esc(m.title)}"><span class="poster-ph">${icon('tv','lg')}</span>${m.poster?`<img data-remote="${esc(m.poster)}" data-kind="tmdb" alt="Poster for ${esc(m.title)}">`:''}</button><b title="${esc(m.title)}">${esc(m.title)}</b><div class="meta">${m.year?`<span class="meta-year">${icon('calendar','sm')}${m.year}</span>`:''}${m.rating?`<span class="meta-rating">${icon('star','sm')}${m.rating}</span>`:''}</div><button class="btn ghost sm" data-act="recommendopen" data-i="${i}">Explore</button></article>`).join('')}</div></section>`;
  }
  loadPosters();
}
function normalizeRecommendationTitle(value) {
  return String(value || '').toLocaleLowerCase().normalize('NFKD').replace(/[\p{M}]/gu, '').replace(/[^\p{L}\p{N}]+/gu, ' ').trim().replace(/\s+/g, ' ');
}
function titleSimilarity(a, b) {
  const x = normalizeRecommendationTitle(a), y = normalizeRecommendationTitle(b);
  if (!x || !y) return 0;
  if (x === y) return 1;
  if (x.includes(y) || y.includes(x)) return Math.min(x.length, y.length) / Math.max(x.length, y.length) * 0.25 + 0.7;
  const xs = new Set(x.split(' ')), ys = new Set(y.split(' '));
  const overlap = [...xs].filter(t => ys.has(t)).length;
  return (2 * overlap) / (xs.size + ys.size);
}
async function loadWitTmdbRecommendations(anime) {
  const W = S.wit, title = anime && anime.title;
  if (!title) return;
  const token = (W.relatedToken || 0) + 1; W.relatedToken = token;
  W.related = null; W.relatedLoading = true; renderTmdbRelated();
  try {
    const search = await call('tmdb_search', title);
    if (token !== W.relatedToken || S.wit.anime !== anime) return;
    if (!search || !search.ok) { W.relatedLoading = false; renderTmdbRelated(); return; }
    const candidates = (search.results || []).filter(x => x.media_type === 'tv');
    candidates.sort((a,b) => titleSimilarity(b.title, title) - titleSimilarity(a.title, title) || (b.popularity || 0) - (a.popularity || 0));
    const best = candidates[0];
    if (!best || titleSimilarity(best.title, title) < 0.48) { W.relatedLoading = false; renderTmdbRelated(); return; }
    const response = await call('tmdb_related', 'tv', best.id, null);
    if (token !== W.relatedToken || S.wit.anime !== anime) return;
    W.related = response && response.ok ? { items: response.items || [], matchedTitle: best.title } : null;
  } catch (_) { W.related = null; }
  if (token === W.relatedToken) { W.relatedLoading = false; renderTmdbRelated(); }
}
async function loadTmdbRelated() {
  const I=S.idx, ref=I.tm.ref; if (!ref || !ref.tmdb_id) return;
  I.tm.related=null; I.tm.relatedLoading=true; renderTmdbRelated();
  if (ref.media_type==='movie' && !(ref.collection && ref.collection.id)) { I.tm.relatedLoading=false; renderTmdbRelated(); return; }
  const r=await call('tmdb_related',ref.media_type,ref.tmdb_id,ref.collection && ref.collection.id || null);
  I.tm.relatedLoading=false; I.tm.related=r && r.ok ? r : null;
  if (r && r.ok && r.kind==='collection') {
    const ids=(r.movies||[]).map(m=>String(m.id));
    I.tm.collectionSelected=ids.includes(String(ref.tmdb_id))?[String(ref.tmdb_id)]:[];
    I.tm.collectionOnly=false;
  }
  renderTmdbRelated();
}

// ---------------------------------------------------------------------------------------- active show header
function renderSelectedShow() {
  const box = $('#selectedShowCard'); if (!box) return;
  if (S.source === 'wit') {
    const a = S.wit.anime, c = witCheck();
    if (!a && !c.valid) { box.innerHTML = ''; return; }
    const title = a ? a.title : prettySlug(c.slug);
    const st = a ? (WIT_STATUS[a.status] || a.status) : '';
    box.innerHTML = `
      <div class="show-header-poster">${icon('film', 'xl')}${a && a.poster ? `<img data-remote="${esc(a.poster)}" alt="">` : ''}</div>
      <div class="show-header-details">
        <div class="show-header-top">
          <div style="min-width:0"><div class="show-header-title">${esc(title)}</div>${a && a.alt_title ? `<div class="muted small" dir="auto">${esc(a.alt_title)}</div>` : ''}</div>
          <div style="display:flex;gap:6px;flex-wrap:wrap">
            ${a ? `<button class="btn ghost sm" data-act="addwatchlistwit">${icon('bookmark', 'sm')}Watchlist</button>` : ''}
            <button class="btn ghost sm" data-act="changeshow">${icon('rotate', 'sm')}Change anime</button>
          </div>
        </div>
        <div class="show-header-pills">
          <span class="pill accent">WitAnime</span>
          ${a && a.type ? `<span class="pill">${esc(a.type)}</span>` : ''}${st ? `<span class="pill">${esc(st)}</span>` : ''}
          ${a && a.info && a.info.year ? `<span class="pill meta-year">${icon('calendar','sm')}${esc(a.info.year)}</span>` : ''}${a && a.rating ? `<span class="pill meta-rating">${icon('star', 'sm')}${esc(a.rating)}</span>` : ''}
          ${a && a.count ? `<span class="pill">${plural(a.count, 'episode')}</span>` : ''}
          ${a ? (a.genres || []).slice(0, 5).map(g => `<span class="pill">${esc(g)}</span>`).join('') : ''}
        </div>
        ${a && a.synopsis ? `<p class="show-header-syn" dir="auto">${esc(a.synopsis)}</p>` : ''}
      </div>`;
    loadPosters();
    renderTmdbRelated();
    return;
  }
  const d = S.idx.show, ref = S.idx.tm.ref || {};
  if (!d) { box.innerHTML = ''; return; }
  box.innerHTML = `
    <div class="show-header-poster">${icon(d.movie_mode ? 'film' : 'tv', 'xl')}${ref.poster ? `<img data-remote="${esc(ref.poster)}" data-kind="tmdb" alt="">` : ''}</div>
    <div class="show-header-details">
      <div class="show-header-top">
        <div style="min-width:0"><div class="show-header-title">${esc(d.show)}</div>${ref.original_title ? `<div class="muted small" dir="auto">${esc(ref.original_title)}</div>` : ''}</div>
        <div style="display:flex;gap:6px;flex-wrap:wrap">
          <button class="btn ghost sm" data-act="addwatchlistidx">${icon('bookmark', 'sm')}Watchlist</button>
          <button class="btn ghost sm" data-act="changeshow">${icon('rotate', 'sm')}Change show</button>
        </div>
      </div>
      <div class="show-header-pills">
        <span class="pill accent">111477</span>
        ${d.category_label ? `<span class="pill">${esc(d.category_label)}</span>` : ''}
        <span class="pill">${d.movie_mode ? 'Movie' : plural((d.seasons || []).length, 'season')}</span>
        ${ref.year ? `<span class="pill meta-year">${icon('calendar','sm')}${esc(ref.year)}</span>` : ''}${ref.rating ? `<span class="pill meta-rating">${icon('star', 'sm')}${esc(ref.rating)}</span>` : ''}
      </div>
      ${ref.overview ? `<p class="show-header-syn" dir="auto">${esc(ref.overview)}</p>` : ''}
    </div>`;
  loadPosters();
  renderTmdbRelated();
}
async function onShowSelected(source) {
  $('#showWorkflow').hidden = false;
  $('#mainResults').hidden = true;
  $('#idxSpecificSection').hidden = source !== 'idx';
  $('#witSpecificSection').hidden = source !== 'wit';
  const subBox = $('#subDiscoveryBox'); if (subBox && source === 'wit') subBox.innerHTML = '';
  renderSelectedShow();
  renderReview();
  if (source === 'wit') {
    await fetchShowHistory();
    renderStorageAndEpisodes();
    autoSelectNextBatch();
    renderReview();
    loadWitTmdbRecommendations(S.wit.anime);
  } else {
    renderIdxControls();
    await fetchShowHistory();
    renderStorageAndEpisodes();
    renderReview();
  }
}

// ---------------------------------------------------------------------------------------- history & storage
function showId() {
  if (S.source === 'wit') return (S.wit.anime && S.wit.anime.slug) || witCheck().slug || '';
  return (S.idx.show && S.idx.show.show) || '';
}
function historyShowId() {
  if (S.source === 'wit') return showId();
  return (S.idx.show && (S.idx.show.url || S.idx.show.show)) || showId();
}
function legacyHistoryShowId() {
  if (S.source === 'wit') return (S.wit.anime && (S.wit.anime.title || S.wit.anime.name)) || '';
  return showId();
}
function showFolder() {
  const id = showId();
  if (!id) return '';
  return joinPath(S.source === 'wit' ? S.st.dir : S.st.dir_idx, id);
}
async function fetchShowHistory() {
  const id = historyShowId();
  if (!id) return false;
  S.history.loading = true;
  const legacyId = legacyHistoryShowId() || null;
  const r = await call('get_show_history', S.source, id, showFolder() || null, legacyId);
  S.history.loading = false;
  if (!r || !r.ok) return false;
  const downloaded = r.downloaded_keys || r.history_keys || [];
  S.history.downloadedKeys = new Set((downloaded || []).map(String));
  S.history.onDiskKeys = new Set((r.on_disk_keys || []).map(String));
  const bs = parseInt(S.st.batch_size || r.batch_size || 7, 10);
  S.history.batchSize = Number.isFinite(bs) && bs > 0 ? bs : 7;
  return true;
}
function getEpisodeItems() {
  const isWit = S.source === 'wit';
  if (isWit) {
    return (S.wit.eps || []).map(ep => {
      const num = Number(ep);
      if (!Number.isFinite(num)) return null;
      const key = String(num);
      const onDisk = S.history.onDiskKeys.has(key);
      const inHistory = S.history.downloadedKeys.has(key);
      const downloaded = !onDisk && inHistory;
      return { key, num, season: 1, episode: num, avail: true, title: '', onDisk, inHistory, downloaded, unseen: !onDisk && !downloaded, size: 0, multi: false };
    }).filter(Boolean);
  }
  return (S.idx.eps || []).map(ep => {
    const num = Number(ep.episode);
    if (!Number.isFinite(num)) return null;
    const season = ep.season == null ? 1 : Number(ep.season);
    const key = String(ep.key != null ? ep.key : `${season}:${num}`);
    const histKeys = [key, `${season}:${num}`];
    const onDisk = histKeys.some(k => S.history.onDiskKeys.has(k));
    const inHistory = histKeys.some(k => S.history.downloadedKeys.has(k));
    const downloaded = !onDisk && inHistory;
    return { key, num, season, episode: num, avail: ep.available !== false, title: ep.title || '',
      onDisk, inHistory, downloaded, unseen: !onDisk && !downloaded, size: ep.size || 0, multi: !!ep.multi };
  }).filter(Boolean);
}
function selectedEpisodeSet() {
  return S.source === 'wit' ? S.wit.sel : S.idx.sel;
}
function isEpisodeSelected(item) {
  return S.source === 'wit' ? S.wit.sel.has(item.num) : S.idx.sel.has(item.key);
}
function setEpisodeSelection(keys, touched = true) {
  if (S.source === 'wit') {
    S.wit.sel = new Set(keys.map(Number));
    if (touched) S.wit.selTouched = true;
  } else {
    S.idx.sel = new Set(keys.map(String));
    if (touched) S.idx.selTouched = true;
  }
  syncEpisodeChips();
  scheduleSubtitleRefresh();
}
function episodeCounts(items) {
  let onDisk = 0, downloaded = 0, unseen = 0;
  items.forEach(it => {
    if (it.onDisk) onDisk++;
    else if (it.downloaded) downloaded++;
    else unseen++;
  });
  return { onDisk, downloaded, unseen, total: items.length };
}
function updateEpCountBadge() {
  const el = $('#episodesCount'); if (!el) return;
  const items = getEpisodeItems();
  if (!items.length) { el.innerHTML = ''; return; }
  const avail = items.filter(i => i.avail);
  const chosen = avail.filter(isEpisodeSelected);
  const size = S.source === 'idx' ? chosen.reduce((a, i) => a + (i.size || 0), 0) : 0;
  el.innerHTML = `<b>${chosen.length}</b> of ${plural(avail.length, 'episode')} selected${size ? ` &middot; ≈ ${fmtSize(size)}` : ''}`;
}
function syncEpisodeChips() {
  const sel = selectedEpisodeSet();
  $$('.ep', $('#episodesContainer')).forEach(b => {
    const k = b.dataset.k;
    b.setAttribute('aria-pressed', String(S.source === 'wit' ? sel.has(Number(k)) : sel.has(k)));
  });
  updateEpCountBadge();
  renderReview();
  refreshSummary();
}
let sumToken = 0;
async function refreshSummary() {
  const I = S.idx;
  if (S.source !== 'idx' || !I.vid) {
    if (I) I.summary = null;
    return;
  }
  const tok = ++sumToken;
  const r = await call('idx_summary', I.vid, [...I.sel]);
  if (tok !== sumToken) return;
  I.summary = r.ok ? r : null;
  updateEpCountBadge();
  renderReview();
}
function setRangeNote(note) {
  if (S.source === 'wit') S.wit.specNote = note; else S.idx.specNote = note;
  const fb = $('#epRangeFb'); if (!fb) return;
  if (!note) { fb.style.display = 'none'; fb.innerHTML = ''; return; }
  fb.style.display = 'block';
  fb.className = 'feedback ' + (note.kind === 'err' ? 'err' : note.kind === 'warn' ? 'warn' : 'ok');
  fb.innerHTML = `${icon(note.kind === 'err' ? 'alert' : 'info', 'sm')}<span>${esc(note.text)}</span>`;
}
function renderStorageAndEpisodes() {
  const box = $('#episodesContainer'), bar = $('#storageStatusBar');
  if (!box) return;
  const episodeSection = $('#episodesSection');
  const isMovie = S.source === 'idx' && !!S.idx.movie;
  if (episodeSection) episodeSection.hidden = isMovie;
  if (isMovie) { box.innerHTML = ''; if (bar) bar.innerHTML = ''; const cnt=$('#episodesCount'); if(cnt)cnt.innerHTML=''; return; }
  if (!hasActiveShow()) {
    box.innerHTML = ''; if (bar) bar.innerHTML = '';
    const cnt = $('#episodesCount'); if (cnt) cnt.innerHTML = '';
    return;
  }
  const items = getEpisodeItems();
  const counts = episodeCounts(items);
  const selectedHistoryCount = items.filter(it => isEpisodeSelected(it) && it.inHistory).length;
  const hasHistory = items.some(it => it.inHistory);
  if (bar) {
    bar.innerHTML = `
      <div class="storage-stats-group">
        <span class="storage-stat-pill" title="Episodes currently saved on your computer"><span class="stat-dot on-disk"></span><b>${counts.onDisk}</b> on disk</span>
        <span class="storage-stat-pill" title="Episodes downloaded previously (watched and deleted from disk)"><span class="stat-dot downloaded"></span><b>${counts.downloaded}</b> in history</span>
        <span class="storage-stat-pill" title="Episodes not yet downloaded"><span class="stat-dot unseen"></span><b>${counts.unseen}</b> remaining</span>
        ${S.history.loading ? '<span class="muted small">Checking your files...</span>' : ''}
      </div>
      <div class="batch-tools-group">
        <label for="batchSizeInp" class="muted small">Batch size:</label>
        <input id="batchSizeInp" class="input sm" type="number" min="1" max="100" value="${S.history.batchSize}" style="width:62px;text-align:center" data-set="batch_size" data-num="1:100" title="Episodes to download per batch">
      </div>`;
  }
  if (!items.length) {
    const msg = S.source === 'idx' && !S.idx.vid
      ? (S.idx.versions && S.idx.versions.length ? 'Choose a release version above to load its episodes.' : 'Reading the episode list...')
      : 'No episodes found for this show.';
    box.innerHTML = `<div class="panel empty"><p class="muted">${esc(msg)}</p></div>`;
    updateEpCountBadge();
    return;
  }
  const note = S.source === 'wit' ? S.wit.specNote : S.idx.specNote;
  const rangePlaceholder = S.source === 'idx' && S.idx.absolute ? 'e.g. 1-6, S2E3' : 'e.g. 1-7 or 8-14';
  const groups = new Map();
  items.forEach(it => {
    const g = S.source === 'wit' ? 'all' : (it.season === 0 ? 'specials' : String(it.season));
    if (!groups.has(g)) groups.set(g, []);
    groups.get(g).push(it);
  });
  const multi = S.source === 'idx' && groups.size > 1;
  const chips = [...groups.entries()].map(([g, list]) => {
    const label = g === 'specials' ? 'Specials' : g === 'all' ? '' : `Season ${g}`;
    const groupKeys = list.filter(i => i.avail).map(i => S.source === 'wit' ? i.num : i.key);
    const allSelected = groupKeys.length && groupKeys.every(k => S.source === 'wit' ? S.wit.sel.has(k) : S.idx.sel.has(k));
    const head = multi ? `<div class="season-label" style="display:flex;align-items:center;gap:8px;margin:10px 2px 6px"><b>${esc(label)}</b><span style="flex:1"></span><button class="btn ghost sm" data-act="selseason" data-s="${esc(g)}">${allSelected ? 'Clear season' : 'Select season'}</button></div>` : '';
    return head + `<div class="eps">${list.map(it => {
      const selected = isEpisodeSelected(it);
      let cls = 'ep';
      if (it.onDisk) cls += ' on-disk';
      else if (it.downloaded) cls += ' downloaded';
      if (!it.avail) cls += ' na';
      let tip = S.source === 'wit' ? `Episode ${it.num}` : `${multi ? 'S' + it.season + ' ' : ''}Episode ${it.num}`;
      if (it.title) tip += ` - ${it.title}`;
      if (it.onDisk) tip += ' (Saved on disk)';
      else if (it.downloaded) tip += ' (Downloaded previously; file may have been deleted)';
      else tip += ' (Not yet downloaded)';
      if (!it.avail) tip += ' - not available in this version';
      const text = S.source === 'idx' && S.idx.movie ? 'Movie' : pad2(it.num);
      const stateText = it.onDisk ? 'already on disk' : it.downloaded ? 'downloaded previously; file may be missing' : it.avail ? 'not downloaded yet' : 'unavailable in this version';
      const seasonText = S.source === 'idx' && multi ? `Season ${it.season}, ` : '';
      const accessibleName = `${seasonText}episode ${it.num}, ${stateText}, ${selected ? 'selected' : 'not selected'}`;
      return `<button type="button" class="${cls}" data-act="epchip" data-k="${esc(it.key)}" data-num="${it.num}" aria-pressed="${selected}" aria-label="${esc(accessibleName)}" ${it.avail ? '' : 'disabled'} title="${esc(tip)}">${text}</button>`;
    }).join('')}</div>`;
  }).join('');
  box.innerHTML = `
    <div class="panel">
      <div class="toolbar" style="flex-wrap:wrap;gap:8px">
        <button class="btn sm primary" data-act="selbatch" title="Select the next ${S.history.batchSize} un-downloaded episodes">${icon('play', 'sm')} Select Next Batch (${S.history.batchSize})</button>
        <button class="btn sm" data-act="selremaining" title="Select all episodes that were never downloaded">Select Remaining (${counts.unseen})</button>
        <button class="btn sm" data-act="selall">Select All</button>
        <button class="btn sm" data-act="clearsel">Clear Selection</button>
        ${hasHistory ? `<button class="btn sm" data-act="unmarkselected" ${selectedHistoryCount ? '' : 'disabled'}>Unmark selected${selectedHistoryCount ? ` (${selectedHistoryCount})` : ''}</button>` : ''}
        <span class="grow"></span>
        <label class="muted small" for="epRangeInp">Custom range</label>
        <input id="epRangeInp" class="input sm" style="width:150px" placeholder="${esc(rangePlaceholder)}" value="${esc(S.source === 'wit' ? S.wit.spec : S.idx.spec)}" spellcheck="false" autocomplete="off">
        <button class="btn sm" data-act="applyrange">Apply</button>
        <button class="btn sm ghost danger" data-act="resethistory" title="Clear download history for this show">Reset History</button>
      </div>
      <div class="feedback info" id="epRangeFb" style="display:none;margin:6px 16px 0"></div>
      <div class="episode-legend" role="group" aria-label="Episode status legend">
        <span><i class="ep-legend-chip selected" aria-hidden="true"></i>Selected</span>
        <span><i class="ep-legend-chip on-disk" aria-hidden="true"></i>Already on disk</span>
        <span><i class="ep-legend-chip downloaded" aria-hidden="true"></i>Downloaded previously</span>
        <span><i class="ep-legend-chip unseen" aria-hidden="true"></i>Not downloaded</span>
        <span><i class="ep-legend-chip unavailable" aria-hidden="true"></i>Unavailable</span>
      </div>
      <div class="eps-wrap">${chips}</div>
    </div>`;
  setRangeNote(note);
  updateEpCountBadge();
}
function selectNextBatch(notify = true) {
  const items = getEpisodeItems().filter(it => it.avail);
  if (!items.length) { if (notify) toast('No available episodes to select.', 'info'); return false; }
  const candidates = items.filter(it => it.unseen);
  const chosen = candidates.slice(0, S.history.batchSize || 7);
  if (!chosen.length) {
    if (notify) toast('There are no new episodes left. Reset this show’s history to download earlier episodes again.', 'info');
    return false;
  }
  setEpisodeSelection(chosen.map(it => S.source === 'wit' ? it.num : it.key), false);
  if (notify) toast(`Selected next batch: ${plural(chosen.length, 'episode')} (${chosen[0].num}–${chosen[chosen.length - 1].num}).`, 'ok');
  return true;
}
function autoSelectNextBatch() {
  const touched = S.source === 'wit' ? S.wit.selTouched : S.idx.selTouched;
  if (touched || selectedEpisodeSet().size) return false;
  return selectNextBatch(false);
}
function selectRemaining() {
  const chosen = getEpisodeItems().filter(it => it.avail && it.unseen);
  if (!chosen.length) { toast('No un-downloaded episodes remain.', 'info'); return; }
  setEpisodeSelection(chosen.map(it => S.source === 'wit' ? it.num : it.key));
  toast(`Selected ${plural(chosen.length, 'remaining episode')}.`, 'ok');
}
function selectAllEpisodes() {
  const chosen = getEpisodeItems().filter(it => it.avail);
  setEpisodeSelection(chosen.map(it => S.source === 'wit' ? it.num : it.key));
}
function clearEpisodeSelection() {
  setEpisodeSelection([]);
  setRangeNote(null);
}
function selectSeason(group) {
  const items = getEpisodeItems().filter(it => {
    const g = S.source === 'wit' ? 'all' : (it.season === 0 ? 'specials' : String(it.season));
    return g === group && it.avail;
  });
  if (!items.length) return;
  const sel = selectedEpisodeSet();
  const keys = items.map(it => S.source === 'wit' ? it.num : it.key);
  const all = keys.every(k => sel.has(k));
  const next = new Set(sel);
  keys.forEach(k => all ? next.delete(k) : next.add(k));
  setEpisodeSelection([...next]);
}
function parseWitSpec(text) {
  const s = String(text || '').trim();
  if (!s) return { ok: false, error: 'Type an episode number or range, e.g. 1-12 or 1,3,5-8' };
  const parts = s.split(/[\s,]+/);
  const eps = new Set();
  for (const part of parts) {
    if (!part) continue;
    const rangeMatch = part.match(/^(\d+)\s*-\s*(\d+)$/);
    if (rangeMatch) {
      const a = parseInt(rangeMatch[1], 10), b = parseInt(rangeMatch[2], 10);
      if (a < 1 || b < 1) return { ok: false, error: 'Episode numbers start at 1.' };
      const [lo, hi] = a <= b ? [a, b] : [b, a];
      if (hi - lo > 500) return { ok: false, error: 'Range is too large.' };
      for (let i = lo; i <= hi; i++) eps.add(i);
    } else if (/^\d+$/.test(part)) {
      const n = parseInt(part, 10);
      if (n < 1) return { ok: false, error: 'Episode numbers start at 1.' };
      eps.add(n);
    } else {
      return { ok: false, error: `Could not understand "${part}". Use formats like 1-12 or 1, 3, 5.` };
    }
  }
  if (!eps.size) return { ok: false, error: 'No valid episode numbers found.' };
  return { ok: true, eps: Array.from(eps).sort((a, b) => a - b) };
}
async function applyEpisodeRange() {
  const inp = $('#epRangeInp');
  const text = (inp ? inp.value : '').trim();
  if (!text) { setRangeNote({ kind: 'warn', text: 'Type a range first, for example 1-7.' }); return; }
  if (S.source === 'wit') {
    S.wit.spec = text;
    const r = parseWitSpec(text);
    if (!r.ok) { setRangeNote({ kind: 'err', text: r.error }); return; }
    const avail = new Set(getEpisodeItems().filter(i => i.avail).map(i => i.num));
    const keys = r.eps.filter(n => avail.has(n));
    if (!keys.length) { setRangeNote({ kind: 'warn', text: 'None of those episodes exist in this anime.' }); return; }
    setEpisodeSelection(keys);
    setRangeNote({ kind: 'ok', text: `${plural(keys.length, 'episode')} selected.` });
    return;
  }
  S.idx.spec = text;
  const r = await call('idx_parse_spec', text);
  if (!r.ok) { setRangeNote({ kind: 'err', text: r.error || 'Could not understand that range.' }); return; }
  const avail = new Set(getEpisodeItems().filter(i => i.avail).map(i => i.key));
  const keys = (r.keys || []).filter(k => avail.has(k));
  if (!keys.length) { setRangeNote({ kind: 'warn', text: 'None of those episodes exist in this version.' }); return; }
  setEpisodeSelection(keys);
  const missing = (r.missing || []).length;
  setRangeNote({ kind: missing ? 'warn' : 'ok', text: `${plural(keys.length, 'episode')} selected${missing ? `; ${missing} not available` : ''}.` });
}
async function unmarkSelectedHistory() {
  const keys = getEpisodeItems().filter(it => isEpisodeSelected(it) && it.inHistory)
    .map(it => S.source === 'wit' ? String(it.num) : `${it.season}:${it.num}`);
  if (!keys.length) { toast('Select one or more episodes marked as downloaded previously.', 'info'); return; }
  const yes = await confirmDialog({ title: `Unmark ${plural(keys.length, 'episode')}?`,
    message: 'This removes only the selected episodes from download history; it does not delete files. Files still on disk will continue to be skipped, so move or delete those files before downloading them again.',
    ok: 'Unmark episodes', danger: true });
  if (!yes) return;
  const id = historyShowId();
  const r = await call('unmark_downloaded_episodes', S.source, id, keys, legacyHistoryShowId() || null);
  if (!r || !r.ok) { toast((r && r.error) || 'Could not update download history.', 'err'); return; }
  await fetchShowHistory();
  renderStorageAndEpisodes();
  toast(`${plural(keys.length, 'episode')} unmarked. Select them to download again.`, 'ok');
}

async function resetHistory() {
  const id = historyShowId(); if (!id) return;
  const ok = await confirmDialog({ title: 'Reset download history?', message: 'This forgets which episodes were downloaded for this show. Files already on disk are not deleted. The next batch will treat them as new again.', ok: 'Reset history', danger: true });
  if (!ok) return;
  const r = await call('clear_show_history', S.source, id, legacyHistoryShowId() || null);
  if (!r.ok) { toast(r.error || 'Could not reset history.', 'err'); return; }
  S.history.downloadedKeys = new Set();
  S.wit.selTouched = false; S.idx.selTouched = false;
  await fetchShowHistory(); // refresh the real on-disk files; resetting history must not hide them
  setEpisodeSelection([], false);
  renderStorageAndEpisodes();
  autoSelectNextBatch();
  toast('Download history was reset for this show.', 'ok');
}

// ---------------------------------------------------------------------------------------- subtitle discovery (111477 only)
function subEpisodeGroups() {
  const items = getEpisodeItems().filter(i => i.avail);
  const chosen = items.filter(isEpisodeSelected);
  const list = chosen.length ? chosen : items;
  const groups = new Map();
  list.forEach(it => {
    const season = it.season == null ? 1 : Number(it.season);
    if (!groups.has(season)) groups.set(season, []);
    if (!groups.get(season).includes(it.num)) groups.get(season).push(it.num);
  });
  return groups;
}
function subtitleSelectionKey() {
  const groups = [...subEpisodeGroups().entries()].sort((a, b) => a[0] - b[0]);
  return showId() + '|' + groups.map(([s, eps]) => `${s}:${eps.sort((a, b) => a - b).join(',')}`).join('|');
}
async function runSubtitleDiscovery(force = false) {
  if (S.source !== 'idx' || !S.idx.show) return;
  const sub = S.subDiscovery;
  // A forced refresh (for example, after the user changes episode selection)
  // supersedes any in-flight lookup. The previous result is ignored by its token.
  if (sub.phase === 'checking' && !force) return;
  const groups = [...subEpisodeGroups().entries()];
  if (!groups.length) {
    sub.phase = 'none'; sub.found = false; sub.languages = []; sub.error = '';
    renderSubDiscovery(); renderReview(); return;
  }
  const key = subtitleSelectionKey();
  if (!force && sub.key === key && (sub.phase === 'found' || sub.phase === 'none' || sub.phase === 'error')) return;
  const prev = { confirmed: sub.confirmed, skipped: sub.skipped, selected: [...sub.selectedLangs], phase: sub.phase };
  const tok = ++sub.tok;
  sub.phase = 'checking'; sub.error = ''; sub.key = key;
  renderSubDiscovery();
  const showTitle = (S.idx.show && S.idx.show.show) || (S.idx.tm.ref && S.idx.tm.ref.title) || '';
  const merged = new Map();
  const errors = [];
  let totalRequested = 0;
  for (const [season, eps] of groups) {
    totalRequested += eps.length;
    const r = await call('subtitles_discover', showTitle, season, eps, 'idx');
    if (tok !== sub.tok) return;
    if (!r || !r.ok) { errors.push((r && r.error) || 'Subtitle check failed.'); continue; }
    if (!r.found || !r.languages || !r.languages.length) continue;
    r.languages.forEach(l => {
      const code = String(l.code || '').toLowerCase();
      if (!code) return;
      if (!merged.has(code)) merged.set(code, { code, name: l.name || code, count: 0, total: 0, all: true, source: l.source || '' });
      const m = merged.get(code);
      m.count += Number(l.count) || 0;
      m.total += Number(l.total) || 0;
      m.all = m.all && !!l.all_covered;
      if (l.source === 'native') m.source = 'native';
    });
  }
  const languages = [...merged.values()].map(l => ({
    code: l.code, name: l.name, count: l.count, total: l.total || totalRequested,
    all_covered: l.all && (l.total >= totalRequested || l.count >= totalRequested),
    coverage_text: (l.total >= totalRequested || l.count >= totalRequested)
      ? `Available for all ${totalRequested} selected episodes`
      : `Available for ${l.count} of ${totalRequested} selected episodes`,
    source: l.source
  }));
  if (languages.length) {
    sub.phase = 'found'; sub.found = true; sub.languages = languages; sub.error = '';
    const codes = new Set(languages.map(l => l.code));
    let selected = prev.selected.filter(c => codes.has(c));
    if (!selected.length) {
      const pref = Array.isArray(S.st.sub_langs) ? S.st.sub_langs.map(x => String(x).toLowerCase()) : [];
      selected = languages.filter(l => pref.includes(l.code)).map(l => l.code);
    }
    if (!selected.length) selected = [languages[0].code];
    sub.selectedLangs = selected;
    if (prev.confirmed) { sub.confirmed = true; sub.skipped = false; S.idx.subLangs = [...selected]; }
    else if (prev.skipped) { sub.confirmed = false; sub.skipped = true; S.idx.subLangs = []; }
    else if (S.st.sub_auto) { sub.confirmed = true; sub.skipped = false; S.idx.subLangs = [...selected]; }
    else { sub.confirmed = false; sub.skipped = false; S.idx.subLangs = []; }
  } else if (errors.length) {
    sub.phase = 'error'; sub.found = false; sub.languages = []; sub.confirmed = false; sub.skipped = false;
    sub.error = errors[0];
  } else {
    sub.phase = 'none'; sub.found = false; sub.languages = []; sub.confirmed = false; sub.skipped = false;
    sub.error = '';
  }
  renderSubDiscovery();
  renderReview();
}
const scheduleSubtitleRefresh = debounce(() => {
  if (S.source === 'idx' && S.idx.show) runSubtitleDiscovery(true);
}, 650);
function renderSubDiscovery() {
  const box = $('#subDiscoveryBox'); if (!box) return;
  if (S.source !== 'idx' || !S.idx.show) { box.innerHTML = ''; return; }
  const sub = S.subDiscovery;
  if (sub.phase === 'checking') {
    box.innerHTML = `<div class="sub-discovery-card"><div style="display:flex;align-items:center;gap:12px"><span class="spinner"></span><div><div class="sub-discovery-title">Checking for subtitles...</div><div class="muted small">Looking for subtitle tracks for the selected episodes</div></div></div></div>`;
    return;
  }
  if (sub.phase === 'error') {
    box.innerHTML = `<div class="sub-discovery-card"><div class="sub-discovery-header"><div class="sub-discovery-title">${icon('alert', 'sm')} Subtitle check failed</div></div>
      <div class="muted small" style="margin-bottom:10px">${esc(sub.error || 'The subtitle provider could not be reached.')} You can still download the episodes without subtitles.</div>
      <div class="sub-discovery-actions"><button class="btn sm" data-act="subretry">${icon('rotate', 'sm')}Try again</button><button class="btn sm ghost" data-act="subskip">Download without subtitles</button></div></div>`;
    return;
  }
  if (sub.phase === 'none') {
    box.innerHTML = `<div class="sub-discovery-card"><div class="sub-discovery-header"><div class="sub-discovery-title">${icon('info', 'sm')} No subtitles found</div><button class="btn sm ghost" data-act="subretry">${icon('rotate', 'sm')}Check again</button></div>
      <div class="muted small">No subtitle files were found for the selected episodes. The videos will be downloaded without extra subtitle files.</div></div>`;
    return;
  }
  if (sub.phase === 'found' && sub.confirmed) {
    const names = sub.languages.filter(l => sub.selectedLangs.includes(l.code)).map(l => l.name).join(', ');
    box.innerHTML = `<div class="sub-discovery-card found"><div class="sub-discovery-header"><div class="sub-discovery-title">${icon('circle-check', 'sm')} Subtitles selected</div>
      <div class="sub-discovery-actions"><button class="btn sm ghost" data-act="subedit">Change</button><button class="btn sm ghost" data-act="subskip">Remove</button></div></div>
      <div class="small"><b>${esc(names || 'Selected languages')}</b> will be downloaded with the episodes.</div></div>`;
    return;
  }
  if (sub.phase === 'found' && sub.skipped) {
    box.innerHTML = `<div class="sub-discovery-card"><div class="sub-discovery-header"><div class="sub-discovery-title">${icon('info', 'sm')} Subtitles skipped</div><button class="btn sm ghost" data-act="subedit">Add subtitles</button></div>
      <div class="muted small">No subtitle files will be downloaded for this show.</div></div>`;
    return;
  }
  if (sub.phase === 'found') {
    const chips = sub.languages.map(l => {
      const on = sub.selectedLangs.includes(l.code);
      return `<button class="sub-lang-chip ${on ? 'selected' : ''}" data-act="sublangtoggle" data-lang="${esc(l.code)}" title="${esc(l.coverage_text || '')}">
        ${on ? icon('check', 'sm') : ''}<span>${esc(l.name)}</span><span class="muted small">${esc(l.coverage_text || '')}</span></button>`;
    }).join('');
    box.innerHTML = `<div class="sub-discovery-card found">
      <div class="sub-discovery-header"><div class="sub-discovery-title">${icon('sparkles', 'sm')} Subtitles found</div><span class="muted small">Available for the selected episodes</span></div>
      <div class="small" style="margin-bottom:4px">Download subtitles with these episodes?</div>
      <div class="sub-lang-list">${chips}</div>
      <div class="sub-discovery-actions"><button class="btn primary sm" data-act="subadd">Add subtitles</button><button class="btn sm" data-act="subskip">No subtitles</button><button class="btn sm ghost" data-act="subretry" title="Check the selected episodes again">${icon('rotate', 'sm')}Refresh</button></div>
    </div>`;
  }
}
function subSelectedNames() {
  return S.subDiscovery.languages.filter(l => S.subDiscovery.selectedLangs.includes(l.code)).map(l => l.name).join(', ');
}
function toggleSubLang(code) {
  const sub = S.subDiscovery;
  if (sub.selectedLangs.includes(code)) sub.selectedLangs = sub.selectedLangs.filter(c => c !== code);
  else sub.selectedLangs.push(code);
  renderSubDiscovery();
}
function addSubtitles() {
  const sub = S.subDiscovery;
  if (!sub.selectedLangs.length) { toast('Choose at least one subtitle language, or choose “No subtitles”.', 'warn'); return; }
  sub.confirmed = true; sub.skipped = false;
  S.idx.subLangs = [...sub.selectedLangs];
  renderSubDiscovery(); renderReview();
}
function skipSubtitles() {
  const sub = S.subDiscovery;
  sub.confirmed = false; sub.skipped = true; S.idx.subLangs = [];
  renderSubDiscovery(); renderReview();
}
function editSubtitles() {
  const sub = S.subDiscovery;
  sub.confirmed = false; sub.skipped = false;
  renderSubDiscovery(); renderReview();
}

// ---------------------------------------------------------------------------------------- 111477: seasons, versions, episodes
function showSeasonControl() {
  const I = S.idx, d = I.show; if (!d) return '';
  if (I.movie) return `<span class="pill">Movie</span>`;
  const opts = (d.seasons || []).map(s => [s.number, s.label]);
  if (opts.length > 1) opts.unshift(['all', 'All seasons']);
  if (!opts.length) return '';
  if (opts.length === 1) return `<span class="pill">${esc(opts[0][1])}</span>`;
  const cur = String(I.scope);
  if (opts.length <= 6) return `<div class="seg" id="seasonRadioGroup" role="radiogroup" aria-label="Season">${opts.map(([v, l]) => { const on = String(v) === cur; return `<button type="button" role="radio" tabindex="${on ? 0 : -1}" aria-checked="${on}" data-act="scope" data-v="${v}">${esc(l)}</button>`; }).join('')}</div>`;
  return `<select class="select" style="width:220px" data-act-change="scope" aria-label="Season">${opts.map(([v, l]) => `<option value="${v}" ${String(v) === cur ? 'selected' : ''}>${esc(l)}</option>`).join('')}</select>`;
}
function langChip(v) {
  if (v && v.combined) return '<span class="chip-lang known" title="Audio tracks may differ between selected episodes">Mixed</span>';
  const a = S.audio[v.id] || { state: 'pending', text: 'Not checked yet' };
  const tip = { unknown: 'The file does not say which language it has.', failed: 'Check refused.', checking: 'Reading audio track...', pending: '' }[a.state] || '';
  if (a.state === 'checking') return `<span class="chip-lang checking" title="${tip}"><span class="spinner"></span>Checking</span>`;
  const cls = a.state === 'known' ? 'known' : a.state === 'failed' ? 'failed' : '';
  return `<span class="chip-lang ${cls}" title="${tip}">${esc(a.text)}</span>`;
}
function renderVersions() {
  const I = S.idx, box = $('#idxVersions'); if (!box) return;
  if (!I.show) { box.innerHTML = ''; return; }
  if (!I.versions.length) {
    box.innerHTML = `<div class="panel empty"><div class="ico">${icon('film', 'lg')}</div><h3>No versions found</h3><p>This season has no downloadable video files recognized.</p></div>`;
    return;
  }
  box.innerHTML = `<div class="panel vtable"><div class="vhead"><span></span><span>Version</span><span>Audio</span><span>Episodes</span><span>Size</span></div><div class="vbody" id="releaseVersionRadioGroup" role="radiogroup" aria-label="Release version">${I.versions.map(v => {
    const combined = !!v.combined;
    const res = combined ? 'Combined' : (v.resolution ? v.resolution + 'p' : 'Unknown');
    const det = combined ? 'Best available file per episode · multiple release groups' : [v.codec, v.container, v.group].filter(Boolean).join(' · ');
    const checked = I.vid === v.id;
    return `<button type="button" class="vrow ${combined ? 'combined' : ''}" role="radio" tabindex="${checked ? 0 : -1}" aria-label="Select ${combined ? 'combined files from multiple releases' : res + ' release ' + esc(v.source || '')}" aria-checked="${checked}" data-act="version" data-id="${esc(v.id)}"><span class="radio"></span>
      <span class="vmain"><span class="l1"><span class="res">${res}</span> ${combined ? '<span class="pill accent">Mix releases</span>' : esc(v.source || '')}</span><span class="l2">${esc(det) || '&nbsp;'}</span></span>
      <span class="vcell" data-lang="${esc(v.id)}">${langChip(v)}</span>
      <span class="vcell"><div class="l1">${v.episodes} of ${I.total}</div><div class="l2">${v.complete ? (combined ? 'All found episodes' : 'All episodes') : `<span style="color:var(--warn)">Incomplete</span> &middot; ${esc(v.coverage)}`}</div></span>
      <span class="vcell"><div class="l1">${v.avg_text ? '≈ ' + esc(v.avg_text) + ' each' : 'Size unknown'}</div><div class="l2">${v.total_text ? esc(v.total_text) + ' in total' : ''}</div></span></button>`;
  }).join('')}</div></div>${I.versions.some(v => v.combined) ? '<p class="muted small" style="margin:8px 4px 0">Combined uses the best available file for each episode across releases. Episodes that do not exist in any release are left out.</p>' : ''}`;
}
function updateLangChips() {
  $$('[data-lang]').forEach(el => {
    const v = S.idx.versions.find(x => x.id === el.dataset.lang);
    if (v) { const h = langChip(v); if (el.innerHTML !== h) el.innerHTML = h; }
  });
}
async function evalSmartProfile() {
  if (!S.idx.versions || !S.idx.versions.length) { S.smartProfile = null; renderSmartProfileBox(); return; }
  const r = await call('idx_eval_profile', S.st.profile || 'balanced');
  if (r.ok) {
    S.smartProfile = r;
    if (!S.idx.vid && r.chosen_id) S.idx.vid = r.chosen_id;
  } else {
    S.smartProfile = null;
  }
  renderSmartProfileBox();
}
function renderSmartProfileBox() {
  const sp = S.smartProfile, box = $('#smartProfileContainer');
  if (!box) return;
  if (!sp || !sp.chosen_id) { box.innerHTML = ''; return; }
  const profName = (sp.profile || 'balanced').toUpperCase();
  const alternativeLabels = (sp.alternatives || []).map(item => {
    if (typeof item === 'string') return item;
    if (!item || typeof item !== 'object') return '';
    const label = item.label || item.name || item.id || 'Alternative';
    return [label, item.reason].filter(Boolean).join(' — ');
  }).filter(Boolean);
  const alts = alternativeLabels.length ? `<div class="sp-alt" style="margin-top:4px;font-size:12px;color:var(--muted)"><b>Alternatives:</b> ${alternativeLabels.map(esc).join(' · ')}</div>` : '';
  box.innerHTML = `
    <div class="smart-profile-box" style="margin-bottom:14px">
      <div class="sp-header" style="display:flex;align-items:center;margin-bottom:8px">
        <span class="pill accent">${icon('sparkles', 'sm')} Profile: ${esc(profName)}</span>
        <span style="flex:1"></span>
        <select class="select sm" style="width:140px" data-act-change="changeprofile" aria-label="Release profile">
          <option value="balanced" ${sp.profile === 'balanced' ? 'selected' : ''}>Balanced</option>
          <option value="best" ${sp.profile === 'best' ? 'selected' : ''}>Best Quality</option>
          <option value="smallest" ${sp.profile === 'smallest' ? 'selected' : ''}>Smallest Size</option>
        </select>
      </div>
      <div class="sp-rec">
        <div style="font-weight:600">Recommended: <b>${esc(sp.chosen_label)}</b></div>
        <div class="muted small" style="margin-top:2px">${esc(sp.reason)}</div>
        ${alts}
      </div>
      <div style="margin-top:10px">
        <button class="btn sm ${S.idx.vid === sp.chosen_id ? 'ghost' : 'primary'}" data-act="applysmartver" data-id="${esc(sp.chosen_id)}">
          ${S.idx.vid === sp.chosen_id ? icon('check', 'sm') + ' Recommended Version Selected' : icon('sparkles', 'sm') + ' Use Recommended Version'}
        </button>
      </div>
    </div>`;
}
function renderIdxControls() {
  if (S.source !== 'idx' || !S.idx.show) return;
  const season = $('#idxSeason');
  if (season) season.innerHTML = `<div style="display:flex;align-items:center;gap:12px;flex-wrap:wrap"><span class="muted">Season</span>${showSeasonControl()}</div>`;
  renderSmartProfileBox();
  renderVersions();
}
async function loadScope(scope) {
  const I = S.idx;
  I.scope = scope;
  const tok = ++I.loadTok;
  const r = await call('idx_versions', scope, S.st.browser || 'auto', !!S.st.show_browser);
  if (tok !== I.loadTok) return;
  if (!r.ok) { toast(r.error || 'Could not read the versions.', 'err'); return; }
  I.versions = r.versions || [];
  I.absolute = !!r.absolute;
  I.hint = r.hint || '';
  I.total = r.total_episodes || 0;
  I.movie = !!r.movie_mode;
  if (!I.versions.some(v => v.id === I.vid)) I.vid = I.versions.length === 1 ? I.versions[0].id : null;
  await evalSmartProfile();
  if (tok !== I.loadTok) return;
  renderIdxControls();
  if (I.vid) await loadEpisodes(false);
  else {
    I.eps = []; I.sel = new Set();
    renderStorageAndEpisodes();
    await fetchShowHistory();
    renderStorageAndEpisodes();
    renderReview();
  }
}
async function loadEpisodes(selectAll = false) {
  const I = S.idx;
  if (!I.vid) return;
  const tok = (I.epsTok = (I.epsTok || 0) + 1);
  const r = await call('idx_episodes', I.vid);
  if (tok !== I.epsTok) return;
  if (!r.ok) { toast(r.error || 'Could not load episodes.', 'err'); return; }
  I.eps = r.episodes || r.eps || [];
  I.absolute = !!r.absolute;
  const avail = new Set(I.eps.filter(e => e.available !== false).map(e => String(e.key)));
  if (selectAll) { I.sel = new Set(avail); I.selTouched = true; }
  else I.sel = new Set([...I.sel].filter(k => avail.has(k)));
  renderStorageAndEpisodes();
  await afterEpisodesLoaded();
}
async function afterEpisodesLoaded() {
  await fetchShowHistory();
  renderStorageAndEpisodes();
  autoSelectNextBatch();
  renderReview();
  await runSubtitleDiscovery();
}

// ---------------------------------------------------------------------------------------- review + footer
function witSelectionText() {
  const W = S.wit;
  if (!W.sel || !W.sel.size) return 'No episodes selected';
  const arr = Array.from(W.sel).sort((a, b) => a - b);
  if (W.eps && arr.length === W.eps.length && W.eps.length > 1) return `All ${arr.length} episodes (${arr[0]} to ${arr[arr.length - 1]})`;
  const ranges = [];
  let start = arr[0], prev = arr[0];
  for (let i = 1; i < arr.length; i++) {
    if (arr[i] === prev + 1) prev = arr[i];
    else { ranges.push(start === prev ? String(start) : `${start}-${prev}`); start = prev = arr[i]; }
  }
  ranges.push(start === prev ? String(start) : `${start}-${prev}`);
  return `${arr.length} ${plural(arr.length, 'episode')} (${ranges.join(', ')})`;
}
function idxSelectionText() {
  const I = S.idx;
  if (!I.sel.size) return '';
  if (I.movie) return 'The movie';
  const s = I.summary;
  if (s && s.episodes) return `${plural(s.episodes, 'episode')}` + (s.describe ? ` (${s.describe})` : '');
  return `${plural(I.sel.size, 'episode')} selected`;
}
function idxDest() {
  const folder = showFolder();
  if (!folder) return (S.st.dir_idx || '').replace(/[\\/]+$/, '');
  if (S.st.idx_layout !== 'plex') return folder;
  const first = getEpisodeItems().find(isEpisodeSelected) || getEpisodeItems()[0];
  const season = first ? (first.season == null ? 1 : first.season) : 1;
  return joinPath(folder, `Season ${pad2(season)}`);
}
function readiness() {
  if (S.downloadActionPending) return { ok: false, text: 'Your download request is being submitted. Please wait.' };
  if (S.job && S.job.status === 'running') return { ok: false, text: 'A download is currently in progress.', link: true };
  const dc = S.destCheck[S.source];
  if (S.source === 'wit') {
    const c = witCheck();
    if (!S.wit.anime) return { ok: false, text: 'Search for an anime and choose it to continue.' };
    if (!c.valid) return { ok: false, text: 'The WitAnime episode link is missing. Choose the anime again.' };
    if (!S.wit.sel || !S.wit.sel.size) return { ok: false, text: 'Select at least one episode to continue.' };
    if (!Object.values(S.st.server_checks || {}).some(Boolean)) return { ok: false, text: 'Turn on at least one download server in Settings.' };
    if (!S.st.dir || (dc && !dc.ok)) return { ok: false, text: 'Choose a valid download folder in Settings.' };
    return { ok: true, text: `Ready: <b>${esc(witTitle())}</b>` };
  }
  const I = S.idx, h = S.helper;
  if (h && h.running && h.kind !== 'langs') return { ok: false, text: 'Please wait while the site is being read...' };
  if (!I.show) return { ok: false, text: 'Find a show to continue.' };
  if (!I.vid) return { ok: false, text: 'Choose a version to continue.' };
  if (!I.sel.size) return { ok: false, text: 'Select at least one episode.' };
  if (!S.st.dir_idx || (dc && !dc.ok)) return { ok: false, text: 'Choose a valid download folder in Settings.' };
  return { ok: true, text: `Ready: <b>${esc(I.show.show)}</b>` };
}
function renderReview() {
  const R = (k, v, sub) => `<div class="rv"><div class="k">${k}</div><div class="v ${v ? '' : 'missing'}">${v || 'Not chosen yet'}${sub ? `<span class="sub">${sub}</span>` : ''}</div></div>`;
  let h;
  if (!hasActiveShow()) {
    h = R('Status', 'Choose a show above to review and start a download.');
  } else if (S.source === 'wit') {
    const c = witCheck();
    const base = (S.st.dir || '').replace(/[\\/]+$/, ''), sep = base.includes('\\') ? '\\' : '/';
    h = R('Show', esc(witTitle())) + R('Source', 'WitAnime') + R('Episodes', esc(witSelectionText())) +
      R('Quality', esc(S.st.quality || 'FHD'), S.st.allow_lower ? 'Uses a lower quality if this one is not available' : '') +
      R('Subtitles', 'Arabic (built-in)') +
      R('Saved to', esc(c.valid ? base + sep + c.slug : base), '') + (S.st.links_only ? R('Mode', 'Collect links only', 'Nothing will be downloaded') : '');
  } else {
    const I = S.idx, v = I.versions.find(x => x.id === I.vid), s = I.summary;
    const ver = v ? (v.combined ? 'Combined across releases' : `${v.resolution ? v.resolution + 'p' : ''} ${esc(v.source || '')} ${esc(v.codec || '')}`.trim()) : '';
    const subText = I.subLangs && I.subLangs.length ? esc(subSelectedNames() || I.subLangs.join(', ')) : 'None selected';
    h = R('Show', I.show ? esc(I.show.show) : '') + R('Source', '111477') + R('Version', ver, v ? esc(v.combined ? 'Best available file per episode; source release may vary' : [v.container, v.group].filter(Boolean).join(' · ')) : '') +
      R('Episodes', esc(idxSelectionText())) + R('Estimated size', s && s.size ? '≈ ' + esc(fmtSize(s.size)) : (s && s.files ? 'Not available' : ''), '') +
      R('Subtitles', subText, I.subLangs && I.subLangs.length ? 'Downloaded with the episodes' : '') +
      R('Saved to', esc(idxDest()), '') + (S.st.idx_links_only ? R('Mode', 'Collect links only', 'Nothing will be downloaded') : '');
  }
  const box = $('#review'); if (box) box.innerHTML = h;
  const rd = readiness(), why = $('#why'), btn = $('#startBtn'), qbtn = $('#queueBtn');
  if (why) {
    why.className = 'why ' + (rd.ok ? 'ready' : '');
    why.innerHTML = rd.ok ? icon('circle-check', 'sm') + ' ' + rd.text : esc(rd.text) + (rd.link ? ' <button class="btn ghost sm" data-act="nav" data-to="downloads">View</button>' : '');
  }
  if (btn) btn.disabled = !rd.ok || S.downloadActionPending;
  if (qbtn) qbtn.disabled = !rd.ok || S.downloadActionPending;
  const lo = S.source === 'wit' ? S.st.links_only : S.st.idx_links_only;
  const lbl = $('#startLbl'); if (lbl) lbl.textContent = S.downloadActionPending && S.downloadActionMode === 'start' ? (lo ? 'Collecting…' : 'Starting…') : (lo ? 'Collect Links' : 'Start Download');
  const qlbl = qbtn && qbtn.querySelector('span');
  if (qlbl) qlbl.textContent = S.downloadActionPending && S.downloadActionMode === 'queue' ? 'Adding…' : 'Add to Queue';
}
function renderAll() {
  renderSource();
  if (hasActiveShow()) {
    $('#showWorkflow').hidden = false;
    $('#mainResults').hidden = true;
    $('#idxSpecificSection').hidden = S.source !== 'idx';
    $('#witSpecificSection').hidden = S.source !== 'wit';
    renderSelectedShow();
    if (S.source === 'idx') { renderIdxControls(); renderSubDiscovery(); }
    renderStorageAndEpisodes();
  } else {
    $('#showWorkflow').hidden = true;
    $('#mainResults').hidden = false;
    renderMainResults();
  }
  renderReview();
}

// ---------------------------------------------------------------------------------------- START & QUEUE
async function startDownload() {
  if (S.downloadActionPending) return;
  const btn = $('#startBtn');
  if (!btn || btn.disabled) return;
  S.downloadActionPending = true; S.downloadActionMode = 'start'; renderReview();
  try {
    let r, src = S.source;
    if (src === 'wit') {
      const c = witCheck();
      const selArr = Array.from(S.wit.sel || []).sort((a, b) => a - b);
      if (!selArr.length) { toast('Please select at least one episode to download.', 'err'); return; }
      const o = { url: c.url, mode: 'range', start: selArr[0], end: selArr[selArr.length - 1], episodes: selArr,
        quality: S.st.quality || 'FHD', allow_lower: S.st.allow_lower, servers: S.st.server_checks,
        title: witTitle(), priority: S.st.server_priority, parallel: S.st.parallel, browser: S.st.browser,
        unzip: S.st.unzip, keep_zip: S.st.keep_zip, links_only: S.st.links_only, detailed: S.st.detailed,
        show_browser: S.st.show_browser, dir: S.st.dir, poster_url: S.wit.anime ? S.wit.anime.poster : '' };
      set({ url: c.url });
      S.lastStart = { src, o }; r = await call('wit_start', o);
    } else {
      const o = { version_id: S.idx.vid, keys: [...S.idx.sel], dir: S.st.dir_idx, naming: namingValue(),
        layout: S.st.idx_layout, links_only: S.st.idx_links_only, detailed: S.st.detailed,
        browser: S.st.browser, show_browser: S.st.show_browser, sub_langs: [...(S.idx.subLangs || [])],
        poster_url: S.idx.tm.ref ? S.idx.tm.ref.poster : '', media_type: S.idx.show && S.idx.show.movie_mode ? 'movie' : 'tv' };
      S.lastStart = { src, o }; r = await call('idx_start', o);
      if (r && !r.ok && r.code === 'low_space') {
        const yes = await confirmDialog({ title: 'Not enough free space', message: `${r.error} Download episodes in order and stop when the disk is full?`, ok: 'Download anyway' });
        if (yes) { o.accept_low_space = true; S.lastStart = { src, o }; r = await call('idx_start', o); }
        else return;
      }
    }
    if (!r || !r.ok) { toast((r && r.error) || 'Could not start.', 'err', 7000); return; }
    S.logSeq = 0; S.logText = ''; S.jobStarted = null; S.openWhy.clear();
    await pollNow(); go('downloads');
  } catch (e) {
    toast('Could not start the download: ' + (e && e.message || e), 'err', 7000);
  } finally {
    S.downloadActionPending = false; S.downloadActionMode = ''; renderReview();
  }
}
async function addToQueue() {
  if (S.downloadActionPending) return;
  const rd = readiness();
  if (!rd.ok) { toast(rd.text.replace(/<[^>]+>/g, ''), 'err'); return; }
  S.downloadActionPending = true; S.downloadActionMode = 'queue'; renderReview();
  try {
    let r, src = S.source;
    if (src === 'wit') {
      const c = witCheck();
      const selArr = Array.from(S.wit.sel || []).sort((a, b) => a - b);
      if (!selArr.length) { toast('Please select at least one episode to queue.', 'err'); return; }
      const o = { url: c.url, slug: (S.wit.anime && S.wit.anime.slug) || c.slug, mode: 'range',
        start: selArr[0], end: selArr[selArr.length - 1], episodes: selArr, quality: S.st.quality || 'FHD',
        allow_lower: S.st.allow_lower, servers: S.st.server_checks, title: witTitle(), priority: S.st.server_priority,
        parallel: S.st.parallel, browser: S.st.browser, unzip: S.st.unzip, keep_zip: S.st.keep_zip,
        links_only: S.st.links_only, detailed: S.st.detailed, show_browser: S.st.show_browser, dir: S.st.dir,
        poster_url: S.wit.anime ? S.wit.anime.poster : '' };
      r = await call('queue_add_wit', o);
    } else {
      const o = { version_id: S.idx.vid, keys: [...S.idx.sel], dir: S.st.dir_idx, naming: namingValue(),
        layout: S.st.idx_layout, links_only: S.st.idx_links_only, detailed: S.st.detailed, browser: S.st.browser,
        show_browser: S.st.show_browser, sub_langs: [...(S.idx.subLangs || [])],
        poster_url: S.idx.tm.ref ? S.idx.tm.ref.poster : '' };
      r = await call('queue_add_idx', o);
    }
    if (!r || !r.ok) { toast((r && r.error) || 'Could not add to queue.', 'err'); return; }
    toast('Added to download queue!', 'ok', 3500);
    const q = await call('queue_list');
    if (q && q.ok) S.queue = q.items || [];
    updateDot();
  } catch (e) {
    toast('Could not add to queue: ' + (e && e.message || e), 'err');
  } finally {
    S.downloadActionPending = false; S.downloadActionMode = ''; renderReview();
  }
}
async function retryLast() {
  const l = S.lastStart; if (!l) { go('new'); return; }
  const o = { ...l.o, accept_low_space: true };
  const r = await call(l.src === 'wit' ? 'wit_start' : 'idx_start', o);
  if (!r.ok) { toast(r.error || 'Could not start.', 'err', 7000); return; }
  S.logSeq = 0; S.logText = ''; S.jobStarted = null; S.openWhy.clear(); await pollNow();
}
async function retryEpisodes(ids, button) {
  const last = S.lastStart;
  if (!last || !Array.isArray(ids) || !ids.length) { toast('The original download selection is no longer available. Select the show and episodes again.', 'warn'); return; }
  if (S.job && S.job.status === 'running') { toast('A download is already running. Stop it or wait for it to finish.', 'warn'); return; }
  const o = { ...last.o };
  if (last.src === 'wit') {
    const eps = [...new Set(ids.map(x => Number(String(x).match(/\d+/)?.[0])).filter(n => Number.isInteger(n) && n > 0))].sort((a,b) => a-b);
    if (!eps.length) { toast('Could not identify the selected episode numbers.', 'err'); return; }
    o.episodes = eps; o.mode = 'range'; o.start = eps[0]; o.end = eps[eps.length - 1];
  } else {
    const keys = ids.map(id => { const m = String(id).match(/S(\d+)E(\d+)/i); return m ? `${Number(m[1])}:${Number(m[2])}` : null; }).filter(Boolean);
    if (!keys.length) { toast('Could not identify the selected season and episode numbers.', 'err'); return; }
    o.keys = [...new Set(keys)];
  }
  const oldLabel = button && button.textContent;
  if (button) { button.disabled = true; button.textContent = 'Retrying…'; }
  try {
    let r = await call(last.src === 'wit' ? 'wit_start' : 'idx_start', o);
    if (r && !r.ok && r.code === 'low_space') {
      const yes = await confirmDialog({ title: 'Not enough free space', message: r.error, ok: 'Continue anyway' });
      if (yes) { o.accept_low_space = true; r = await call('idx_start', o); }
    }
    if (!r || !r.ok) { toast((r && r.error) || 'Could not retry the selected episodes.', 'err', 7000); return; }
    S.lastStart = { src: last.src, o };
    S.logSeq = 0; S.logText = ''; S.jobStarted = null; S.openWhy.clear();
    await pollNow(); go('downloads');
  } finally {
    if (button && button.isConnected) { button.disabled = false; button.textContent = oldLabel || 'Retry'; }
  }
}
async function renderQueue() {
  const box = $('#queuePage');
  if (!box) return;
  const scroll = box.closest('.scroll');
  const scrollTop = scroll ? scroll.scrollTop : 0;
  const active = document.activeElement;
  const focusInfo = active && active.dataset ? { act: active.dataset.act, id: active.dataset.id, dir: active.dataset.dir } : null;
  const r = await call('queue_list');
  const loadError = !r || r.ok !== true;
  if (!loadError) S.queue = r.items || [];
  updateDot();
  const items = S.queue || [];
  const failedN = items.filter(x => x.status === 'failed').length;
  const doneN = items.filter(x => x.status === 'completed').length;

  let content = '';
  if (!items.length) {
    content = `<div class="panel empty"><div class="ico">${icon('list', 'lg')}</div><h3>Download Queue is Empty</h3><p>Choose a show on the Download page and click <b>Add to Queue</b> to queue multiple items.</p><div style="margin-top:14px"><button class="btn primary" data-act="nav" data-to="new">${icon('plus', 'sm')}Add Downloads</button></div></div>`;
  } else {
    content = `
      <div class="panel" style="overflow-x:auto">
        <table class="queue-table">
          <thead>
            <tr>
              <th style="width:40px">#</th>
              <th>Show / Title</th>
              <th>Source</th>
              <th>Status</th>
              <th>Progress</th>
              <th>Priority</th>
              <th style="text-align:right">Actions</th>
            </tr>
          </thead>
          <tbody>
            ${items.map((item, idx) => {
              const pillCls = { pending: '', running: 'accent', completed: 'ok', failed: 'err', paused: 'warn', cancelled: '' }[item.status] || '';
              const statusLabel = { pending: 'Waiting', running: 'Downloading', completed: 'Completed', failed: 'Failed', paused: 'Paused', cancelled: 'Cancelled' }[item.status] || 'Waiting';
              const prog = Math.max(0, Math.min(100, Number(item.progress) || 0));
              const isRun = item.status === 'running', isP = item.status === 'pending', isFail = item.status === 'failed';
              return `<tr>
                <td data-label="#" class="mono small">${idx + 1}</td>
                <td data-label="Show / Title">
                  <div style="font-weight:600">${esc(item.title)}</div>
                  <div class="muted small">${esc(item.subtitle || '')}</div>
                </td>
                <td data-label="Source"><span class="source-badge ${esc(item.source)}">${esc(item.source === 'wit' ? 'WitAnime' : '111477')}</span></td>
                <td data-label="Status"><span class="pill ${pillCls}">${statusLabel}</span></td>
                <td data-label="Progress" style="min-width:110px">
                  <div class="bar sm" role="progressbar" aria-label="Download progress for ${esc(item.title)}" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${prog}"><i style="width:${prog}%"></i></div>
                  <div class="muted small" style="margin-top:2px">${prog}%</div>
                </td>
                <td data-label="Priority">
                  <select class="select sm" data-act-change="qpriority" data-id="${item.id}" aria-label="Priority for ${esc(item.title)}" style="width:90px">
                    <option value="20" ${item.priority >= 20 ? 'selected' : ''}>High</option>
                    <option value="10" ${item.priority === 10 ? 'selected' : ''}>Normal</option>
                    <option value="0" ${item.priority <= 0 ? 'selected' : ''}>Low</option>
                  </select>
                </td>
                <td data-label="Actions" style="text-align:right">
                  <div class="queue-primary-actions">
                    ${isRun || isP ? `<button class="btn ghost sm" data-act="qpause" data-id="${item.id}" aria-label="Pause ${esc(item.title)}">Pause</button>` : ''}
                    ${item.status === 'paused' ? `<button class="btn ghost sm" data-act="qresume" data-id="${item.id}" aria-label="Resume ${esc(item.title)}">Resume</button>` : ''}
                    ${isFail ? `<button class="btn ghost sm" data-act="qretry" data-id="${item.id}" aria-label="Retry ${esc(item.title)}">Retry</button>` : ''}
                    ${isRun || isP ? `<button class="btn ghost sm danger" data-act="qcancel" data-id="${item.id}" aria-label="Cancel ${esc(item.title)}">Cancel</button>` : ''}
                    <details class="queue-more"><summary aria-label="More actions for ${esc(item.title)}">More</summary><div class="queue-more-menu">
                      <button class="btn ghost sm" data-act="qmove" data-id="${item.id}" data-dir="-1" ${idx === 0 ? 'disabled' : ''}>${icon('arrow-up', 'sm')}Move earlier</button>
                      <button class="btn ghost sm" data-act="qmove" data-id="${item.id}" data-dir="1" ${idx === items.length - 1 ? 'disabled' : ''}>${icon('arrow-down', 'sm')}Move later</button>
                      ${!isRun ? `<button class="btn ghost sm danger" data-act="qremove" data-id="${item.id}">${icon('x', 'sm')}Remove</button>` : ''}
                    </div></details>
                  </div>
                </td>
              </tr>`;
            }).join('')}
          </tbody>
        </table>
      </div>
    `;
  }

  box.innerHTML = `
    <header class="page-head">
      <div style="display:flex;align-items:center;justify-content:space-between">
        <div>
          <h1>Download Queue</h1>
          <p class="muted">Sequential background processing with priority scheduling and crash recovery.</p>
        </div>
        <div style="display:flex;gap:8px">
          ${failedN ? `<button class="btn sm" data-act="qretryall">${icon('rotate', 'sm')}Retry All Failed</button>` : ''}
          ${doneN ? `<button class="btn sm" data-act="qcleardone">${icon('check', 'sm')}Clear Finished</button>` : ''}
        </div>
      </div>
    </header>
    ${loadError ? `<div class="banner warn" role="alert">The queue could not be refreshed. Showing the last known queue state. ${esc(r && r.error || '')}</div>` : ''}
    ${content}
  `;
  if (scroll) scroll.scrollTop = scrollTop;
  if (focusInfo && focusInfo.act) {
    const candidate = [...box.querySelectorAll('[data-act]')].find(el => el.dataset.act === focusInfo.act && (!focusInfo.id || el.dataset.id === focusInfo.id) && (!focusInfo.dir || el.dataset.dir === focusInfo.dir));
    if (candidate) candidate.focus({ preventScroll: true });
  }
}

// ---------------------------------------------------------------------------------------- WATCHLIST SCREEN
async function renderWatchlist() {
  const box = $('#watchlistPage');
  const r = await call('watchlist_list');
  if (r.ok) S.watchlist = r.items || [];
  updateDot();
  const items = S.watchlist || [];

  let content = '';
  if (!items.length) {
    content = `<div class="panel empty"><div class="ico">${icon('bookmark', 'lg')}</div><h3>Your Watchlist is Empty</h3><p>Subscribe to ongoing anime or TV series in Discover to automatically check for new episodes.</p><div style="margin-top:14px"><button class="btn primary" data-act="nav" data-to="new">${icon('search', 'sm')}Find Shows</button></div></div>`;
  } else {
    content = `<div class="cards-grid">${items.map(item => {
      const hasNew = !!item.has_new;
      return `
        <div class="media-card">
          <div class="poster">
            <span class="ph">${icon(item.source === 'wit' ? 'play' : 'tv', 'xl')}</span>
            ${item.poster_url ? `<img data-remote="${esc(item.poster_url)}" data-kind="${String(item.poster_url).includes('image.tmdb.org') ? 'tmdb' : 'wit'}" alt="Poster for ${esc(item.title)}">` : ''}
            <span class="badge ${item.source}">${esc(item.source === 'wit' ? 'WitAnime' : '111477')}</span>
            ${hasNew ? `<span class="pill ok" style="position:absolute;top:8px;right:8px;font-size:10px;font-weight:700">NEW</span>` : ''}
          </div>
          <div class="content">
            <div class="title" title="${esc(item.title)}">${esc(item.title)}</div>
            <div class="muted small">${item.latest_episode ? `Latest: Episode ${item.latest_episode}` : 'Checking episodes...'}</div>
            <div class="muted small">Last checked: ${esc(item.last_checked ? new Date(item.last_checked * 1000).toLocaleDateString() : 'Never')}</div>
            <div style="margin-top:8px;display:flex;align-items:center;justify-content:space-between">
              <label class="watchlist-auto-label"><span class="small muted">Auto-Queue</span><span class="switch sm"><input type="checkbox" data-act-change="wlautoqueue" data-id="${item.id}" aria-label="Automatically queue new episodes of ${esc(item.title)}" ${item.auto_queue ? 'checked' : ''}><span class="track"></span></span></label>
            </div>
            <div style="margin-top:12px;display:flex;gap:6px">
              <button class="btn sm" style="flex:1" data-act="wlcheck" data-id="${item.id}">${icon('rotate', 'sm')}Check</button>
              <button class="btn sm icon ghost danger" data-act="wlremove" data-id="${item.id}" aria-label="Remove ${esc(item.title)} from Watchlist" title="Remove from Watchlist">${icon('x', 'sm')}</button>
            </div>
          </div>
        </div>
      `;
    }).join('')}</div>`;
  }

  box.innerHTML = `
    <header class="page-head">
      <div style="display:flex;align-items:center;justify-content:space-between">
        <div>
          <h1>Watchlist &amp; Subscriptions</h1>
          <p class="muted">Track ongoing shows and detect new releases safely with cooldown awareness.</p>
        </div>
        <div style="display:flex;gap:8px">
          <button class="btn primary sm" data-act="wlcheckall">${icon('rotate', 'sm')}Check All</button>
        </div>
      </div>
    </header>
    ${content}
  `;
  loadPosters();
}

// ---------------------------------------------------------------------------------------- MEDIA LIBRARY
function ensureLibraryShell() {
  const box = $('#libraryPage');
  if (!box) return null;
  if (!$('#libResults', box)) {
    box.innerHTML = `
      <header class="page-head">
        <div class="lib-head-row">
          <div>
            <h1>Media Library</h1>
            <p class="muted">Safe, read-only scanner detecting seasons, episode gaps, and completeness.</p>
          </div>
          <button class="btn primary sm" id="libScanBtn" type="button" data-act="libscan">
            ${icon('rotate', 'sm')}Rescan Folders
          </button>
        </div>
        <div class="lib-toolbar" style="margin-top:14px;display:flex;gap:12px;align-items:center;flex-wrap:wrap">
          <div class="pills-row" id="libPills" aria-label="Filter library by category">
            <button type="button" class="pill-btn" data-act="libcat" data-cat="all" aria-pressed="false">All</button>
            <button type="button" class="pill-btn" data-act="libcat" data-cat="anime" aria-pressed="false">Anime</button>
            <button type="button" class="pill-btn" data-act="libcat" data-cat="tv" aria-pressed="false">TV</button>
            <button type="button" class="pill-btn" data-act="libcat" data-cat="movie" aria-pressed="false">Movies</button>
          </div>
          <form id="libSearchForm" class="lib-search-form" role="search">
            <label class="sr-only" for="libSearch">Filter media library by title</label>
            <input class="input sm" type="search" id="libSearch" name="q" placeholder="Filter titles…" autocomplete="off" value="${esc(S.librarySearch || '')}">
            <button class="btn sm" type="button" id="libClearSearch" data-act="libclearsearch" aria-label="Clear library search" hidden>Clear</button>
          </form>
          <label class="lib-missing-filter"><input type="checkbox" id="libMissingToggle" ${S.libraryMissingOnly ? 'checked' : ''}><span>Show only titles with missing episodes</span></label>
        </div>
        <div id="libScanStatus" class="small muted" role="status" aria-live="polite" aria-atomic="true"></div>
      </header>
      <section id="libResults" aria-live="off" aria-busy="false"></section>
    `;
  }
  updateLibraryToolbar();
  return box;
}
function updateLibraryToolbar() {
  const scan = $('#libScanBtn');
  if (scan) {
    scan.disabled = !!S.libraryScanning;
    scan.innerHTML = S.libraryScanning ? '<span class="spinner sm"></span>Scanning…' : `${icon('rotate', 'sm')}Rescan Folders`;
  }
  const status = $('#libScanStatus');
  if (status) { const n = S.libraryScanProgress && Number(S.libraryScanProgress.scanned_files || 0); status.textContent = S.libraryScanning ? `Scanning your download folders… ${n ? `${n.toLocaleString()} video files checked.` : 'Your existing library remains available.'}` : ''; }
  $$('#libPills [data-cat]').forEach(btn => {
    const active = btn.dataset.cat === S.libraryCat;
    btn.classList.toggle('active', active);
    btn.setAttribute('aria-pressed', String(active));
  });
  const search = $('#libSearch');
  if (search && search.value !== S.librarySearch) search.value = S.librarySearch;
  const clear = $('#libClearSearch');
  if (clear) clear.hidden = !S.librarySearch;
  const missing = $('#libMissingToggle');
  if (missing) missing.checked = !!S.libraryMissingOnly;
}
function renderLibraryCards(items) {
  const box = $('#libResults');
  if (!box) return;
  if (!items.length) {
    let title, body, action = '';
    const allItems = S.library || [];
    if (!allItems.length && !S.librarySearch && S.libraryCat === 'all') {
      title = 'No media has been scanned yet';
      body = 'Scan your download folders to index local series, movies, and episodes. This scanner only reads your files.';
      action = `<button class="btn primary" type="button" data-act="libscan" ${S.libraryScanning ? 'disabled' : ''}>${icon('rotate', 'sm')}Scan Library Folders</button>`;
    } else if (S.libraryMissingOnly && allItems.length && !items.length && !S.librarySearch && S.libraryCat === 'all') {
      title = 'No titles have missing episodes';
      body = 'Every scanned title is currently complete.';
      action = `<button class="btn" type="button" data-act="libclearfilters">Clear filters</button>`;
    } else {
      title = 'No titles match this search';
      body = 'Try a different title, category, or missing-episodes filter.';
      action = `<button class="btn" type="button" data-act="libclearfilters">Clear filters</button>`;
    }
    box.innerHTML = `<div class="panel empty"><div class="ico">${icon('library', 'lg')}</div><h3>${title}</h3><p>${body}</p><div style="margin-top:14px">${action}</div></div>`;
    return;
  }
  box.innerHTML = `<div class="cards-grid">${items.map(item => {
    const missing = item.missing_count || 0;
    const label = `View episodes for ${item.title}`;
    return `
      <article class="media-card library-media-card">
        <button class="lib-card-button" type="button" data-act="libdetail" data-id="${item.id}" aria-label="${esc(label)}">
          <span class="poster">
            <span class="ph">${icon(item.category === 'movie' ? 'film' : 'tv', 'xl')}</span>
            <span class="badge">${esc(item.category || 'media')}</span>
          </span>
          <span class="content">
            <span class="title" title="${esc(item.title)}">${esc(item.title)}</span>
            <span class="muted small">${item.season_count || 1} seasons · ${item.episode_count || 0} episodes</span>
            <span style="margin-top:8px">${missing > 0 ? `<span class="pill warn">${missing} Missing</span>` : `<span class="pill ok">Complete</span>`}</span>
            <span class="muted small mono library-path">${esc(item.path)}</span>
            <span class="library-card-action">View episodes ${icon('chevron-right', 'sm')}</span>
          </span>
        </button>
      </article>`;
  }).join('')}</div>`;
}
async function renderLibrary(requestId = null) {
  ensureLibraryShell();
  const token = requestId == null ? ++S.libraryRequestId : requestId;
  const query = S.librarySearch || '';
  const category = S.libraryCat || 'all';
  updateLibraryToolbar();
  const results = $('#libResults');
  if (!results) return;
  results.setAttribute('aria-busy', 'true');
  const r = await call('library_list', category, query.trim());
  if (token !== S.libraryRequestId) return;
  results.setAttribute('aria-busy', 'false');
  if (!r || r.ok !== true) {
    results.innerHTML = `<div class="panel empty" role="alert"><div class="ico">${icon('alert', 'lg')}</div><h3>Could not load the library</h3><p>${esc((r && r.error) || 'The library request failed. Your scanned files have not been changed.')}</p><div style="margin-top:14px"><button class="btn" type="button" data-act="libretry">Try again</button></div></div>`;
    return;
  }
  S.library = r.items || [];
  // The library is useful immediately: on its first visit, automatically index
  // the current download destinations when there is no saved library yet.
  if (!S.library.length && !S.librarySearch && S.libraryCat === 'all' &&
      !S.libraryAutoScanAttempted && !S.libraryScanning) {
    S.libraryAutoScanAttempted = true;
    await runLibraryScan(true);
    return;
  }
  let filtered = S.library;
  if (S.libraryMissingOnly) filtered = filtered.filter(x => (x.missing_count || 0) > 0);
  renderLibraryCards(filtered);
  if (S.libraryScanError) {
    results.insertAdjacentHTML('afterbegin', `<div class="banner warn library-scan-error" role="alert"><div class="b-txt"><b>Library scan failed</b><div class="b-body">${esc(S.libraryScanError)} Your existing library data has been kept.</div></div><button class="btn sm" type="button" data-act="libscan" ${S.libraryScanning ? 'disabled' : ''}>Retry scan</button></div>`);
  }
  const status = $('#libScanStatus');
  if (status && !S.libraryScanning) status.textContent = `${plural(filtered.length, 'title')} shown`;
}
async function runLibraryScan(silent = false) {
  if (S.libraryScanning) return;
  S.libraryAutoScanAttempted = true;
  S.libraryScanning = true;
  S.libraryScanError = '';
  S.libraryScanProgress = null;
  updateLibraryToolbar();
  const results = $('#libResults');
  if (results) results.setAttribute('aria-busy', 'true');
  if (!silent) toast('Scanning library folders…', 'info', 3000);

  try {
    const started = await call('library_scan');
    if (!started || started.ok !== true) {
      throw new Error((started && started.error) || 'Could not start the library scan.');
    }

    const deadline = Date.now() + 15 * 60 * 1000;
    while (Date.now() < deadline) {
      await new Promise(resolve => setTimeout(resolve, 400));
      const status = await call('library_status');
      if (!status || status.ok !== true) {
        throw new Error((status && status.error) || 'Could not read the library scan status.');
      }
      S.libraryScanProgress = status.progress || null;
      updateLibraryToolbar();
      if (!status.scanning) {
        if (status.error || (status.result && status.result.ok === false)) {
          throw new Error(status.error || status.result.error || 'The library scan failed.');
        }
        const found = Number((status.result && status.result.found_items) || 0);
        S.libraryScanError = '';
        if (!silent) toast(`Library scan complete: ${found} ${found === 1 ? 'title' : 'titles'} found.`, 'ok');
        break;
      }
    }
    if (Date.now() >= deadline) throw new Error('The library scan is taking too long. You can retry it.');
  } catch (error) {
    S.libraryScanError = String(error && error.message ? error.message : error);
    if (!silent) toast(S.libraryScanError, 'err');
  } finally {
    S.libraryScanning = false;
    S.libraryScanProgress = null;
    updateLibraryToolbar();
    await renderLibrary();
  }
}

const debouncedLibrarySearch = debounce(token => renderLibrary(token), 280);
async function showLibraryDetail(itemId) {
  const trigger = document.activeElement;
  const r = await call('library_episodes', itemId);
  if (!r || r.ok !== true) { toast((r && r.error) || 'Could not load this title’s episodes.', 'err'); return; }
  const item = S.library.find(x => x.id === +itemId);
  $('#missingDlgTitle').textContent = item ? `${item.title} — Episodes` : 'Episodes & Gaps';
  const eps = r.episodes || [];
  let h = '';
  if (!eps.length) {
    h = '<p class="muted">No episode files found in this directory.</p>';
  } else {
    h = `<div class="mono small" style="max-height:260px;overflow-y:auto;line-height:1.8">` +
      eps.map(e => `
        <div style="display:flex;align-items:center;justify-content:space-between;padding:4px 0;border-bottom:1px solid var(--border)">
          <span>${icon(e.is_missing ? 'circle-x' : 'circle-check', 'sm')} S${pad2(e.season_number)}E${pad2(e.episode_number)}: ${esc(e.file_name || 'Missing Episode')}</span>
          ${e.file_path ? `<button class="btn sm primary btn-play" data-act="playfile" data-path="${esc(e.file_path)}" style="padding:2px 8px;font-size:11px">${icon('play', 'sm')}Play</button>` : ''}
        </div>
      `).join('') +
      `</div>`;
  }
  $('#missingDlgList').innerHTML = h;
  S.activeMissing = item;
  showDialog($('#missingDlg'), trigger);
}
// ---------------------------------------------------------------------------------------- downloads screen
const STATUS_PILL = { running: ['Downloading', 'accent'], completed: ['Completed', 'ok'], needs_attention: ['Needs attention', 'warn'], failed: ['Failed', 'err'], stopped: ['Stopped', ''] };
function epRow(e, j) {
  const open = S.openWhy.has(e.id), label = esc(e.label) + (e.title ? ` <span class="muted" style="font-weight:400">${esc(e.title)}</span>` : '');
  let ic, info = '';
  switch (e.status) {
    case 'completed': ic = `<span class="ic-ok">${icon('circle-check')}</span>`; info = j.links_only ? 'Link saved' : `Downloaded${e.server ? ' from ' + esc(srvName(e.server)) : ''}`; break;
    case 'skipped': ic = `<span class="ic-muted">${icon('circle-check')}</span>`; info = 'Already downloaded earlier'; break;
    case 'active': ic = '<span class="spinner" style="color:var(--accent)"></span>'; info = esc(e.stage_text || 'Working') + (e.server && e.stage !== 'searching' ? ' · ' + esc(srvName(e.server)) : '') + (e.percent != null ? ` · ${e.percent.toFixed(0)}%` : e.mb ? ` · ${fmtMB(e.mb)}` : ''); break;
    case 'failed': ic = `<span class="ic-err">${icon('circle-x')}</span>`; info = esc(e.friendly || 'Failed'); break;
    case 'attention': ic = `<span class="ic-warn">${icon('alert')}</span>`; info = esc(e.friendly || 'Needs attention'); break;
    case 'stopped': ic = `<span class="ic-warn">${icon('stop')}</span>`; info = esc(e.friendly || 'Stopped'); break;
    default: ic = `<span class="ic-muted">${icon('circle')}</span>`; info = j.status === 'running' ? 'Waiting' : 'Not started';
  }
  const hasWhy = (e.status === 'failed' || e.status === 'attention' || e.status === 'stopped') && (e.detail || e.error_info);
  const episodeName = String(e.label || `Episode ${e.id}`);
  const playBtn = ((e.status === 'completed' || e.status === 'skipped') && e.file_path)
    ? ` <button class="btn sm primary btn-play" data-act="playfile" data-path="${esc(e.file_path)}" aria-label="Play ${esc(episodeName)}" style="margin-left:auto;padding:3px 8px;font-size:11.5px">${icon('play', 'sm')}Play</button>`
    : '';

  let errBox = '';
  if (open && hasWhy) {
    const err = e.error_info || {
      title: 'Episode Issue',
      what_happened: e.friendly || 'This episode could not be downloaded.',
      safety: 'Your files are safe. Already completed episodes were saved to your folder.',
      action: 'Click Retry or try choosing another quality or server.',
      can_retry: true,
      technical: e.detail
    };
    errBox = `
      <div style="margin-top:8px;padding:12px 14px;background:var(--surface-2);border-radius:8px;border:1px solid var(--border)">
        <div style="font-weight:700;font-size:13.5px;color:var(--text);margin-bottom:4px">${esc(err.title || 'Episode Issue')}</div>
        <div style="font-size:13px;color:var(--text);margin-bottom:8px">${esc(err.what_happened || e.friendly || '')}</div>
        <div class="safety-badge" style="margin-bottom:8px"><svg class="i sm"><use href="#i-shield"/></svg> ${esc(err.safety || 'Your files are safe.')}</div>
        <div class="error-action-row" style="margin-top:6px;padding-top:6px">
          <div class="error-action-text"><svg class="i sm"><use href="#i-info"/></svg> <b>Next step:</b> ${esc(err.action || 'Try retrying or choose another server.')}</div>
          ${err.can_retry !== false ? `<button class="btn sm primary" data-act="retryepisode" data-id="${esc(e.id)}" aria-label="Retry download for ${esc(episodeName)}" style="margin-left:auto">${icon('rotate', 'sm')}Retry</button>` : ''}
        </div>
        ${err.technical ? `
          <details class="error-diagnostics" style="margin-top:8px">
            <summary>Technical diagnostics</summary>
            <pre>${esc(err.technical)}</pre>
          </details>` : ''}
      </div>`;
  }

  const errorId = `episode-error-${esc(e.id)}`;
  return `<div class="eprow ${e.status}" data-episode-id="${esc(e.id)}"><span class="st" aria-hidden="true">${ic}</span><span class="nm">${label}</span><span class="info">${info}${hasWhy ? ` <button class="why-btn" data-act="why" data-id="${esc(e.id)}" aria-expanded="${open}" aria-controls="${errorId}">${open ? 'Hide details' : 'How to fix'}</button>` : ''}</span>${playBtn}${hasWhy ? `<div id="${errorId}" class="episode-error-panel" ${open ? '' : 'hidden'}>${open ? errBox : ''}</div>` : ''}</div>`;
}
const srvName = id => srvLabel(id);
function buildHistoryGroups(items) {
  const map = new Map();
  for (const row of items || []) {
    const source = String(row.source || 'idx'), showId = String(row.show_id || row.show_title || 'unknown');
    const key = `${source}\u0000${showId}`;
    if (!map.has(key)) map.set(key, { key, source, show_id: showId, title: row.show_title || showId,
      poster_url: row.poster_url || '', media_type: row.media_type || (source === 'wit' ? 'anime' : 'tv'),
      rows: [], last_downloaded: 0, episodeKeys: new Set(), episodeBySeason: new Map() });
    const group = map.get(key);
    group.rows.push(row);
    group.poster_url = group.poster_url || row.poster_url || '';
    group.media_type = group.media_type || row.media_type || '';
    group.last_downloaded = Math.max(group.last_downloaded, Number(row.downloaded_at || 0));
    const season = Number(row.season || 1), first = Number(row.episode || 1), last = Number(row.episode_end || first);
    if (!group.episodeBySeason.has(season)) group.episodeBySeason.set(season, new Set());
    for (let ep = first; ep <= Math.max(first, last) && ep - first < 1000; ep++) {
      const episodeKey = `${season}:${ep}`;
      group.episodeKeys.add(episodeKey); group.episodeBySeason.get(season).add(ep);
    }
  }
  return [...map.values()].map(g => ({ ...g, episodeCount: g.episodeKeys.size }))
    .sort((a,b) => b.last_downloaded - a.last_downloaded || a.title.localeCompare(b.title));
}
function compressHistoryEpisodes(numbers) {
  const xs = [...numbers].sort((a,b) => a-b), ranges = [];
  for (let i=0; i<xs.length;) {
    let j=i; while (j+1<xs.length && xs[j+1]===xs[j]+1) j++;
    const a=`E${pad2(xs[i])}`, b=`E${pad2(xs[j])}`;
    ranges.push(j>i ? `${a}–${b}` : a); i=j+1;
  }
  return ranges.join(', ');
}
function historyEpisodesHtml(group) {
  if (group.media_type === 'movie') return '<div class="history-episode-line">Movie file saved in history</div>';
  return [...group.episodeBySeason.entries()].sort((a,b)=>a[0]-b[0]).map(([season, eps]) => {
    const label = group.source === 'wit' ? '' : `<b>S${pad2(season)}</b> `;
    return `<div class="history-episode-line">${label}${esc(compressHistoryEpisodes(eps))}</div>`;
  }).join('');
}
function ensureHistoryShell() {
  const page = $('#historyPage'); if (!page) return null;
  if (!$('#historyResults', page)) {
    page.innerHTML = `
      <header class="page-head">
        <h1>Download History</h1>
        <p class="muted" id="historySummary">Your downloaded shows, grouped by title. Removing a show here only removes its history record; it never deletes video files.</p>
        <div class="history-toolbar" style="display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-top:14px">
          <form id="historySearchForm" role="search" style="display:flex;gap:8px;flex:1;min-width:220px">
            <label class="sr-only" for="historySearch">Search download history</label>
            <input class="input sm" type="search" id="historySearch" placeholder="Search titles…" value="${esc(S.history.search || '')}" autocomplete="off">
            <button class="btn sm" id="historyClearSearch" type="button" data-act="historyclearsearch" aria-label="Clear history search" ${S.history.search ? '' : 'hidden'}>Clear</button>
          </form>
          <label class="small muted" for="historySort">Sort by</label>
          <select class="select sm" id="historySort" aria-label="Sort download history">
            <option value="recent" ${S.history.sort === 'recent' ? 'selected' : ''}>Most recent</option>
            <option value="title" ${S.history.sort === 'title' ? 'selected' : ''}>Title A–Z</option>
            <option value="episodes" ${S.history.sort === 'episodes' ? 'selected' : ''}>Most episodes</option>
          </select>
        </div>
      </header>
      <section id="historyResults" aria-live="off" aria-busy="false"></section>
    `;
  }
  return page;
}
function renderHistoryGroups(groups) {
  const page = ensureHistoryShell(); if (!page) return;
  const episodeTotal = groups.filter(g => g.media_type !== 'movie').reduce((n, g) => n + g.episodeCount, 0);
  const summary = $('#historySummary');
  if (summary) summary.textContent = `${plural(groups.length, 'show')} in your history · ${plural(episodeTotal, 'episode')} recorded. Removing a show here only removes its history record; it never deletes video files.`;
  const input = $('#historySearch');
  if (input && input.value !== S.history.search) input.value = S.history.search;
  const sort = $('#historySort'); if (sort) sort.value = S.history.sort;
  const clear = $('#historyClearSearch'); if (clear) clear.hidden = !S.history.search;
  const query = (S.history.search || '').trim().toLocaleLowerCase();
  let visible = groups.filter(g => !query || `${g.title} ${g.source} ${g.media_type}`.toLocaleLowerCase().includes(query));
  if (S.history.sort === 'title') visible.sort((a, b) => a.title.localeCompare(b.title));
  else if (S.history.sort === 'episodes') visible.sort((a, b) => b.episodeCount - a.episodeCount || b.last_downloaded - a.last_downloaded);
  else visible.sort((a, b) => b.last_downloaded - a.last_downloaded || a.title.localeCompare(b.title));
  const results = $('#historyResults'); if (!results) return;
  if (!visible.length) {
    results.innerHTML = groups.length
      ? `<div class="panel empty"><div class="ico">${icon('search', 'lg')}</div><h3>No history matches “${esc(S.history.search)}”</h3><p>Try another title or clear your search.</p><button class="btn" type="button" data-act="historyclearsearch">Clear search</button></div>`
      : `<div class="panel empty"><div class="ico">${icon('clock', 'lg')}</div><h3>No download history yet</h3><p>Completed shows will appear here with their poster and downloaded-episode count.</p></div>`;
    return;
  }
  results.innerHTML = `<div class="history-grid">${visible.map((g, i) => {
    const posterIndex = (S.history.groups || []).indexOf(g);
    const date = g.last_downloaded ? new Date(g.last_downloaded * 1000).toLocaleDateString() : '';
    const isMovie = g.media_type === 'movie';
    const countLabel = isMovie ? 'Movie downloaded' : `${plural(g.episodeCount, 'episode')} downloaded`;
    const posterKind = (g.poster_url || '').includes('image.tmdb.org') ? 'tmdb' : 'wit';
    const posterId = `historyPoster${posterIndex >= 0 ? posterIndex : i}`;
    return `<article class="history-card"><div class="history-poster" id="${posterId}">${icon(isMovie ? 'film' : 'tv', 'xl')}${g.poster_url ? `<img data-remote="${esc(g.poster_url)}" data-kind="${posterKind}" alt="Poster for ${esc(g.title)}">` : ''}<span class="history-source">${g.source === 'wit' ? 'WitAnime' : '111477'}</span></div><div class="history-card-body"><h3 title="${esc(g.title)}">${esc(g.title)}</h3><div class="history-count">${icon(isMovie ? 'film' : 'tv', 'sm')}<b>${esc(countLabel)}</b></div><div class="muted tiny">${date ? `Last download ${esc(date)}` : 'Download date unavailable'}</div>${!isMovie ? `<details class="history-details"><summary>${icon('list', 'sm')}Episode details</summary><div class="history-episodes">${historyEpisodesHtml(g)}</div></details>` : ''}<button class="btn danger sm history-delete" data-act="historydelete" data-source="${esc(g.source)}" data-show="${esc(g.show_id)}" data-title="${esc(g.title)}" aria-label="Remove ${esc(g.title)} from download history">${icon('trash-2', 'sm')}Remove from history</button></div></article>`;
  }).join('')}</div>`;
  loadPosters();
}
async function loadMissingHistoryPosters(groups) {
  for (let i=0; i<Math.min(groups.length, 30); i++) {
    const group=groups[i];
    if (group.poster_url || !group.title) continue;
    const res=await call('tmdb_search',group.title);
    if (!res || !res.ok) continue;
    const wantedKinds=group.source==='wit'?['tv']:['movie','tv'];
    const matches=(res.results||[]).filter(x=>wantedKinds.includes(x.media_type)).map(x=>({...x,matchScore:titleSimilarity(x.title,group.title),typePreference:x.media_type===group.media_type?1:0})).sort((a,b)=>b.matchScore-a.matchScore || b.typePreference-a.typePreference);
    const best=matches[0];
    if (!best || best.matchScore<0.78 || !best.poster) continue;
    group.poster_url=best.poster;
    const box=$(`#historyPoster${i}`);
    if (box) { box.innerHTML=`<img data-remote="${esc(best.poster)}" data-kind="tmdb" alt="Poster for ${esc(group.title)}"><span class="history-source">${group.source==='wit'?'WitAnime':'111477'}</span>`; loadPosters(); }
    group.media_type=best.media_type; await call('history_set_poster',group.source,group.show_id,best.poster,best.media_type);
  }
}
let historyRequestId = 0;
async function renderHistory() {
  const page = ensureHistoryShell(); if (!page) return;
  const results = $('#historyResults');
  if (results) { results.setAttribute('aria-busy', 'true'); results.innerHTML = `<div class="panel loading"><span class="spinner"></span><span class="muted small">Loading download history…</span></div>`; }
  const token = ++historyRequestId;
  const r = await call('download_history_all', 2000);
  if (token !== historyRequestId) return;
  if (!r || !r.ok) {
    if (results) { results.setAttribute('aria-busy', 'false'); results.innerHTML = `<div class="panel empty" role="alert"><div class="ico">${icon('alert', 'lg')}</div><h3>Could not load download history</h3><p>${esc((r && r.error) || 'The history request failed.')}</p><button class="btn" type="button" data-act="historyretry">Try again</button></div>`; }
    return;
  }
  const groups = buildHistoryGroups(r.items || []); S.history.groups = groups;
  if (results) results.setAttribute('aria-busy', 'false');
  renderHistoryGroups(groups);
  loadMissingHistoryPosters(groups);
}

let lastDlJobKey = null;
function setHtmlIfChanged(el, html) {
  if (el && el.innerHTML !== html) el.innerHTML = html;
}
function renderDownloads() {
  const j = S.job, top = $('#dlTop'), tech = $('#techBox');
  if (!top) return;
  if (!j) {
    const key = 'empty';
    if (lastDlJobKey !== key) {
      top.innerHTML = `<header class="page-head"><h1>Downloads</h1></header><div class="panel empty"><div class="ico">${icon('download', 'lg')}</div><h3>No downloads yet</h3><p>When you start a download, you can follow its progress here.</p><div style="margin-top:16px"><button class="btn primary" data-act="nav" data-to="new">${icon('plus', 'sm')}New Download</button></div></div>`;
      lastDlJobKey = key;
    }
    if (tech) tech.hidden = true;
    return;
  }
  if (tech) tech.hidden = false;
  const jobKey = String(j.id ?? j.started ?? S.jobStarted ?? `${j.title || ''}|${j.dest || ''}`);
  const episodes = Array.isArray(j.episodes) ? j.episodes : [];
  const shellMissing = !$('#dlBanners', top) || !$('#dlActions', top) || !$('#dlEpisodeRows', top);
  if (lastDlJobKey !== jobKey || shellMissing) {
    top.innerHTML = `
      <header class="page-head"><h1>Downloads</h1></header>
      <div id="dlBanners" aria-live="polite"></div>
      <div id="dlLiveStatus" class="sr-only" role="status" aria-live="polite" aria-atomic="true"></div>
      <div class="panel">
        <div class="job-head">
          <div style="min-width:0;flex:1">
            <div class="job-title">${esc(j.title)}</div>
            <div class="muted" style="margin-top:2px">${esc(j.subtitle || '')}</div>
            <div class="muted small" style="margin-top:6px;display:flex;gap:6px;align-items:center">${icon('folder', 'sm')}<span class="mono" style="word-break:break-all">${esc(j.dest)}</span></div>
          </div>
          <span id="dlStatusPill" class="pill" style="margin-top:3px"></span>
        </div>
        <div class="job-head" style="padding-top:0"><div class="job-actions" id="dlActions" style="margin-left:0"></div></div>
        <div class="prog" id="dlProgress" aria-live="off"></div>
        <div class="stats" id="dlStats"></div>
      </div>
      <div id="dlEpisodeRows"></div>`;
    lastDlJobKey = jobKey;
  }

  const running = j.status === 'running';
  const c = j.counts || { total: 0, completed: 0, skipped: 0, failed: 0, attention: 0, pending: 0, active: 0 };
  const total = Number(c.total) || 0;
  const [pt, pc] = running ? (j.robot_check ? ['Needs attention', 'warn'] : [j.stage_text || 'Working', 'accent']) : (STATUS_PILL[j.status] || ['Ready', '']);
  const okN = (Number(c.completed) || 0) + (Number(c.skipped) || 0);
  const badN = (Number(c.failed) || 0) + (Number(c.attention) || 0);

  let ban = '';
  if (running && j.robot_check) ban += `<div class="banner warn" role="status">${icon('shield')}<div class="b-txt"><div class="b-title">A robot check needs your help</div><div class="b-body">A browser window has opened. Complete the check there.</div></div></div>`;
  if (j.error && j.status !== 'completed') {
    const err = j.error;
    ban += `<div class="error-card" role="alert">
      <div class="error-card-head"><svg class="i lg"><use href="#i-alert"/></svg><div style="flex:1"><div class="error-card-title">${esc(err.title || 'Download Issue')}</div><div class="error-card-body" style="margin-top:2px">${esc(err.friendly || 'Something interrupted the download.')}</div></div></div>
      <div class="safety-badge"><svg class="i sm"><use href="#i-shield"/></svg> ${esc(err.safety || 'Your files are safe. Any completed episodes have been saved.')}</div>
      <div class="error-action-row"><div class="error-action-text"><svg class="i sm"><use href="#i-info"/></svg> <b>What you can do:</b> ${esc(err.action || 'Click Retry to try again.')}</div>${err.can_retry !== false ? `<button class="btn primary sm" data-act="retry" aria-label="Retry this download"><svg class="i sm"><use href="#i-rotate"/></svg>Retry Download</button>` : ''}</div>
      ${err.technical ? `<details class="error-diagnostics"><summary>Show technical diagnostics</summary><pre>${esc(err.technical)}</pre></details>` : ''}
    </div>`;
  }
  if (!running && j.status === 'completed') ban += `<div class="banner ok" role="status">${icon('circle-check')}<div class="b-txt"><div class="b-title">${j.links_only ? 'Links collected' : (okN === 1 ? 'Your episode is ready' : `All ${okN} episodes are ready`)}</div></div></div>`;
  if (!running && j.status === 'needs_attention') ban += `<div class="banner warn" role="status">${icon('alert')}<div class="b-txt"><div class="b-title">Finished with issues</div><div class="b-body">Some episodes need attention. See below for details on how to fix each.</div></div></div>`;
  setHtmlIfChanged($('#dlBanners'), ban);
  const liveStatus = $('#dlLiveStatus');
  const liveText = running ? `${j.robot_check ? 'Robot check required.' : (j.current_label ? j.current_label + ': ' : '') + (j.stage_text || 'Download in progress.')}` : (STATUS_PILL[j.status] || ['Download status updated'])[0];
  if (liveStatus && liveStatus.textContent !== liveText) liveStatus.textContent = liveText;

  const pill = $('#dlStatusPill');
  if (pill) {
    pill.className = `pill ${pc}`;
    if (pill.textContent !== pt) pill.textContent = pt;
  }

  const failedEpisodes = (j.episodes || []).filter(e => ['failed', 'attention', 'stopped'].includes(e.status));
  const retryFailedButton = (!running && failedEpisodes.length && S.lastStart)
    ? `<button class="btn primary" data-act="retryallfailed">${icon('rotate', 'sm')}Retry all failed (${failedEpisodes.length})</button>` : '';
  const acts = running
    ? `<button class="btn" data-act="togglebrowser">${icon('monitor', 'sm')}${j.browser_visible ? 'Hide' : 'Show'} browser</button><button class="btn" data-act="openfolder">${icon('folder-open', 'sm')}Open folder</button><button class="btn danger" data-act="stop">${icon('stop', 'sm')}Stop</button>`
    : `<button class="btn" data-act="openfolder">${icon('folder-open', 'sm')}Open download folder</button>${retryFailedButton}<button class="btn" data-act="retry">${icon('rotate', 'sm')}Run again</button><button class="btn" data-act="nav" data-to="new">${icon('plus', 'sm')}New download</button>`;
  setHtmlIfChanged($('#dlActions'), acts);

  let cur = '';
  if (running) {
    let line = esc(j.stage_text || 'Working'), bar = '<div class="bar indet" role="progressbar" aria-label="Current download stage" aria-valuemin="0" aria-valuemax="100" aria-valuetext="In progress" aria-busy="true"><i></i></div>', extra = '';
    if (j.stage === 'downloading') {
      if (j.percent != null) {
        const currentPct = Math.max(0, Math.min(100, Number(j.percent) || 0));
        bar = `<div class="bar" role="progressbar" aria-label="Current episode download" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${currentPct}"><i style="width:${currentPct}%"></i></div>`;
        extra = `${currentPct.toFixed(1)}%${j.mb ? ' · ' + fmtMB(j.mb) : ''}${j.speed ? ' · ' + Number(j.speed).toFixed(1) + ' MB/s' : ''}`;
      } else if (j.mb) extra = `${fmtMB(j.mb)} downloaded`;
    }
    cur = `<div class="cur"><div class="who" aria-live="off">${j.robot_check ? `<span class="ic-warn" aria-hidden="true">${icon('shield')}</span>` : '<span class="spinner" style="color:var(--accent)" aria-hidden="true"></span>'}<span>${j.current_label ? esc(j.current_label) + ' – ' : ''}${line}</span></div>${extra ? `<div class="stage">${esc(extra)}</div>` : ''}${bar}</div>`;
  }
  const done = Math.max(0, Number(j.done) || 0);
  const pct = total ? Math.max(0, Math.min(100, Math.round(done * 100 / total))) : 0;
  const prog = total ? `<div class="prog-line"><span class="big">${done} of ${plural(total, 'episode')}</span><span class="muted small">${pct}%</span></div><div class="bar" role="progressbar" aria-label="Overall download progress" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${pct}"><i style="width:${pct}%"></i></div>` : '';
  setHtmlIfChanged($('#dlProgress'), `${prog}${cur}`);
  setHtmlIfChanged($('#dlStats'), `<div class="stat ok"><div class="n">${okN}</div><div class="l">Completed</div></div><div class="stat ${badN ? 'err' : ''}"><div class="n">${badN}</div><div class="l">Need attention</div></div><div class="stat"><div class="n">${(Number(c.pending) || 0) + (Number(c.active) || 0)}</div><div class="l">Remaining</div></div><div class="stat"><div class="n">${total}</div><div class="l">Total</div></div>`);

  const episodeRoot = $('#dlEpisodeRows');
  if (!episodeRoot) return;
  if (!episodes.length) { episodeRoot.hidden = true; episodeRoot.innerHTML = ''; return; }
  episodeRoot.hidden = false;
  if (!$('.eplist', episodeRoot)) episodeRoot.innerHTML = `<div class="panel eplist" style="margin-top:16px"><div class="step-head" style="padding:12px 18px;margin:0;border-bottom:1px solid var(--border)"><h2>Episodes</h2></div><div class="body" id="dlEpisodeList" aria-live="off"></div></div>`;
  const rows = $('#dlEpisodeList');
  const nextIds = new Set(episodes.map(e => String(e.id)));
  [...rows.children].forEach(node => { if (!nextIds.has(node.dataset.episodeId)) node.remove(); });
  episodes.forEach(e => {
    const id = String(e.id), html = epRow(e, j);
    let node = [...rows.children].find(child => child.dataset.episodeId === id);
    if (!node) { rows.insertAdjacentHTML('beforeend', html); return; }
    const fresh = document.createElement('div'); fresh.innerHTML = html;
    const next = fresh.firstElementChild;
    if (node.outerHTML !== next.outerHTML) {
      const focused = node.contains(document.activeElement) ? document.activeElement : null;
      const act = focused && focused.dataset.act, focusId = focused && focused.dataset.id;
      node.replaceWith(next);
      if (act) {
        const replacement = [...next.querySelectorAll('[data-act]')].find(x => x.dataset.act === act && (!focusId || x.dataset.id === focusId));
        if (replacement) replacement.focus({ preventScroll: true });
      }
    }
  });
}
function appendLog(lines) {
  if (!lines.length) return; const pre = $('#logPre'); if (!pre) return;
  const stick = pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 20;
  const add = lines.map(l => l[1]).join('\n') + '\n'; S.logText += add; pre.textContent += add; if (stick) pre.scrollTop = pre.scrollHeight;
}

// ---------------------------------------------------------------------------------------- shared settings rows
const row = (label, desc, ctl, cls = '') => `<div class="row ${cls}"><div class="txt"><div class="lbl">${label}</div>${desc ? `<div class="desc">${desc}</div>` : ''}</div><div class="ctl">${ctl}</div></div>`;
const sw = (key, extra = '') => `<label class="switch"><input type="checkbox" data-set="${key}" ${S.st[key] ? 'checked' : ''} ${extra}><span class="track"></span></label>`;
const browserSelect = () => `<select class="select sm" style="width:250px" data-set="browser">${(S.meta.browsers || []).map(b => `<option value="${b.id}" ${S.st.browser === b.id ? 'selected' : ''}>${esc(b.label)}</option>`).join('')}</select>`;
function serverRows(ids) {
  let n = 0;
  return ids.map((id, i) => {
    const on = !!(S.st.server_checks && S.st.server_checks[id]), info = (S.meta.servers || []).find(s => s.id === id) || {};
    const rank = on ? ++n : '–';
    return `<div class="srv ${on ? '' : 'off'}"><span class="rank">${rank}</span>
      <div class="txt"><div class="nm">${esc(info.label || id)}</div><div class="nt">${esc(info.note || '')}</div></div>
      <div class="mv"><button class="btn icon ghost" data-act="srvmove" data-id="${id}" data-dir="-1" aria-label="Try earlier" title="Try earlier" ${i === 0 ? 'disabled' : ''}>${icon('arrow-up', 'sm')}</button>
      <button class="btn icon ghost" data-act="srvmove" data-id="${id}" data-dir="1" aria-label="Try later" title="Try later" ${i === ids.length - 1 ? 'disabled' : ''}>${icon('arrow-down', 'sm')}</button></div>
      <label class="switch" title="${on ? 'On' : 'Off'}"><input type="checkbox" data-srv="${id}" ${on ? 'checked' : ''} aria-label="Use ${esc(info.label || id)}"><span class="track"></span></label></div>`;
  }).join('');
}
const orderedGroup = ids => (S.st.server_priority || []).filter(s => ids.includes(s));
function serversBlock() {
  const wahmiOn = S.st.server_checks && S.st.server_checks.wahmi;
  return `<p class="help" style="margin:0 0 6px">The downloader tries the servers in this order. If a server fails for an episode, it moves on to the next one.</p>
    ${serverRows(orderedGroup(MAIN_SERVERS()))}
    ${wahmiOn ? `<div class="row sub"><div class="txt"><div class="lbl">Wahmi: episodes at the same time</div><div class="desc">Lower is gentler on the site.</div></div><input class="input sm num short" type="number" min="1" max="8" step="1" data-set="parallel" data-num="1:8" value="${S.st.parallel || 3}" aria-label="Wahmi episodes at once"></div>` : ''}
    <div class="group-title">Experimental servers</div>
    ${serverRows(orderedGroup(EXP_SERVERS()))}`;
}
function moveServer(id, dir) {
  const group = orderedGroup((S.meta.servers.find(s => s.id === id) || {}).experimental ? EXP_SERVERS() : MAIN_SERVERS());
  const i = group.indexOf(id), j = i + dir; if (j < 0 || j >= group.length) return;
  const pr = [...S.st.server_priority], a = pr.indexOf(group[i]), b = pr.indexOf(group[j]);
  [pr[a], pr[b]] = [pr[b], pr[a]];
  set({ server_priority: pr });
  if (S.screen === 'settings') renderServerSettingsRows({ act: 'srvmove', id, dir: String(dir) }); else renderReview();
}

// ---------------------------------------------------------------------------------------- destination check
async function checkDest() {
  const key = S.source, path = S.st[destKey()] || '';
  const r = await call('validate_folder', path);
  S.destCheck[key] = r;
  renderDestFb();
  renderReview();
}
const checkDestSoon = debounce(checkDest, 250);
function renderDestFb() {
  const inp = $('#destPath'), fb = $('#destFb');
  const r = S.destCheck[S.source];
  if (inp) inp.classList.toggle('invalid', !!r && !r.ok);
  if (!fb) return;
  if (!r) { fb.className = 'feedback info'; fb.innerHTML = ''; return; }
  if (!r.ok) { fb.className = 'feedback err'; fb.innerHTML = `${icon('alert', 'sm')}<span>${esc(r.message)}</span>`; }
  else { fb.className = 'feedback info'; fb.innerHTML = `${icon(r.exists ? 'circle-check' : 'info', 'sm')}<span>${r.exists ? 'Folder found.' : esc(r.message)}${r.free_text ? ` ${esc(r.free_text)} free on this drive.` : ''}</span>`; }
}

// ---------------------------------------------------------------------------------------- SETTINGS SCREEN
function associateSettingsLabels() {
  const root = $('#setPage'); if (!root) return;
  root.querySelectorAll('.row').forEach((rowEl, index) => {
    const label = rowEl.querySelector('.lbl');
    if (!label) return;
    if (!label.id) label.id = `setting-label-${index}`;
    const controls = rowEl.querySelectorAll('.ctl input, .ctl select, .ctl textarea, .ctl button, .ctl [role=radiogroup]');
    controls.forEach(control => {
      if (control.matches('[role=radiogroup]')) {
        control.setAttribute('aria-labelledby', label.id);
        return;
      }
      if (control.dataset.act === 'browse') {
        control.setAttribute('aria-label', `Browse for ${label.textContent.trim()}`);
      } else if (control.dataset.act === 'toggleSecret') {
        // The button already has a context-specific changing label.
      } else if (!control.hasAttribute('aria-label') && !control.hasAttribute('aria-labelledby')) {
        control.setAttribute('aria-labelledby', label.id);
      }
    });
  });
  root.querySelectorAll('.seg[role=radiogroup]').forEach(group => {
    const radios = [...group.querySelectorAll('[role=radio]')];
    if (!group.hasAttribute('aria-labelledby') && !group.hasAttribute('aria-label')) {
      const rowEl = group.closest('.row'), label = rowEl && rowEl.querySelector('.lbl');
      if (label) { if (!label.id) label.id = `setting-group-${Math.random().toString(36).slice(2, 8)}`; group.setAttribute('aria-labelledby', label.id); }
    }
    radios.forEach(radio => { radio.tabIndex = radio.getAttribute('aria-checked') === 'true' ? 0 : -1; });
  });
}
function updateSettingsDependencies() {
  const keepZip = $('#setPage .row.sub');
  if (keepZip) keepZip.hidden = !S.st.unzip;
  const msGroup = [...$('#setPage').querySelectorAll('.set-group')].find(group => (group.querySelector('h3')?.textContent || '').includes('Media Server Integration'));
  if (msGroup) [...msGroup.querySelectorAll('.panel > .row')].forEach((rowEl, index) => { if (index > 0) rowEl.hidden = (S.st.ms_type || 'none') === 'none'; });
}
function renderServerSettingsRows(focus = null) {
  const box = $('#serverSettingsRows'); if (!box) return;
  box.innerHTML = serversBlock();
  if (focus) {
    const target = focus.srv ? box.querySelector(`[data-srv="${focus.srv}"]`) : box.querySelector(`[data-act="${focus.act}"][data-id="${focus.id}"][data-dir="${focus.dir}"]`);
    if (target) target.focus({ preventScroll: true });
  }
}
async function refreshMinimumFreeSpaceInfo() {
  const node = $('#minimumFreeSpaceInfo');
  if (!node) return;
  node.textContent = 'Checking download drives…';
  const paths = [
    ['111477', S.st.dir_idx || ''],
    ['WitAnime', S.st.dir || '']
  ].filter(([, path]) => !!path);
  const results = await Promise.all(paths.map(async ([label, path]) => [label, await call('disk_space_info', path)]));
  if (!node.isConnected) return;
  const valid = results.filter(([, r]) => r && r.ok);
  const failed = results.filter(([, r]) => !r || !r.ok);
  const parts = valid.map(([label, r]) => `${label}: ${r.free_label}`);
  if (failed.length) parts.push(`${failed.map(([label]) => label).join(', ')}: unavailable`);
  node.textContent = parts.length ? `Currently free — ${parts.join(' · ')}` : 'Free space is unavailable for the configured folders.';
  node.classList.toggle('error-text', valid.length === 0);
}
function renderSettings() {
  const st = S.st, root = $('#setPage'), scroll = root && root.closest('.scroll');
  const previousScroll = scroll ? scroll.scrollTop : 0;
  const previousDetails = root ? [...root.querySelectorAll('details')].map(d => d.open) : [];
  const active = document.activeElement;
  const focusInfo = root && active && root.contains(active) ? { id: active.id, set: active.dataset.set, path: active.dataset.path, srv: active.dataset.srv, act: active.dataset.act, key: active.dataset.key, target: active.dataset.target } : null;
  const pathCtl = key => { const label = key === 'dir' ? 'WitAnime download folder' : '111477 download folder'; return `<div class="path-ctl"><input class="input sm" data-path="${key}" value="${esc(st[key] || '')}" aria-label="${label}"><button type="button" class="btn sm" data-act="browse" data-key="${key}" aria-label="Browse for ${label}">Browse...</button></div>`; };
  const seg = (key, opts) => `<div class="seg" id="settingRadio-${key}" role="radiogroup" aria-label="${esc(key.replaceAll('_', ' '))}">${opts.map(([v, l]) => { const on = String(st[key]) === String(v); return `<button type="button" role="radio" tabindex="${on ? 0 : -1}" aria-checked="${on}" data-act="setseg" data-key="${key}" data-v="${esc(v)}">${l}</button>`; }).join('')}</div>`;
  const namingCleanOn = st.idx_naming !== 'original';
  const namingSeg = `<div class="seg" id="settingRadio-idx_naming" role="radiogroup" aria-label="Episode filename format"><button type="button" role="radio" tabindex="${namingCleanOn ? 0 : -1}" aria-checked="${namingCleanOn}" data-act="setseg" data-key="idx_naming" data-v="${esc(namingClean())}">Clean episode names</button><button type="button" role="radio" tabindex="${!namingCleanOn ? 0 : -1}" aria-checked="${!namingCleanOn}" data-act="setseg" data-key="idx_naming" data-v="original">Original filenames</button></div>`;

  $('#setPage').innerHTML = `
    <header class="page-head">
      <div class="settings-heading-row"><div><h1>Settings</h1><p class="muted">Changes are saved automatically and applied to your downloads.</p></div><div id="settingsSaveStatus" class="settings-save-status" role="status" aria-live="polite"></div></div>
    </header>

    <div class="panel" style="padding:16px 20px;margin-bottom:20px;display:flex;align-items:center;justify-content:space-between;background:color-mix(in srgb, var(--accent) 8%, var(--surface));border:1px solid color-mix(in srgb, var(--accent) 30%, transparent);border-radius:12px;flex-wrap:wrap;gap:12px">
      <div>
        <div style="font-weight:700;font-size:14.5px;color:var(--text)">First-Time Setup Wizard</div>
        <div class="muted small" style="margin-top:2px">Run through the friendly setup again to change folder, quality, organization, audio and batch size.</div>
      </div>
      <button class="btn primary sm" data-act="runwizard">${icon('rotate', 'sm')}Run Setup Wizard</button>
    </div>

    <div class="set-group">
      <h2>Download Locations</h2>
      <div class="panel">
        ${row('WitAnime download folder', 'Anime episodes are saved in their own show folder inside this location.', pathCtl('dir'))}
        ${row('111477 download folder', 'Series, dramas and movies are saved inside this location.', pathCtl('dir_idx'))}
      </div>
    </div>

    <div class="set-group">
      <h2>Video Quality</h2>
      <div class="panel">
        ${row('Preferred video quality', 'Default resolution for new WitAnime downloads.', seg('quality', [['FHD', '1080p FHD'], ['HD', '720p HD'], ['SD', '480p SD']]))}
        ${row('Smart quality fallback', 'If an episode does not offer your quality, automatically use the next best resolution.', sw('allow_lower'))}
        ${row('Release profile', 'How 111477 versions are chosen when several are available.', seg('profile', [['balanced', 'Balanced'], ['best', 'Best Quality'], ['smallest', 'Smallest Size']]))}
      </div>
    </div>

    <div class="set-group">
      <h2>Folder &amp; Filename Organization</h2>
      <div class="panel">
        ${row('Folder layout', 'How episodes are arranged on disk.', seg('idx_layout', [['flat', 'One folder per show'], ['plex', 'Season folders (Plex / Jellyfin)']]))}
        ${row('Episode filename format', 'Clean names use a standard S01E01 format. Original keeps the server filename.', namingSeg)}
        ${row('Extract ZIP archives automatically', 'Unpack WitAnime episodes automatically when a download finishes.', sw('unzip'))}
        ${row('Keep the ZIP file after extracting', 'Only applies when automatic extraction is enabled. Uses about double the disk space.', sw('keep_zip'), 'sub')}
      </div>
    </div>

    <div class="set-group">
      <h2>Limited Storage &amp; Batch Downloads</h2>
      <div class="panel">
        ${row('Batch size', 'How many unseen episodes the “Select Next Batch” button picks at a time.', `<input class="input sm num short" type="number" min="1" max="100" step="1" data-set="batch_size" data-num="1:100" value="${esc(st.batch_size || 7)}" aria-label="Batch size">`)}
        ${row('Minimum free disk space', 'Keep this much free on the 111477 download drive before starting a file. Enter 0 MB to disable the reserve.', `<div class="min-free-setting"><input class="input sm num short" type="number" min="0" max="1048576" step="1" data-set="minimum_free_disk_space_mb" data-num="0:1048576" value="${esc(st.minimum_free_disk_space_mb ?? 300)}" aria-label="Minimum free disk space in megabytes"><span class="muted small">MB (0 = disabled)</span><span id="minimumFreeSpaceInfo" class="muted small" role="status" aria-live="polite">Checking download drive…</span></div>`)}
        <div class="row"><div class="txt"><div class="desc">Episodes already on disk are marked green. Episodes downloaded before and deleted are marked blue. The next batch skips both so you can work through a large show without running out of space.</div></div></div>
      </div>
    </div>

    <div class="set-group">
      <h2>Audio &amp; Subtitles</h2>
      <div class="panel">
        ${row('Preferred audio language', 'When releases offer multiple audio tracks, prioritize this language.', seg('pref_audio', [['Japanese', 'Japanese'], ['Arabic', 'Arabic'], ['English', 'English'], ['', 'Any / Original']]))}
        ${row('Auto-download subtitles', 'Automatically keep the discovered subtitle languages for 111477 episodes.', sw('sub_auto'))}
        ${row('Preferred subtitle languages', 'Comma-separated language codes, for example “ar, en”.', `<input class="input sm" style="width:220px" data-set="sub_langs_str" value="${esc(Array.isArray(st.sub_langs) ? st.sub_langs.join(', ') : (st.sub_langs || 'en, ar'))}" aria-label="Subtitle languages">`)}
        ${row('Subtitle provider', 'External service used when a show has no built-in subtitle files.', seg('sub_provider', [['opensubtitles', 'OpenSubtitles'], ['subdl', 'Subdl']]))}
      </div>
    </div>

    <div class="set-group">
      <h2>Integrations &amp; API Credentials</h2>
      <div class="panel">
        ${row('Subtitle provider API key', 'Only needed by subtitle providers that require an account key. Stored encrypted with Windows DPAPI.', `<div class="credential-controls"><input type="password" id="subApiInput" class="input sm" style="width:200px" placeholder="Paste API key..." aria-label="Subtitle provider API key"><button type="button" class="btn sm" data-act="toggleSecret" data-target="subApiInput" aria-label="Show subtitle API key" aria-pressed="false">Show</button><button type="button" class="btn sm" data-act="subsavekey">Save key</button><span id="subKeyStatus" class="credential-status small muted" role="status" aria-live="polite" aria-atomic="true"></span></div>`)}
      </div>
    </div>

    <details class="adv-settings-box">
      <summary class="adv-settings-summary">
        <div style="display:flex;align-items:center;gap:10px">${icon('settings', 'sm')}<span>Advanced Settings</span></div>
        <span class="muted small" style="font-weight:normal">Profiles, Plex, servers, browser &amp; troubleshooting</span>
      </summary>
      <div class="adv-settings-content">
        <div class="set-group" style="margin-bottom:0">
          <h3 style="font-size:14px;margin-bottom:8px">111477 Smart Profile Details</h3>
          <div class="panel">
            ${row('Target resolution', 'Preferred resolution for smart profile recommendations.', seg('pref_target_res', [['1080', '1080p'], ['2160', '4K (2160p)'], ['720', '720p']]))}
            ${row('Minimum resolution', 'Never recommend versions below this resolution.', seg('pref_min_res', [['720', '720p'], ['1080', '1080p'], ['480', '480p']]))}
            ${row('Preferred video codec', 'Modern codecs offer smaller file sizes.', seg('pref_codec', [['x265', 'x265 / HEVC'], ['x264', 'x264 / AVC'], ['av1', 'AV1']]))}
          </div>
        </div>

        <div class="set-group" style="margin-bottom:0">
          <h3 style="font-size:14px;margin-bottom:8px">Media Server Integration</h3>
          <div class="panel">
            ${row('Media server type', 'Notify your home media server after downloads finish.', seg('ms_type', [['none', 'None'], ['plex', 'Plex'], ['jellyfin', 'Jellyfin']]))}
            ${row('Server URL', 'For example http://localhost:32400 (Plex) or http://localhost:8096 (Jellyfin).', `<input class="input sm" style="width:280px" data-set="ms_url" value="${esc(st.ms_url || '')}">`)}
            ${row('API token / key', 'Encrypted securely with Windows DPAPI.', `<div style="display:flex;gap:6px"><input type="password" id="msTokenInput" class="input sm" style="width:200px" placeholder="Paste token..." aria-label="Media server API token"><button type="button" class="btn sm" data-act="toggleSecret" data-target="msTokenInput" aria-label="Show media server API token" aria-pressed="false">Show</button><button type="button" class="btn sm" data-act="mssavetoken">Save token</button><span id="msTokenStatus" class="credential-status small muted" role="status" aria-live="polite" aria-atomic="true"></span></div>`)}
            ${row('Connection test', 'Verify the server URL and token.', `<button type="button" class="btn sm" data-act="mstest">Test connection</button><span id="msTestStatus" class="credential-status small muted" role="status" aria-live="polite" aria-atomic="true"></span>`)}
            ${row('Auto-refresh library', 'Trigger a server library scan when a download finishes.', sw('ms_auto_refresh'))}
          </div>
        </div>

        <div class="set-group" style="margin-bottom:0">
          <h3 style="font-size:14px;margin-bottom:8px">WitAnime Download Servers</h3>
          <div class="panel" style="padding-top:14px;padding-bottom:10px"><div id="serverSettingsRows">${serversBlock()}</div></div>
        </div>

        <div class="set-group" style="margin-bottom:0">
          <h3 style="font-size:14px;margin-bottom:8px">Browser &amp; Diagnostics</h3>
          <div class="panel">
            ${row('Browser to use', 'Downloads run in an automated browser instance.', browserSelect())}
            ${row('Keep the browser window visible', 'Normally runs hidden in the background.', sw('show_browser'))}
            ${row('Auto-detect audio languages', 'Check audio languages when viewing 111477 versions.', sw('auto_audio_check'))}
            ${row('Collect links only (111477)', 'Do not download video files; save links instead.', sw('idx_links_only'))}
            ${row('Detailed debug logging', 'Saves verbose logs for troubleshooting.', sw('detailed'))}
            ${row('Appearance', 'Choose light, dark, or follow your Windows theme.', seg('theme', [['light', 'Light'], ['dark', 'Dark'], ['system', 'Same as Windows']]))}
            ${row('Open program folder', 'Open the folder containing application files.', '<button class="btn sm" data-act="appdir">Open folder</button>')}
            ${row('Reset all settings', 'Restores factory defaults and re-enables the setup wizard.', '<button type="button" class="btn sm danger" data-act="reset">Reset settings...</button>', 'reset-setting-row')}
          </div>
        </div>
      </div>
    </details>`;
  associateSettingsLabels();
  updateSettingsDependencies();
  renderSaveStatus();
  refreshMinimumFreeSpaceInfo();
  [...root.querySelectorAll('details')].forEach((d, i) => { if (i < previousDetails.length) d.open = previousDetails[i]; });
  if (scroll) scroll.scrollTop = previousScroll;
  if (focusInfo) {
    let target = focusInfo.id ? document.getElementById(focusInfo.id) : null;
    if (!target && focusInfo.set) target = [...root.querySelectorAll('[data-set]')].find(el => el.dataset.set === focusInfo.set);
    if (!target && focusInfo.path) target = [...root.querySelectorAll('[data-path]')].find(el => el.dataset.path === focusInfo.path);
    if (!target && focusInfo.srv) target = [...root.querySelectorAll('[data-srv]')].find(el => el.dataset.srv === focusInfo.srv);
    if (!target && focusInfo.act) target = [...root.querySelectorAll('[data-act]')].find(el => el.dataset.act === focusInfo.act && (!focusInfo.key || el.dataset.key === focusInfo.key));
    if (target) target.focus({ preventScroll: true });
  }
}

// ---------------------------------------------------------------------------------------- episode chip toggling
function toggleEpisode(key, num, shift) {
  if (S.source === 'wit') {
    const W = S.wit, ep = Number(num);
    const avail = (W.eps || []).map(Number).filter(Number.isFinite);
    if (shift && W.last && avail.includes(W.last)) {
      const a = avail.indexOf(W.last), b = avail.indexOf(ep), [lo, hi] = a < b ? [a, b] : [b, a], on = !W.sel.has(ep);
      avail.slice(lo, hi + 1).forEach(k => on ? W.sel.add(k) : W.sel.delete(k));
    } else {
      W.sel.has(ep) ? W.sel.delete(ep) : W.sel.add(ep);
    }
    W.last = ep; W.selTouched = true; W.specNote = null;
    setRangeNote(null); syncEpisodeChips(); scheduleSubtitleRefresh();
    return;
  }
  const I = S.idx, k = String(key);
  const avail = I.eps.filter(e => e.available !== false).map(e => String(e.key));
  if (shift && I.last && avail.includes(I.last)) {
    const a = avail.indexOf(I.last), b = avail.indexOf(k), [lo, hi] = a < b ? [a, b] : [b, a], on = !I.sel.has(k);
    avail.slice(lo, hi + 1).forEach(x => on ? I.sel.add(x) : I.sel.delete(x));
  } else {
    I.sel.has(k) ? I.sel.delete(k) : I.sel.add(k);
  }
  I.last = k; I.selTouched = true; I.specNote = '';
  setRangeNote(null); syncEpisodeChips(); scheduleSubtitleRefresh();
}

// Queue mutations share one result-aware path so failures never look successful.
async function runQueueAction(apiName, args, el, successMessage = '') {
  if (el && (el.disabled || el.dataset.pending === 'true')) return false;
  const oldValue = el && el.tagName === 'SELECT' ? el.value : null;
  if (el) { el.disabled = true; el.dataset.pending = 'true'; }
  try {
    const r = await call(apiName, ...args);
    if (!r || r.ok !== true) {
      if (el && oldValue !== null) el.value = oldValue;
      toast((r && r.error) || `Could not complete ${apiName.replaceAll('_', ' ')}.`, 'err');
      return false;
    }
    const q = await call('queue_list');
    if (q && q.ok) S.queue = q.items || [];
    else toast('The action succeeded, but the queue could not be refreshed. Showing the last known state.', 'warn', 5000);
    if (successMessage) toast(successMessage, 'ok', 2500);
    await renderQueue();
    return true;
  } catch (e) {
    if (el && oldValue !== null) el.value = oldValue;
    toast('Queue action failed: ' + (e && e.message || e), 'err');
    return false;
  } finally {
    if (el && el.isConnected) { el.disabled = false; delete el.dataset.pending; }
  }
}

function setCredentialStatus(id, message, kind = '') {
  const el = document.getElementById(id); if (!el) return;
  el.textContent = message || '';
  el.className = `credential-status small ${kind === 'error' ? 'error' : kind === 'success' ? 'success' : 'muted'}`;
}

// ---------------------------------------------------------------------------------------- events
const actions = {
  nav: el => go(el.dataset.to),
  async updateinstall(el) {
    if (!S.updateInfo || el.dataset.pending === 'true') return;
    el.disabled = true; el.dataset.pending = 'true'; el.textContent = 'Preparing update…';
    const r = await call('update_install', S.updateInfo);
    if (!r || !r.ok) {
      el.disabled = false; delete el.dataset.pending; el.textContent = 'Update now';
      toast((r && r.error) || 'The update could not be prepared.', 'err', 6000);
      return;
    }
    toast(`Installing WitAnime ${r.version}. The app will close and reopen automatically.`, 'ok', 5000);
  },
  async updatedismiss() {
    const version = S.updateInfo && S.updateInfo.latest_version;
    if (version) await call('update_dismiss', version);
    S.updateInfo = null;
    const box = $('#updateBanner'); if (box) box.hidden = true;
  },
  witcard: el => witPick(+el.dataset.i),
  witchange: () => clearActiveShow(),
  witretry: () => witSearch(),
  tmdbcard: el => tmdbPick(+el.dataset.i),
  tmdbretry: () => { const q = S.idx.tm.q; if (q) tmdbSearch(q); },
  tmdbchange() { const I = S.idx; I.tm.ref = null; I.tm.related = null; I.tm.tok++; resetIdxChoice(); I.tm.phase = I.tm.results.length ? 'results' : 'idle'; renderAll(); },
  collectionall() { S.idx.tm.collectionOnly=false; renderTmdbRelated(); },
  collectionselected() { S.idx.tm.collectionOnly=true; renderTmdbRelated(); },
  relatedopen(el) { const m=(S.idx.tm.related && S.idx.tm.related.movies || [])[+el.dataset.i]; if(m) tmdbPickRelated(m); },
  recommendopen(el) { const m=(S.idx.tm.related && S.idx.tm.related.items || [])[+el.dataset.i]; if(m) tmdbPickRelated(m); },
  witrecommendopen(el) { const m=(S.wit.related && S.wit.related.items || [])[+el.dataset.i]; if(m && m.title) { const title=m.title; clearActiveShow(false); $('#mainQuery').value=title; witSearch(title); } },
  recscroll(el) { const track=document.getElementById(el.dataset.track); if(track) track.scrollBy({left:(Number(el.dataset.dir)||1)*Math.max(240,track.clientWidth*.8),behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth'}); },
  historyclearsearch() { S.history.search = ''; if ($('#historySearch')) $('#historySearch').value = ''; renderHistoryGroups(S.history.groups || []); const input = $('#historySearch'); if (input) input.focus(); },
  historyretry: () => renderHistory(),
  async historydelete(el) { const source=el.dataset.source, showId=el.dataset.show; const title=el.dataset.title || 'this show'; if(!source || !showId) return; const ok=await confirmDialog({title:'Remove from download history?',message:`This removes ${title} and its downloaded-episode count from History. Downloaded video files will not be deleted.`,ok:'Remove history',danger:true}); if(!ok) return; const r=await call('clear_show_history',source,showId); if(!r || !r.ok) { toast(r.error || 'Could not remove this show from history.','err'); return; } toast('Show removed from history. Downloaded files were kept.','ok'); renderHistory(); },
  idxclassic() { const q = S.idx.tm.q || ($('#mainQuery').value || '').trim(); if (q) $('#mainQuery').value = q; S.idx.tm.ref = null; S.idx.tm.phase = 'idle'; startFind(q); },
  cand(el) { S.idx.cand = +el.dataset.i; renderMainResults(); },
  canduse() { const c = S.idx.cands[S.idx.cand]; if (c) loadShow(c.url); },
  async idxcancel() { await call('idx_cancel'); S.idx.phase = 'idle'; S.helper = null; renderMainResults(); },
  changeshow: () => clearActiveShow(),
  scope: el => loadScope(el.dataset.v === 'all' ? 'all' : +el.dataset.v),
  version(el) {
    if (S.idx.vid === el.dataset.id) return;
    S.idx.vid = el.dataset.id;
    S.idx.sel = new Set(); S.idx.selTouched = false; S.idx.summary = null;
    renderVersions(); renderSmartProfileBox(); loadEpisodes(false);
  },
  epchip: (el, e) => toggleEpisode(el.dataset.k, el.dataset.num, e.shiftKey),
  selbatch: () => selectNextBatch(true),
  selremaining: selectRemaining,
  selall: selectAllEpisodes,
  clearsel: clearEpisodeSelection,
  selseason: el => selectSeason(el.dataset.s),
  applyrange: applyEpisodeRange,
  resethistory: resetHistory,
  sublangtoggle: el => toggleSubLang(el.dataset.lang),
  subadd: addSubtitles,
  subskip: skipSubtitles,
  subedit: editSubtitles,
  subretry: () => runSubtitleDiscovery(true),
  applysmartver(el) {
    const vid = el.dataset.id;
    if (vid) {
      S.idx.vid = vid;
      S.idx.sel = new Set(); S.idx.selTouched = false;
      renderVersions(); renderSmartProfileBox(); loadEpisodes(false);
      toast('Recommended version applied.', 'ok', 2000);
    }
  },
  start: startDownload,
  queueadd: addToQueue,
  async stop() {
    const ok = await confirmDialog({ title: 'Stop this download?', message: 'The file downloading right now will be left unfinished. Finished episodes are kept.', ok: 'Stop download', cancel: 'Keep downloading', danger: true });
    if (ok) { const r = await call('stop'); if (!r.ok) toast(r.error, 'err'); pollNow(); }
  },
  async togglebrowser() { const r = await call('toggle_browser'); if (!r.ok) toast(r.error, 'err'); },
  async openfolder() { const r = await call('open_folder', S.job ? S.job.dest : S.st[destKey()]); if (!r.ok) toast(r.error || 'Could not open the folder.', 'err'); },
  retry: retryLast,
  retryepisode: el => retryEpisodes([el.dataset.id], el),
  retryallfailed: el => retryEpisodes((S.job && S.job.episodes || []).filter(e => ['failed', 'attention', 'stopped'].includes(e.status)).map(e => e.id), el),
  unmarkselected: unmarkSelectedHistory,
  async playfile(el) {
    const p = el.dataset.path;
    if (p) { const r = await call('open_file', p); if (!r.ok) toast(r.error || 'Could not open media file.', 'err'); }
  },
  runwizard: openWizard,
  retrysettingssave: () => saveNow(),
  toggleSecret(el) {
    const input = document.getElementById(el.dataset.target); if (!input) return;
    const showing = input.type === 'text'; input.type = showing ? 'password' : 'text';
    const label = input.id === 'subApiInput' ? 'subtitle API key' : 'media server API token';
    el.textContent = showing ? 'Show' : 'Hide';
    el.setAttribute('aria-label', `${showing ? 'Show' : 'Hide'} ${label}`);
    el.setAttribute('aria-pressed', String(!showing));
  },
  why(el) { const id = el.dataset.id; S.openWhy.has(id) ? S.openWhy.delete(id) : S.openWhy.add(id); renderDownloads(); },
  async copylog() {
    try { await navigator.clipboard.writeText(S.logText); toast('Copied the technical log.', 'ok'); }
    catch { const ta = document.createElement('textarea'); ta.value = S.logText; document.body.appendChild(ta); ta.select(); document.execCommand('copy'); ta.remove(); toast('Copied the technical log.', 'ok'); }
  },
  setseg(el) {
    const k = el.dataset.key, group = el.closest('[role=radiogroup]');
    set({ [k]: el.dataset.v });
    if (group) [...group.querySelectorAll('[role=radio]')].forEach(radio => {
      const checked = radio === el; radio.setAttribute('aria-checked', String(checked)); radio.tabIndex = checked ? 0 : -1;
    });
    if (k === 'theme') applyTheme();
    if (k === 'ms_type') updateSettingsDependencies();
    renderReview();
    el.focus({ preventScroll: true });
  },
  browse: el => browse(el.dataset.key),
  async reset() {
    if (await confirmDialog({ title: 'Reset all settings?', message: 'Every setting goes back to its original value and the setup wizard will run again. Your downloaded files are not touched.', ok: 'Reset settings', danger: true })) {
      saveSoon.cancel();
      if (saveInFlight) await saveInFlight;
      const r = noteSave(await call('reset_settings'));
      if (r.ok) { S.st = r.settings; applyTheme(); renderSettings(); renderAll(); toast('Settings were reset.', 'ok'); checkDest(); }
    }
  },
  async appdir() { const r = await call('open_folder', S.meta.app_dir); if (!r.ok) toast(r.error, 'err'); },
  async subsavekey(el) {
    const inp = $('#subApiInput'); const key = inp ? inp.value.trim() : '';
    if (!key) { setCredentialStatus('subKeyStatus', 'Enter an API key first.', 'error'); toast('Type or paste an API key first.', 'warn'); return; }
    if (el) el.disabled = true;
    setCredentialStatus('subKeyStatus', 'Saving encrypted key…');
    try {
      const r = await call('save_subtitle_key', key);
      if (r && r.ok === true) { if (inp) inp.value = ''; setCredentialStatus('subKeyStatus', 'Key saved securely.', 'success'); toast('Subtitle API key saved securely.', 'ok'); }
      else { const msg = (r && r.error) || 'Could not save the subtitle key.'; setCredentialStatus('subKeyStatus', msg, 'error'); toast(msg, 'err'); }
    } finally { if (el && el.isConnected) el.disabled = false; }
  },

  // Watchlist
  async addwatchlistwit() {
    const a = S.wit.anime; if (!a) return;
    const r = await call('watchlist_add', { source: 'wit', title: a.title, url: a.watch_url, poster_url: a.poster || '', latest_episode: a.last || 1, total_episodes: a.declared || a.count });
    if (r.ok) toast(`Added "${a.title}" to Watchlist!`, 'ok'); else toast(r.error || 'Could not add to watchlist.', 'err');
  },
  async addwatchlistidx() {
    const d = S.idx.show; if (!d) return;
    const r = await call('watchlist_add', { source: 'idx', title: d.show, url: d.url || '', poster_url: (S.idx.tm.ref && S.idx.tm.ref.poster) || '', latest_episode: S.idx.total || 1 });
    if (r.ok) toast(`Added "${d.show}" to Watchlist!`, 'ok'); else toast(r.error || 'Could not add to watchlist.', 'err');
  },
  async wlcheck(el) {
    const sid = el.dataset.id, old = el.innerHTML;
    if (el.disabled) return;
    el.disabled = true; el.setAttribute('aria-busy', 'true'); el.innerHTML = '<span class="spinner sm"></span>Checking…';
    try {
      const r = await call('watchlist_check', sid);
      if (r && r.ok === true) {
        if (r.has_new) toast(`New episodes detected for ${r.title}!`, 'ok', 4000);
        else toast(`No new episodes found for ${r.title}.`, 'info', 3000);
        await renderWatchlist();
      } else toast((r && r.error) || 'Check failed. Please try again.', 'err');
    } finally { if (el.isConnected) { el.disabled = false; el.removeAttribute('aria-busy'); el.innerHTML = old; } }
  },
  async wlcheckall(el) {
    if (el.disabled) return;
    const old = el.innerHTML; el.disabled = true; el.setAttribute('aria-busy', 'true'); el.innerHTML = '<span class="spinner sm"></span>Checking…';
    try {
      const r = await call('watchlist_check_all');
      if (r && r.ok === true) {
        const n = (r.results || []).filter(x => x.has_new).length;
        if (n > 0) toast(`Found new episodes for ${n} show(s)!`, 'ok', 4000);
        else toast('Watchlist is up to date.', 'info', 3000);
        await renderWatchlist();
      } else toast((r && r.error) || 'Check all failed. Please try again.', 'err');
    } finally { if (el.isConnected) { el.disabled = false; el.removeAttribute('aria-busy'); el.innerHTML = old; } }
  },
  async wlremove(el) {
    const sid = el.dataset.id;
    if (await confirmDialog({ title: 'Remove from Watchlist?', message: 'This show will no longer be tracked for new episodes.', ok: 'Remove', danger: true })) {
      const r = await call('watchlist_remove', sid);
      if (r && r.ok === true) { toast('Removed from watchlist.', 'ok'); renderWatchlist(); }
      else toast((r && r.error) || 'Could not remove this show from the watchlist.', 'err');
    }
  },

  // Queue
  qmove(el) { const item = S.queue.find(x => String(x.id) === String(el.dataset.id)); return runQueueAction('queue_move', [el.dataset.id, +el.dataset.dir], el, item ? `${item.title} moved in the queue.` : 'Queue order updated.'); },
  qpause(el) { return runQueueAction('queue_pause', [el.dataset.id], el, 'Download paused.'); },
  qresume(el) { return runQueueAction('queue_resume', [el.dataset.id], el, 'Download resumed.'); },
  qretry(el) { return runQueueAction('queue_retry', [el.dataset.id], el, 'Download added to the retry queue.'); },
  async qcancel(el) {
    const item = S.queue.find(x => String(x.id) === String(el.dataset.id));
    if (item && item.status === 'running') {
      const yes = await confirmDialog({ title: 'Cancel this download?', message: `Cancel ${item.title}? The current file may be incomplete; already completed episodes are kept.`, ok: 'Cancel download', danger: true });
      if (!yes) return;
    }
    return runQueueAction('queue_cancel', [el.dataset.id], el, 'Download cancelled.');
  },
  qremove(el) { return runQueueAction('queue_remove', [el.dataset.id], el, 'Queue entry removed. Downloaded files are not deleted.'); },
  qretryall(el) { return runQueueAction('queue_retry_all', [], el, 'Failed downloads were queued for retry.'); },
  async qcleardone(el) {
    const yes = await confirmDialog({ title: 'Clear finished queue entries?', message: 'This removes completed entries from the queue only. Downloaded files in your folders will not be deleted.', ok: 'Clear finished' });
    if (yes) return runQueueAction('queue_clear', [], el, 'Finished queue entries cleared. Downloaded files were kept.');
  },

  // Library
  async libscan() { return runLibraryScan(false); },
  libdetail: el => { S.libraryTrigger = el; showLibraryDetail(el.dataset.id); },
  libcat: el => { S.libraryCat = el.dataset.cat; renderLibrary(); },
  libclearsearch: () => { S.librarySearch = ''; const input = $('#libSearch'); if (input) { input.value = ''; input.focus(); } renderLibrary(); },
  libclearfilters: () => { S.librarySearch = ''; S.libraryCat = 'all'; S.libraryMissingOnly = false; if ($('#libSearch')) $('#libSearch').value = ''; updateLibraryToolbar(); renderLibrary(); },
  libretry: () => renderLibrary(),

  // Media server
  async mssavetoken(el) {
    const inp = $('#msTokenInput'); const token = inp ? (inp.value || '').trim() : '';
    if (!token) { setCredentialStatus('msTokenStatus', 'Enter a token first.', 'error'); toast('Type or paste a token first.', 'warn'); return; }
    if (el) el.disabled = true;
    setCredentialStatus('msTokenStatus', 'Saving encrypted token…');
    try {
      const r = await call('mediaserver_save', S.st.ms_type || 'plex', S.st.ms_url || '', token, S.st.ms_library_id || '', !!S.st.ms_auto_refresh);
      if (r && r.ok === true) { inp.value = ''; setCredentialStatus('msTokenStatus', 'Token saved securely.', 'success'); toast('Server token encrypted and saved securely with DPAPI.', 'ok'); }
      else { const msg = (r && r.error) || 'Could not save token.'; setCredentialStatus('msTokenStatus', msg, 'error'); toast(msg, 'err'); }
    } finally { if (el && el.isConnected) el.disabled = false; }
  },
  async mstest(el) {
    if (el) el.disabled = true;
    setCredentialStatus('msTestStatus', 'Testing server connection…');
    try {
      const inp = $('#msTokenInput'); const token = inp ? inp.value.trim() : '';
      const r = await call('mediaserver_test', S.st.ms_type || 'plex', S.st.ms_url || '', token || undefined);
      if (r && r.ok === true) { const msg = `Connected: ${r.server_name || 'Media Server'} (v${r.version || '?'})`; setCredentialStatus('msTestStatus', msg, 'success'); toast(`Connected successfully! Server: ${r.server_name || 'Media Server'} (v${r.version || '?'})`, 'ok', 5000); }
      else { const msg = (r && r.error) || 'Check the server URL and token.'; setCredentialStatus('msTestStatus', `Connection failed: ${msg}`, 'error'); toast(`Connection test failed: ${msg}`, 'err', 6000); }
    } finally { if (el && el.isConnected) el.disabled = false; }
  }
};

async function browse(key) {
  const cur = S.st[key];
  const r = await call('browse_folder', cur);
  if (r && r.ok && r.path) {
    set({ [key]: r.path });
    const input = [...document.querySelectorAll('[data-path]')].find(el => el.dataset.path === key);
    if (input) input.value = r.path;
    checkDest();
  }
}

document.addEventListener('click', e => {
  const el = e.target.closest('[data-act]'); if (!el || el.disabled) return;
  const fn = actions[el.dataset.act]; if (fn) fn(el, e);
});
document.addEventListener('change', async e => {
  const t = e.target;
  if (t.dataset.srv) {
    S.st.server_checks[t.dataset.srv] = t.checked;
    set({ server_checks: S.st.server_checks });
    if (S.screen === 'settings') renderServerSettingsRows({ srv: t.dataset.srv }); else renderReview();
    return;
  }
  if (t.dataset.actChange === 'collectiontoggle') {
    const id=String(t.dataset.id), chosen=new Set(S.idx.tm.collectionSelected||[]);
    if(t.checked) chosen.add(id); else chosen.delete(id);
    S.idx.tm.collectionSelected=[...chosen]; renderTmdbRelated(); return;
  }
  if (t.dataset.actChange === 'scope') { loadScope(t.value === 'all' ? 'all' : +t.value); return; }
  if (t.dataset.actChange === 'changeprofile') {
    set({ profile: t.value });
    await evalSmartProfile();
    if (S.smartProfile && S.smartProfile.chosen_id) {
      S.idx.vid = S.smartProfile.chosen_id;
      renderVersions(); loadEpisodes(false);
    }
    return;
  }
  if (t.dataset.actChange === 'qpriority') {
    const item = S.queue.find(x => String(x.id) === String(t.dataset.id));
    const previous = item ? Number(item.priority) : 10;
    const selected = Number(t.value);
    const ok = await runQueueAction('queue_set_priority', [t.dataset.id, selected], t, 'Priority updated.');
    if (!ok && t.isConnected) t.value = String(previous);
    if (ok && item) item.priority = selected;
    return;
  }
  if (t.dataset.actChange === 'wlautoqueue') {
    const item = S.watchlist.find(x => String(x.id) === String(t.dataset.id));
    const previous = item ? !!item.auto_queue : !t.checked;
    t.disabled = true;
    const r = await call('watchlist_update', t.dataset.id, true, t.checked);
    if (!r || r.ok !== true) { t.checked = previous; toast((r && r.error) || 'Could not update Auto-Queue.', 'err'); }
    else if (item) item.auto_queue = t.checked;
    if (t.isConnected) t.disabled = false;
    return;
  }
  if (t.dataset.path) { set({ [t.dataset.path]: t.value }); checkDestSoon(); return; }
  if (t.dataset.set) {
    const key = t.dataset.set;
    let v = t.type === 'checkbox' ? t.checked : t.value;
    if (t.dataset.num) {
      const [lo, hi] = t.dataset.num.split(':').map(Number);
      v = parseInt(v, 10);
      if (!Number.isFinite(v)) v = lo;
      v = Math.max(lo, Math.min(hi, v));
      t.value = v;
    }
    if (key === 'sub_langs_str') {
      const arr = String(v).split(',').map(s => s.trim().toLowerCase()).filter(Boolean);
      set({ sub_langs: arr });
      return;
    }
    set({ [key]: v });
    if (key === 'theme') applyTheme();
    if (key === 'batch_size') {
      S.history.batchSize = parseInt(v, 10) || 7;
      if (S.screen === 'new') renderStorageAndEpisodes();
    }
    if (key === 'dir' || key === 'dir_idx') checkDestSoon();
    if (key === 'dir' || key === 'dir_idx' || key === 'minimum_free_disk_space_mb') refreshMinimumFreeSpaceInfo();
    if (key === 'quality' || key === 'allow_lower' || key === 'profile') renderReview();
    if (S.screen === 'settings' && key === 'unzip') updateSettingsDependencies();
    if (S.screen === 'settings' && key === 'ms_auto_refresh') { /* value is reflected directly by the focused checkbox */ }
  }
});

// ---------------------------------------------------------------------------------------- first-run wizard
let wizStep = 1;
let wizDiskCheckSeq = 0;
let wizDiskValid = false;
const WIZ_TOTAL_STEPS = 5;
const WIZ_HEADINGS = [
  ['Welcome to WitAnime Downloader!', 'First, choose where your downloads should be saved.'],
  ['Choose your video quality', 'Pick the balance between picture sharpness and file size.'],
  ['Organize your files', 'Choose how show folders and episode filenames are arranged on disk.'],
  ['Audio, subtitles & batches', 'Set language preferences and how many episodes to grab at a time.'],
  ['You are ready to go!', 'Review your choices below. Everything can be changed later in Settings.']
];

function openWizard() {
  const dlg = $('#wizardDlg'); if (!dlg || dlg.open) return;
  wizStep = 1;
  const st = S.st;
  $('#wizDestPath').value = st.dir || '';
  checkWizDisk(st.dir || '');

  const qual = st.quality || 'FHD';
  $$('.wiz-option-card[data-qual]').forEach(el => {
    const on = el.dataset.qual === qual;
    el.classList.toggle('active', on);
    const radio = el.querySelector('input'); if (radio) radio.checked = on;
  });
  $('#wizAllowLower').checked = st.allow_lower !== false;

  const layout = st.idx_layout || 'flat';
  $$('.wiz-option-card[data-layout]').forEach(el => {
    const on = el.dataset.layout === layout;
    el.classList.toggle('active', on);
    const radio = el.querySelector('input'); if (radio) radio.checked = on;
  });
  const naming = st.idx_naming === 'original' ? 'original' : 'clean';
  $$('.wiz-option-card[data-naming]').forEach(el => {
    const on = el.dataset.naming === naming;
    el.classList.toggle('active', on);
    const radio = el.querySelector('input'); if (radio) radio.checked = on;
  });

  const aud = st.pref_audio ?? 'Japanese';
  $$('.wiz-pill-card[data-audio]').forEach(el => {
    const on = el.dataset.audio === aud;
    el.classList.toggle('active', on);
    const radio = el.querySelector('input'); if (radio) radio.checked = on;
  });
  const langs = Array.isArray(st.sub_langs) ? st.sub_langs.map(x => String(x).toLowerCase()) : ['ar', 'en'];
  $('#wizSubAr').checked = langs.includes('ar');
  $('#wizSubEn').checked = langs.includes('en');
  $('#wizSubAuto').checked = !!st.sub_auto;
  const batch = parseInt(st.batch_size, 10);
  $('#wizBatchSize').value = Number.isFinite(batch) && batch > 0 ? batch : 7;

  updateWizStepView();
  showDialog(dlg, document.activeElement);
}

async function checkWizDisk(path) {
  const el = $('#wizDiskText'), next = $('#wizNextBtn'); if (!el) return false;
  const seq = ++wizDiskCheckSeq, value = String(path || '').trim();
  wizDiskValid = false;
  if (next) next.disabled = (wizStep === 1 || wizStep === WIZ_TOTAL_STEPS);
  if (!value) { el.textContent = 'Please choose a download folder.'; el.setAttribute('role', 'alert'); return false; }
  el.textContent = 'Checking available drive space…'; el.setAttribute('role', 'status');
  const v = await call('validate_folder', value);
  if (seq !== wizDiskCheckSeq || value !== ($('#wizDestPath')?.value || '').trim()) return false;
  wizDiskValid = !!(v && v.ok === true);
  if (wizDiskValid) { el.textContent = `${v.free_text ? v.free_text + ' free. ' : ''}${v.exists ? 'Folder found.' : 'This folder will be created automatically.'}`; el.classList.remove('error'); }
  else { el.textContent = (v && (v.message || v.error)) || 'This folder cannot be used.'; el.classList.add('error'); }
  if (next) next.disabled = (wizStep === 1 || wizStep === WIZ_TOTAL_STEPS) && !wizDiskValid;
  return wizDiskValid;
}

function updateWizStepView() {
  for (let i = 1; i <= WIZ_TOTAL_STEPS; i++) {
    const stepEl = $(`#wizStep${i}`);
    if (stepEl) stepEl.hidden = i !== wizStep;
  }
  $$('.step-dot').forEach(el => {
    const s = +el.dataset.step;
    el.classList.toggle('active', s === wizStep);
    el.classList.toggle('done', s < wizStep);
  });
  const head = WIZ_HEADINGS[wizStep - 1] || WIZ_HEADINGS[0];
  const h = $('#wizHeading'), sub = $('#wizSubheading');
  if (h) { h.textContent = head[0]; h.setAttribute('aria-label', `Step ${wizStep} of ${WIZ_TOTAL_STEPS}: ${head[0]}`); }
  const count = $('#wizStepCount'); if (count) count.textContent = `Step ${wizStep} of ${WIZ_TOTAL_STEPS}`;
  if (sub) sub.textContent = head[1];
  $$('.step-dot').forEach(el => { el.setAttribute('aria-hidden', 'true'); });

  $('#wizBackBtn').style.display = wizStep > 1 ? 'inline-flex' : 'none';
  $('#wizSkipBtn').style.display = wizStep < WIZ_TOTAL_STEPS ? 'inline-flex' : 'none';
  if (wizStep === WIZ_TOTAL_STEPS) {
    $('#wizNextBtn').textContent = 'Finish setup';
    renderWizSummary();
    $('#wizNextBtn').disabled = !wizDiskValid;
  } else {
    $('#wizNextBtn').innerHTML = 'Next &rarr;';
    $('#wizNextBtn').disabled = wizStep === 1 && !wizDiskValid;
  }
}

function renderWizSummary() {
  const dest = ($('#wizDestPath').value || '').trim() || S.st.dir || '';
  const qual = ($('input[name="wizQual"]:checked') || {}).value || 'FHD';
  const layout = ($('input[name="wizLayout"]:checked') || {}).value || 'flat';
  const naming = ($('input[name="wizNaming"]:checked') || {}).value || 'clean';
  const audio = ($('input[name="wizAudio"]:checked') || {}).value || '';
  const subs = [];
  if ($('#wizSubAr').checked) subs.push('Arabic');
  if ($('#wizSubEn').checked) subs.push('English');
  const batch = parseInt($('#wizBatchSize').value, 10) || 7;
  const qLabel = qual === 'FHD' ? '1080p Full HD' : qual === 'HD' ? '720p HD' : '480p SD';
  $('#wizSummaryText').innerHTML = `
    <div style="display:flex;flex-direction:column;gap:8px">
      <div><b>Download folder:</b> <span class="mono">${esc(dest)}</span></div>
      <div><b>Video quality:</b> ${qLabel} (${$('#wizAllowLower').checked ? 'fallback enabled' : 'strict'})</div>
      <div><b>Folder layout:</b> ${layout === 'plex' ? 'Season folders (Plex / Jellyfin)' : 'One folder per show'}</div>
      <div><b>Filenames:</b> ${naming === 'original' ? 'Original server filenames' : 'Clean S01E01 names'}</div>
      <div><b>Batch size:</b> ${plural(batch, 'episode')} per batch</div>
      <div><b>Audio:</b> ${esc(audio || 'Any / Original')}</div>
      <div><b>Subtitles:</b> ${subs.length ? subs.join(', ') : 'None'}</div>
    </div>`;
}

async function saveWizardPrefs() {
  const dest = ($('#wizDestPath').value || '').trim() || S.st.dir;
  if (!wizDiskValid || !dest || dest !== ($('#wizDestPath').value || '').trim()) {
    toast('Choose and validate a usable download folder before finishing setup.', 'warn');
    wizStep = 1; updateWizStepView(); $('#wizDestPath').focus(); return;
  }
  const qual = ($('input[name="wizQual"]:checked') || {}).value || 'FHD';
  const layout = ($('input[name="wizLayout"]:checked') || {}).value || 'flat';
  const naming = ($('input[name="wizNaming"]:checked') || {}).value || 'clean';
  const audio = ($('input[name="wizAudio"]:checked') || {}).value || '';
  const subLangs = [];
  if ($('#wizSubAr').checked) subLangs.push('ar');
  if ($('#wizSubEn').checked) subLangs.push('en');
  let batch = parseInt($('#wizBatchSize').value, 10);
  if (!Number.isFinite(batch) || batch < 1) batch = 7;
  batch = Math.max(1, Math.min(100, batch));

  const prefs = {
    dir: dest,
    quality: qual,
    allow_lower: $('#wizAllowLower').checked,
    idx_layout: layout,
    idx_naming: naming === 'original' ? 'original' : namingClean(),
    batch_size: batch,
    pref_audio: audio,
    sub_auto: $('#wizSubAuto').checked,
    sub_langs: subLangs,
    pref_target_res: qual === 'FHD' ? 1080 : qual === 'HD' ? 720 : 480
  };

  const res = await call('complete_wizard', prefs);
  if (!res || !res.ok || !res.settings) {
    toast((res && res.error) || 'The setup could not be completed. Please try again.', 'err');
    return;
  }

  Object.assign(S.st, res.settings);
  S.history.batchSize = parseInt(S.st.batch_size, 10) || 7;
  applyTheme();
  renderAll();
  if (S.screen === 'settings') renderSettings();
  checkDest();
  $('#wizardDlg').close();
  if (res.saved === false) {
    S.saveStatus = { state: 'error', message: `Couldn’t save setup: ${res.save_error || 'settings file is not writable'}. Choices are active for this session but may be lost when the program closes.` };
    renderSaveStatus();
    toast(`Your choices are active for this session, but could not be saved: ${res.save_error || 'settings file is not writable'}`, 'warn');
  } else {
    S.saveStatus = { state: 'saved', message: 'Saved just now' }; renderSaveStatus();
    toast('Preferences saved! Welcome to WitAnime Downloader.', 'ok');
  }
}

// ---------------------------------------------------------------------------------------- static bindings
function bindStatic() {
  const on = (sel, ev, fn) => { const el = $(sel); if (el) el.addEventListener(ev, fn); };

  on('#mainSearchForm', 'submit', e => { e.preventDefault(); runMainSearch(); });
  document.addEventListener('keydown', e => {
    if (e.key !== 'Enter') return;
    if (e.target && e.target.id === 'epRangeInp') { e.preventDefault(); applyEpisodeRange(); }
  });
  on('#mainQuery', 'input', () => {
    setMainFb('');
    S.wit.error = ''; S.idx.error = '';
    updateMainSearchButton();
  });
  on('#mainClearSearch', 'click', () => {
    const q = $('#mainQuery'); if (!q) return;
    q.value = ''; setMainFb(''); S.wit.error = ''; S.idx.error = '';
    if (!hasActiveShow()) {
      if (S.source === 'wit') Object.assign(S.wit, { phase: 'idle', query: '', results: [], error: '', opening: null });
      else {
        Object.assign(S.idx.tm, { phase: 'idle', q: '', results: [], error: '', ref: null });
        Object.assign(S.idx, { phase: 'idle', query: '', cands: [], cand: null, error: '' });
      }
    }
    updateMainSearchButton(); renderMainResults(); q.focus();
  });

  on('#mainPaste', 'click', async () => {
    let text = '';
    const r = await call('paste');
    if (r.ok) text = (r.text || '').trim();
    if (!text) { try { text = (await navigator.clipboard.readText() || '').trim(); } catch { } }
    if (!text) { toast('Nothing in the clipboard to paste.', 'warn'); return; }
    const q = $('#mainQuery');
    q.value = text; q.focus(); updateMainSearchButton();
    if (parseWitUrl(text) || /^https?:/i.test(text)) runMainSearch();
  });
  $$('.source-seg-btn[data-source]').forEach(b => b.addEventListener('click', () => setSource(b.dataset.source)));

  const cat = $('#idxCat');
  if (cat) {
    cat.innerHTML = CATS.map(([v, l]) => `<option value="${v}">${l}</option>`).join('');
    cat.addEventListener('change', e => set({ idx_category: e.target.value }));
  }

  on('#startBtn', 'click', startDownload);
  on('#queueBtn', 'click', addToQueue);
  $$('[data-nav]').forEach(b => b.addEventListener('click', () => go(b.dataset.nav)));

  on('#helpBtn', 'click', () => {
    const info = $('#aboutInfo');
    if (info) info.textContent = `WitAnime Media Manager ${S.meta.version || ''} · ${S.meta.app_dir || ''}`;
    showDialog($('#helpDlg'), $('#helpBtn'));
  });
  on('#helpClose', 'click', () => $('#helpDlg').close());
  on('#openAppDir', 'click', () => actions.appdir());

  on('#missingDlgClose', 'click', () => $('#missingDlg').close());
  on('#missingDlgSearch', 'click', () => {
    $('#missingDlg').close();
    if (S.activeMissing) {
      const q = $('#mainQuery');
      if (q) q.value = S.activeMissing.title || '';
      go('new');
      runMainSearch();
    }
  });

  // The downloads view needs its log container before the first render.
  const dlPage = $('#dlPage');
  if (dlPage) {
    dlPage.innerHTML = `<div id="dlTop"></div><details class="collapse tech" id="techBox" hidden><summary>${icon('terminal')}<span>Technical details</span><span class="muted small" style="font-weight:400">Activity log</span>${icon('chevron-down', 'chev')}</summary><div class="tools"><button class="btn sm" data-act="copylog">${icon('copy', 'sm')}Copy log</button></div><pre id="logPre" tabindex="0" aria-label="Activity log"></pre></details>`;
  }

  // The Library toolbar stays mounted; only the results region is refreshed.
  document.addEventListener('input', e => {
    if (e.target && e.target.id === 'historySearch') {
      S.history.search = e.target.value;
      const clear = $('#historyClearSearch'); if (clear) clear.hidden = !S.history.search;
      renderHistoryGroups(S.history.groups || []);
      const input = $('#historySearch'); if (input) { input.focus({ preventScroll: true }); input.setSelectionRange(input.value.length, input.value.length); }
    }
    if (e.target && e.target.id === 'libSearch') {
      S.librarySearch = e.target.value;
      const token = ++S.libraryRequestId; // invalidate older responses immediately
      const results = $('#libResults'); if (results) results.setAttribute('aria-busy', 'true');
      updateLibraryToolbar();
      debouncedLibrarySearch(token);
    }
  });
  document.addEventListener('submit', e => {
    if (e.target && e.target.id === 'historySearchForm') {
      e.preventDefault(); S.history.search = $('#historySearch')?.value || ''; renderHistoryGroups(S.history.groups || []);
    }
    if (e.target && e.target.id === 'libSearchForm') {
      e.preventDefault(); S.librarySearch = $('#libSearch').value; ++S.libraryRequestId; renderLibrary();
    }
  });
  document.addEventListener('change', e => {
    if (e.target && e.target.id === 'libMissingToggle') { S.libraryMissingOnly = e.target.checked; renderLibrary(); }
    if (e.target && e.target.id === 'historySort') { S.history.sort = e.target.value; renderHistoryGroups(S.history.groups || []); }
  });

  // Keyboard navigation for custom radio groups with a single tab stop.
  document.addEventListener('keydown', e => {
    if (!['ArrowDown', 'ArrowUp', 'ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) return;
    const current = e.target;
    const g = current && current.closest ? current.closest('[role=radiogroup]') : null;
    if (!g || current.getAttribute('role') !== 'radio') return;
    const items = $$('[role=radio]:not(:disabled)', g);
    const i = items.indexOf(current);
    if (!items.length || i < 0) return;
    let n;
    if (e.key === 'Home') n = items[0];
    else if (e.key === 'End') n = items[items.length - 1];
    else { const d = (e.key === 'ArrowDown' || e.key === 'ArrowRight') ? 1 : -1; n = items[(i + d + items.length) % items.length]; }
    if (!n) return;
    e.preventDefault();
    items.forEach(item => { item.tabIndex = item === n ? 0 : -1; });
    n.click();
    requestAnimationFrame(() => {
      // Some groups re-render when a selection changes; restore focus to the
      // newly-rendered checked radio where it still represents the same group.
      const id = g.id;
      const refreshed = id ? document.getElementById(id) : (g.isConnected ? g : null);
      if (!refreshed) return;
      const radios = $$('[role=radio]:not(:disabled)', refreshed);
      const checked = radios.find(item => item.getAttribute('aria-checked') === 'true') || radios.find(item => item.dataset.v === n.dataset.v) || radios[0];
      radios.forEach(item => { item.tabIndex = item === checked ? 0 : -1; });
      if (checked) checked.focus({ preventScroll: true });
    });
  });

  // Wizard listeners.
  on('#wizDestBrowse', 'click', async () => {
    const cur = ($('#wizDestPath').value || '').trim() || S.st.dir;
    const r = await call('browse_folder', cur);
    if (r.ok && r.path) { $('#wizDestPath').value = r.path; checkWizDisk(r.path); }
  });
  on('#wizDestPath', 'input', e => checkWizDisk(e.target.value.trim()));
  on('#wizDestPath', 'blur', e => checkWizDisk(e.target.value.trim()));
  $$('.wiz-option-card[data-qual]').forEach(card => card.addEventListener('click', () => {
    $$('.wiz-option-card[data-qual]').forEach(c => c.classList.toggle('active', c === card));
    const radio = card.querySelector('input'); if (radio) radio.checked = true;
  }));
  $$('.wiz-option-card[data-layout]').forEach(card => card.addEventListener('click', () => {
    $$('.wiz-option-card[data-layout]').forEach(c => c.classList.toggle('active', c === card));
    const radio = card.querySelector('input'); if (radio) radio.checked = true;
  }));
  $$('.wiz-option-card[data-naming]').forEach(card => card.addEventListener('click', () => {
    $$('.wiz-option-card[data-naming]').forEach(c => c.classList.toggle('active', c === card));
    const radio = card.querySelector('input'); if (radio) radio.checked = true;
  }));
  $$('.wiz-pill-card[data-audio]').forEach(card => card.addEventListener('click', () => {
    $$('.wiz-pill-card[data-audio]').forEach(c => c.classList.toggle('active', c === card));
    const radio = card.querySelector('input'); if (radio) radio.checked = true;
  }));
  on('#wizNextBtn', 'click', () => {
    if (wizStep < WIZ_TOTAL_STEPS) { wizStep++; updateWizStepView(); }
    else saveWizardPrefs();
  });
  on('#wizBackBtn', 'click', () => { if (wizStep > 1) { wizStep--; updateWizStepView(); } });
  on('#wizSkipBtn', 'click', () => { wizStep = WIZ_TOTAL_STEPS; updateWizStepView(); });
  const wizDlg = $('#wizardDlg');
  if (wizDlg) wizDlg.addEventListener('cancel', e => { if (!S.st.wizard_completed) e.preventDefault(); });
}

// ---------------------------------------------------------------------------------------- polling
let pollTimer = null;
const pollNow = () => { clearTimeout(pollTimer); return poll(); };
let lastQueueSig = '';
let prevQueueActive = null;

async function refreshCurrentHistory() {
  if (!hasActiveShow()) return;
  await fetchShowHistory();
  if (S.screen === 'new') renderStorageAndEpisodes();
}

async function poll() {
  let delay = 1200;
  try {
    const r = await call('poll', S.logSeq);
    if (r.ok) {
      const j = r.job;
      if (j && j.started !== S.jobStarted) {
        S.jobStarted = j.started; S.logSeq = 0; S.logText = '';
        const pre = $('#logPre'); if (pre) pre.textContent = '';
        return poll();
      }
      const prev = S.job && S.job.status;
      S.job = j;
      if (j) {
        S.logSeq = j.seq;
        appendLog(j.log || []);
        if (prev === 'running' && j.status !== 'running') {
          if (S.screen !== 'downloads') S.unseen = j.status;
          toast(j.status === 'completed' ? 'Download finished.' : j.status === 'stopped' ? 'Download stopped.' : 'Download finished - some episodes need attention.', j.status === 'completed' ? 'ok' : '', 5000);
          renderReview();
          refreshCurrentHistory();
        }
        if (S.screen === 'downloads') renderDownloads(); else if (j.status === 'running') renderReview();
        if (j.status === 'running') delay = 450;
      }

      const items = r.queue || [];
      const sig = items.map(x => `${x.id}:${x.status}:${Math.round(x.progress || 0)}`).join('|');
      if (sig !== lastQueueSig) {
        lastQueueSig = sig;
        S.queue = items;
        if (S.screen === 'queue') renderQueue();
      }
      const active = r.active_queue_id || null;
      if (prevQueueActive && active !== prevQueueActive) refreshCurrentHistory();
      prevQueueActive = active;

      if (!!r.library_scanning !== S.libraryScanning) {
        S.libraryScanning = !!r.library_scanning;
        if (S.screen === 'library') renderLibrary();
      }

      updateDot();
      S.cooldowns = r.cooldowns || {};
      const h = r.helper, prevH = S.helper;
      S.helper = h; S.audio = r.audio || {};
      if (h && h.running) delay = Math.min(delay, 500);
      if (h && h.done && h.id !== S.handledHelper) {
        S.handledHelper = h.id;
        await onHelperResult(h.result, h.id);
        renderReview();
      } else if (S.source === 'idx' && S.screen === 'new' && ((h && h.running) || (prevH && prevH.running))) {
        renderMainResults();
      }
      if (S.source === 'idx' && S.screen === 'new') updateLangChips();
    }
  } catch (e) { console.error(e); }
  pollTimer = setTimeout(poll, delay);
}

// ---------------------------------------------------------------------------------------- updates
function showUpdateBanner(info) {
  const box = $('#updateBanner');
  if (!box || !info || !info.available) return;
  S.updateInfo = info;
  const notes = String(info.release_notes || '').trim();
  const summary = notes ? notes.split(/\r?\n/).filter(Boolean).slice(0, 2).join(' · ') : 'A newer version is ready to install.';
  box.hidden = false;
  box.innerHTML = `<div class="update-copy"><b>${icon('download', 'sm')} WitAnime ${esc(info.latest_version)} is available</b><span>${esc(summary)}</span></div>
    <div class="update-actions"><button class="btn primary sm" data-act="updateinstall">Update now</button><button class="btn ghost sm" data-act="updatedismiss">Later</button></div>`;
}
async function checkForUpdates() {
  const r = await call('update_check');
  if (r && r.ok && r.available) showUpdateBanner(r);
  else if (r && r.ok && r.configured === false) {
    // The code is ready, but a public release repository still needs to be configured by the maintainer.
    const el = $('#updateBanner'); if (el) el.hidden = true;
  }
}

// ---------------------------------------------------------------------------------------- init
async function init() {
  const r = await call('get_state');
  if (!r.ok) {
    document.body.innerHTML = `<div style="padding:40px">${esc(r.error || 'The program could not be started.')}</div>`;
    return;
  }
  S.st = r.settings || {};
  S.meta = r;
  S.source = S.st.source === 'idx' ? 'idx' : 'wit';
  const bs = parseInt(S.st.batch_size, 10);
  S.history.batchSize = Number.isFinite(bs) && bs > 0 ? bs : 7;
  applyTheme();
  bindStatic();

  const q = $('#mainQuery');
  if (q) q.value = S.st[S.source + '_query'] || S.st.wit_query || '';
  const cat = $('#idxCat');
  if (cat) cat.value = S.st.idx_category || 'auto';
  S.st.detailed = !!(S.st.detailed || S.st.idx_detailed);

  renderAll();
  checkDest();

  if (!S.st.wizard_completed) setTimeout(openWizard, 300);

  call('queue_list').then(res => { if (res.ok) { S.queue = res.items || []; updateDot(); } });
  call('watchlist_list').then(res => { if (res.ok) { S.watchlist = res.items || []; updateDot(); } });

  poll();
  setTimeout(checkForUpdates, 1200);
}
if (window.pywebview && window.pywebview.api) init();
else window.addEventListener('pywebviewready', init, { once: true });
