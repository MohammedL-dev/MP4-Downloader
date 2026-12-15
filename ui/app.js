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
// Like call(), but a missing answer becomes a visible failure after `ms` instead of a spinner that never ends.
async function callTimeout(name, ms, ...args) {
  let timer;
  const limit = new Promise(res => { timer = setTimeout(() => res({ ok: false, code: 'client_timeout',
    error: 'This is taking longer than expected, so it was stopped. Try again, or search another way.' }), ms); });
  try { return await Promise.race([call(name, ...args), limit]); } finally { clearTimeout(timer); }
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
         tm: { phase: 'idle', q: '', results: [], animeResults: { tenrai: [], anilist: [], errors: [] }, catalogue: 'tmdb', ref: null, animeRef: null, error: '', tok: 0, helperId: 0, skipped: [], problem: '', related: null, relatedLoading: false, collectionSelected: [], collectionOnly: false } },
  wit: { phase: 'idle', query: '', mode: 'meta', provider: '', failover: false, relaxedFrom: '', fallbackNote: '', choice: null, resolving: null, slow: false, slowTimer: null, results: [], total: null, error: '', anime: null, opening: null, tok: 0, eps: [], sel: new Set(), spec: '', specNote: null, hint: 'Examples: 1-12 or 1,3,5-8', last: null, url: '', selTouched: false, related: null, relatedLoading: false, relatedToken: 0 },
  audio: {}, helper: null, handledHelper: 0, cooldowns: {},
  job: null, jobStarted: null, logSeq: 0, logText: '', lastStart: null, unseen: null, openWhy: new Set(), prevStatus: null,
  smartProfile: null, updateInfo: null,
  queue: [], watchlist: [], library: [], libraryCat: 'all', librarySearch: '', libraryMissingOnly: false,
  libraryScanning: false, libraryScanError: '', libraryScanProgress: null, libraryAutoScanAttempted: false, libraryRequestId: 0, libraryScanned: false,
  libraryInsights: new Map(), libraryInsightFailed: new Set(), libraryHistory: null, libraryPosters: null, libraryPosterMiss: new Set(), libraryEnrichRun: 0, libraryPosterRun: 0, libraryVisit: 0, libraryPosterBackoff: 0, libraryMetadataRun: 0, libraryMetadataFailed: new Set(), activeLibraryItem: null,
  libraryTitleId: null, libraryTitleData: null, libraryTitleView: { season: null, filter: 'all', tab: 'episodes' }, libraryTitlePushed: false, libraryListScroll: 0, libraryEpisodeSelection: new Set(),
  libraryDownloadPending: false, libraryDownloadIntent: null,
  downloadActionPending: false, downloadActionMode: '',
  saveStatus: { state: 'saved', message: 'Saved' }, saveSeq: 0,
  wizardValidationSeq: 0, wizardValidation: { pending: false, valid: false, path: '' },
  history: { downloadedKeys: new Set(), onDiskKeys: new Set(), batchSize: 7, loading: false, groups: [], search: '', sort: 'recent', src: 'all' },
  watchlistFilter: 'all', watchlistLoaded: false, watchlistNote: '', watchlistError: '',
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
const PALETTES = [{"id":"slate","name":"Slate","light":{"bg":"#f4f4f6","surface":"#fdfdfd","sidebar":"#e8eaed","text":"#191b1f","muted":"#4f5564","accent":"#213ade","soft":"#e5e8fa","border":"#dddfe4"},"dark":{"bg":"#14161a","surface":"#1b1d22","sidebar":"#0f1013","text":"#eeeff2","muted":"#acb2be","accent":"#8c99ee","soft":"#34384f","border":"#2b2e36"}},{"id":"ember","name":"Ember","light":{"bg":"#f6f5f3","surface":"#fdfdfd","sidebar":"#eeebe8","text":"#201c18","muted":"#67594c","accent":"#cc3b0f","soft":"#f8e8e3","border":"#e5e0dc"},"dark":{"bg":"#1a1714","surface":"#231f1a","sidebar":"#13110e","text":"#f2f0ed","muted":"#c0b5aa","accent":"#f27954","soft":"#513327","border":"#383029"}},{"id":"midnight","name":"Midnight","light":{"bg":"#f2f4f8","surface":"#fdfdfe","sidebar":"#e4e8f1","text":"#141924","muted":"#3e4f74","accent":"#0973a5","soft":"#e2eef4","border":"#d7ddea"},"dark":{"bg":"#10141e","surface":"#151b28","sidebar":"#0c0f16","text":"#ebeef4","muted":"#9faccb","accent":"#47bef5","soft":"#203f55","border":"#222b3f"}},{"id":"sakura","name":"Sakura","light":{"bg":"#f7f3f4","surface":"#fefdfd","sidebar":"#eee7e9","text":"#21171a","muted":"#694954","accent":"#c11f5b","soft":"#f7e5eb","border":"#e6dbdf"},"dark":{"bg":"#1b1316","surface":"#24191d","sidebar":"#140e10","text":"#f2edef","muted":"#c2a8b1","accent":"#eb84aa","soft":"#50313c","border":"#39282e"}},{"id":"violet","name":"Violet","light":{"bg":"#f4f3f7","surface":"#fdfdfe","sidebar":"#eae7ef","text":"#1b1622","muted":"#56476b","accent":"#7f2fda","soft":"#efe6fa","border":"#dfdae7"},"dark":{"bg":"#16121c","surface":"#1e1825","sidebar":"#100d14","text":"#efedf3","muted":"#b3a6c4","accent":"#bf97ed","soft":"#413451","border":"#2f273a"}},{"id":"amber","name":"Amber","light":{"bg":"#f6f5f3","surface":"#fefdfd","sidebar":"#eeebe7","text":"#211d18","muted":"#685d4b","accent":"#a66107","soft":"#f4ece2","border":"#e5e2dc"},"dark":{"bg":"#1b1813","surface":"#23201a","sidebar":"#13110e","text":"#f2f0ed","muted":"#c1b8a9","accent":"#f6a131","soft":"#523c1f","border":"#383329"}},{"id":"ocean","name":"Ocean","light":{"bg":"#f3f6f7","surface":"#fdfdfe","sidebar":"#e7ecee","text":"#171f21","muted":"#496169","accent":"#09758b","soft":"#e2eef1","border":"#dbe3e6"},"dark":{"bg":"#13191b","surface":"#192124","sidebar":"#0e1214","text":"#edf1f2","muted":"#a8bcc2","accent":"#2cd1f2","soft":"#1d4851","border":"#283539"}},{"id":"mono","name":"Mono","light":{"bg":"#f5f5f5","surface":"#ffffff","sidebar":"#ebebeb","text":"#171717","muted":"#575757","accent":"#1a1a1a","soft":"#efefef","border":"#e0e0e0"},"dark":{"bg":"#171717","surface":"#1f1f1f","sidebar":"#111111","text":"#f0f0f0","muted":"#b5b5b5","accent":"#f5f5f5","soft":"#383838","border":"#303030"}}];
const DEFAULT_PALETTE = 'slate';
function applyTheme() {
  const t = S.st.theme || 'system';
  const dark = t === 'dark' || (t === 'system' && matchMedia('(prefers-color-scheme: dark)').matches);
  document.documentElement.dataset.theme = dark ? 'dark' : 'light';
  const pal = PALETTES.some(p => p.id === S.st.palette) ? S.st.palette : DEFAULT_PALETTE;
  document.documentElement.dataset.palette = pal;
}
function paletteGridHtml() {
  const mode = document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light';
  const cur = PALETTES.some(p => p.id === S.st.palette) ? S.st.palette : DEFAULT_PALETTE;
  return PALETTES.map(p => {
    const c = p[mode], on = p.id === cur;
    return `<button type="button" class="swatch" role="radio" tabindex="${on ? 0 : -1}" aria-checked="${on}" data-act="setpalette" data-id="${p.id}" aria-label="${esc(p.name)} color theme">
      <span class="sw-preview" style="--sw-bg:${c.bg};--sw-side:${c.sidebar};--sw-surface:${c.surface};--sw-line:${c.border};--sw-text:${c.muted};--sw-accent:${c.accent};--sw-soft:${c.soft}" aria-hidden="true"><i class="sw-side"><b></b><b class="on"></b><b></b></i><span class="sw-main"><i class="sw-title"></i><span class="sw-card"><i></i><i class="s"></i></span><em></em></span></span>
      <span class="sw-name">${esc(p.name)}${p.id === DEFAULT_PALETTE ? ' <small>Default</small>' : ''}</span></button>`;
  }).join('');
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
  if (screen === 'library') { leaveLibraryTitle(false); startLibraryVisit(); renderLibrary(); }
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
    : 'Title (e.g. Breaking Bad), or paste a link';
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
    S.idx.tm.animeRef = null;
    const tm = S.idx.tm;
    tm.phase = tm.catalogue === 'anime'
      ? ((tm.animeResults.tenrai.length + tm.animeResults.anilist.length) ? 'results' : 'idle')
      : (tm.results.length ? 'results' : 'idle');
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
    ? (S.wit.phase === 'searching' || S.wit.resolving != null)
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
      if (W.resolving != null) message = `Finding ${(W.results[W.resolving] || {}).title || 'the anime'} on WitAnime`;
      else if (W.phase === 'searching') message = `Searching ${W.mode === 'direct' ? 'WitAnime' : 'the anime database'} for ${W.query}`;
      else if (W.phase === 'results') message = `${W.results.length} results found for ${W.query}`;
      else if (W.phase === 'none') message = `No results found for ${W.query}`;
      else if (W.phase === 'failed') message = `Search failed: ${W.error}`;
    } else {
      if (helperBusy || tm.phase === 'searching') message = tm.catalogue === 'anime' ? 'Searching Tenrai and AniList…' : 'Searching TMDB…';
      else if (!tm.ref && tm.phase === 'results') message = tm.catalogue === 'anime'
        ? `${(tm.animeResults.tenrai || []).length + (tm.animeResults.anilist || []).length} anime catalogue matches found`
        : `${tm.results.length} title results found`;
      else if (tm.phase === 'none' || S.idx.phase === 'none') message = 'No matching titles found';
      else if (S.idx.phase === 'failed' || S.idx.error) message = `Search failed: ${S.idx.error}`;
    }
    status.textContent = message;
  }
}

// ---------------------------------------------------------------------------------------- poster caching
const imgCache = new Map();
function posterKind(url) {
  try {
    const host = new URL(String(url || '')).hostname.toLowerCase();
    if (host === 'image.tmdb.org') return 'tmdb';
    if (host === 'witanime.site' || host.endsWith('.witanime.site')) return 'wit';
    return 'direct';
  } catch (_) { return 'direct'; }
}
async function loadPosters() {
  const imgs = $$('img[data-remote]'); let i = 0;
  const worker = async () => {
    while (i < imgs.length) {
      const img = imgs[i++], url = img.dataset.remote; img.removeAttribute('data-remote');
      if (!imgCache.has(url)) {
        if (img.dataset.kind === 'direct') imgCache.set(url, url);
        else {
          const r = await call(img.dataset.kind === 'tmdb' ? 'tmdb_image' : 'wit_image', url);
          imgCache.set(url, r.ok ? r.data : url);
        }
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
const WIT_SLOW_MS = 8000;
function clearWitSlowTimer() { const W = S.wit; if (W.slowTimer) { clearTimeout(W.slowTimer); W.slowTimer = null; } W.slow = false; }
function startWitSlowTimer(tok) {
  const W = S.wit; if (W.slowTimer) clearTimeout(W.slowTimer); W.slow = false;
  W.slowTimer = setTimeout(() => { if (tok === W.tok && (W.phase === 'searching' || W.resolving != null)) { W.slow = true; renderMainResults(); } }, WIT_SLOW_MS);
}
const recentSearches = () => (Array.isArray(S.st.wit_recent_searches) ? S.st.wit_recent_searches : []).filter(x => typeof x === 'string' && x.trim()).slice(0, 8);
function rememberSearch(q) {
  const list = [q, ...recentSearches().filter(x => x.toLowerCase() !== q.toLowerCase())].slice(0, 8);
  set({ wit_recent_searches: list });
}
function witMetaCardHtml(c, i) {
  const W = S.wit, busy = W.resolving === i, sub = c.romaji && c.romaji !== c.title ? c.romaji : '';
  return `<button class="acard${busy ? ' busy' : ''}" data-act="witmeta" data-i="${i}" aria-label="Select ${esc(c.title)}${c.year ? `, ${esc(c.year)}` : ''}" ${W.resolving != null ? 'disabled' : ''} title="${esc(c.title)}">
    <span class="poster"><span class="ph">${icon('film', 'xl')}</span>${c.poster ? `<img data-remote="${esc(c.poster)}" data-kind="${posterKind(c.poster)}" alt="">` : ''}${c.type ? `<span class="badge">${esc(c.type)}</span>` : ''}${busy ? '<span class="wait"><span class="spinner lg"></span></span>' : ''}</span>
    <span class="ttl">${esc(c.title)}</span>
    ${sub ? `<span class="orig" dir="auto">${esc(sub)}</span>` : ''}
    <span class="meta">${c.year ? `<span>${esc(c.year)}</span>` : ''}${c.episodes ? `<span>${esc(plural(c.episodes, 'episode'))}</span>` : ''}${c.rating ? `<span class="rate">${icon('star', 'sm')}${Number(c.rating).toFixed(1)}<small>/10</small></span>` : ''}</span></button>`;
}
function witChoiceHtml(ch) {
  const title = (ch.meta && ch.meta.title) || '', cands = ch.candidates || [];
  return `<section class="panel wit-choice" aria-labelledby="witChoiceH">
    <h3 id="witChoiceH">${ch.status === 'not_found' ? `We couldn’t find “${esc(title)}” on WitAnime` : `Which WitAnime page is “${esc(title)}”?`}</h3>
    <p class="muted small">${esc(ch.message || '')}</p>
    ${cands.length ? `<ul class="cand-list">${cands.map((c, i) => `<li><button class="btn cand" type="button" data-act="witchoose" data-i="${i}" aria-label="Use ${esc(c.title || c.slug)}${c.year ? `, ${esc(c.year)}` : ''}">
      <span class="cand-title" dir="auto">${esc(c.title || c.slug)}</span>
      <span class="muted small">${[c.type, c.year, `${Math.round((Number(c.score) || 0) * 100)}% match`].filter(Boolean).map(esc).join(' · ')}</span></button></li>`).join('')}</ul>` : ''}
    <div class="cand-actions"><button class="btn" type="button" data-act="witchoicecancel">Back to Results</button><button class="btn" type="button" data-act="witdirect">Search WitAnime for “${esc(title)}”</button></div>
  </section>`;
}
function renderWitResults(box) {
  const W = S.wit, busy = W.phase === 'searching';
  if (W.error && W.phase !== 'failed') setMainFb(W.error, 'warn');
  if (W.choice) { box.innerHTML = witChoiceHtml(W.choice); return; }
  const cancelBtn = `<button class="btn sm" type="button" data-act="witcancel">Cancel</button>`;
  if (busy) {
    box.innerHTML = `<div class="panel loading" role="status"><span class="spinner lg"></span><div style="flex:1;min-width:0"><div style="font-weight:600">Searching${W.mode === 'direct' ? ' WitAnime' : ''}…</div><div class="muted small">Looking for “${esc(W.query)}”.${W.slow ? ' This is taking longer than usual; you can cancel and try again.' : ''}</div></div>${cancelBtn}</div>`;
    return;
  }
  if (W.phase === 'results') {
    const meta = W.mode === 'meta';
    const staleNote = W.stale ? `<div class="banner warn" style="margin:0 0 10px"><div class="b-txt"><div class="b-body">These are cached results. The site could not be reached right now.</div></div></div>` : '';
    const notes = [W.fallbackNote, meta && W.failover ? 'The main anime database did not answer, so these results come from AniList.' : '',
      meta && W.relaxedFrom ? `Nothing matched “${W.relaxedFrom}” exactly; showing close matches.` : ''].filter(Boolean)
      .map(t => `<div class="muted small" style="margin:0 2px 6px">${esc(t)}</div>`).join('');
    const resolving = W.resolving != null ? `<div class="panel loading" role="status" style="margin-bottom:10px"><span class="spinner"></span><div style="flex:1;min-width:0"><div style="font-weight:600">Finding it on WitAnime…</div><div class="muted small">${esc((W.results[W.resolving] || {}).title || '')}${W.slow ? '. This is taking longer than usual.' : ''}</div></div>${cancelBtn}</div>` : '';
    box.innerHTML = `${staleNote}${resolving}${notes}<div class="muted small" style="margin:0 2px 10px">${plural(W.results.length, 'result')} for “${esc(W.query)}”. ${meta ? 'Choose one and we’ll find its page on WitAnime.' : 'Click one to choose it.'}${meta ? ` <button class="btn ghost sm" type="button" data-act="witdirectsearch">Search WitAnime Directly</button>` : ''}</div><div class="acards">${W.results.map(meta ? witMetaCardHtml : witCardHtml).join('')}</div>`;
    loadPosters(); return;
  }
  if (W.phase === 'none') {
    box.innerHTML = `<div class="panel empty"><div class="ico">${icon('search', 'lg')}</div><h3>Nothing found for “${esc(W.query)}”</h3><p>${W.mode === 'meta' ? 'Check the spelling, or search WitAnime directly, which knows its own titles.' : 'Try fewer words or another spelling.'}</p>${W.mode === 'meta' ? `<div style="margin-top:14px"><button class="btn" type="button" data-act="witdirectsearch">Search WitAnime Directly</button></div>` : ''}</div>`; return;
  }
  if (W.phase === 'failed') {
    box.innerHTML = `<div class="panel empty"><div class="ico">${icon('alert', 'lg')}</div><h3>The search did not work</h3><p>${esc(W.error)}</p><div style="margin-top:14px;display:flex;gap:8px;justify-content:center;flex-wrap:wrap"><button class="btn" data-act="witretry">${icon('rotate', 'sm')}Try Again</button>${W.mode === 'meta' ? `<button class="btn" type="button" data-act="witdirectsearch">Search WitAnime Directly</button>` : ''}</div></div>`; return;
  }
  const recent = recentSearches();
  box.innerHTML = recent.length ? `<section class="recent-searches" aria-label="Recent searches"><div class="muted small">Recent searches</div><div class="recent-row">${recent.map((q, i) => `<button class="recent-chip" type="button" data-act="witrecent" data-i="${i}">${esc(q)}</button>`).join('')}<button class="btn ghost sm" type="button" data-act="witclearrecent">Clear Recent Searches</button></div></section>` : '';
}
async function witOpenAnime(a, ref) {
  const W = S.wit;
  if (!a.poster && ref && ref.poster) a.poster = ref.poster;
  if (ref && (ref.provider_id || ref.mal_id || ref.anilist_id)) {
    // provenance only: ids stay with the provider that issued them
    a.metaRef = { provider: ref.provider || '', provider_id: String(ref.provider_id || ''), mal_id: ref.mal_id || 0, anilist_id: ref.anilist_id || 0 };
  }
  W.anime = a; W.choice = null; W.resolving = null; W.opening = null;
  W.eps = (a.episodes && a.episodes.length) ? [...a.episodes] : Array.from({ length: a.count || (a.last - a.first + 1) }, (_, idx) => (a.first || 1) + idx);
  W.sel = new Set(); W.selTouched = false;
  W.spec = ''; W.specNote = null;
  setWitUrl(a.watch_url);
  await onShowSelected('wit');
  toast(`${a.title}: ${plural(a.count, 'episode')} found.`, 'ok', 3200);
}
async function witSearch(forced, opts = {}) {
  const W = S.wit, q = typeof forced === 'string' ? forced.trim() : ($('#mainQuery').value || '').trim();
  if (!q) { W.error = 'Type an anime name or paste a link to search.'; W.phase = W.results.length ? 'results' : 'idle'; renderMainResults(); $('#mainQuery').focus(); return; }
  const live = !!opts.live;
  if (!live) setMainFb('');
  const parsedUrl = parseWitUrl(q);
  if (parsedUrl) {
    if (live) return;
    if (parsedUrl.type === 'unknown_url') {
      W.phase = 'failed';
      W.error = 'That does not look like a WitAnime link. Please paste a valid WitAnime anime or episode link, or type a title to search.';
      renderMainResults(); return;
    }
    const tok = ++W.tok; clearWitSlowTimer();
    Object.assign(W, { phase: 'searching', mode: 'direct', query: q, error: '', results: [], total: null, anime: null, opening: parsedUrl.slug, choice: null, resolving: null });
    set({ wit_query: q }); renderMainResults(); startWitSlowTimer(tok);
    const r = await callTimeout('wit_open', 45000, parsedUrl.kind, parsedUrl.slug);
    if (tok !== W.tok) return;
    clearWitSlowTimer();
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
    } else if (parsedUrl.type === 'watch' && parsedUrl.slug && r.code !== 'client_timeout') {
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
  // As-you-type search: never replaces what is on screen with a spinner and never reports an error.
  if (live && (W.phase === 'searching' || W.resolving != null || W.choice || hasActiveShow())) return;
  let direct = !!opts.direct;
  const tok = ++W.tok; clearWitSlowTimer();
  if (!live) {
    Object.assign(W, { phase: 'searching', mode: direct ? 'direct' : 'meta', query: q, error: '', results: [], total: null, anime: null,
      opening: null, choice: null, resolving: null, failover: false, relaxedFrom: '', fallbackNote: '', stale: false });
    set({ wit_query: q }); renderMainResults(); startWitSlowTimer(tok);
  }
  if (!direct) {
    const r = await callTimeout('wit_find', 25000, q, live);
    if (tok !== W.tok) return;
    if (r.ok) {
      clearWitSlowTimer();
      Object.assign(W, { mode: 'meta', query: q, results: r.results || [], provider: r.provider || '', failover: !!r.failover,
        relaxedFrom: r.relaxed_from || '', fallbackNote: '', stale: false, error: '', total: null });
      W.phase = W.results.length ? 'results' : 'none';
      if (W.results.length && !live) rememberSearch(q);
      renderMainResults(); return;
    }
    if (live) return;                              // quietly keep what is on screen
    // The anime database did not answer: WitAnime's own search keeps the user moving.
    direct = true;
    Object.assign(W, { mode: 'direct', fallbackNote: 'The anime database did not answer, so this is WitAnime’s own search.' });
    renderMainResults();
  }
  const r = await callTimeout('wit_search', 40000, q);
  if (tok !== W.tok) return;
  clearWitSlowTimer();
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
    if (W.results.length) rememberSearch(q);
  }
  renderMainResults();
}
const debouncedWitLive = debounce(() => {
  const q = ($('#mainQuery').value || '').trim();
  if (S.source !== 'wit' || q.length < 3 || parseWitUrl(q) || /^https?:/i.test(q)) return;
  if (q === S.wit.query && S.wit.phase !== 'failed') return;
  witSearch(q, { live: true });
}, 700);
async function witPick(i) {
  const W = S.wit, c = W.results[i]; if (!c || W.opening) return;
  const tok = ++W.tok; W.opening = c.slug; W.error = ''; renderMainResults(); startWitSlowTimer(tok);
  const r = await callTimeout('wit_open', 45000, c.kind, c.slug);
  if (tok !== W.tok) return;
  clearWitSlowTimer();
  W.opening = null;
  if (!r.ok) { W.error = r.error || 'Could not open this anime.'; renderMainResults(); toast(W.error, 'err', 6500); return; }
  await witOpenAnime(r.anime, c);
}
// A metadata result was chosen: find its exact WitAnime page (cache, search variants, slug probes, browse filters).
async function witPickMeta(i) {
  const W = S.wit, meta = W.results[i]; if (!meta || W.resolving != null) return;
  const tok = ++W.tok; W.resolving = i; W.error = ''; W.choice = null; renderMainResults(); startWitSlowTimer(tok);
  const r = await callTimeout('wit_resolve', 75000, meta);
  if (tok !== W.tok) return;
  clearWitSlowTimer();
  W.resolving = null;
  if (r && r.ok && r.status === 'resolved' && r.anime) { await witOpenAnime(r.anime, meta); return; }
  if (r && r.ok && (r.status === 'ambiguous' || r.status === 'not_found')) {
    W.choice = { meta, status: r.status, message: r.message || '', candidates: r.candidates || [] };
    renderMainResults();
    const first = $('#mainResults .cand') || $('#mainResults [data-act="witchoicecancel"]'); if (first) first.focus();
    return;
  }
  W.error = (r && r.error) || 'Could not find this anime on WitAnime.';
  renderMainResults(); toast(W.error, 'err', 6500);
}
// A recommendation takes exactly the same road as a search result: through the resolver, with its provider id.
function witResolveRecommendation(m) {
  const W = S.wit, fromAnilist = /anilist/i.test(String(m.source || '')) && !/tenrai|myanimelist/i.test(String(m.source || ''));
  const meta = { provider: fromAnilist ? 'anilist' : 'tenrai', provider_id: String(fromAnilist ? (m.anilist_id || '') : (m.mal_id || '')),
    mal_id: m.mal_id || 0, anilist_id: m.anilist_id || 0, title: m.title, titles: [m.title], year: m.year || 0, poster: m.poster || '', rating: m.rating || null };
  clearActiveShow(false);
  const q = $('#mainQuery'); if (q) q.value = m.title;
  clearWitSlowTimer();
  Object.assign(W, { phase: 'results', mode: 'meta', query: m.title, results: [meta], error: '', choice: null, resolving: null, failover: false, relaxedFrom: '', fallbackNote: '' });
  return witPickMeta(0);
}

// ---------------------------------------------------------------------------------------- 111477: search
const CATS = [['auto', 'All categories'], ['anime', 'Anime'], ['tvs', 'TV series'], ['kdrama', 'Korean drama'], ['asiandrama', 'Asian drama'], ['movies', 'Movies'], ['misc', 'Other']];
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
function animeCardHtml(c, provider, i) {
  const meta = [c.year ? String(c.year) : '', c.episodes ? `${c.episodes} eps` : '', c.rating ? `★ ${c.rating}` : '']
    .filter(Boolean).join(' · ');
  return `<button type="button" class="acard" data-act="animecard" data-provider="${provider}" data-i="${i}" aria-label="Select ${esc(c.title)} from ${esc(c.source)}" title="${esc(c.title)}">
    <span class="poster"><span class="ph">${icon('tv', 'xl')}</span>${c.poster ? `<img data-remote="${esc(c.poster)}" data-kind="direct" alt="">` : ''}<span class="badge">${esc(c.source)}</span></span>
    <span class="ttl">${esc(c.title)}</span>${c.original_title && c.original_title !== c.title ? `<span class="orig" dir="auto">${esc(c.original_title)}</span>` : ''}
    <span class="meta">${esc(meta || 'Anime')}</span>
  </button>`;
}
function animeSelectedHtml(c) {
  if (!c) return '';
  const meta = [c.source, c.year || '', c.episodes ? `${c.episodes} episodes` : ''].filter(Boolean).join(' · ');
  return `<div class="panel wit-sel" style="margin-bottom:12px">
    <div class="poster sm">${icon('tv', 'xl')}${c.poster ? `<img data-remote="${esc(c.poster)}" data-kind="direct" alt="">` : ''}</div>
    <div class="info"><div class="top"><div style="min-width:0"><div class="name">${esc(c.title)}</div>${c.original_title ? `<div class="muted small" dir="auto">${esc(c.original_title)}</div>` : ''}</div>
      <button class="btn ghost sm" data-act="animechange">Change title</button></div><div class="muted small">${esc(meta)}</div></div>
  </div>`;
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
  if (I.phase === 'finding' && !busy) {
    box.innerHTML = `<div class="panel loading"><span class="spinner lg"></span><div><div style="font-weight:600">Searching 111477…</div><div class="muted small">Checking for “${esc(tm.q)}”</div></div></div>`; return;
  }
  if (busy) {
    const msg = h.robot_check ? 'A robot check needs you. Solve it in the browser window.' : (h.message || 'Working...');
    const title = h.kind === 'match' ? 'Looking for it on 111477...' : h.kind === 'find' ? 'Searching the site...' : 'Reading the list of episodes...';
    box.innerHTML = `<div class="panel loading"><span class="spinner lg"></span><div style="flex:1;min-width:0"><div style="font-weight:600">${title}</div><div class="muted small" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${h.robot_check ? icon('shield', 'sm') + ' ' : ''}${esc(msg)}</div></div><button class="btn sm" data-act="idxcancel">Cancel</button></div>`;
    return;
  }
  if (tm.phase === 'searching') {
    const providerText = tm.catalogue === 'anime' ? 'Searching Tenrai and AniList…' : 'Searching TMDB…';
    box.innerHTML = `<div class="panel loading"><span class="spinner lg"></span><div><div style="font-weight:600">${providerText}</div><div class="muted small">Looking for “${esc(tm.q)}”</div></div></div>`; return;
  }
  if (!tm.ref && !tm.animeRef && tm.phase === 'results' && tm.catalogue === 'anime') {
    const tenrai = tm.animeResults.tenrai || [], anilist = tm.animeResults.anilist || [];
    const errors = (tm.animeResults.errors || []).map(esc).join(' · ');
    box.innerHTML = `<div class="muted small" style="margin:0 2px 12px">Choose the correct anime match for “${esc(tm.q)}”. The two catalogues are shown separately.</div>
      <section class="anime-catalogue"><h3>Tenrai / MyAnimeList <span class="muted small">${tenrai.length}</span></h3>${tenrai.length ? `<div class="acards tmdb">${tenrai.map((c, i) => animeCardHtml(c, 'tenrai', i)).join('')}</div>` : '<p class="muted small">No matches from Tenrai.</p>'}</section>
      <section class="anime-catalogue"><h3>AniList <span class="muted small">${anilist.length}</span></h3>${anilist.length ? `<div class="acards tmdb">${anilist.map((c, i) => animeCardHtml(c, 'anilist', i)).join('')}</div>` : '<p class="muted small">No matches from AniList.</p>'}</section>
      ${errors ? `<p class="muted small" role="status">Some catalogue results could not load: ${errors}</p>` : ''}
      <div class="help" style="margin-top:12px">Not what you are looking for? <button class="linkbtn" data-act="idxclassic">Search 111477 folder names directly</button></div>`;
    loadPosters(); return;
  }
  if (!tm.ref && !tm.animeRef && tm.phase === 'results') {
    box.innerHTML = `<div class="muted small" style="margin:0 2px 10px">${plural(tm.results.length, 'result')} for “${esc(tm.q)}”. Click the right one.</div><div class="acards tmdb">${tm.results.map(tmdbCardHtml).join('')}</div>
      <div class="help" style="margin-top:12px">Not what you are looking for? <button class="linkbtn" data-act="idxclassic">Search folder names for “${esc(tm.q)}” instead</button></div>`;
    loadPosters(); return;
  }
  if (!tm.ref && !tm.animeRef && tm.phase === 'none') {
    box.innerHTML = `<div class="panel empty"><div class="ico">${icon('search', 'lg')}</div><h3>No ${tm.catalogue === 'anime' ? 'anime title' : 'show or movie'} found for “${esc(tm.q)}”</h3><p>Try fewer words or another spelling.</p><div style="margin-top:14px"><button class="btn" data-act="idxclassic">Search folder names</button></div></div>`; return;
  }
  if (!tm.ref && !tm.animeRef && tm.phase === 'failed') {
    const retryAction = tm.catalogue === 'anime' ? 'animeretry' : 'tmdbretry';
    const providerName = tm.catalogue === 'anime' ? 'anime catalogue' : 'TMDB';
    box.innerHTML = `<div class="panel empty"><div class="ico">${icon('alert', 'lg')}</div><h3>The ${providerName} search did not work</h3><p>${esc(tm.error)}</p><div style="margin-top:14px"><button class="btn" data-act="${retryAction}">${icon('rotate', 'sm')}Try again</button></div></div>`; return;
  }
  if (I.phase === 'choose' && I.cands.length) {
    const head = tm.ref ? tmdbSelectedHtml(tm.ref) : tm.animeRef ? animeSelectedHtml(tm.animeRef) : '';
    const skipped = tm.skipped && tm.skipped.length ? `<div class="muted small" style="margin:4px 2px 8px">Skipped: ${esc(tm.skipped.join(' · '))}</div>` : '';
    box.innerHTML = `${head}${skipped}<div class="muted small" style="margin:0 2px 8px">${plural(I.cands.length, 'match', 'matches')} found. Pick the right one:</div>
      <div class="panel results" id="candidateRadioGroup" role="radiogroup" aria-label="Matching show folders">${I.cands.map((c, i) => matchRowHtml(c, i, I)).join('')}</div>
      <div style="margin-top:12px"><button class="btn primary" data-act="canduse" ${I.cand === null ? 'disabled' : ''}>Use this show</button></div>`;
    if (head) loadPosters();
    return;
  }
  if (I.phase === 'none') {
    const head = tm.ref ? tmdbSelectedHtml(tm.ref) : tm.animeRef ? animeSelectedHtml(tm.animeRef) : '';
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
  if (String(S.st.idx_category || 'auto').toLowerCase() === 'anime') return animeSearch(q);
  return tmdbSearch(q);
}
async function startFind(forced, selectedAnime = null) {
  const q = typeof forced === 'string' ? forced.trim() : ($('#mainQuery').value || '').trim();
  if (!q) return;
  const I = S.idx;
  I.tm.q = q;
  I.tm.animeRef = selectedAnime || null;
  if (selectedAnime) { I.tm.catalogue = 'anime'; I.tm.ref = null; }
  else if (!I.tm.ref) I.tm.catalogue = 'tmdb';
  resetIdxChoice();
  I.error = ''; I.phase = 'finding';
  set({ idx_query: q }); renderMainResults();
  const r = await call('idx_find', q, S.st.idx_category || 'auto', S.st.browser || 'auto', !!S.st.show_browser);
  if (!r.ok) {
    I.phase = 'idle'; I.error = r.error || 'Could not start the search.';
    if (selectedAnime) { I.tm.animeRef = null; I.tm.phase = 'results'; }
    renderMainResults(); toast(I.error, 'err');
  }
  else { S.helper = { ...(S.helper || {}), running: true, kind: q.toLowerCase().startsWith('http') ? 'list' : 'find', message: 'Starting...' }; renderMainResults(); }
}
async function tmdbSearch(q) {
  const I = S.idx, tm = I.tm, tok = ++tm.tok;
  if (S.helper && S.helper.running && S.helper.kind === 'match') await call('idx_cancel');
  resetIdxChoice();
  Object.assign(tm, { phase: 'searching', catalogue: 'tmdb', q, ref: null, animeRef: null, results: [], animeResults: { tenrai: [], anilist: [], errors: [] }, error: '', skipped: [], problem: '' });
  set({ idx_query: q }); renderMainResults();
  const r = await call('tmdb_search', q);
  if (tok !== tm.tok) return;
  if (!r.ok) { tm.phase = 'failed'; tm.error = r.error || 'Could not reach TMDB.'; }
  else { tm.results = r.results || []; tm.phase = tm.results.length ? 'results' : 'none'; }
  renderMainResults();
}
async function animeSearch(q) {
  const I = S.idx, tm = I.tm, tok = ++tm.tok;
  if (S.helper && S.helper.running && S.helper.kind === 'match') await call('idx_cancel');
  resetIdxChoice();
  Object.assign(tm, { phase: 'searching', catalogue: 'anime', q, ref: null, animeRef: null, results: [], animeResults: { tenrai: [], anilist: [], errors: [] }, error: '', skipped: [], problem: '' });
  set({ idx_query: q, idx_category: 'anime' }); renderMainResults();
  const r = await call('anime_search', q);
  if (tok !== tm.tok) return;
  if (!r || !r.ok) { tm.phase = 'failed'; tm.error = r && r.error || 'Could not reach the anime catalogues.'; }
  else {
    tm.animeResults = { tenrai: r.tenrai || [], anilist: r.anilist || [], errors: r.errors || [] };
    const count = tm.animeResults.tenrai.length + tm.animeResults.anilist.length;
    tm.phase = count ? 'results' : (tm.animeResults.errors.length ? 'failed' : 'none');
    tm.error = tm.animeResults.errors.join(' · ');
  }
  renderMainResults();
}
async function animePick(provider, i) {
  const matches = provider === 'tenrai' ? S.idx.tm.animeResults.tenrai : S.idx.tm.animeResults.anilist;
  const card = matches && matches[i]; if (!card || !card.title) return;
  const input = $('#mainQuery'); if (input) input.value = card.title;
  return startFind(card.title, card);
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
  const libraryIntent = S.libraryDownloadIntent;
  if (res.cancelled) {
    if (libraryIntent && libraryIntent.source === 'idx' &&
        (libraryIntent.helperId == null || libraryIntent.helperId === hid)) {
      S.libraryDownloadIntent = null; S.libraryDownloadPending = false;
      toast('The Library download request was cancelled. Nothing was queued.', 'warn');
    }
    I.phase = 'idle'; renderMainResults(); return;
  }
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
    if (libraryIntent && libraryIntent.source === 'idx' &&
        (libraryIntent.helperId == null || libraryIntent.helperId === hid)) {
      if (res.error) {
        S.libraryDownloadIntent = null; S.libraryDownloadPending = false;
        I.phase = 'idle'; I.error = 'Could not read the saved 111477 source. ' + res.error;
        renderMainResults(); toast(I.error, 'err', 6500); return;
      }
      await completeLibraryIndexDownload(libraryIntent, res);
      return;
    }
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
  return r;
}

async function completeLibraryIndexDownload(intent, showData) {
  const I = S.idx;
  try {
    const versionsResult = await call('idx_versions', 'all', S.st.browser || 'auto', !!S.st.show_browser);
    if (!versionsResult || versionsResult.ok !== true) {
      throw new Error((versionsResult && versionsResult.error) || 'Could not list the available 111477 versions.');
    }
    const wanted = [...new Set((intent.keys || []).map(String))];
    if (!wanted.length) throw new Error('No selected episodes were passed from the Library.');
    const candidates = [];
    const availableAnywhere = new Set();
    for (const version of versionsResult.versions || []) {
      const episodeResult = await call('idx_episodes', version.id);
      if (!episodeResult || episodeResult.ok !== true) continue;
      const eps = episodeResult.episodes || [];
      const available = new Set(eps.filter(ep => ep.available !== false).map(ep => String(ep.key)));
      available.forEach(key => availableAnywhere.add(key));
      if (wanted.every(key => available.has(key))) candidates.push({ version, episodes: eps, absolute: !!episodeResult.absolute });
    }
    // Prefer one consistent release when it contains the full selection. The
    // combined version is used only when no single release covers all selected keys.
    const chosen = candidates.find(candidate => !candidate.version.combined) || candidates[0];
    if (!chosen) {
      const missing = wanted.filter(key => !availableAnywhere.has(key));
      const labels = missing.length ? missing.map(key => {
        const [season, episode] = key.split(':');
        return `S${String(season || '1').padStart(2, '0')}E${String(episode).padStart(2, '0')}`;
      }).join(', ') : 'the selected episodes in one compatible release';
      throw new Error(`The saved 111477 folder cannot provide ${labels}. No download was queued.`);
    }

    Object.assign(I, {
      show: showData, movie: !!showData.movie_mode, phase: 'ready', error: '', scope: 'all',
      versions: versionsResult.versions || [], vid: chosen.version.id, eps: chosen.episodes,
      absolute: !!versionsResult.absolute, total: Number(versionsResult.total_episodes) || chosen.episodes.length,
      sel: new Set(wanted), selTouched: true, last: null,
    });
    S.source = 'idx';
    I.tm.ref = { title: intent.title || showData.show, poster: intent.poster || '', year: intent.year || 0,
      rating: intent.rating || '', overview: '' };
    I.tm.q = intent.title || showData.show;
    const query = $('#mainQuery');
    if (query) query.value = intent.title || showData.show || '';
    set({ source: 'idx', idx_query: intent.title || showData.show || '' });
    await onShowSelected('idx');
    renderAll();

    const options = {
      version_id: chosen.version.id, keys: wanted, dir: S.st.dir_idx,
      naming: namingValue(), layout: S.st.idx_layout || 'flat',
      links_only: !!S.st.idx_links_only, detailed: !!S.st.idx_detailed,
      browser: S.st.browser || 'auto', show_browser: !!S.st.show_browser,
      sub_langs: [...(S.idx.subLangs || [])], poster_url: intent.poster || '',
      library_dedupe_key: intent.dedupeKey,
    };
    const queued = await call('queue_add_idx', options);
    if (!queued || queued.ok !== true) throw new Error((queued && queued.error) || 'The selected episodes could not be added to the download queue.');

    S.libraryDownloadIntent = null; S.libraryDownloadPending = false;
    S.libraryEpisodeSelection.clear();
    const queue = await call('queue_list');
    if (queue && queue.ok) S.queue = queue.items || [];
    toast(queued.created === false
      ? 'These exact episodes are already in the download queue.'
      : `Queued ${plural(wanted.length, 'selected episode')} from ${intent.title || showData.show}.`, 'ok', 4500);
    await pollNow();
    go('downloads');
  } catch (error) {
    S.libraryDownloadIntent = null; S.libraryDownloadPending = false;
    I.phase = 'idle'; I.error = String(error && error.message || error);
    renderMainResults();
    toast(I.error, 'err', 7000);
    if (S.screen === 'library') libRenderTitleList();
  }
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
    const matched = W.related.matched_title || W.anime.title;
    box.innerHTML = `<section class="panel related-panel"><div class="related-head"><div><div class="related-kicker">${icon('sparkles','sm')} ANIME DATABASE PICKS</div><h3>You may also like</h3><p class="muted small">Recommendations for ${esc(matched)}, combining Tenrai / MyAnimeList community suggestions and AniList recommendations. Choose one to search on WitAnime.</p></div><div class="related-arrows"><button class="btn icon sm" data-act="recscroll" data-track="witRecTrack" data-dir="-1" aria-label="Scroll recommendations left" title="Scroll left">${icon('chevron-left','sm')}</button><button class="btn icon sm" data-act="recscroll" data-track="witRecTrack" data-dir="1" aria-label="Scroll recommendations right" title="Scroll right">${icon('chevron-right','sm')}</button></div></div><div class="recommendation-track" id="witRecTrack" role="region" aria-label="Anime recommendations">${items.slice(0,8).map((m,i)=>`<article class="recommendation-card"><button class="recommendation-poster" data-act="witrecommendopen" data-i="${i}" aria-label="Search WitAnime for ${esc(m.title)}"><span class="poster-ph">${icon('tv','lg')}</span>${m.poster?`<img data-remote="${esc(m.poster)}" data-kind="${posterKind(m.poster)}" alt="Poster for ${esc(m.title)}">`:''}</button><b title="${esc(m.title)}">${esc(m.title)}</b><div class="meta">${m.year?`<span class="meta-year">${icon('calendar','sm')}${m.year}</span>`:''}${m.rating?`<span class="meta-rating">${icon('star','sm')}${Number(m.rating).toFixed(1)}/10</span>`:''}${m.votes?`<span class="meta-year">${Number(m.votes)} votes</span>`:''}</div><span class="muted small">${esc(m.source || 'Anime database')}</span><button class="btn ghost sm" data-act="witrecommendopen" data-i="${i}">Search on WitAnime</button></article>`).join('')}</div></section>`;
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
    const aliases = [anime.alt_title, anime.title_english].filter(Boolean);
    const response = await call('anime_recommendations', title, aliases);
    if (token !== W.relatedToken || S.wit.anime !== anime) return;
    const metadata = response && response.metadata || {};
    if (metadata.poster_url) anime.poster = metadata.poster_url;
    if (metadata.rating != null) anime.catalogueRating = Number(metadata.rating);
    if (metadata.year) anime.catalogueYear = Number(metadata.year);
    if (metadata.source) anime.catalogueRatingSource = metadata.source;
    if (metadata.mal_id) anime.mal_id = Number(metadata.mal_id);
    if (metadata.anilist_id) anime.anilist_id = Number(metadata.anilist_id);
    if (metadata.poster_url || metadata.rating != null || metadata.year) renderSelectedShow();
    W.related = response && response.ok && (response.items || []).length ? response : null;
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
          ${a && (a.catalogueYear || (a.info && a.info.year)) ? `<span class="pill meta-year">${icon('calendar','sm')}${esc(a.catalogueYear || a.info.year)}</span>` : ''}${a && a.catalogueRating != null ? `<span class="pill meta-rating" title="${esc(a.catalogueRatingSource || 'Anime database')} rating">${icon('star', 'sm')}${Number(a.catalogueRating).toFixed(1)}/10</span>` : (a && a.rating ? `<span class="pill meta-rating">${icon('star', 'sm')}${esc(a.rating)}</span>` : '')}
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
// ---- Queue: state machine labels, progress, and the portal "More Actions" menu ---------------------------------------
// pending -> running -> completed | failed;  running/pending <-> paused;  any unfinished -> cancelled;
// failed | cancelled | stopped -> retry. 'stopped' only means "interrupted by a restart" (resume it).
const QUEUE_STATUS = {
  pending: { label: 'Queued', cls: '' }, running: { label: 'Downloading', cls: 'accent' }, paused: { label: 'Paused', cls: 'warn' },
  stopped: { label: 'Interrupted', cls: 'warn' }, needs_attention: { label: 'Needs attention', cls: 'warn' },
  failed: { label: 'Failed', cls: 'err' }, cancelled: { label: 'Cancelled', cls: '' }, completed: { label: 'Completed', cls: 'ok' },
};
const QUEUE_UNFINISHED = ['pending', 'running', 'paused', 'stopped', 'needs_attention'];
function fmtDuration(sec) {
  sec = Math.max(0, Math.round(sec));
  if (sec < 60) return 'under a minute';
  if (sec < 3600) return `${Math.round(sec / 60)} min`;
  const h = Math.floor(sec / 3600), m = Math.round((sec % 3600) / 60);
  return m ? `${h} h ${m} min` : `${h} h`;
}
// The backend stores a progress SNAPSHOT (counts, percent of the current file, speed, start time); older rows hold a number.
function queueProgress(item) {
  const p = item.progress && typeof item.progress === 'object' ? item.progress : null;
  const c = (p && p.counts) || {}, total = Number(c.total) || 0, finished = (Number(c.completed) || 0) + (Number(c.skipped) || 0);
  if (item.status === 'completed') return { pct: 100, text: total ? `${plural(total, 'episode')} downloaded` : 'Finished', eta: '' };
  const cur = p && item.status === 'running' ? Math.max(0, Math.min(100, Number(p.percent) || 0)) / 100 : 0;
  const frac = p ? (total ? Math.min(1, (finished + cur) / total) : cur) : Math.max(0, Math.min(1, (Number(item.progress) || 0) / 100));
  const parts = [];
  if (total) parts.push(`${finished} of ${plural(total, 'episode')}`);
  if (item.status === 'running' && p && Number(p.speed) > 0) parts.push(`${Number(p.speed).toFixed(1)} MB/s`);
  let eta = '';
  if (item.status === 'running' && p && Number(p.started) > 0 && frac > 0.03 && frac < 1) {
    eta = `about ${fmtDuration(((Date.now() / 1000 - Number(p.started)) * (1 - frac)) / frac)} left`;
    parts.push(eta);
  }
  return { pct: Math.round(frac * 100), text: parts.join(' · '), eta };
}
function queueRowActions(item) {
  const id = item.id, st = item.status, t = esc(item.title);
  const btn = (act, label, extra = '') => `<button class="btn ghost sm ${extra}" type="button" data-act="${act}" data-id="${id}" aria-label="${label} ${t}">${label}</button>`;
  const out = [];
  if (st === 'running' || st === 'pending') out.push(btn('qpause', 'Pause'));
  if (st === 'paused' || st === 'stopped') out.push(btn('qresume', 'Resume'));
  if (st === 'failed' || st === 'cancelled' || st === 'needs_attention') out.push(btn('qretry', 'Retry'));
  if (QUEUE_UNFINISHED.includes(st)) out.push(btn('qcancel', 'Cancel', 'danger'));
  else out.push(btn('qremove', 'Remove', 'danger'));
  if (QUEUE_UNFINISHED.includes(st)) out.push(`<button class="btn ghost sm queue-more-btn" type="button" data-act="qmenu" data-id="${id}" aria-haspopup="menu" aria-expanded="false" aria-label="More actions for ${t}">More Actions${icon('chevron-down', 'sm')}</button>`);
  return out.join('');
}
const queueMenuState = { id: null, trigger: null };
function ensureQueueMenu() {
  let m = document.getElementById('queueMenu');
  if (!m) {
    m = document.createElement('div'); m.id = 'queueMenu'; m.className = 'queue-menu'; m.setAttribute('role', 'menu'); m.hidden = true;
    m.addEventListener('keydown', onQueueMenuKey); document.body.appendChild(m);
  }
  return m;
}
function closeQueueMenu(returnFocus = true) {
  const m = document.getElementById('queueMenu'); if (!m || m.hidden) return;
  m.hidden = true; m.innerHTML = '';
  const t = queueMenuState.trigger && queueMenuState.trigger.isConnected ? queueMenuState.trigger
    : (queueMenuState.id != null ? document.querySelector(`[data-act="qmenu"][data-id="${queueMenuState.id}"]`) : null);
  if (t) { t.setAttribute('aria-expanded', 'false'); if (returnFocus) t.focus({ preventScroll: true }); }
  queueMenuState.id = null; queueMenuState.trigger = null;
}
function openQueueMenu(trigger) {
  const item = (S.queue || []).find(x => String(x.id) === String(trigger.dataset.id)); if (!item) return;
  if (queueMenuState.id != null && String(queueMenuState.id) === String(item.id)) { closeQueueMenu(); return; }
  closeQueueMenu(false);
  const pend = (S.queue || []).filter(x => x.status === 'pending'), pi = pend.findIndex(x => x.id === item.id);
  const entries = [];
  if (item.status === 'pending') {
    entries.push({ act: 'qmove', label: 'Move Earlier', ic: 'arrow-up', dir: '-1', off: pi <= 0 });
    entries.push({ act: 'qmove', label: 'Move Later', ic: 'arrow-down', dir: '1', off: pi === pend.length - 1 });
  }
  entries.push({ act: 'qremove', label: 'Remove From Queue', ic: 'x', danger: true });
  const m = ensureQueueMenu();
  m.setAttribute('aria-label', `Actions for ${item.title}`);
  m.innerHTML = entries.map(e => `<button class="queue-menu-item${e.danger ? ' danger' : ''}" type="button" role="menuitem" tabindex="-1" data-act="${e.act}" data-id="${item.id}"${e.dir ? ` data-dir="${e.dir}"` : ''}${e.off ? ' disabled' : ''}>${icon(e.ic, 'sm')}${e.label}</button>`).join('')
    + `<div class="queue-menu-note muted small">Removing only deletes the queue entry. Downloaded files stay on your disk.</div>`;
  // Portal: the menu lives on <body>, so no scroll container or overflow can clip it; it flips above the button near the bottom edge.
  m.hidden = false; m.style.visibility = 'hidden'; m.style.left = '0px'; m.style.top = '0px';
  const r = trigger.getBoundingClientRect(), mw = m.offsetWidth, mh = m.offsetHeight, vw = window.innerWidth, vh = window.innerHeight, gap = 6, edge = 8;
  const below = r.bottom + gap, above = r.top - gap - mh;
  const top = (below + mh <= vh - edge) ? below : (above >= edge ? above : Math.max(edge, vh - mh - edge));
  const left = Math.max(edge, Math.min(r.right - mw, vw - mw - edge));
  m.style.left = `${left}px`; m.style.top = `${top}px`; m.style.visibility = 'visible'; m.dataset.placement = top < r.top ? 'above' : 'below';
  trigger.setAttribute('aria-expanded', 'true');
  queueMenuState.id = item.id; queueMenuState.trigger = trigger;
  const first = m.querySelector('.queue-menu-item:not([disabled])'); if (first) first.focus({ preventScroll: true });
}
function onQueueMenuKey(e) {
  const items = [...document.querySelectorAll('#queueMenu .queue-menu-item:not([disabled])')]; if (!items.length) return;
  const i = items.indexOf(document.activeElement);
  if (e.key === 'ArrowDown') { e.preventDefault(); items[(i + 1) % items.length].focus(); }
  else if (e.key === 'ArrowUp') { e.preventDefault(); items[(i - 1 + items.length) % items.length].focus(); }
  else if (e.key === 'Home') { e.preventDefault(); items[0].focus(); }
  else if (e.key === 'End') { e.preventDefault(); items[items.length - 1].focus(); }
  else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeQueueMenu(true); }
  else if (e.key === 'Tab') { e.preventDefault(); closeQueueMenu(true); }
}
document.addEventListener('pointerdown', e => {
  if (queueMenuState.id == null) return;
  if (e.target.closest && (e.target.closest('#queueMenu') || e.target.closest('[data-act="qmenu"]'))) return;
  closeQueueMenu(false);
}, true);
window.addEventListener('resize', () => closeQueueMenu(false));
document.addEventListener('scroll', e => { if (queueMenuState.id != null && !(e.target.closest && e.target.closest('#queueMenu'))) closeQueueMenu(false); }, true);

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
  const doneN = items.filter(x => x.status === 'completed' || x.status === 'cancelled').length;

  let content = '';
  if (!items.length) {
    content = `<div class="panel empty"><div class="ico">${icon('list', 'lg')}</div><h3>Download Queue is Empty</h3><p>Choose a show on the Download page and click <b>Add to Queue</b> to queue multiple items.</p><div style="margin-top:14px"><button class="btn primary" data-act="nav" data-to="new">${icon('plus', 'sm')}Add Downloads</button></div></div>`;
  } else {
    content = `
      <div class="panel queue-panel">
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
              const st = QUEUE_STATUS[item.status] || { label: String(item.status || 'Unknown'), cls: '' };
              const pr = queueProgress(item);
              const quiet = item.status === 'failed' || item.status === 'cancelled' ? ' quiet' : '';
              const problem = (item.status === 'failed' || item.status === 'stopped' || item.status === 'needs_attention')
                ? `<div class="queue-error" role="note"><span class="queue-error-lead">${item.status === 'failed' ? 'What went wrong:' : 'Note:'}</span> ${esc(item.error_text || (item.status === 'failed' ? 'No details were recorded. Retry it, or open Downloads to see the activity log.' : 'The app closed while this was downloading. Resume it to continue.'))}</div>` : '';
              return `<tr>
                <td data-label="#" class="mono small">${idx + 1}</td>
                <td data-label="Show / Title">
                  <div style="font-weight:600">${esc(item.title)}</div>
                  <div class="muted small">${esc(item.subtitle || '')}</div>
                  ${problem}
                </td>
                <td data-label="Source"><span class="source-badge ${esc(item.source)}">${esc(item.source === 'wit' ? 'WitAnime' : '111477')}</span></td>
                <td data-label="Status"><span class="pill ${st.cls}">${esc(st.label)}</span></td>
                <td data-label="Progress" style="min-width:150px">
                  <div class="bar sm${quiet}" role="progressbar" aria-label="Download progress for ${esc(item.title)}" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${pr.pct}"><i style="width:${pr.pct}%"></i></div>
                  <div class="muted small queue-prog-text">${pr.pct}%${pr.text ? ` · ${esc(pr.text)}` : ''}</div>
                </td>
                <td data-label="Priority">
                  <select class="select sm" data-act-change="qpriority" data-id="${item.id}" aria-label="Priority for ${esc(item.title)}" style="width:108px">
                    <option value="20" ${item.priority >= 20 ? 'selected' : ''}>High</option>
                    <option value="10" ${item.priority === 10 ? 'selected' : ''}>Normal</option>
                    <option value="0" ${item.priority <= 0 ? 'selected' : ''}>Low</option>
                  </select>
                </td>
                <td data-label="Actions" style="text-align:right">
                  <div class="queue-primary-actions">${queueRowActions(item)}</div>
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
  if (queueMenuState.id != null) {            // the rows were rebuilt: re-attach the open menu or close it if its row is gone
    const t = box.querySelector(`[data-act="qmenu"][data-id="${queueMenuState.id}"]`);
    if (t) { queueMenuState.trigger = t; t.setAttribute('aria-expanded', 'true'); } else closeQueueMenu(false);
  }
  if (focusInfo && focusInfo.act && focusInfo.act !== 'qmenu') {
    const candidate = [...box.querySelectorAll('[data-act]')].find(el => el.dataset.act === focusInfo.act && (!focusInfo.id || el.dataset.id === focusInfo.id) && (!focusInfo.dir || el.dataset.dir === focusInfo.dir));
    if (candidate) candidate.focus({ preventScroll: true });
  }
}

// ---------------------------------------------------------------------------------------- shared helpers
// ---- Watchlist / History helpers (hw = history & watchlist)
const hwCollator = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' });
function hwRanges(nums) {
  const out = [];
  [...new Set(nums)].sort((a, b) => a - b).forEach(n => { const l = out[out.length - 1]; if (l && n === l[1] + 1) l[1] = n; else out.push([n, n]); });
  return out;
}
const hwRangeText = ([a, b]) => a === b ? `Episode ${a}` : `Episodes ${a}–${b}`;
const srcName = s => s === 'wit' ? 'WitAnime' : '111477';
function relTimeParts(sec) {
  if (!sec) return null;
  const ms = Number(sec) * 1000, diff = ms - Date.now(), abs = Math.abs(diff);
  const rtf = new Intl.RelativeTimeFormat(undefined, { numeric: 'auto' });
  let text;
  if (abs < 60e3) text = 'just now';
  else if (abs < 36e5) text = rtf.format(Math.round(diff / 6e4), 'minute');
  else if (abs < 864e5) text = rtf.format(Math.round(diff / 36e5), 'hour');
  else if (abs < 30 * 864e5) text = rtf.format(Math.round(diff / 864e5), 'day');
  else text = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' }).format(ms);
  return { text, full: new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' }).format(ms) };
}
// Jump to the Download screen with a show already searched, on the right source.
function findOnDownload(source, query) {
  if (source === 'wit' || source === 'idx') setSource(source);
  const q = $('#mainQuery'); if (q) q.value = query || '';
  go('new'); runMainSearch();
}

// ---------------------------------------------------------------------------------------- WATCHLIST SCREEN
function wlSorted(items) {
  return [...items].sort((a, b) => (b.has_new ? 1 : 0) - (a.has_new ? 1 : 0) || hwCollator.compare(a.title || '', b.title || ''));
}
function wlEpisodeText(values) {
  const episodes = [...new Set((values || []).map(value => String(value).trim()).filter(Boolean))];
  const numeric = episodes.map(value => /^\d+$/.test(value) ? Number(value) : null);
  if (numeric.length && numeric.every(value => value != null)) return compressHistoryEpisodes(numeric);
  return episodes.slice(0, 12).map(value => /^e\d+$/i.test(value) ? value.toUpperCase() : value).join(', ');
}
function wlCardHtml(item) {
  const hasNew = !!item.has_new, checked = relTimeParts(item.last_checked), newText = wlEpisodeText(item.new_episodes);
  const poster = item.poster_url ? `<img data-remote="${esc(item.poster_url)}" data-kind="${posterKind(item.poster_url)}" alt="">` : '';
  return `
    <article class="media-card wl-card${hasNew ? ' has-new' : ''}" data-id="${esc(item.id)}">
      <div class="poster"><span class="ph">${icon(item.source === 'wit' ? 'play' : 'tv', 'xl')}</span>${poster}<span class="badge">${esc(srcName(item.source))}</span></div>
      <div class="content">
        <div class="title" title="${esc(item.title)}">${esc(item.title)}</div>
        ${hasNew ? `<span class="pill ok wl-new">${icon('circle-check', 'sm')}New: ${esc(newText || `${item.new_episodes.length} episode${item.new_episodes.length === 1 ? '' : 's'}`)}</span>` : ''}
        <div class="muted small">${item.latest_episode ? `Latest known: Episode ${esc(item.latest_episode)}` : 'No episodes found yet'}</div>
        <div class="muted small" ${checked ? `title="${esc(checked.full)}"` : ''}>${checked ? `Checked ${esc(checked.text)}` : 'Not checked yet'}</div>
        <label class="watchlist-auto-label"><span class="small">Auto-Queue<span class="muted"> new episodes</span></span><span class="switch sm"><input type="checkbox" data-act-change="wlautoqueue" data-id="${esc(item.id)}" data-key="auto-${esc(item.id)}" aria-label="Automatically queue new episodes of ${esc(item.title)}" ${item.auto_queue ? 'checked' : ''}><span class="track"></span></span></label>
        <div class="wl-actions">
          <button class="btn sm wl-get${hasNew ? ' primary' : ''}" type="button" data-act="wldownload" data-id="${esc(item.id)}" data-key="get-${esc(item.id)}" aria-label="${hasNew ? 'Get new episodes of' : 'Open on Download screen:'} ${esc(item.title)}">${icon(hasNew ? 'download' : 'search', 'sm')}${hasNew ? 'Get New Episodes' : 'Open to Download'}</button>
          <button class="btn sm" type="button" data-act="wlcheck" data-id="${esc(item.id)}" data-key="check-${esc(item.id)}" aria-label="Check ${esc(item.title)} for new episodes">${icon('rotate', 'sm')}Check Now</button>
          <button class="btn sm icon ghost danger" type="button" data-act="wlremove" data-id="${esc(item.id)}" data-key="remove-${esc(item.id)}" aria-label="Remove ${esc(item.title)} from Watchlist" title="Remove from Watchlist">${icon('x', 'sm')}</button>
        </div>
      </div>
    </article>`;
}
function wlPaint() {
  const box = $('#watchlistPage'); if (!box) return;
  const scroller = box.closest('.scroll'), top = scroller ? scroller.scrollTop : 0;
  const f = document.activeElement, keep = f && box.contains(f) && f.dataset && f.dataset.key ? f.dataset.key : null;
  const all = S.watchlist || [], newCount = all.filter(x => x.has_new).length;
  if (S.watchlistFilter === 'new' && !newCount) S.watchlistFilter = 'all';
  const items = wlSorted(S.watchlistFilter === 'new' ? all.filter(x => x.has_new) : all);
  const status = all.length ? `${plural(all.length, 'show')} · ${newCount ? `${newCount} with new episodes` : 'no new episodes'}${S.watchlistNote ? ` · ${S.watchlistNote}` : ''}` : '';
  let content;
  if (!all.length) {
    content = `<div class="panel empty"><div class="ico">${icon('bookmark', 'lg')}</div><h3>You’re not following any shows yet</h3><p>Open a show on the Download screen and choose Watchlist. Then you can check it for new episodes here.</p><div class="hw-empty-actions"><button class="btn primary" type="button" data-act="nav" data-to="new">${icon('search', 'sm')}Find a Show</button></div></div>`;
  } else {
    content = `<div class="cards-grid hw-grid">${items.map(wlCardHtml).join('')}</div>`;
  }
  box.innerHTML = `
    <header class="page-head">
      <div class="hw-head-row">
        <div>
          <h1 tabindex="-1">Watchlist</h1>
          <p class="muted">Shows you follow. Check for new episodes, or turn on Auto-Queue to add them to your download queue automatically.</p>
        </div>
        ${all.length ? `<button class="btn primary sm" type="button" data-act="wlcheckall" data-key="checkall">${icon('rotate', 'sm')}Check All</button>` : ''}
      </div>
      ${all.length ? `<div class="hw-toolbar"><div class="pills-row" role="group" aria-label="Filter watchlist">
        <button type="button" class="pill-btn${S.watchlistFilter === 'all' ? ' active' : ''}" data-act="wlfilter" data-f="all" data-key="f-all" aria-pressed="${S.watchlistFilter === 'all'}">All <span class="n">${all.length}</span></button>
        ${newCount ? `<button type="button" class="pill-btn${S.watchlistFilter === 'new' ? ' active' : ''}" data-act="wlfilter" data-f="new" data-key="f-new" aria-pressed="${S.watchlistFilter === 'new'}">New Episodes <span class="n">${newCount}</span></button>` : ''}
      </div></div>` : ''}
      <div class="small muted hw-status" role="status" aria-live="polite" aria-atomic="true">${esc(status)}</div>
    </header>
    ${S.watchlistError ? `<div class="banner warn" role="alert"><div class="b-txt"><b>Couldn’t refresh your watchlist</b><div class="b-body">${esc(S.watchlistError)} You’re seeing the last list that loaded.</div></div><button class="btn sm" type="button" data-act="wlretry">Try Again</button></div>` : ''}
    ${content}`;
  if (scroller) scroller.scrollTop = top;
  if (keep) { const el = box.querySelector(`[data-key="${CSS.escape(keep)}"]`); if (el) el.focus({ preventScroll: true }); }
  loadPosters();
}
async function renderWatchlist() {
  const box = $('#watchlistPage'); if (!box) return;
  if (!S.watchlistLoaded) box.innerHTML = `<header class="page-head"><h1>Watchlist</h1></header><div class="panel loading"><span class="spinner"></span><span class="muted small">Loading your watchlist…</span></div>`;
  const r = await call('watchlist_list');
  if (r && r.ok) { S.watchlist = r.items || []; S.watchlistError = ''; S.watchlistLoaded = true; }
  else if (S.watchlistLoaded) S.watchlistError = (r && r.error) || 'The request failed.';
  else {
    box.innerHTML = `<header class="page-head"><h1>Watchlist</h1></header><div class="panel empty" role="alert"><div class="ico">${icon('alert', 'lg')}</div><h3>Could not load your watchlist</h3><p>${esc((r && r.error) || 'The request failed. Your saved shows have not been changed.')}</p><div class="hw-empty-actions"><button class="btn" type="button" data-act="wlretry">Try Again</button></div></div>`;
    return;
  }
  updateDot();
  wlPaint();
}

// ---------------------------------------------------------------------------------------- MEDIA LIBRARY
// Vocabulary deliberately matches the Download screen so the two never contradict each other:
//   "on disk"            a video file for this episode exists in the title's folder
//   "downloaded earlier" no file now, but the episode is in Download History (the Download screen calls this "in history")
//   "not downloaded"     no file and no history record
//   "not on disk"        no file, and the history could not be used to tell which of the two above applies
// The scanner's own `missing_count` is still the source of truth for "is there a gap"; the UI only explains it.
const LIB_CATEGORY_LABELS = { anime: 'Anime', tv: 'TV', movie: 'Movie', movies: 'Movie' };
const libCategoryLabel = c => LIB_CATEGORY_LABELS[String(c || '').toLowerCase()] || (c ? prettySlug(c) : 'Media');
const libIsMovie = item => /^movies?$/i.test(String((item && item.category) || ''));
const libItemById = id => (S.library || []).find(x => String(x.id) === String(id));
const libCleanTitle = t => String(t || '').replace(/\[[^\]]*\]/g, ' ').replace(/\(\s*(?:19|20)\d{2}\s*\)/g, ' ').replace(/\s+/g, ' ').trim();
// Provider episode titles sometimes contain HTML entities (e.g. &#x34;) and
// repeat the parent series title. Decode entities before escaping for HTML,
// then remove only a confidently matching leading series-title prefix.
function libDecodeEpisodeEntities(value) {
  return String(value || '').replace(/&#(?:x([0-9a-f]{1,6})|(\d{1,7}));?/gi, (match, hex, dec) => {
    const code = Number.parseInt(hex || dec, hex ? 16 : 10);
    return Number.isFinite(code) && code > 0 && code <= 0x10ffff && !(code >= 0xd800 && code <= 0xdfff)
      ? String.fromCodePoint(code) : match;
  }).replace(/&amp;/gi, '&').replace(/&quot;/gi, '\"').replace(/&#39;|&apos;/gi, "'")
    .replace(/&lt;/gi, '<').replace(/&gt;/gi, '>').replace(/&nbsp;/gi, ' ').replace(/&apos;/gi, "'").replace(/&ndash;/gi, '–').replace(/&mdash;/gi, '—').replace(/&rsquo;/gi, '’').replace(/&lsquo;/gi, '‘').replace(/&rdquo;/gi, '”').replace(/&ldquo;/gi, '“');
}
function libEpisodeTitle(name, item) {
  let title = libDecodeEpisodeEntities(name).replace(/\s+/g, ' ').trim();
  if (!title) return '';
  const aliases = [item && item.title, item && item.original_title, item && item.tmdb_title,
    item && item.anime_title, item && item.metadata_title, item && item.name].filter(Boolean);
  const normalize = value => String(value || '').toLocaleLowerCase().normalize('NFKD')
    .replace(/[\u0300-\u036f]/g, '').replace(/[^a-z0-9]+/g, '');
  const titleKey = normalize(title);
  for (const alias of aliases) {
    const aliasKey = normalize(alias);
    if (aliasKey.length < 4 || !titleKey.startsWith(aliasKey) || titleKey.length <= aliasKey.length) continue;
    // Locate the original-text boundary corresponding to the normalized alias.
    let boundary = 0, key = '';
    while (boundary < title.length && key.length < aliasKey.length) {
      key = normalize(title.slice(0, ++boundary));
    }
    if (key !== aliasKey) continue;
    const remainder = title.slice(boundary).replace(/^[\s:：|–—~·•-]+/, '').trim();
    if (remainder && normalize(remainder).length >= 2) { title = remainder; break; }
  }
  return title.replace(/^[\s:：|–—-]+|[\s:：|–—-]+$/g, '').trim();
}
const libInsightKey = item => `${item.id}:${item.episode_count}:${item.missing_count}`;
const libGapCount = item => Number(item.missing_count) || 0;
const libBySE = (a, b) => a.season - b.season || a.episode - b.episode;

// A cached analysis is only used when it agrees with the scanner about whether a title has gaps at all.
function libInsightFor(item) {
  const ins = S.libraryInsights.get(libInsightKey(item));
  return ins && (ins.gaps.length > 0) === (libGapCount(item) > 0) ? ins : null;
}
function libStoreInsight(item, ins) {
  if ((ins.gaps.length > 0) === (libGapCount(item) > 0)) { ins.visit = S.libraryVisit; S.libraryInsights.set(libInsightKey(item), ins); }
  else S.libraryInsightFailed.add(libInsightKey(item)); // disagrees with the scanner: fall back to the scanner's own number
}
// Entering the Library again keeps what was already worked out (shown instantly) but re-checks it against fresh history.
function startLibraryVisit() {
  ++S.libraryVisit; S.libraryHistory = null; S.libraryInsightFailed = new Set();
  ++S.libraryEnrichRun; ++S.libraryPosterRun;
}
function resetLibraryCaches() {
  S.libraryInsights = new Map();
  S.libraryInsightFailed = new Set();
  S.libraryMetadataFailed = new Set();
  ++S.libraryMetadataRun;
  S.libraryHistory = null;
  ++S.libraryEnrichRun;
  ++S.libraryPosterRun;
}

// ---- download history (read-only), used to explain gaps and to find posters -------------------------------------
function loadLibraryHistory() {
  if (!S.libraryHistory) {
    S.libraryHistory = call('download_history_all', 2000)
      .then(r => (r && r.ok ? buildHistoryGroups(r.items || []) : null))
      .catch(() => null);
  }
  return S.libraryHistory;
}
function libHistoryMatch(item, groups) {
  if (!groups || !groups.length) return null;
  const wanted = libCleanTitle(item.title);
  let best = null, bestScore = 0;
  for (const g of groups) {
    if (libIsMovie(item) !== (g.media_type === 'movie')) continue;
    const score = titleSimilarity(g.title, wanted);
    if (score > bestScore || (score === bestScore && best && g.episodeCount > best.episodeCount)) { best = g; bestScore = score; }
  }
  return bestScore >= 0.9 ? best : null; // strict on purpose: a wrong match would mislabel real gaps
}
function libHistoryHas(group, season, episode) {
  const bySeason = group.episodeBySeason;
  if (group.source === 'wit') { for (const eps of bySeason.values()) if (eps.has(episode)) return true; return false; } // WitAnime numbers are absolute
  return !!(bySeason.get(season) && bySeason.get(season).has(episode));
}
function libAnalyze(item, episodes, groups) {
  const rows = (episodes || []).map(e => ({
    season: Number(e.season_number) || 0, episode: Number(e.episode_number) || 0,
    missing: !!e.is_missing, future: !!e.is_future,
    name: libEpisodeTitle(e.episode_title || e.file_name || '', item), fileName: e.file_name || '', path: e.file_path || '',
    episodeId: e.id == null ? null : Number(e.id), airDate: e.air_date || '',
    rating: e.rating == null ? null : Number(e.rating),
    ratingScale: Number(e.rating_scale) || 10,
    seasonRating: e.season_rating == null ? null : Number(e.season_rating),
  }));
  const have = rows.filter(r => !r.missing).sort(libBySE);
  const gaps = rows.filter(r => r.missing && !r.future).sort(libBySE);
  const upcoming = rows.filter(r => r.missing && r.future).sort(libBySE);
  const match = libHistoryMatch(item, groups);
  const earlier = [], fresh = [], unknown = [];
  for (const g of gaps) (!match ? unknown : libHistoryHas(match, g.season, g.episode) ? earlier : fresh).push(g);
  return { have, gaps, upcoming, earlier, fresh, unknown, matched: !!match };
}
function libRangeText(rows, multiSeason) {
  const bySeason = new Map();
  rows.forEach(r => { if (!bySeason.has(r.season)) bySeason.set(r.season, []); bySeason.get(r.season).push(r.episode); });
  return [...bySeason.entries()].sort((a, b) => a[0] - b[0])
    .map(([s, eps]) => `${multiSeason ? (s === 0 ? 'Specials ' : `S${pad2(s)} `) : ''}${compressHistoryEpisodes(eps)}`).join(' · ');
}

// ---- what each card says --------------------------------------------------------------------------------------
const LIB_TIPS = {
  fresh: 'No file here and no record in your download history. This episode is expected to be available.',
  earlier: 'Recorded in your download history, but no longer saved on this computer.',
  unknown: 'No file found. These could not be checked against your download history.',
};
const libChip = (cls, ic, text, tip) => `<span class="pill ${cls}"${tip ? ` title="${esc(tip)}"` : ''}>${icon(ic, 'sm')}${esc(text)}</span>`;
function libChipsHtml(ins) {
  if (!ins.gaps.length) return ins.upcoming.length ? libChip('', 'calendar-clock', `${ins.upcoming.length} upcoming`, 'These episodes have future release dates.') : libChip('ok', 'circle-check', 'No gaps');
  return [
    ins.fresh.length ? libChip('warn', 'alert', `${ins.fresh.length} not downloaded`, LIB_TIPS.fresh) : '',
    ins.earlier.length ? libChip('', 'clock', `${ins.earlier.length} downloaded earlier`, LIB_TIPS.earlier) : '',
    ins.unknown.length ? libChip('', 'circle', `${ins.unknown.length} not on disk`, LIB_TIPS.unknown) : '',
    ins.upcoming.length ? libChip('', 'calendar-clock', `${ins.upcoming.length} upcoming`, 'These episodes have future release dates.') : '',
  ].join('');
}
function libStatusHtml(item) {
  if (libIsMovie(item)) return '';
  const ins = libInsightFor(item);
  const chip = libChip;
  if (ins) return libChipsHtml(ins);
  const raw = libGapCount(item);
  return raw > 0 ? chip('', 'circle', `${raw} not on disk`, LIB_TIPS.unknown) : chip('ok', 'circle-check', 'No gaps');
}
function libMetaHtml(item) {
  if (libIsMovie(item)) return 'Movie';
  const ins = libInsightFor(item);
  if (!ins && libGapCount(item) > 0 && !S.libraryInsightFailed.has(libInsightKey(item))) return 'Checking episodes…';
  const episodes = plural(ins ? ins.have.length : Number(item.episode_count) || 0, 'episode');
  const seasons = Number(item.season_count) || 1;
  return seasons > 1 ? `${episodes} · ${plural(seasons, 'season')}` : episodes;
}
function libNeedsAttention(item) {
  if (libIsMovie(item)) return false;
  const ins = libInsightFor(item);
  if (ins) return ins.fresh.length > 0 || ins.unknown.length > 0;
  return libGapCount(item) > 0;
}
function libVisibleItems() {
  let items = S.library || [];
  if (S.libraryCat && S.libraryCat !== 'all') items = items.filter(item => String(item.category || '').toLowerCase() === S.libraryCat);
  return S.libraryMissingOnly ? items.filter(libNeedsAttention) : items;
}
function refreshLibraryCard(item) {
  const card = $(`#libResults [data-lib-card="${CSS.escape(String(item.id))}"]`);
  if (!card) return;
  const meta = $('.lib-meta', card), status = $('.lib-status', card);
  if (meta) meta.textContent = libMetaHtml(item);
  if (status) status.innerHTML = libStatusHtml(item);
}

// ---- background: classify gaps for titles that have them -------------------------------------------------------
async function enrichLibraryInsights(items) {
  const run = ++S.libraryEnrichRun;
  const todo = items.filter(x => { if (libIsMovie(x) || String(x.category || '').toLowerCase() === 'anime' || libGapCount(x) <= 0 || S.libraryInsightFailed.has(libInsightKey(x))) return false; const have = S.libraryInsights.get(libInsightKey(x)); return !have || have.visit !== S.libraryVisit; });
  if (!todo.length) return;
  const groups = await loadLibraryHistory();
  let next = 0;
  const worker = async () => {
    while (next < todo.length && run === S.libraryEnrichRun) {
      const item = todo[next++], key = libInsightKey(item);
      const r = await call('library_episodes', item.id);
      if (r && r.ok === true) libStoreInsight(item, libAnalyze(item, r.episodes, groups));
      else if (!S.libraryInsights.has(key)) S.libraryInsightFailed.add(key); // keep a stale answer rather than discard it
      refreshLibraryCard(item); // updates in place: no re-render, no lost focus
    }
  };
  await Promise.all([worker(), worker(), worker()]);
  // With "only titles with gaps" on, titles whose gaps turned out to be in history now drop out of the list.
  if (run === S.libraryEnrichRun && S.libraryMissingOnly && S.screen === 'library') {
    renderLibraryCards(libVisibleItems());
    updateLibraryCount();
  }
}

// ---- posters ---------------------------------------------------------------------------------------------------
// Prefer the poster persisted by Library metadata, then a poster from Download History,
// then a TMDB search as a fallback. The fallback is cached locally for the current device.
const LIB_POSTER_STORE = 'witanime.library.posters.v1';
const libPosterKey = item => `${libIsMovie(item) ? 'm' : 's'}|${normalizeRecommendationTitle(libCleanTitle(item.title))}`;
function libPosters() {
  if (!S.libraryPosters) {
    let saved = {};
    try { saved = JSON.parse(localStorage.getItem(LIB_POSTER_STORE) || '{}') || {}; } catch { /* storage unavailable: session-only */ }
    S.libraryPosters = new Map(Object.entries(saved));
  }
  return S.libraryPosters;
}
const saveLibraryPosters = debounce(() => {
  try { localStorage.setItem(LIB_POSTER_STORE, JSON.stringify(Object.fromEntries([...libPosters()].slice(-400)))); } catch { /* best effort */ }
}, 800);
const libPosterUrl = item => String(item.category || '').toLowerCase() === 'anime' ? (item.poster_url || '') : (item.poster_url || libPosters().get(libPosterKey(item)) || '');
const libPosterImg = url => `<img data-remote="${esc(url)}" data-kind="${posterKind(url)}" alt="" width="200" height="300">`;
function paintLibraryPoster(item) {
  const url = libPosterUrl(item);
  if (!url) return;
  const id = CSS.escape(String(item.id));
  $$(`#libResults [data-lib-poster="${id}"], #libTitlePage [data-lib-poster="${id}"]`).forEach(box => {
    if (!$('img', box)) $('.ph', box).insertAdjacentHTML('afterend', libPosterImg(url));
  });
  loadPosters();
}
async function resolveLibraryPosters(items) {
  const run = ++S.libraryPosterRun;
  const todo = items.filter(x => !x.is_demo && String(x.category || '').toLowerCase() !== 'anime' && !libPosterUrl(x) && !S.libraryPosterMiss.has(libPosterKey(x)));
  if (!todo.length) return;
  const groups = await loadLibraryHistory();
  if (run !== S.libraryPosterRun) return;
  const keep = (item, url) => { libPosters().set(libPosterKey(item), url); saveLibraryPosters(); paintLibraryPoster(item); };
  for (const item of todo) {
    const g = libHistoryMatch(item, groups);
    if (g && g.poster_url) keep(item, g.poster_url);
  }
  const rest = Date.now() < S.libraryPosterBackoff ? [] : todo.filter(x => !libPosterUrl(x)); // lookups failed recently: do not hammer them
  let next = 0, failures = 0;
  const worker = async () => {
    while (next < rest.length && run === S.libraryPosterRun && failures < 3) {
      const item = rest[next++], query = libCleanTitle(item.title);
      const res = await call('tmdb_search', query);
      if (!res || !res.ok) { failures++; continue; } // e.g. offline or no TMDB key: stop hammering after a few misses
      failures = 0;
      const kinds = libIsMovie(item) ? ['movie'] : String(item.category).toLowerCase() === 'anime' ? ['tv', 'movie'] : ['tv'];
      const best = (res.results || []).filter(x => kinds.includes(x.media_type) && x.poster)
        .map(x => ({ ...x, score: titleSimilarity(x.title, query), pref: x.media_type === kinds[0] ? 1 : 0 }))
        .sort((a, b) => b.score - a.score || b.pref - a.pref || (b.popularity || 0) - (a.popularity || 0))[0];
      if (best && best.score >= 0.78) keep(item, best.poster); else S.libraryPosterMiss.add(libPosterKey(item));
    }
  };
  await Promise.all([worker(), worker()]);
  if (failures >= 3) S.libraryPosterBackoff = Date.now() + 60000;
}

// ---- page shell ------------------------------------------------------------------------------------------------
function ensureLibraryShell() {
  const box = $('#libraryPage');
  if (!box) return null;
  if (!$('#libResults', box)) {
    box.innerHTML = `
      <header class="page-head">
        <div class="lib-head-row">
          <div>
            <h1>Media Library</h1>
            <p class="muted">Shows and movies saved in your download folders. Scanning never changes or deletes your files.</p>
          </div>
          <div class="lib-head-actions">
            <button class="btn primary sm" id="libScanBtn" type="button" data-act="libscan">
              ${icon('rotate', 'sm')}Rescan Folders
            </button>
          </div>
        </div>
        <div class="lib-toolbar">
          <div class="pills-row" id="libPills" role="group" aria-label="Filter library by category">
            <button type="button" class="pill-btn" data-act="libcat" data-cat="all" aria-pressed="false">All</button>
            <button type="button" class="pill-btn" data-act="libcat" data-cat="anime" aria-pressed="false">Anime</button>
            <button type="button" class="pill-btn" data-act="libcat" data-cat="tv" aria-pressed="false">TV</button>
            <button type="button" class="pill-btn" data-act="libcat" data-cat="movie" aria-pressed="false">Movies</button>
          </div>
          <form id="libSearchForm" class="lib-search-form" role="search">
            <label class="sr-only" for="libSearch">Filter media library by title</label>
            <input class="input sm" type="search" id="libSearch" name="q" placeholder="Filter titles…" autocomplete="off" spellcheck="false" value="${esc(S.librarySearch || '')}">
            <button class="btn sm" type="button" id="libClearSearch" data-act="libclearsearch" aria-label="Clear library search" hidden>Clear</button>
          </form>
          <label class="lib-toggle" title="Hide titles that have every episode, or only miss episodes you downloaded earlier">
            <span>Only titles with gaps</span>
            <span class="switch sm"><input type="checkbox" id="libMissingToggle" ${S.libraryMissingOnly ? 'checked' : ''}><span class="track"></span></span>
          </label>
        </div>
        <div id="libScanStatus" class="small muted lib-status-line" role="status" aria-live="polite" aria-atomic="true"></div>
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
  const n = S.libraryScanProgress && Number(S.libraryScanProgress.scanned_files || 0);
  const progress = S.libraryScanning ? `Scanning your download folders… ${n ? `${n.toLocaleString()} video files checked.` : 'Your existing library stays available meanwhile.'}` : '';
  const status = $('#libScanStatus');
  if (status && S.libraryScanning) status.textContent = $('#libScanProgress') ? '' : progress; // the empty-state panel already shows progress
  else if (status && /^Scanning/.test(status.textContent)) status.textContent = ''; // a finished scan must not leave stale text behind
  const panelProgress = $('#libScanProgress');
  if (panelProgress) panelProgress.textContent = n ? `${n.toLocaleString()} video files checked so far.` : 'This can take a moment for large folders.';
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
function updateLibraryCount() {
  const status = $('#libScanStatus');
  if (!status || S.libraryScanning) return;
  const shown = libVisibleItems().length, total = (S.library || []).length;
  status.textContent = S.libraryMissingOnly && shown !== total ? `${shown} of ${plural(total, 'title')}` : plural(total, 'title');
}

// ---- cards -----------------------------------------------------------------------------------------------------
const libLoadingPanel = (text, extra = '') => `<div class="panel loading lib-loading"><span class="spinner"></span><span class="muted small">${esc(text)}</span>${extra}</div>`;
function libEmptyHtml() {
  const all = S.library || [], q = (S.librarySearch || '').trim();
  let ic = 'library', title, body, action = '';
  if (S.libraryScanning && !all.length) {
    return `<div class="panel empty" role="status"><div class="ico"><span class="spinner lg"></span></div><h3>Scanning your download folders…</h3><p id="libScanProgress">This can take a moment for large folders.</p></div>`;
  }
  if (!all.length && !q && S.libraryCat === 'all') {
    if (S.libraryScanned) {
      title = 'No videos found in your download folders';
      body = 'If you have downloaded something, check that the download folders in Settings are the right ones, then scan again.';
      action = `<button class="btn" type="button" data-act="nav" data-to="settings">${icon('settings', 'sm')}Check Download Folders</button> <button class="btn primary" type="button" data-act="libscan">${icon('rotate', 'sm')}Scan Again</button>`;
    } else {
      title = 'Your library is empty so far';
      body = 'Scan your download folders to list the shows and movies saved there. Scanning only reads your files.';
      action = `<button class="btn primary" type="button" data-act="libscan">${icon('rotate', 'sm')}Scan Library Folders</button>`;
    }
  } else if (S.libraryMissingOnly && all.length && !q && S.libraryCat === 'all') {
    ic = 'circle-check';
    title = 'No gaps to fill';
    body = 'Every title either has all its episodes on disk or is only missing episodes you downloaded earlier.';
    action = `<button class="btn" type="button" data-act="libclearfilters">Show All Titles</button>`;
  } else {
    ic = 'search';
    title = q ? `No titles match “${q}”` : `No ${S.libraryCat === 'all' ? '' : libCategoryLabel(S.libraryCat) + ' '}titles to show`;
    body = 'Try a different title, another category, or turn off “Only titles with gaps”.';
    action = `<button class="btn" type="button" data-act="libclearfilters">Clear Filters</button>`;
  }
  return `<div class="panel empty"><div class="ico">${icon(ic, 'lg')}</div><h3>${esc(title)}</h3><p>${esc(body)}</p><div class="lib-empty-actions">${action}</div></div>`;
}
function libCardHtml(item, showBadge) {
  const url = libPosterUrl(item);
  const movie = libIsMovie(item);
  return `
    <article class="media-card library-media-card" data-lib-card="${esc(item.id)}">
      <a class="lib-card-button" href="#library/${encodeURIComponent(item.id)}" data-act="libdetail" data-id="${esc(item.id)}">
        <span class="poster" data-lib-poster="${esc(item.id)}">
          <span class="ph" aria-hidden="true">${icon(movie ? 'film' : 'tv', 'xl')}</span>
          ${url ? libPosterImg(url) : ''}
          ${showBadge ? `<span class="badge">${esc(libCategoryLabel(item.category))}</span>` : ''}
        </span>
        <span class="content">
          <span class="title" title="${esc(item.title)}">${esc(item.title)}</span>
          <span class="muted small lib-meta">${esc(libMetaHtml(item))}</span>
          <span class="lib-status">${libStatusHtml(item)}</span>
        </span>
      </a>
    </article>`;
}
function renderLibraryCards(items) {
  const box = $('#libResults');
  if (!box) return;
  if (!items.length) { box.innerHTML = libEmptyHtml(); return; }
  const showBadge = S.libraryCat === 'all'; // the badge repeats the active filter otherwise
  box.innerHTML = `<div class="cards-grid lib-grid">${items.map(item => libCardHtml(item, showBadge)).join('')}</div>`;
  loadPosters();
}
async function renderLibrary(requestId = null) {
  ensureLibraryShell();
  const token = requestId == null ? ++S.libraryRequestId : requestId;
  const query = S.librarySearch || '';
  updateLibraryToolbar();
  const results = $('#libResults');
  if (!results) return;
  results.setAttribute('aria-busy', 'true');
  if (!results.children.length) results.innerHTML = S.libraryScanning ? libEmptyHtml() : libLoadingPanel('Loading your library…');
  const r = await call('library_list', 'all', query.trim());
  if (token !== S.libraryRequestId) return;
  results.setAttribute('aria-busy', 'false');
  if (!r || r.ok !== true) {
    results.innerHTML = `<div class="panel empty" role="alert"><div class="ico">${icon('alert', 'lg')}</div><h3>Could not load the library</h3><p>${esc((r && r.error) || 'The library request failed. Your files have not been changed.')}</p><div class="lib-empty-actions"><button class="btn" type="button" data-act="libretry">Try Again</button></div></div>`;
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
  renderLibraryCards(libVisibleItems());
  if (S.libraryScanError) {
    results.insertAdjacentHTML('afterbegin', `<div class="banner warn library-scan-error" role="alert"><div class="b-txt"><b>Library scan failed</b><div class="b-body">${esc(S.libraryScanError)} Your existing library data has been kept.</div></div><button class="btn sm" type="button" data-act="libscan" ${S.libraryScanning ? 'disabled' : ''}>Retry Scan</button></div>`);
  }
  updateLibraryCount();
  enrichLibraryInsights(S.library);
  resolveLibraryPosters(S.library);
  enrichLibraryMetadata(S.library);
}
async function enrichLibraryMetadata(items) {
  const run = ++S.libraryMetadataRun;
  const now = Date.now() / 1000;
  const todo = (items || []).filter(item => {
    if (libIsMovie(item) || item.is_demo || S.libraryMetadataFailed.has(String(item.id))) return false;
    const checked = Number(item.metadata_checked_at) || 0;
    const interval = Number(item.tmdb_id) ? 30 * 86400 : 7 * 86400;
    return now - checked > interval;
  });
  if (!todo.length) return;
  let next = 0, changed = false;
  const worker = async () => {
    while (next < todo.length && run === S.libraryMetadataRun) {
      const item = todo[next++];
      const before = `${item.category}:${item.tmdb_id || ''}:${item.poster_url || ''}`;
      const r = await call('library_enrich_metadata', item.id, false);
      if (run !== S.libraryMetadataRun) return;
      if (r && r.ok && r.item) {
        Object.assign(item, r.item);
        if (S.activeLibraryItem && String(S.activeLibraryItem.id) === String(item.id)) Object.assign(S.activeLibraryItem, r.item);
        if (before !== `${item.category}:${item.tmdb_id || ''}:${item.poster_url || ''}`) changed = true;
      } else if (r && r.code === 'no_credentials') {
        S.libraryMetadataFailed.add(String(item.id));
      }
    }
  };
  await Promise.all([worker(), worker()]);
  if (changed && run === S.libraryMetadataRun && S.screen === 'library' && !libInTitle()) {
    renderLibraryCards(libVisibleItems());
    updateLibraryCount();
    resolveLibraryPosters(S.library);
  }
}
async function runLibraryScan(silent = false) {
  if (S.libraryScanning) return;
  S.libraryAutoScanAttempted = true;
  S.libraryScanning = true;
  S.libraryScanError = '';
  S.libraryScanProgress = null;
  updateLibraryToolbar();
  const results = $('#libResults');
  if (results) {
    results.setAttribute('aria-busy', 'true');
    if (!(S.library || []).length) { results.innerHTML = libEmptyHtml(); updateLibraryToolbar(); }
  }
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
        S.libraryScanned = true;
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
    resetLibraryCaches(); // files changed on disk: forget every cached gap analysis
    updateLibraryToolbar();
    await renderLibrary();
    refreshOpenLibraryTitle();
  }
}

const debouncedLibrarySearch = debounce(token => renderLibrary(token), 280);

// ---- title page ------------------------------------------------------------------------------------------------
// Opening a title swaps the Library list for a page of its own inside the same view. The list stays mounted, so its
// filters, search text and scroll position are exactly as they were when you come back. One history entry lets Back,
// Alt+Left and the mouse Back button return to the list; the "Library" link on the page always works as well.
let libTitleToken = 0, libNavSeq = 0; // libNavSeq changes whenever a title page opens or closes
const libInTitle = () => S.libraryTitleId != null;
const libSeasonLabel = n => (n === 0 ? 'Specials' : `Season ${n}`);

function libShowPane(showTitle) {
  const list = $('#libListScroll'), page = $('#libTitleScroll');
  if (!list || !page) return;
  if (showTitle) S.libraryListScroll = list.scrollTop; // read before the list is hidden
  list.hidden = showTitle;
  page.hidden = !showTitle;
  if (showTitle) page.scrollTop = 0; else list.scrollTop = S.libraryListScroll || 0;
}
function libPushTitleEntry(id) {
  try {
    const url = `${location.pathname}${location.search}#library/${encodeURIComponent(id)}`;
    const state = { libTitle: String(id) };
    if (S.libraryTitlePushed) history.replaceState(state, '', url); else history.pushState(state, '', url); // never stack two title entries
    S.libraryTitlePushed = true;
  } catch { /* history is best effort; the Library link on the page still goes back */ }
}
function openLibraryTitle(itemId, fromHistory = false, historyOrigin = false) {
  const item = libItemById(itemId) || (S.activeLibraryItem && String(S.activeLibraryItem.id) === String(itemId) ? S.activeLibraryItem : null); // the list may have been filtered since
  if (!item) return;
  if (!fromHistory) item.historyOrigin = !!historyOrigin;
  S.activeLibraryItem = item;
  S.libraryTitleId = item.id;
  ++libNavSeq;
  S.libraryTitleData = null;
  S.libraryTitleView = { season: null, filter: 'all', tab: 'episodes' };
  S.libraryEpisodeSelection = new Set();
  if (!fromHistory) libPushTitleEntry(item.id);
  $('#libTitlePage').innerHTML = libTitleShellHtml(item);
  libShowPane(true);
  libPaintTitleHead(item, null, null);
  loadPosters();
  const h1 = $('#ltTitle'); if (h1) h1.focus({ preventScroll: true }); // announces the new page and keeps keyboard users oriented
  loadLibraryTitle(item);
}
// Back from the page. Goes through history when we added an entry, so the stack stays in step with what is on screen.
function closeLibraryTitle() {
  if (!libInTitle()) return;
  if (S.libraryTitlePushed) {
    const seq = libNavSeq;
    history.back(); // popstate does the rest
    setTimeout(() => { if (seq === libNavSeq && libInTitle() && S.screen === 'library') leaveLibraryTitle(true); }, 300); // history refused: still go back, but only if nothing else has happened since
    return;
  }
  leaveLibraryTitle(true);
}
function leaveLibraryTitle(restoreFocus) {
  if (!libInTitle()) return;
  const id = S.libraryTitleId;
  ++libTitleToken; ++libNavSeq; // drop any episode request still in flight
  S.libraryTitleId = null; S.libraryTitleData = null;
  libShowPane(false);
  if (restoreFocus) {
    const card = $(`#libResults .lib-card-button[data-id="${CSS.escape(String(id))}"]`);
    if (card) card.focus(); // the card you came from, so Tab continues where you left off
  }
}
window.addEventListener('popstate', e => {
  const id = e.state && e.state.libTitle;
  S.libraryTitlePushed = !!id; // the current history entry is a title entry or it is not
  if (S.screen !== 'library') return;
  if (id) { if (String(S.libraryTitleId) !== String(id)) openLibraryTitle(id, true); }
  else {
    const cameFromHistory = !!(S.activeLibraryItem && S.activeLibraryItem.historyOrigin);
    leaveLibraryTitle(true);
    // A History detail page is hosted inside Library. Browser Back must return
    // to History, not strand the user on the Library list.
    if (cameFromHistory) go('history');
  }
});

function libTitleShellHtml(item) {
  const movie = libIsMovie(item), url = libPosterUrl(item);
  return `
    <nav class="lt-crumbs" aria-label="Breadcrumb">
      <ol>
        <li><a class="lt-back" href="${item.historyOrigin ? '#history' : '#library'}" data-act="${item.historyOrigin ? 'histback' : 'libback'}">${icon('chevron-left', 'sm')}${item.historyOrigin ? 'History' : 'Library'}</a></li>
        <li aria-current="page" title="${esc(item.title)}">${esc(item.title)}</li>
      </ol>
    </nav>
    <header class="lt-hero">
      <div class="lt-poster" data-lib-poster="${esc(item.id)}" aria-hidden="true">
        <span class="ph">${icon(movie ? 'film' : 'tv', 'xl')}</span>${url ? libPosterImg(url) : ''}
      </div>
      <div class="lt-info">
        <h1 id="ltTitle" tabindex="-1">${esc(item.title)}</h1>
        <p class="lt-meta" id="ltMeta"></p>
        <div class="lt-chips" id="ltChips"></div>
        <div class="lt-actions" id="ltActions"></div>
        ${item.path ? `<dl class="lt-where"><dt>Location</dt><dd>${esc(item.path)}</dd></dl>` : ''}
      </div>
    </header>
    <div id="ltBody" aria-busy="true"></div>`;
}
// Everything in the hero that depends on what was found on disk. `ins` is the gap analysis (series), `files` the movie files.
function libRatingText(value, scale = 10) {
  if (S.st.show_ratings === false || value == null || !Number.isFinite(Number(value)) || Number(value) <= 0) return '';
  // Ratings are always shown out of 10. A value that still carries a 5-point scale (not yet migrated) is doubled
  // for display, keeping its decimals (4.5/5 -> 9.0/10).
  const shown = Math.min(10, Number(scale) === 5 ? Number(value) * 2 : Number(value));
  const source = Number(scale) === 5 ? 'Tenrai / MyAnimeList episode poll score, shown out of 10' : 'Rating out of 10';
  return `<span class="lt-rating" title="${source}">★ ${shown.toFixed(1)}<small>/10</small></span>`;
}
function libPaintTitleHead(item, ins, files) {
  const movie = libIsMovie(item);
  const bits = [libCategoryLabel(item.category)];
  const rating = libRatingText(item.rating);
  if (rating) bits.push(rating);
  if (movie) { if (files) bits.push(files.length ? `${plural(files.length, 'file')} on disk` : 'No file on disk'); }
  else {
    bits.push(plural(Number(item.season_count) || 1, 'season'));
    if (ins) bits.push(`${plural(ins.have.length, 'episode')} on disk`);
  }
  $('#ltMeta').innerHTML = bits.join(' · ');
  $('#ltChips').innerHTML = ins ? libChipsHtml(ins) : libStatusHtml(item);
  const hasGaps = ins ? ins.gaps.length > 0 : libGapCount(item) > 0;
  const first = movie && files && files[0];
  $('#ltActions').innerHTML = [
    first ? `<button class="btn primary" type="button" data-act="playfile" data-path="${esc(first.file_path)}" aria-label="Play ${esc(item.title)}">${icon('play', 'sm')}Play</button>` : '',
    `<button class="btn${!first && hasGaps ? ' primary' : ''}" type="button" data-act="libsearchdl">${icon('search', 'sm')}Search in Download</button>`,
    item.path ? `<button class="btn" type="button" data-act="libopenfolder" aria-label="Open the folder for ${esc(item.title)}">${icon('folder-open', 'sm')}Open Folder</button>` : '',
    !item.historyOnly ? `<label class="sr-only" for="ltCategory">Category for ${esc(item.title)}</label><select id="ltCategory" class="select sm" data-act-change="libcategory" data-id="${esc(item.id)}" aria-label="Category for ${esc(item.title)}"><option value="auto" ${item.category_override ? '' : 'selected'}>Automatic</option><option value="anime" ${item.category === 'anime' && item.category_override ? 'selected' : ''}>Anime</option><option value="tv" ${item.category === 'tv' && item.category_override ? 'selected' : ''}>TV</option><option value="movie" ${item.category === 'movie' && item.category_override ? 'selected' : ''}>Movie</option></select>` : '',
    item.historyGroup ? `<button class="btn ghost danger" type="button" data-act="libhistoryremove">${icon('trash-2', 'sm')}Remove from History</button>` : '',
  ].join('');
}

const libTitleSkeletonHtml = () => `<div class="lt-section" aria-hidden="true"><div class="lt-skel"><div class="lt-skel-head"></div>${'<div class="lt-skel-row"></div>'.repeat(6)}</div></div><p class="sr-only" role="status">Loading episodes…</p>`;
const libTitleErrorHtml = (item, r) => `<div class="lt-section"><div class="lib-error" role="alert">${icon('alert')}<div><b>Could not load this title’s episodes.</b><div class="muted small">${esc((r && r.error) || 'The request failed. Your files have not been changed.')}</div></div><button class="btn sm" type="button" data-act="libtitleretry">Try Again</button></div></div>`;

function renderHistoryOnlyTitle(item, group, loadedEpisodes = null) {
  const episodes = loadedEpisodes || [];
  if (!loadedEpisodes) {
    for (const [season, values] of group.episodeBySeason.entries()) {
      for (const episode of values) episodes.push({ season_number: season, episode_number: episode, is_missing: true, is_future: false, episode_title: '' });
    }
  }
  if (libIsMovie(item)) {
    libPaintTitleHead(item, null, []);
    $('#ltBody').setAttribute('aria-busy', 'false');
    $('#ltBody').innerHTML = '<section class="lt-section"><p class="muted lt-none">This movie is recorded in your download history. The history record is available here; removing it will not delete any video file.</p></section>';
    return;
  }
  const ins = libAnalyze(item, episodes, [group]);
  const kindOf = new Map();
  ins.fresh.forEach(g => kindOf.set(g, 'fresh'));
  ins.earlier.forEach(g => kindOf.set(g, 'earlier'));
  ins.unknown.forEach(g => kindOf.set(g, 'unknown'));
  const rows = ins.gaps.map(g => ({ ...g, kind: kindOf.get(g) || 'unknown' })).sort(libBySE);
  const seasons = [...new Set(rows.map(x => x.season))].sort((a, b) => (a === 0) - (b === 0) || a - b);
  const v = S.libraryTitleView;
  if (v.season == null || !seasons.includes(v.season)) v.season = seasons[0] ?? null;
  S.libraryTitleData = { ins, rows, seasons, multi: seasons.length > 1 || (String(item.category || '').toLowerCase() === 'anime' && Number(item.season_count) > 1) };
  libPaintTitleHead(item, ins, null);
  $('#ltBody').setAttribute('aria-busy', 'false');
  $('#ltBody').innerHTML = libTitleBodyHtml(item, S.libraryTitleData);
  libRenderTitleList();
}

async function openHistoryTitleInLibrary(group) {
  // History details deliberately reuse the Library's full title page. Clear
  // Library-only filters first so a matched title is never hidden by an old filter.
  S.libraryCat = 'all'; S.librarySearch = ''; S.libraryMissingOnly = false;
  S.libraryTitlePushed = false;
  go('library'); // ensures the shared Library page shell and detail pane exist
  const requestId = ++S.libraryRequestId; // ignore the list request started by go()
  const result = await call('library_list', 'all', '');
  if (requestId !== S.libraryRequestId) return;
  if (!result || result.ok !== true) {
    toast((result && result.error) || 'Could not open this title in the Library.', 'err');
    go('history');
    return;
  }
  S.library = result.items || [];
  renderLibraryCards(libVisibleItems());
  updateLibraryToolbar(); updateLibraryCount();
  const wantedMovie = group.media_type === 'movie';
  const candidates = S.library.filter(item => libIsMovie(item) === wantedMovie)
    .map(item => ({ item, score: titleSimilarity(item.title, group.title) }))
    .sort((a, b) => b.score - a.score);
  const best = candidates[0];
  let item;
  if (best && best.score >= 0.90) {
    item = best.item;
    item.historyGroup = group;
    item.historyOrigin = true;
  } else {
    // A history item can exist without a current local file or Library row.
    // It still receives the same page layout and can be removed from History.
    item = {
      id: `history:${group.source}:${group.show_id}`,
      title: group.title,
      category: wantedMovie ? 'movie' : (group.media_type === 'anime' ? 'anime' : 'tv'),
      media_type: group.media_type,
      poster_url: group.poster_url || '',
      path: '', folder_path: '', episode_count: group.episodeCount || 0,
      season_count: group.episodeBySeason.size || 1,
      downloaded_episodes: 0, total_episodes: group.episodeCount || 0,
      missing_count: group.episodeCount || 0, missing_episodes: {},
      historyOnly: true, historyGroup: group, historyOrigin: true,
    };
  }
  S.activeLibraryItem = item;
  openLibraryTitle(item.id, false, true);
}

async function loadLibraryTitle(item, soft = false) {
  if (item && item.historyOnly && item.historyGroup) {
    const token = ++libTitleToken;
    const group = item.historyGroup;
    renderHistoryOnlyTitle(item, group);
    const r = await call('library_history_episodes', group.source, group.show_id, group.title, group.media_type);
    if (token !== libTitleToken || !$('#ltBody')?.isConnected) return;
    if (r && r.ok === true) {
      Object.assign(item, r.item || {});
      if (S.activeLibraryItem && String(S.activeLibraryItem.id) === String(item.id)) Object.assign(S.activeLibraryItem, r.item || {});
      renderHistoryOnlyTitle(item, group, r.episodes || []);
    }
    return;
  }
  const token = ++libTitleToken;
  const movie = libIsMovie(item);
  const body = $('#ltBody');
  if (!body) return;
  if (!soft) { body.setAttribute('aria-busy', 'true'); body.innerHTML = libTitleSkeletonHtml(); }
  const [r, groups] = await Promise.all([call('library_episodes', item.id), loadLibraryHistory()]);
  if (token !== libTitleToken || !body.isConnected) return; // closed, or another title opened, while loading
  body.setAttribute('aria-busy', 'false');
  if (!r || r.ok !== true) { libPaintTitleHead(item, null, null); body.innerHTML = libTitleErrorHtml(item, r); return; }
  if (r.item) {
    Object.assign(item, r.item);
    if (S.activeLibraryItem && String(S.activeLibraryItem.id) === String(item.id)) Object.assign(S.activeLibraryItem, r.item);
    const stored = libItemById(item.id); if (stored && stored !== item) Object.assign(stored, r.item);
    renderLibraryCards(libVisibleItems());
  }
  item.historyGroup = libHistoryMatch(item, groups);
  const currentIsMovie = libIsMovie(item);
  if (currentIsMovie) {
    const files = (r.episodes || []).filter(e => !e.is_missing && e.file_path);
    S.libraryTitleData = { files };
    libPaintTitleHead(item, null, files);
    body.innerHTML = libMovieBodyHtml(item, files);
    return;
  }
  const ins = libAnalyze(item, r.episodes, groups);
  libStoreInsight(item, ins); refreshLibraryCard(item); // the card behind this page learns what we just worked out
  const kindOf = new Map();
  ins.fresh.forEach(g => kindOf.set(g, 'fresh')); ins.earlier.forEach(g => kindOf.set(g, 'earlier')); ins.unknown.forEach(g => kindOf.set(g, 'unknown'));
  const rows = [
    ...ins.have.map(h => ({ ...h, kind: 'have' })),
    ...ins.gaps.map(g => ({ ...g, kind: kindOf.get(g) || 'unknown' })),
    ...ins.upcoming.map(g => ({ ...g, kind: 'upcoming' })),
  ].sort(libBySE);
  const rowSeasons = rows.map(x => x.season);
  const relationSeasons = String(item.category || '').toLowerCase() === 'anime'
    ? (Array.isArray(item.anime_relations) ? item.anime_relations : []).filter(x => x && x.kind !== 'movie' && Number(x.season_number) > 0).map(x => Number(x.season_number))
    : [];
  const seasons = [...new Set([...rowSeasons, ...relationSeasons])].sort((a, b) => (a === 0) - (b === 0) || a - b); // Specials last
  const v = S.libraryTitleView;
  const currentAnimeSeason = Number(item.anime_tmdb_season || (item.anime_relations || []).find(x => x && x.is_current)?.season_number || 0);
  if (v.season == null || !seasons.includes(v.season)) v.season = (currentAnimeSeason && seasons.includes(currentAnimeSeason)) ? currentAnimeSeason : (seasons[0] ?? null);
  const movies = String(item.category || '').toLowerCase() === 'anime'
    ? (Array.isArray(item.anime_relations) ? item.anime_relations : []).filter(x => x && x.kind === 'movie' && String(x.title || '').trim())
        .sort((a, b) => (Number(a.year) || 9999) - (Number(b.year) || 9999) || String(a.title).localeCompare(String(b.title)))
    : [];
  if (v.tab === 'movies' && !movies.length) v.tab = 'episodes';
  S.libraryTitleData = { ins, rows, seasons, movies, multi: seasons.length > 1 || (String(item.category || '').toLowerCase() === 'anime' && Number(item.season_count) > 1) };
  libPaintTitleHead(item, ins, null);
  body.innerHTML = libTitleBodyHtml(item, S.libraryTitleData);
  libRenderTitleList();
}
// After a rescan the files on disk may have changed: reload quietly, keeping the season and filter you picked.
function refreshOpenLibraryTitle() {
  if (!libInTitle()) return;
  const fresh = libItemById(S.libraryTitleId);
  if (fresh) S.activeLibraryItem = fresh;
  loadLibraryTitle(S.activeLibraryItem, true);
}

function libMovieBodyHtml(item, files) {
  if (!files.length) return `<section class="lt-section"><p class="muted lt-none">No video file is on disk for this movie right now. Use Search in Download to get it again.</p></section>`;
  return `<section class="lt-section" aria-labelledby="ltEpHead"><div class="section-head"><h2 id="ltEpHead">Files</h2></div>
    <ul class="lt-list" id="ltList" role="list">${files.map(f => `<li class="lt-ep"><span class="lt-ep-name" title="${esc(f.file_name || '')}">${esc(f.file_name || 'Movie file')}</span>
      <button class="btn sm lib-play" type="button" data-act="playfile" data-path="${esc(f.file_path)}" aria-label="Play ${esc(f.file_name || item.title)}">${icon('play', 'sm')}Play</button></li>`).join('')}</ul></section>`;
}
function libTitleBodyHtml(item, d) {
  const { ins, rows, seasons, movies = [], multi } = d, v = S.libraryTitleView;
  let h = '';
  const selectedSeason = v.season == null ? (seasons[0] ?? 1) : v.season;
  const seasonRating = rows.find(r => r.season === selectedSeason && r.seasonRating > 0)?.seasonRating;
  if (S.st.show_ratings !== false && seasonRating > 0) {
    const ratingLabel = String(item.category || '').toLowerCase() === 'anime' ? 'Anime rating' : 'Season rating';
    h += `<div class="lt-season-rating" aria-label="${ratingLabel}">${ratingLabel} ${libRatingText(seasonRating)}</div>`;
  }
  if (ins.gaps.length) {
    const line = (cls, ic, label, list, tip) => list.length ? `
      <li class="${cls}"><span class="lib-gap-ic">${icon(ic, 'sm')}</span><span><b>${label}</b> <span class="lib-gap-eps">${esc(libRangeText(list, multi))}</span><span class="small muted lib-gap-tip">${esc(tip)}</span></span></li>` : '';
    h += `<section class="lib-gaps lt-gaps" aria-labelledby="ltGapsHead">
      <h2 id="ltGapsHead">Not on disk <span class="muted">· ${ins.gaps.length}</span></h2>
      <ul>${line('info', 'info', 'Not downloaded yet', ins.fresh, LIB_TIPS.fresh)}${line('', 'clock', 'Downloaded earlier', ins.earlier, LIB_TIPS.earlier)}${line('', 'circle', 'No file found', ins.unknown, 'Couldn’t check these against your download history, so they may have been downloaded earlier.')}</ul>
    </section>`;
  }
  const noFilesNote = !ins.have.length ? '<p class="muted lt-none">No episode files are on disk for this title right now. The list below still shows the episodes recorded for this season.</p>' : '';
  if (ins.upcoming.length) {
    h += `<section class="lt-section"><p class="small muted">${plural(ins.upcoming.length, 'upcoming episode')} are listed from season metadata and are not counted as missed downloads.</p></section>`;
  }
  const gapSeasons = new Set(rows.filter(r => r.kind !== 'have').map(r => r.season));
  let seasonCtl = '';
  if (seasons.length > 1 || movies.length) {
    const label = n => `${libSeasonLabel(n)}${gapSeasons.has(n) ? '<i class="lt-gapdot" title="Has episodes not on disk"></i>' : ''}`;
    const aria = n => `${libSeasonLabel(n)}${gapSeasons.has(n) ? ', has episodes not on disk' : ''}`;
    seasonCtl = seasons.length <= 6
      ? `<div class="seg" id="ltSeasonGroup" role="radiogroup" aria-label="Season">${seasons.map(n => `<button type="button" role="radio" tabindex="${v.tab === 'episodes' && n === v.season ? 0 : -1}" aria-checked="${v.tab === 'episodes' && n === v.season}" aria-label="${esc(aria(n))}" data-act="libseason" data-v="${n}">${label(n)}</button>`).join('')}${movies.length ? `<button type="button" role="radio" tabindex="${v.tab === 'movies' ? 0 : -1}" aria-checked="${v.tab === 'movies'}" data-act="libmovies" data-v="movies">Movies</button>` : ''}</div>`
      : `<div class="lt-season-select-wrap"><select class="select" id="ltSeasonSelect" aria-label="Season">${seasons.map(n => `<option value="${n}" ${n === v.season ? 'selected' : ''}>${libSeasonLabel(n)}${gapSeasons.has(n) ? ' (has gaps)' : ''}</option>`).join('')}</select>${movies.length ? `<div class="seg"><button type="button" data-act="libmovies" data-v="movies" aria-pressed="${v.tab === 'movies'}">Movies</button></div>` : ''}</div>`;
  }
  const filters = [['all', 'All'], ['have', 'On disk'], ['gaps', 'Not on disk']];
  const filterCtl = (ins.gaps.length || ins.upcoming.length)
    ? `<div class="seg lt-filter" id="ltFilterGroup" role="radiogroup" aria-label="Show episodes">${filters.map(([k, l]) => `<button type="button" role="radio" tabindex="${k === v.filter ? 0 : -1}" aria-checked="${k === v.filter}" data-act="libfilter" data-v="${k}">${l}</button>`).join('')}</div>` : '';
  const episodeHeading = v.tab === 'movies' ? 'Movies' : (multi && v.season != null ? `${libSeasonLabel(v.season)} episodes` : 'Episodes');
  return h + `<section class="lt-section" aria-labelledby="ltEpHead">
    <div class="section-head"><h2 id="ltEpHead">${esc(episodeHeading)}</h2><div class="count-badge" id="ltCount" role="status" aria-atomic="true"></div></div>
    <div class="lt-bulkbar" id="ltBulkbar" role="toolbar" aria-label="Selected episode actions" hidden></div>
    ${seasonCtl || filterCtl ? `<div class="lt-controls">${seasonCtl}${v.tab === 'episodes' ? filterCtl : ''}</div>` : ''}
    ${v.tab === 'episodes' ? noFilesNote : ''}
    <ul class="lt-list" id="ltList" role="list"></ul>
  </section>`;
}
function libTitleRowHtml(r, multi) {
  const no = `<span class="lt-ep-no">E${pad2(r.episode)}</span>`;
  const rating = libRatingText(r.rating, r.ratingScale);
  if (r.kind === 'have') {
    const selected = S.libraryEpisodeSelection.has(`${r.season}:${r.episode}`);
    return `<li class="lt-ep lt-selectable${selected ? ' is-selected' : ''}"><label class="lt-row-select"><input type="checkbox" data-act="libtoggleepisode" data-season="${r.season}" data-episode="${r.episode}" aria-label="Select ${esc(libSeasonLabel(r.season))} episode ${r.episode}" ${selected ? 'checked' : ''}><span></span></label>${no}<span class="lt-ep-name" title="${esc(r.name || `Episode ${r.episode}`)}">${esc(r.name || `Episode ${r.episode}`)}</span>${rating}
      ${r.path ? `<button class="btn sm lib-play" type="button" data-act="playfile" data-path="${esc(r.path)}" aria-label="Play ${multi ? `${libSeasonLabel(r.season).toLowerCase()} ` : ''}episode ${r.episode}">${icon('play', 'sm')}Play</button>` : ''}
      ${r.path && r.episodeId != null ? `<button class="btn sm danger lib-delete" type="button" data-act="libdeleteepisode" data-episode-id="${r.episodeId}" data-episode-number="${r.episode}" aria-label="Delete episode ${r.episode} from disk" title="Delete file; keep its Library history">${icon('trash-2', 'sm')}Delete</button>` : ''}</li>`;
  }
  const [cls, ic, text, tip] = { fresh: ['info', 'info', 'Not downloaded yet', LIB_TIPS.fresh], earlier: ['', 'clock', 'Downloaded earlier', LIB_TIPS.earlier], unknown: ['', 'circle', 'No file found', LIB_TIPS.unknown], upcoming: ['', 'calendar-clock', 'Not aired yet', 'This episode has a future release date.'] }[r.kind];
  const selected = S.libraryEpisodeSelection.has(`${r.season}:${r.episode}`);
  return `<li class="lt-ep gap lt-selectable${selected ? ' is-selected' : ''}"><label class="lt-row-select"><input type="checkbox" data-act="libtoggleepisode" data-season="${r.season}" data-episode="${r.episode}" aria-label="Select ${esc(libSeasonLabel(r.season))} episode ${r.episode}" ${selected ? 'checked' : ''}><span></span></label>${no}<span class="lt-ep-name"><span class="lt-episode-title" title="${esc(r.name || `Episode ${r.episode}`)}">${esc(r.name || `Episode ${r.episode}`)}</span><span class="pill ${cls}" title="${esc(tip)}">${icon(ic, 'sm')}${text}</span></span>${rating}</li>`;
}
// Re-draws only the rows and the count, so the season and filter controls keep keyboard focus.
function libRenderTitleList() {
  const d = S.libraryTitleData, list = $('#ltList'), count = $('#ltCount');
  if (!d || !d.rows || !list) return;
  const v = S.libraryTitleView;
  const heading = $('#ltEpHead');
  if (v.tab === 'movies') {
    const movies = d.movies || [];
    if (heading) heading.textContent = 'Movies';
    if (count) count.textContent = `${movies.length} ${movies.length === 1 ? 'movie' : 'movies'}`;
    list.classList.add('lt-movie-grid');
    list.classList.remove('lt-list');
    list.innerHTML = movies.length ? movies.map(m => {
      const title = String(m.title || 'Untitled movie');
      const relation = String(m.relation || 'RELATED').replaceAll('_', ' ').toLowerCase().replace(/\b\w/g, c => c.toUpperCase());
      const rating = Number(m.rating);
      const poster = String(m.poster || '').trim();
      const meta = [
        m.year ? `<span class="lt-movie-meta-chip">${icon('calendar', 'sm')}${esc(m.year)}</span>` : '',
        Number.isFinite(rating) && rating > 0 ? `<span class="lt-movie-meta-chip lt-movie-rating">${icon('star', 'sm')}${rating.toFixed(1)}/10</span>` : '',
      ].filter(Boolean).join('');
      return `<li class="lt-movie-card">
        <div class="lt-movie-poster"><span class="ph" aria-hidden="true">${icon('film', 'xl')}</span>${poster ? `<img data-remote="${esc(poster)}" alt="Poster for ${esc(title)}" loading="lazy">` : ''}<span class="lt-movie-format">Movie</span></div>
        <div class="lt-movie-content"><h3 class="lt-movie-title" title="${esc(title)}">${esc(title)}</h3>
          <div class="lt-movie-meta">${meta || '<span class="muted small">Release details unavailable</span>'}</div>
          <span class="lt-movie-relation">${esc(relation)}</span>
        </div>
      </li>`;
    }).join('') : '<li class="lt-empty">No related movies found.</li>';
    if (movies.length) loadPosters();
    return;
  }
  list.classList.remove('lt-movie-grid');
  list.classList.add('lt-list');
  if (heading) heading.textContent = d.multi && v.season != null ? `${libSeasonLabel(v.season)} episodes` : 'Episodes';
  const inSeason = d.rows.filter(r => v.season == null || r.season === v.season);
  const have = inSeason.filter(r => r.kind === 'have').length;
  const upcoming = inSeason.filter(r => r.kind === 'upcoming').length;
  const gaps = inSeason.filter(r => r.kind !== 'have' && r.kind !== 'upcoming').length;
  const shown = inSeason.filter(r => v.filter === 'all' || (v.filter === 'have') === (r.kind === 'have'));
  if (count) count.textContent = `${have} on disk${gaps ? ` · ${gaps} not downloaded` : ''}${upcoming ? ` · ${upcoming} upcoming` : ''}`;
  list.innerHTML = shown.length ? shown.map(r => libTitleRowHtml(r, d.multi)).join('')
    : `<li class="lt-empty">${v.filter === 'gaps' ? 'Every released episode in this season is on disk.' : 'No episodes from this season are on disk.'}</li>`;
  const visibleKeys = new Set(shown.map(r => `${r.season}:${r.episode}`));
  S.libraryEpisodeSelection = new Set([...S.libraryEpisodeSelection].filter(key => visibleKeys.has(key)));
  const selectedRows = shown.filter(r => S.libraryEpisodeSelection.has(`${r.season}:${r.episode}`));
  const deletable = selectedRows.filter(r => r.kind === 'have' && r.path && r.episodeId != null).length;
  const downloadable = selectedRows.filter(r => r.kind !== 'have' && r.kind !== 'upcoming').length;
  const bulk = $('#ltBulkbar');
  if (bulk) {
    bulk.hidden = selectedRows.length === 0;
    bulk.innerHTML = selectedRows.length ? `<span class="lt-bulk-count" role="status">${selectedRows.length} selected</span><button class="btn sm" type="button" data-act="libselectdownload" ${downloadable && !S.libraryDownloadPending ? '' : 'disabled'} title="${downloadable ? 'Queue the selected episodes for download' : 'Select episodes that are not on disk to download'}">${icon('download','sm')}${S.libraryDownloadPending ? 'Queuing…' : `Download${downloadable ? ` (${downloadable})` : ''}`}</button><button class="btn sm danger" type="button" data-act="libselectdelete" ${deletable ? '' : 'disabled'} title="${deletable ? `Delete ${deletable} selected files` : 'Select episodes that are on disk to delete files'}">${icon('trash-2','sm')}Delete${deletable ? ` (${deletable})` : ''}</button><button class="btn sm ghost" type="button" data-act="libselectclear">Cancel</button>` : '';
  }
}
function libSetSeg(group, value) {
  if (!group) return;
  $$('[role=radio]', group).forEach(b => { const on = b.dataset.v === String(value); b.setAttribute('aria-checked', String(on)); b.tabIndex = on ? 0 : -1; });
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
function histLatest(g) {
  if (g.media_type === 'movie' || !g.episodeBySeason.size) return '';
  const seasons = [...g.episodeBySeason.keys()].sort((a, b) => a - b), s = seasons[seasons.length - 1];
  const e = Math.max(...g.episodeBySeason.get(s));
  return seasons.length > 1 || s !== 1 ? `Latest: S${pad2(s)}E${pad2(e)}` : `Latest: Episode ${e}`;
}
function ensureHistoryShell() {
  const page = $('#historyPage'); if (!page) return null;
  if (!$('#historyResults', page)) {
    page.innerHTML = `
      <header class="page-head">
        <h1 tabindex="-1">Download History</h1>
        <p class="muted">Shows you have downloaded. Removing one here only removes its history record; your video files are never deleted.</p>
        <div class="hw-toolbar">
          <div class="pills-row" id="historyPills" role="group" aria-label="Filter history by source">
            <button type="button" class="pill-btn" data-act="histsrc" data-src="all" aria-pressed="false">All <span class="n"></span></button>
            <button type="button" class="pill-btn" data-act="histsrc" data-src="wit" aria-pressed="false">WitAnime <span class="n"></span></button>
            <button type="button" class="pill-btn" data-act="histsrc" data-src="idx" aria-pressed="false">111477 <span class="n"></span></button>
          </div>
          <form id="historySearchForm" class="hw-search-form" role="search">
            <label class="sr-only" for="historySearch">Search download history</label>
            <input class="input sm" type="search" id="historySearch" placeholder="Search by title…" value="${esc(S.history.search || '')}" autocomplete="off" spellcheck="false">
            <button class="btn sm" id="historyClearSearch" type="button" data-act="historyclearsearch" aria-label="Clear history search" ${S.history.search ? '' : 'hidden'}>Clear</button>
          </form>
          <div class="hw-sort">
            <label class="small muted" for="historySort">Sort by</label>
            <select class="select sm" id="historySort">
              <option value="recent">Most Recent</option>
              <option value="title">Title (A–Z)</option>
              <option value="episodes">Most Episodes</option>
            </select>
          </div>
        </div>
        <div id="historySummary" class="small muted hw-status" role="status" aria-live="polite" aria-atomic="true"></div>
      </header>
      <section id="historyResults" aria-live="off" aria-busy="false"></section>
    `;
  }
  return page;
}
function histCardHtml(g, gi) {
  const isMovie = g.media_type === 'movie', last = relTimeParts(g.last_downloaded), latest = histLatest(g);
  const kind = (g.poster_url || '').includes('image.tmdb.org') ? 'tmdb' : 'wit';
  const meta = isMovie ? 'Movie downloaded' : `${plural(g.episodeCount, 'episode')} downloaded`;
  const label = `${g.title}. ${meta}${latest ? `. ${latest}` : ''}${last ? `. Last download ${last.text}` : ''}. Open details`;
  return `
    <article class="media-card history-media-card" data-gi="${gi}">
      <button class="hw-card-button" type="button" data-act="histdetail" data-gi="${gi}" data-key="hist-${gi}" aria-label="${esc(label)}">
        <span class="poster" id="historyPoster${gi}"><span class="ph">${icon(isMovie ? 'film' : 'tv', 'xl')}</span>${g.poster_url ? `<img data-remote="${esc(g.poster_url)}" data-kind="${kind}" alt="">` : ''}<span class="badge">${esc(srcName(g.source))}</span></span>
        <span class="content">
          <span class="title" title="${esc(g.title)}">${esc(g.title)}</span>
          <span class="muted small">${esc(meta)}${latest ? ` · ${esc(latest.replace('Latest: ', 'up to '))}` : ''}</span>
          <span class="muted small" ${last ? `title="${esc(last.full)}"` : ''}>${last ? `Last download ${esc(last.text)}` : 'Download date unavailable'}</span>
        </span>
      </button>
    </article>`;
}
function renderHistoryGroups(groups) {
  const page = ensureHistoryShell(); if (!page) return;
  const episodeTotal = groups.filter(g => g.media_type !== 'movie').reduce((n, g) => n + g.episodeCount, 0);
  const query = (S.history.search || '').trim().toLocaleLowerCase();
  const counts = { all: groups.length, wit: 0, idx: 0 }; groups.forEach(g => { if (g.source in counts) counts[g.source]++; });
  $$('#historyPills [data-src]').forEach(b => {
    const on = b.dataset.src === S.history.src; b.classList.toggle('active', on); b.setAttribute('aria-pressed', String(on));
    const n = $('.n', b); if (n) n.textContent = groups.length ? counts[b.dataset.src] : '';
  });
  const input = $('#historySearch'); if (input && input.value !== S.history.search) input.value = S.history.search;
  const sort = $('#historySort'); if (sort) sort.value = S.history.sort;
  const clear = $('#historyClearSearch'); if (clear) clear.hidden = !S.history.search;
  let visible = groups.filter(g => (S.history.src === 'all' || g.source === S.history.src) && (!query || `${g.title} ${srcName(g.source)}`.toLocaleLowerCase().includes(query)));
  if (S.history.sort === 'title') visible.sort((a, b) => hwCollator.compare(a.title, b.title));
  else if (S.history.sort === 'episodes') visible.sort((a, b) => b.episodeCount - a.episodeCount || b.last_downloaded - a.last_downloaded);
  else visible.sort((a, b) => b.last_downloaded - a.last_downloaded || hwCollator.compare(a.title, b.title));
  const summary = $('#historySummary');
  if (summary) summary.textContent = groups.length ? `${visible.length === groups.length ? plural(groups.length, 'show') : `Showing ${visible.length} of ${plural(groups.length, 'show')}`} · ${plural(episodeTotal, 'episode')} downloaded` : '';
  const results = $('#historyResults'); if (!results) return;
  if (!visible.length) {
    const clearBtn = `<button class="btn" type="button" data-act="histclearfilters">Clear Filters</button>`;
    results.innerHTML = groups.length
      ? `<div class="panel empty"><div class="ico">${icon('search', 'lg')}</div><h3>${S.history.search ? `No history matches “${esc(S.history.search)}”` : 'Nothing here'}</h3><p>Try another title, or show all sources.</p><div class="hw-empty-actions">${clearBtn}</div></div>`
      : `<div class="panel empty"><div class="ico">${icon('clock', 'lg')}</div><h3>No history yet</h3><p>Shows you download will appear here, so you can see what you have and pick up where you left off.</p><div class="hw-empty-actions"><button class="btn primary" type="button" data-act="nav" data-to="new">${icon('search', 'sm')}Find a Show</button></div></div>`;
    return;
  }
  results.innerHTML = `<div class="cards-grid hw-grid">${visible.map(g => histCardHtml(g, (S.history.groups || []).indexOf(g))).join('')}</div>`;
  loadPosters();
}
async function loadMissingHistoryPosters(groups) {
  for (let i=0; i<Math.min(groups.length, 30); i++) {
    const group=groups[i];
    if (group.poster_url || !group.title || group.source === 'wit' || String(group.media_type || '').toLowerCase() === 'anime') continue;
    const res=await call('tmdb_search',group.title);
    if (!res || !res.ok) continue;
    const wantedKinds=group.source==='wit'?['tv']:['movie','tv'];
    const matches=(res.results||[]).filter(x=>wantedKinds.includes(x.media_type)).map(x=>({...x,matchScore:titleSimilarity(x.title,group.title),typePreference:x.media_type===group.media_type?1:0})).sort((a,b)=>b.matchScore-a.matchScore || b.typePreference-a.typePreference);
    const best=matches[0];
    if (!best || best.matchScore<0.78 || !best.poster) continue;
    group.poster_url=best.poster;
    const box=$(`#historyPoster${i}`);
    if (box && !box.querySelector('img')) { box.insertAdjacentHTML('afterbegin', `<img data-remote="${esc(best.poster)}" data-kind="tmdb" alt="">`); loadPosters(); }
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
      top.innerHTML = `<header class="page-head"><h1>Download Progress</h1></header><div class="panel empty"><div class="ico">${icon('download', 'lg')}</div><h3>Nothing is downloading</h3><p>When you start a download, you can follow its progress here.</p><div style="margin-top:16px"><button class="btn primary" data-act="nav" data-to="new">${icon('plus', 'sm')}New Download</button></div></div>`;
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
      <header class="page-head"><h1>Download Progress</h1></header>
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
      <h2>Appearance</h2>
      <div class="panel">
        ${row('Mode', 'Light, dark, or follow your Windows setting.', seg('theme', [['light', 'Light'], ['dark', 'Dark'], ['system', 'Same as Windows']]))}
        ${row('Show ratings', 'Display ratings for shows, seasons, and individual episodes in the Library.', sw('show_ratings'))}
        <div class="palette-block"><div class="lbl" id="paletteLbl">Color theme</div><div class="desc">Pick the colors that are easiest on your eyes. Changes apply instantly.</div>
          <div class="palette-grid" id="paletteGrid" role="radiogroup" aria-labelledby="paletteLbl">${paletteGridHtml()}</div></div>
      </div>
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

        <div class="set-group" style="margin-bottom:0">
          <h3 style="font-size:14px;margin-bottom:8px">Application Updates</h3>
          <div class="panel">
            ${row('WitAnime version', 'Check GitHub for the latest stable release whenever you want.', `<div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap"><button type="button" class="btn sm" data-act="manualupdatecheck">${icon('refresh-cw', 'sm')}Check for updates</button><button type="button" class="btn primary sm" id="manualUpdateInstall" data-act="updateinstall" hidden>Install update</button><span id="manualUpdateStatus" class="credential-status small muted" role="status" aria-live="polite">Automatic checks run when the app starts.</span></div>`)}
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
    const install = $('#manualUpdateInstall'); if (install) install.hidden = true;
    if (version) await call('update_dismiss', version);
    S.updateInfo = null;
    const box = $('#updateBanner'); if (box) box.hidden = true;
  },
  async manualupdatecheck(el) {
    const status = $('#manualUpdateStatus');
    if (el.dataset.pending === 'true') return;
    el.disabled = true; el.dataset.pending = 'true';
    if (status) { status.textContent = 'Checking GitHub Releases…'; status.className = 'credential-status small muted'; }
    try {
      const r = await call('update_check', true);
      if (r && r.ok && r.available) {
        showUpdateBanner(r);
        const install = $('#manualUpdateInstall'); if (install) install.hidden = false;
        if (status) { status.textContent = `Version ${r.latest_version} is available.`; status.className = 'credential-status small success'; }
      } else if (r && r.ok) {
        const install = $('#manualUpdateInstall'); if (install) install.hidden = true;
        if (status) { status.textContent = r.dismissed ? `Version ${r.latest_version} was dismissed.` : `You’re up to date (${r.current_version || S.meta?.version || 'current version'}).`; status.className = 'credential-status small success'; }
      } else {
        const install = $('#manualUpdateInstall'); if (install) install.hidden = true;
        if (status) { status.textContent = (r && r.error) || 'Could not check for updates.'; status.className = 'credential-status small error'; }
      }
    } catch (err) {
      if (status) { status.textContent = `Could not check for updates: ${err && err.message || err}`; status.className = 'credential-status small error'; }
    } finally {
      if (el.isConnected) { el.disabled = false; delete el.dataset.pending; }
    }
  },
  witcard: el => witPick(+el.dataset.i),
  witchange: () => clearActiveShow(),
  witretry: () => witSearch(),
  witmeta: el => witPickMeta(+el.dataset.i),
  witdirectsearch: () => { const W = S.wit, q = W.query || ($('#mainQuery').value || '').trim(); if (q) { const inp = $('#mainQuery'); if (inp) inp.value = q; witSearch(q, { direct: true }); } },
  witcancel() {
    const W = S.wit; ++W.tok; clearWitSlowTimer(); W.opening = null; W.resolving = null;
    W.phase = W.results.length ? 'results' : 'idle'; renderMainResults();
    const q = $('#mainQuery'); if (q) q.focus();
    toast('Search cancelled.', '', 2200);
  },
  async witchoose(el) {
    const W = S.wit, ch = W.choice, c = ch && (ch.candidates || [])[+el.dataset.i]; if (!c || el.dataset.pending === 'true') return;
    el.dataset.pending = 'true'; el.disabled = true;
    const tok = ++W.tok;
    try {
      const r = await callTimeout('wit_choose', 45000, ch.meta, c.kind || 'anime', c.slug);
      if (tok !== W.tok) return;
      if (!r || !r.ok) { toast((r && r.error) || 'Could not open that page.', 'err', 6500); return; }
      await witOpenAnime(r.anime, ch.meta);
    } finally { if (el.isConnected) { el.disabled = false; delete el.dataset.pending; } }
  },
  witchoicecancel() { S.wit.choice = null; renderMainResults(); },
  witdirect() {
    const W = S.wit, t = (W.choice && W.choice.meta && W.choice.meta.title) || W.query || '';
    W.choice = null; const q = $('#mainQuery'); if (q) q.value = t; witSearch(t, { direct: true });
  },
  witrecent(el) { const t = recentSearches()[+el.dataset.i]; if (t) { const q = $('#mainQuery'); if (q) q.value = t; witSearch(t); } },
  witclearrecent() { set({ wit_recent_searches: [] }); renderMainResults(); toast('Recent searches cleared.', '', 2200); },
  tmdbcard: el => tmdbPick(+el.dataset.i),
  animecard: el => animePick(el.dataset.provider, +el.dataset.i),
  animeretry: () => { const q = S.idx.tm.q; if (q) animeSearch(q); },
  animechange() { const I = S.idx; I.tm.animeRef = null; I.tm.tok++; I.tm.phase = 'results'; renderAll(); },
  tmdbretry: () => { const q = S.idx.tm.q; if (q) tmdbSearch(q); },
  tmdbchange() { const I = S.idx; I.tm.ref = null; I.tm.related = null; I.tm.tok++; resetIdxChoice(); I.tm.phase = I.tm.results.length ? 'results' : 'idle'; renderAll(); },
  collectionall() { S.idx.tm.collectionOnly=false; renderTmdbRelated(); },
  collectionselected() { S.idx.tm.collectionOnly=true; renderTmdbRelated(); },
  relatedopen(el) { const m=(S.idx.tm.related && S.idx.tm.related.movies || [])[+el.dataset.i]; if(m) tmdbPickRelated(m); },
  recommendopen(el) { const m=(S.idx.tm.related && S.idx.tm.related.items || [])[+el.dataset.i]; if(m) tmdbPickRelated(m); },
  witrecommendopen(el) { const m = (S.wit.related && S.wit.related.items || [])[+el.dataset.i]; if (m && m.title) witResolveRecommendation(m); },
  recscroll(el) { const track=document.getElementById(el.dataset.track); if(track) track.scrollBy({left:(Number(el.dataset.dir)||1)*Math.max(240,track.clientWidth*.8),behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth'}); },
  historyclearsearch() { S.history.search = ''; if ($('#historySearch')) $('#historySearch').value = ''; renderHistoryGroups(S.history.groups || []); const input = $('#historySearch'); if (input) input.focus(); },
  historyretry: () => renderHistory(),
  wlfilter: el => { S.watchlistFilter = el.dataset.f; wlPaint(); },
  wlretry: () => renderWatchlist(),
  wldownload(el) {
    const item = (S.watchlist || []).find(x => String(x.id) === String(el.dataset.id)); if (!item) return;
    findOnDownload(item.source, item.url || item.title);
  },
  histsrc: el => { S.history.src = el.dataset.src; renderHistoryGroups(S.history.groups || []); },
  histclearfilters: () => { S.history.src = 'all'; S.history.search = ''; renderHistoryGroups(S.history.groups || []); },
  histdetail(el) { const g = (S.history.groups || [])[+el.dataset.gi]; if (g) openHistoryTitleInLibrary(g); },
  idxclassic() { const q = S.idx.tm.q || ($('#mainQuery').value || '').trim(); if (q) $('#mainQuery').value = q; S.idx.tm.ref = null; S.idx.tm.animeRef = null; S.idx.tm.phase = 'idle'; S.idx.tm.tok++; startFind(q); },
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
  setpalette(el) {
    set({ palette: el.dataset.id });
    applyTheme();
    const group = el.closest('[role=radiogroup]');
    if (group) [...group.querySelectorAll('[role=radio]')].forEach(radio => {
      const checked = radio === el; radio.setAttribute('aria-checked', String(checked)); radio.tabIndex = checked ? 0 : -1;
    });
    el.focus({ preventScroll: true });
  },
  setseg(el) {
    const k = el.dataset.key, group = el.closest('[role=radiogroup]');
    set({ [k]: el.dataset.v });
    if (group) [...group.querySelectorAll('[role=radio]')].forEach(radio => {
      const checked = radio === el; radio.setAttribute('aria-checked', String(checked)); radio.tabIndex = checked ? 0 : -1;
    });
    if (k === 'theme') { applyTheme(); const g = $('#paletteGrid'); if (g) g.innerHTML = paletteGridHtml(); }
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
        if (r.has_new) toast(`New episodes for ${r.title}: ${wlEpisodeText(r.new_episodes) || r.new_count}.`, 'ok', 5000);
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
        const n = (r.results || []).filter(x => x.has_new).length, total = (r.results || []).length || (S.watchlist || []).length;
        S.watchlistNote = `Checked ${plural(total, 'show')} at ${new Intl.DateTimeFormat(undefined, { timeStyle: 'short' }).format(new Date())}`;
        if (n > 0) toast(`Found new episodes for ${plural(n, 'show')}.`, 'ok', 4000);
        else toast('Everything is up to date.', 'info', 3000);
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
  qretry(el) { return runQueueAction('queue_retry', [el.dataset.id], el, 'Back in the queue. It will start when its turn comes.'); },
  qmenu(el) { openQueueMenu(el); },
  async qcancel(el) {
    const item = S.queue.find(x => String(x.id) === String(el.dataset.id));
    if (item && item.status === 'running') {
      const yes = await confirmDialog({ title: 'Cancel this download?', message: `Cancel ${item.title}? The file being downloaded may be incomplete; episodes that already finished are kept. The entry stays in the queue so you can retry it or remove it.`, ok: 'Cancel Download', danger: true });
      if (!yes) return;
    }
    return runQueueAction('queue_cancel', [el.dataset.id], el, 'Download cancelled. You can retry it or remove it from the queue.');
  },
  async qremove(el) {
    closeQueueMenu(false);
    const item = S.queue.find(x => String(x.id) === String(el.dataset.id));
    const running = item && item.status === 'running';
    const yes = await confirmDialog({ title: 'Remove this from the queue?',
      message: `${item ? item.title + ': ' : ''}${running ? 'The running download will be stopped and the entry removed. ' : 'The entry will be removed. '}Files that were already downloaded stay on your disk; only the queue entry is removed.`,
      ok: 'Remove From Queue', danger: true });
    if (!yes) return;
    return runQueueAction('queue_remove', [el.dataset.id], el, 'Removed from the queue. Downloaded files were not deleted.');
  },
  qretryall(el) { return runQueueAction('queue_retry_all', [], el, 'Failed downloads were queued for retry.'); },
  async qcleardone(el) {
    const n = (S.queue || []).filter(x => x.status === 'completed' || x.status === 'cancelled').length;
    const yes = await confirmDialog({ title: `Clear ${plural(n, 'finished entry', 'finished entries')}?`, message: 'This removes completed and cancelled entries from the queue only. Failed entries stay so you can retry them. Downloaded files in your folders are never deleted.', ok: 'Clear Finished' });
    if (yes) return runQueueAction('queue_clear_finished', [false], el, 'Finished entries cleared. Downloaded files were kept.');
  },

  // Library
  libtoggleepisode(el) {
    const key = `${Number(el.dataset.season)}:${Number(el.dataset.episode)}`;
    if (S.libraryEpisodeSelection.has(key)) S.libraryEpisodeSelection.delete(key); else S.libraryEpisodeSelection.add(key);
    libRenderTitleList();
  },
  libselectclear() { S.libraryEpisodeSelection.clear(); libRenderTitleList(); },
  async libselectdownload() {
    if (S.libraryDownloadPending) return;
    const item = S.activeLibraryItem, data = S.libraryTitleData;
    if (!item || !data || !Array.isArray(data.rows)) return;
    const selectedRows = data.rows.filter(row => S.libraryEpisodeSelection.has(`${row.season}:${row.episode}`));
    const downloadable = selectedRows.filter(row => row.kind !== 'have' && row.kind !== 'upcoming');
    if (!downloadable.length) { toast('Select one or more episodes that are not on disk.', 'info'); return; }

    const source = String(item.history_source || (item.historyGroup && item.historyGroup.source) || '').toLowerCase();
    const showId = String(item.history_show_id || (item.historyGroup && item.historyGroup.show_id) || '').trim();
    if (!showId || !['wit', 'idx'].includes(source)) {
      toast('This title has no saved download-source link. I cannot safely match its local episode numbers to a provider. Use Search in Download to identify the source first.', 'warn', 7000);
      return;
    }

    S.libraryDownloadPending = true;
    libRenderTitleList();
    const selectedNumbers = downloadable.map(row => Number(row.episode)).filter(number => Number.isInteger(number) && number > 0);
    try {
      if (source === 'wit') {
        const result = await call('library_queue_wit', showId, item.title || '', item.poster_url || '', selectedNumbers);
        if (!result || result.ok !== true) throw new Error((result && result.error) || 'Could not queue the selected WitAnime episodes.');
        const anime = result.anime || {};
        const available = (anime.episodes || []).map(Number).filter(number => Number.isInteger(number) && number > 0);
        if (!available.length || selectedNumbers.some(number => !available.includes(number))) {
          throw new Error('WitAnime did not return the complete selected episode list. The request was not displayed as a completed hand-off.');
        }
        S.source = 'wit';
        Object.assign(S.wit, {
          phase: 'idle', query: anime.title || item.title || '', results: [], total: null, error: '',
          anime, opening: null, eps: available, sel: new Set(selectedNumbers), selTouched: true,
          spec: '', specNote: null, url: anime.watch_url || '',
        });
        S.history.downloadedKeys = new Set(); S.history.onDiskKeys = new Set();
        const query = $('#mainQuery'); if (query) query.value = S.wit.query;
        set({ source: 'wit', wit_query: S.wit.query, url: S.wit.url });
        await fetchShowHistory();
        renderAll();
        renderStorageAndEpisodes();
        S.libraryEpisodeSelection.clear();
        S.libraryDownloadPending = false;
        const queue = await call('queue_list');
        if (queue && queue.ok) S.queue = queue.items || [];
        toast(result.created === false
          ? 'These exact episodes are already in the download queue.'
          : `Queued ${plural(selectedNumbers.length, 'selected episode')} from ${anime.title || item.title}.`, 'ok', 4500);
        await pollNow();
        go('downloads');
        return;
      }

      const keys = [...new Set(downloadable.map(row => `${Number(row.season) || 1}:${Number(row.episode)}`))];
      if (keys.some(key => !/^\d+:\d+$/.test(key))) throw new Error('The selected season and episode numbers are invalid. Select them again.');
      const normalizedDir = String(S.st.dir_idx || '').trim().replace(/[\\/]+$/, '').toLowerCase();
      const dedupeKey = `library:idx:${encodeURIComponent(showId)}:${keys.slice().sort().join(',')}:${normalizedDir}`;
      S.libraryDownloadIntent = {
        source: 'idx', showId, title: item.title || '', poster: item.poster_url || '', year: item.year || 0,
        rating: item.rating || '', keys, dedupeKey, helperId: null,
      };
      S.source = 'idx';
      S.idx.tm.q = item.title || '';
      S.idx.tm.ref = null;
      Object.assign(S.idx, { phase: 'loading', error: '', show: null, movie: false, scope: null,
        versions: [], vid: null, eps: [], sel: new Set(), selTouched: false, total: 0 });
      const query = $('#mainQuery'); if (query) query.value = item.title || '';
      set({ source: 'idx', idx_query: item.title || '' });
      go('new');
      S.libraryDownloadIntent.helperId = null;
      const loadResult = await loadShow(showId);
      if (!loadResult || loadResult.ok !== true) {
        S.libraryDownloadIntent = null;
        throw new Error((loadResult && loadResult.error) || 'Could not load the saved 111477 source.');
      }
      if (S.libraryDownloadIntent && S.libraryDownloadIntent.source === 'idx') {
        S.libraryDownloadIntent.helperId = Number(loadResult.id) || null;
      }
    } catch (error) {
      S.libraryDownloadIntent = null;
      S.libraryDownloadPending = false;
      if (S.screen === 'library') libRenderTitleList();
      toast(String(error && error.message || error), 'err', 7000);
    }
  },
  async libselectdelete() {
    const item = S.activeLibraryItem;
    if (!item || item.historyOnly) return;
    const d = S.libraryTitleData;
    const rows = (d && d.rows || []).filter(r => S.libraryEpisodeSelection.has(`${r.season}:${r.episode}`) && r.kind === 'have' && r.path && r.episodeId != null);
    if (!rows.length) return;
    const yes = await confirmDialog({ title: `Delete ${rows.length} selected episode files?`, message: `Delete ${rows.length} video files from disk? Their download records and Library history will be kept.`, ok: `Delete ${rows.length} files`, danger: true });
    if (!yes) return;
    const button = $('#ltBulkbar [data-act="libselectdelete"]');
    if (button) { button.disabled = true; button.textContent = 'Deleting…'; }
    const failures = [];
    for (const row of rows) {
      const result = await call('library_delete_episode', item.id, row.episodeId);
      if (!result || result.ok !== true) failures.push(row.episode);
    }
    S.libraryEpisodeSelection.clear();
    if (failures.length) toast(`Could not delete episode${failures.length === 1 ? '' : 's'} ${failures.join(', ')}. Other selected files were processed.`, 'err', 6500);
    else toast(`${rows.length} episode files deleted. Download history was kept.`, 'ok');
    const updated = await call('library_list', 'all', '');
    if (updated && updated.ok) S.library = updated.items || [];
    const fresh = libItemById(item.id) || item; S.activeLibraryItem = fresh;
    await loadLibraryTitle(fresh, true); renderLibraryCards(libVisibleItems()); updateLibraryCount();
  },
  async libscan() { return runLibraryScan(false); },
  async libdeleteepisode(el) {
    const item = S.activeLibraryItem;
    const episodeId = Number(el.dataset.episodeId);
    const episodeNumber = Number(el.dataset.episodeNumber);
    if (!item || item.historyOnly || !Number.isInteger(episodeId) || episodeId <= 0) return;
    const yes = await confirmDialog({
      title: 'Delete this episode file?',
      message: `Delete episode ${episodeNumber} from disk? Its download record will stay in the Library as “Downloaded earlier”, and the show will remain in your Library.`,
      ok: 'Delete file', danger: true,
    });
    if (!yes) return;
    const r = await call('library_delete_episode', item.id, episodeId);
    if (!r || r.ok !== true) { toast((r && r.error) || 'Could not delete this episode file.', 'err'); return; }
    const updated = await call('library_list', 'all', '');
    if (updated && updated.ok) S.library = updated.items || [];
    const fresh = libItemById(item.id) || item;
    S.activeLibraryItem = fresh;
    toast('Episode file deleted. Its completed record was kept in the Library.', 'ok');
    await loadLibraryTitle(fresh, true);
    renderLibraryCards(libVisibleItems()); updateLibraryCount();
  },
  async libhistoryremove() {
    const item = S.activeLibraryItem, group = item && item.historyGroup;
    if (!item || !group) return;
    const yes = await confirmDialog({ title: 'Remove from History?', message: `Remove ${item.title} and its downloaded-episode records from History? Your video files will stay on disk.`, ok: 'Remove from History', danger: true });
    if (!yes) return;
    const r = await call('clear_show_history', group.source, group.show_id);
    if (!r || !r.ok) { toast((r && r.error) || 'Could not remove this title from History.', 'err'); return; }
    item.historyGroup = null;
    item.historyOrigin = false;
    S.libraryHistory = null;
    S.history.groups = (S.history.groups || []).filter(g => !(g.source === group.source && String(g.show_id) === String(group.show_id)));
    if (item.historyOnly) {
      toast('Removed from History. Your video files were kept.', 'ok');
      S.libraryTitlePushed = false;
      try { history.replaceState(null, '', `${location.pathname}${location.search}#history`); } catch {}
      leaveLibraryTitle(false);
      go('history');
    } else {
      toast('Removed from History. Your video files were kept.', 'ok');
      const crumb = $('.lt-back');
      if (crumb) { crumb.href = '#library'; crumb.dataset.act = 'libback'; crumb.innerHTML = `${icon('chevron-left', 'sm')}Library`; }
      await loadLibraryTitle(item, true);
    }
  },
  libdetail: (el, e) => { if (e) e.preventDefault(); openLibraryTitle(el.dataset.id); },
  libback: (el, e) => { if (e) e.preventDefault(); closeLibraryTitle(); },
  histback: (el, e) => { if (e) e.preventDefault(); leaveLibraryTitle(false); S.libraryTitlePushed = false; try { history.replaceState(null, '', `${location.pathname}${location.search}#history`); } catch {} go('history'); },
  libtitleretry: () => { if (S.activeLibraryItem) loadLibraryTitle(S.activeLibraryItem); },
  libseason(el) {
    S.libraryTitleView.season = Number(el.dataset.v);
    S.libraryTitleView.tab = 'episodes';
    libSetSeg(el.closest('[role=radiogroup]'), el.dataset.v);
    libRenderTitleList();
  },
  libmovies(el) {
    S.libraryTitleView.tab = 'movies';
    const group = el.closest('[role=radiogroup]');
    if (group) libSetSeg(group, 'movies');
    else el.setAttribute('aria-pressed', 'true');
    libRenderTitleList();
  },
  libfilter(el) {
    S.libraryTitleView.filter = el.dataset.v;
    libSetSeg(el.closest('[role=radiogroup]'), el.dataset.v);
    libRenderTitleList();
  },
  async libopenfolder() {
    const item = S.activeLibraryItem;
    if (!item || !item.path) return;
    const r = await call('open_folder', item.path);
    if (!r || !r.ok) toast((r && r.error) || 'Could not open the folder.', 'err');
  },
  libsearchdl() {
    const item = S.activeLibraryItem;
    if (!item) return;
    const q = $('#mainQuery');
    if (q) q.value = item.title || '';
    go('new');
    runMainSearch();
  },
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
  if (t.dataset.actChange === 'libcategory') {
    const item = libItemById(t.dataset.id) || S.activeLibraryItem;
    if (!item || String(item.id) !== String(t.dataset.id)) return;
    const previous = item.category_override || 'auto';
    const selected = t.value;
    t.disabled = true;
    const r = await call('library_set_category', item.id, selected);
    t.disabled = false;
    if (!r || r.ok !== true || !r.item) {
      t.value = previous;
      toast((r && r.error) || 'Could not update this category.', 'err');
      return;
    }
    Object.assign(item, r.item);
    if (S.activeLibraryItem && String(S.activeLibraryItem.id) === String(item.id)) Object.assign(S.activeLibraryItem, r.item);
    renderLibraryCards(libVisibleItems());
    updateLibraryCount();
    await loadLibraryTitle(item, true);
    toast(selected === 'auto' ? 'Automatic category enabled.' : `Category changed to ${libCategoryLabel(selected)}.`, 'ok');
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
    if (key === 'show_ratings' && S.libraryTitleData && S.activeLibraryItem) {
      const data = S.libraryTitleData, body = $('#ltBody');
      if (data.rows && body) { libPaintTitleHead(S.activeLibraryItem, data.ins, null); body.innerHTML = libTitleBodyHtml(S.activeLibraryItem, data); libRenderTitleList(); }
    }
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
    if (S.source === 'wit') debouncedWitLive();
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
    if (info) info.innerHTML = `WitAnime Media Manager ${esc(S.meta.version || '')} · ${esc(S.meta.app_dir || '')}<div class=\"tmdb-attribution\"><img class=\"tmdb-logo\" src=\"https://www.themoviedb.org/assets/2/v4/logos/v2/blue_square_2-d537fb228cf3ded904ef09b136fe3fec72548ebc1fea3fbbd1ad9e36364db38b.svg\" alt=\"TMDB logo\"><span>This product uses the TMDB API but is not endorsed or certified by TMDB. <a href=\"https://www.themoviedb.org\" target=\"_blank\" rel=\"noopener noreferrer\">The Movie Database</a> · <a href=\"https://www.themoviedb.org/about/logos-attribution\" target=\"_blank\" rel=\"noopener noreferrer\">Logo & attribution</a></span></div>`;
    showDialog($('#helpDlg'), $('#helpBtn'));
  });
  on('#helpClose', 'click', () => $('#helpDlg').close());
  on('#openAppDir', 'click', () => actions.appdir());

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
    if (e.target && e.target.id === 'ltSeasonSelect') { S.libraryTitleView.season = Number(e.target.value); S.libraryTitleView.tab = 'episodes'; libRenderTitleList(); }
    if (e.target && e.target.id === 'historySort') { S.history.sort = e.target.value; renderHistoryGroups(S.history.groups || []); }
  });

  // Keyboard navigation for custom radio groups with a single tab stop.
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape' && S.libraryEpisodeSelection.size && libInTitle()) {
      S.libraryEpisodeSelection.clear(); libRenderTitleList(); return;
    }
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
      const sig = items.map(x => { const q = queueProgress(x); return `${x.id}:${x.status}:${q.pct}:${q.text}`; }).join('|');
      if (sig !== lastQueueSig) {
        lastQueueSig = sig;
        S.queue = items;
        if (S.screen === 'queue') renderQueue();
      }
      const active = r.active_queue_id || null;
      if (prevQueueActive && active !== prevQueueActive) refreshCurrentHistory();
      prevQueueActive = active;

      if (r.library_rev !== undefined && r.library_rev !== S.libraryRev) {
        const first = S.libraryRev === undefined;
        S.libraryRev = r.library_rev;
        if (!first) {                                   // a download finished and the library was rescanned
          resetLibraryCaches();
          if (S.screen === 'library') renderLibrary().then(refreshOpenLibraryTitle);
        }
      }
      if (!!r.library_scanning !== S.libraryScanning) {
        const wasScanning = S.libraryScanning;
        S.libraryScanning = !!r.library_scanning;
        if (wasScanning && !S.libraryScanning) resetLibraryCaches();
        if (S.screen === 'library') renderLibrary().then(refreshOpenLibraryTitle);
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
