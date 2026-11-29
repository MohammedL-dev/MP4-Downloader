'use strict';
/* WitAnime Downloader & Media Manager - front-end.
 * Connects to Python app_backend.Api via window.pywebview.api.
 */

// ---------------------------------------------------------------------------------------- helpers
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const icon = (n, cls = '') => `<svg class="i ${cls}" aria-hidden="true"><use href="#i-${n}"/></svg>`;
const sleep = ms => new Promise(r => setTimeout(r, ms));
const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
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
const prettySlug = s => s.replace(/[-_]+/g, ' ').trim().split(/\s+/).map(w => /^[a-z]/.test(w) ? w[0].toUpperCase() + w.slice(1) : w).join(' ');

function toast(msg, kind = '', ms = 4200) {
  const t = document.createElement('div');
  t.className = 'toast ' + kind; t.setAttribute('role', kind === 'err' ? 'alert' : 'status');
  t.innerHTML = icon(kind === 'err' ? 'alert' : kind === 'ok' ? 'circle-check' : 'info') + `<div>${esc(msg)}</div>`;
  $('#toasts').appendChild(t);
  setTimeout(() => t.remove(), ms);
}
function confirmDialog({ title, message, ok = 'OK', cancel = 'Cancel', danger = false }) {
  return new Promise(res => {
    const d = $('#dlg');
    $('#dlgTitle').textContent = title; $('#dlgMsg').textContent = message;
    $('#dlgActs').innerHTML = `<button class="btn" id="dlgNo">${esc(cancel)}</button><button class="btn ${danger ? 'danger solid' : 'primary'}" id="dlgYes">${esc(ok)}</button>`;
    const done = v => { d.close(); res(v); };
    $('#dlgNo').onclick = () => done(false); $('#dlgYes').onclick = () => done(true);
    d.oncancel = e => { e.preventDefault(); done(false); };
    d.showModal(); $('#dlgNo').focus();
  });
}

// ---------------------------------------------------------------------------------------- state
const S = {
  screen: 'new', st: {}, meta: { servers: [], browsers: [], naming: { clean: '{show} - S{season:02d}E{episode:02d}' } }, source: 'wit',
  destCheck: { wit: null, idx: null },
  idx: { phase: 'idle', cands: [], cand: null, show: null, scope: null, absolute: false, movie: false, versions: [], vid: null,
         eps: [], sel: new Set(), summary: null, hint: '', spec: '', specNote: '', last: null, error: '', total: 0,
         tm: { phase: 'idle', q: '', results: [], ref: null, error: '', tok: 0, helperId: 0, skipped: [], problem: '' } },
  wit: { phase: 'idle', query: '', results: [], total: null, error: '', anime: null, opening: null, tok: 0, eps: [], sel: new Set(), spec: '', specNote: null, hint: 'Examples: 1-12 or 1,3,5-8', last: null },
  audio: {}, helper: null, handledHelper: 0, cooldowns: {},
  job: null, jobStarted: null, logSeq: 0, logText: '', lastStart: null, unseen: null, openWhy: new Set(), prevStatus: null,
  
  // Intelligent additions
  unif: { query: '', cat: 'all', phase: 'idle', results: [], error: '' },
  smartProfile: null,
  queue: [],
  watchlist: [],
  library: [],
  libraryCat: 'all',
  librarySearch: '',
  libraryMissingOnly: false,
  libraryScanning: false,
  activeMissing: null,
};
const MAIN_SERVERS = () => (S.meta.servers || []).filter(s => !s.experimental).map(s => s.id);
const EXP_SERVERS = () => (S.meta.servers || []).filter(s => s.experimental).map(s => s.id);
const srvLabel = id => ((S.meta.servers || []).find(s => s.id === id) || { label: id }).label;

let saveFailShown = false;
function noteSave(r) {
  if (r && r.ok && r.saved === false) { if (!saveFailShown) { saveFailShown = true; toast('Settings were NOT saved: ' + (r.save_error || 'the file could not be written.') + ' They will be lost when the program closes.', 'err', 9000); } }
  else if (r && r.ok) saveFailShown = false;
  return r;
}
const saveNow = async () => noteSave(await call('save_settings', S.st));
const saveSoon = debounce(saveNow, 350);
function set(patch) { Object.assign(S.st, patch); saveSoon(); }
const destKey = () => S.source === 'wit' ? 'dir' : 'dir_idx';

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
  $$('[data-nav]').forEach(b => b.toggleAttribute('aria-current', b.dataset.nav === screen) || (b.dataset.nav === screen ? b.setAttribute('aria-current', 'page') : b.removeAttribute('aria-current')));
  if (screen === 'downloads') { S.unseen = null; renderDownloads(true); }
  if (screen === 'settings') renderSettings();
  if (screen === 'new') renderAll();
  if (screen === 'queue') renderQueue();
  if (screen === 'watchlist') renderWatchlist();
  if (screen === 'library') renderLibrary();
  updateDot();
}
function updateDot() {
  const d = $('#dlDot'), j = S.job; let cls = '', show = false;
  if (j && j.status === 'running') { show = true; cls = j.robot_check ? 'warn' : 'pulse'; }
  else if (S.unseen) { show = true; cls = { completed: 'ok', needs_attention: 'warn', failed: 'err', stopped: 'warn' }[S.unseen] || 'ok'; }
  d.hidden = !show; d.className = 'dot ' + cls;

  const qd = $('#queueDot');
  if (qd) {
    const qCount = (S.queue || []).filter(x => x.status === 'pending' || x.status === 'running').length;
    qd.hidden = !qCount;
  }
  const wd = $('#wlDot');
  if (wd) {
    const wCount = (S.watchlist || []).filter(x => x.has_new).length;
    wd.hidden = !wCount;
  }
}

// ---------------------------------------------------------------------------------------- source cards
function renderSource() {
  $$('.source').forEach(b => b.setAttribute('aria-checked', String(b.dataset.source === S.source)));
  $('#witPanel').hidden = S.source !== 'wit';
  $('#idxPanel').hidden = S.source !== 'idx';
  $('#destNo').textContent = S.source === 'wit' ? '5' : (S.idx.movie ? '4' : '5');
  $('#destPath').value = S.st[destKey()] || '';
}

// ---------------------------------------------------------------------------------------- poster caching
const imgCache = new Map();
async function loadPosters() {
  const imgs = $$('img[data-remote]'); let i = 0;
  const worker = async () => {
    while (i < imgs.length) {
      const img = imgs[i++], url = img.dataset.remote; img.removeAttribute('data-remote');
      if (!imgCache.has(url)) { const r = await call(img.dataset.kind === 'tmdb' ? 'tmdb_image' : 'wit_image', url); imgCache.set(url, r.ok ? r.data : url); }
      if (img.isConnected) { img.onerror = () => img.remove(); img.src = imgCache.get(url); }
    }
  };
  await Promise.all([worker(), worker(), worker(), worker()]);
}

// ---------------------------------------------------------------------------------------- UNIFIED SEARCH
async function runUnifiedSearch() {
  const q = ($('#unifQuery').value || '').trim();
  const U = S.unif;
  if (!q) { U.error = 'Type a title or keyword to search across sources.'; U.phase = U.results.length ? 'results' : 'idle'; renderUnifiedResults(); return; }
  U.query = q; U.phase = 'searching'; U.error = ''; renderUnifiedResults();
  const r = await call('unified_search', q, U.cat);
  if (!r.ok) {
    U.phase = 'failed'; U.error = r.error || 'Unified search failed.';
  } else {
    U.results = r.results || [];
    U.phase = U.results.length ? 'results' : 'none';
  }
  renderUnifiedResults();
}
function renderUnifiedResults() {
  const U = S.unif, box = $('#unifResults'), busy = U.phase === 'searching';
  $('#unifSearchBtn').disabled = busy;
  $('#unifSearchBtn').innerHTML = busy ? '<span class="spinner"></span>Searching' : `${icon('search', 'sm')}Search`;
  if (busy) {
    box.innerHTML = `<div class="panel loading"><span class="spinner lg"></span><div><div style="font-weight:600">Searching across sources...</div><div class="muted small">Querying TMDB, WitAnime, and 111477 for “${esc(U.query)}”</div></div></div>`;
    return;
  }
  if (U.phase === 'none') {
    box.innerHTML = `<div class="panel empty"><div class="ico">${icon('search', 'lg')}</div><h3>Nothing found for “${esc(U.query)}”</h3><p>Try searching directly in WitAnime or 111477 below.</p></div>`;
    return;
  }
  if (U.phase === 'failed') {
    box.innerHTML = `<div class="panel empty"><div class="ico">${icon('alert', 'lg')}</div><h3>Search failed</h3><p>${esc(U.error)}</p></div>`;
    return;
  }
  if (U.phase === 'results') {
    box.innerHTML = `<div class="muted small" style="margin:8px 2px 10px">${plural(U.results.length, 'result')} across sources for “${esc(U.query)}”. Click one to select source:</div>
      <div class="acards">${U.results.map((c, i) => {
        const badges = (c.sources || []).map(s => `<span class="source-badge ${s}">${s === 'wit' ? 'WitAnime' : '111477'}</span>`).join(' ');
        return `<button class="acard" data-act="unifpick" data-i="${i}" title="${esc(c.title)}">
          <span class="poster"><span class="ph">${icon(c.media_type === 'movie' ? 'film' : 'tv', 'xl')}</span>${c.poster ? `<img data-remote="${esc(c.poster)}" alt="">` : ''}<span class="badge">${esc(c.media_type || 'Media')}</span></span>
          <span class="ttl">${esc(c.title)}</span>
          <span class="meta">${c.year ? `<span>${esc(c.year)}</span>` : ''}${badges}</span>
        </button>`;
      }).join('')}</div>`;
    loadPosters();
    return;
  }
  box.innerHTML = '';
}
function unifPick(i) {
  const c = S.unif.results[i];
  if (!c) return;
  const sources = c.sources || [];
  if (sources.length === 1) {
    applyUnifiedSource(c, sources[0]);
  } else if (sources.length > 1) {
    $('#srcDlgTitle').textContent = `Choose Source for "${c.title}"`;
    $('#srcDlgDesc').textContent = `This title is available on multiple sources. Choose which provider you want to use:`;
    $('#srcDlgChoices').innerHTML = `
      <div class="source-choice-item" data-act="chooseunifsrc" data-i="${i}" data-src="wit">
        <div style="font-weight:600">WitAnime (Arabic Subtitles)</div>
        <div class="muted small">High-speed anime streaming servers with embedded/hardcoded Arabic subs.</div>
      </div>
      <div class="source-choice-item" data-act="chooseunifsrc" data-i="${i}" data-src="idx">
        <div style="font-weight:600">111477 (Multi-source / High Quality)</div>
        <div class="muted small">Multiple release groups, resolutions (1080p/4K), and original audio tracks.</div>
      </div>
    `;
    $('#sourceDlg').showModal();
  } else {
    const defSrc = c.media_type === 'anime' ? 'wit' : 'idx';
    applyUnifiedSource(c, defSrc);
  }
}
function applyUnifiedSource(item, source) {
  try { $('#sourceDlg').close(); } catch(e) {}
  S.source = source;
  set({ source });
  renderSource();
  renderDestExtra();
  if (source === 'wit') {
    $('#witQuery').value = item.title;
    witSearch();
    $('#witPanel').scrollIntoView({ behavior: 'smooth' });
  } else {
    $('#idxQuery').value = item.title;
    smartFind();
    $('#idxPanel').scrollIntoView({ behavior: 'smooth' });
  }
}

// ---------------------------------------------------------------------------------------- WitAnime: search
const WIT_STATUS = { 'مكتمل': 'Completed', 'مستمر': 'Ongoing', 'يعرض حاليا': 'Airing', 'يعرض حالياً': 'Airing' };
function witTitle() {
  const c = witCheck(), A = S.wit.anime;
  return A && c.valid && c.slug === A.slug ? A.title : c.title;
}
function setWitUrl(url) {
  if ($('#witUrl')) $('#witUrl').value = url || '';
  S.st.url = url || '';
  if (!S.wit) S.wit = {};
  S.wit.url = url || '';
  set({ url: url || '' });
  renderWitUrl(); renderWitChoices(); renderDestExtra(); renderReview();
}
async function witSearch() {
  const W = S.wit, q = ($('#witQuery').value || '').trim();
  if (!q) { W.error = 'Type an anime name or paste a link to search.'; W.phase = W.results.length ? 'results' : 'idle'; renderWitSearch(); $('#witQuery').focus(); return; }

  const parsedUrl = parseWitUrl(q);
  if (parsedUrl) {
    if (parsedUrl.type === 'unknown_url') {
      W.phase = 'failed';
      W.error = 'That does not look like a WitAnime link. Please paste a valid WitAnime anime or episode link, or type a title to search.';
      renderWitSearch();
      return;
    }
    const tok = ++W.tok;
    Object.assign(W, { phase: 'searching', query: q, error: '', results: [], total: null, anime: null, opening: parsedUrl.slug });
    set({ wit_query: q });
    renderWitSearch();
    renderReview();

    const r = await call('wit_open', parsedUrl.kind, parsedUrl.slug);
    if (tok !== W.tok) return;
    W.opening = null;

    if (r.ok && r.anime) {
      const a = r.anime;
      W.anime = a;
      W.phase = 'idle';
      W.eps = (a.episodes && a.episodes.length) ? [...a.episodes] : Array.from({length: a.count || (a.last - a.first + 1)}, (_, idx) => (a.first || 1) + idx);
      W.sel = new Set(W.eps);
      W.spec = '';
      W.specNote = null;
      const targetUrl = parsedUrl.type === 'watch' ? parsedUrl.url : a.watch_url;
      setWitUrl(targetUrl);
      renderWitSearch();
      renderWitEpisodes();
      renderReview();
      toast(`${a.title}: ${plural(a.count, 'episode')} available.`, 'ok', 3200);
    } else {
      if (parsedUrl.type === 'watch' && parsedUrl.slug) {
        const fallbackAnime = {
          title: prettySlug(parsedUrl.slug),
          slug: parsedUrl.slug,
          first: 1,
          last: Math.max(parsedUrl.ep || 1, 12),
          count: Math.max(parsedUrl.ep || 1, 12),
          episodes: Array.from({length: Math.max(parsedUrl.ep || 1, 12)}, (_, i) => i + 1),
          watch_url: parsedUrl.url,
          info: {},
          genres: []
        };
        W.anime = fallbackAnime;
        W.phase = 'idle';
        W.eps = fallbackAnime.episodes;
        W.sel = new Set(W.eps);
        W.spec = '';
        W.specNote = null;
        setWitUrl(parsedUrl.url);
        renderWitSearch();
        renderWitEpisodes();
        renderReview();
        toast(`Loaded link: ${fallbackAnime.title}`, 'ok', 3200);
      } else {
        W.phase = 'failed';
        W.error = (r && r.error) || 'Could not load this anime link. Please check the address or try searching by title.';
        renderWitSearch();
      }
    }
    return;
  }

  const tok = ++W.tok;
  Object.assign(W, { phase: 'searching', query: q, error: '', results: [], total: null, anime: null, opening: null });
  set({ wit_query: q }); renderWitSearch(); renderReview();
  const r = await call('wit_search', q);
  if (tok !== W.tok) return;
  if (!r.ok) {
    W.phase = 'failed';
    W.error = r.error || 'The search could not be completed.';
  } else {
    W.results = r.results || [];
    W.total = r.total;
    if (r.zero_confirmed) { W.phase = 'none'; }
    else if (W.results.length) { W.phase = 'results'; }
    else if (r.status === 'parser_mismatch') { W.phase = 'failed'; W.error = 'The site layout may have changed. Try again later.'; }
    else { W.phase = 'none'; }
    W.stale = !!(r._stale && W.results.length);
  }
  renderWitSearch();
}
async function witPick(i) {
  const W = S.wit, c = W.results[i]; if (!c || W.opening) return;
  const tok = ++W.tok; W.opening = c.slug; W.error = ''; renderWitSearch();
  const r = await call('wit_open', c.kind, c.slug);
  if (tok !== W.tok) return;
  W.opening = null;
  if (!r.ok) { W.error = r.error || 'Could not open this anime.'; renderWitSearch(); toast(W.error, 'err', 6500); return; }
  const a = r.anime; if (!a.poster && c.poster) a.poster = c.poster;
  W.anime = a; if ($('#witLinkBox')) $('#witLinkBox').open = false;
  W.eps = (a.episodes && a.episodes.length) ? [...a.episodes] : Array.from({length: a.count || (a.last - a.first + 1)}, (_, idx) => (a.first || 1) + idx);
  W.sel = new Set(W.eps);
  W.spec = '';
  W.specNote = null;
  setWitUrl(a.watch_url); renderWitSearch();
  renderWitEpisodes();
  toast(`${a.title}: ${plural(a.count, 'episode')} found.`, 'ok', 3200);
}
function witClear() {
  const W = S.wit; W.tok++; Object.assign(W, { anime: null, opening: null, error: '', phase: W.results.length ? 'results' : 'idle', eps: [], sel: new Set(), spec: '', specNote: null });
  setWitUrl('');
  renderWitSearch(); renderWitEpisodes(); renderReview(); $('#witQuery').focus();
}
function witCardHtml(c, i) {
  const W = S.wit, busy = W.opening === c.slug;
  return `<button class="acard${busy ? ' busy' : ''}" data-act="witcard" data-i="${i}" ${W.opening ? 'disabled' : ''} title="${esc(c.title)}">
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
      <div class="pills">${a.type ? `<span class="pill accent">${esc(a.type)}</span>` : ''}${st ? `<span class="pill">${esc(st)}</span>` : ''}${a.info.year ? `<span class="pill">${esc(a.info.year)}</span>` : ''}${a.rating ? `<span class="pill">${icon('star', 'sm')}${esc(a.rating)}</span>` : ''}${a.info.studio ? `<span class="pill">${esc(a.info.studio)}</span>` : ''}${a.genres.map(g => `<span class="pill">${esc(g)}</span>`).join('')}</div>
      ${a.synopsis ? `<p class="syn" dir="auto">${esc(a.synopsis)}</p>` : ''}
      <div class="avail">${icon('circle-check', 'sm')}<span><b>${plural(a.count, 'episode')} available</b> &middot; ${range}.${more}</span></div>
    </div></div>`;
}
function renderWitSearch() { renderWitSearch0(); loadPosters(); }
function renderWitSearch0() {
  const W = S.wit, fb = $('#witSearchFb'), res = $('#witResults'), sel = $('#witSelected'), btn = $('#witSearch'), busy = W.phase === 'searching';
  btn.disabled = busy; btn.innerHTML = busy ? '<span class="spinner"></span>Searching' : `${icon('search', 'sm')}Search`;
  fb.className = 'feedback info'; fb.innerHTML = '';
  if (W.error && W.phase !== 'failed') { fb.className = 'feedback warn'; fb.innerHTML = `${icon('alert', 'sm')}<span>${esc(W.error)}</span>`; }
  if (W.anime) { sel.hidden = false; sel.innerHTML = witSelectedHtml(W.anime); res.innerHTML = ''; return; }
  sel.hidden = true; sel.innerHTML = '';
  if (busy) { res.innerHTML = `<div class="panel loading"><span class="spinner lg"></span><div><div style="font-weight:600">Searching WitAnime...</div><div class="muted small">Looking for “${esc(W.query)}”</div></div></div>`; return; }
  if (W.phase === 'results') {
    const n = W.results.length;
    const staleNote = W.stale ? `<div class="banner warn" style="margin:0 0 10px"><div class="b-txt"><div class="b-body">These are cached results. The site could not be reached right now.</div></div></div>` : '';
    res.innerHTML = `${staleNote}<div class="muted small" style="margin:0 2px 10px">${plural(n, 'result')} for “${esc(W.query)}”. Click one to choose it.</div><div class="acards">${W.results.map(witCardHtml).join('')}</div>`; return;
  }
  if (W.phase === 'none') {
    res.innerHTML = `<div class="panel empty"><div class="ico">${icon('search', 'lg')}</div><h3>Nothing found for “${esc(W.query)}”</h3><p>Try fewer words or another spelling.</p></div>`; return;
  }
  if (W.phase === 'failed') {
    res.innerHTML = `<div class="panel empty"><div class="ico">${icon('alert', 'lg')}</div><h3>The search did not work</h3><p>${esc(W.error)}</p><div style="margin-top:14px"><button class="btn" data-act="witretry">${icon('rotate', 'sm')}Try again</button></div></div>`; return;
  }
  res.innerHTML = '';
}

// ---------------------------------------------------------------------------------------- WitAnime
function witCheck() {
  const url = (S.st.url || (S.wit && S.wit.url) || ($('#witUrl') && $('#witUrl').value) || '').trim();
  const m = url.match(WIT_RE);
  return { url, valid: !!m, slug: m && m[1], ep: m && +m[2], title: m && prettySlug(m[1]) };
}
function renderWitUrl() {
  const c = witCheck(), inp = $('#witUrl'), fb = $('#witUrlFb'), ic = $('#witUrlIcon');
  if (inp) {
    inp.classList.toggle('valid', c.valid); inp.classList.toggle('invalid', !!c.url && !c.valid);
  }
  if (ic) ic.innerHTML = c.valid ? `<span class="ic-ok">${icon('circle-check')}</span>` : '';
  if (fb) {
    if (c.valid) { fb.className = 'feedback ok'; fb.innerHTML = `${icon('circle-check', 'sm')}<span>Link recognized: <b>${esc(c.title)}</b>, episode ${c.ep}</span>`; }
    else if (c.url) { fb.className = 'feedback warn'; fb.innerHTML = `${icon('alert', 'sm')}<span>This does not look like a WitAnime episode link yet.</span>`; }
    else { fb.className = 'feedback info'; fb.innerHTML = ''; }
  }
}
function renderWitChoices() {
  const q = [['FHD', 'FHD', 'Best quality, largest files'], ['HD', 'HD', 'Good quality, smaller files'], ['SD', 'SD', 'Lowest quality, smallest files']];
  $('#witQuality').innerHTML = q.map(([id, t, d]) => `<button class="choice" role="radio" aria-checked="${S.st.quality === id}" data-act="quality" data-id="${id}"><span class="radio"></span><span><span class="t">${t}${id === 'FHD' ? ' <span class="pill accent">Recommended</span>' : ''}</span><span class="d" style="display:block">${d}</span></span></button>`).join('');
  $('#witFallback').checked = !!S.st.allow_lower;
  renderWitEpisodes();
}

// ---------------------------------------------------------------------------------------- WitAnime: episodes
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

function renderWitEpisodes() {
  const W = S.wit, box = $('#witEpisodes');
  if (!box) return;
  const c = witCheck();
  const A = W.anime;

  if (!A && !c.valid) {
    box.innerHTML = `<div class="panel empty"><div class="ico">${icon('film', 'lg')}</div><h3>Find an anime first</h3><p>Search for an anime above or enter an episode link to choose episodes.</p></div>`;
    updateWitCount();
    return;
  }

  if (!W.eps || !W.eps.length) {
    if (A && A.episodes && A.episodes.length) {
      W.eps = [...A.episodes];
    } else if (A && A.last) {
      W.eps = Array.from({ length: A.last - (A.first || 1) + 1 }, (_, i) => (A.first || 1) + i);
    } else if (c.valid) {
      const maxEp = Math.max(c.ep || 1, 12);
      W.eps = Array.from({ length: maxEp }, (_, i) => i + 1);
    }
  }

  if (!W.sel || W.sel.size === 0) {
    W.sel = new Set(W.eps);
  }

  const chips = `<div class="eps">${W.eps.map(ep => `<button class="ep" data-act="witep" data-k="${ep}" aria-pressed="${W.sel.has(ep)}" title="Episode ${ep}">${pad2(ep)}</button>`).join('')}</div>`;

  box.innerHTML = `<div class="panel">
    <div class="toolbar">
      <button class="btn sm" data-act="witselall">Select all</button>
      <button class="btn sm" data-act="witclearsel">Clear selection</button>
      <span class="grow"></span>
      <label class="muted small" for="witSpec">Custom range</label>
      <input id="witSpec" class="input sm" style="width:200px" placeholder="e.g. 1-6, 9, 11" value="${esc(W.spec || '')}" autocomplete="off" spellcheck="false">
      <button class="btn sm" id="witSpecApply" data-act="applywitspec">Apply</button>
    </div>
    <div class="feedback info" id="witSpecFb" style="padding:0 16px;margin:6px 0 0" title="${esc(W.hint || 'Examples: 1-12 or 1,3,5-8')}"></div>
    <div class="eps-wrap">${chips}</div>
  </div>`;

  renderWitSpecNote();
  updateWitCount();
}

function renderWitSpecNote() {
  const fb = $('#witSpecFb');
  if (!fb) return;
  const W = S.wit;
  if (W.specNote) {
    fb.className = 'feedback ' + (W.specNote.kind || 'warn');
    fb.innerHTML = `${icon(W.specNote.kind === 'err' ? 'alert' : 'info', 'sm')}<span>${esc(W.specNote.text)}</span>`;
  } else {
    fb.className = 'feedback info';
    fb.innerHTML = `<span class="faint">${esc(W.hint || 'Examples: 1-12 or 1,3,5-8')}</span>`;
  }
}

function syncWitChips() {
  $$('.ep', $('#witEpisodes')).forEach(b => b.setAttribute('aria-pressed', String(S.wit.sel.has(+b.dataset.k))));
  updateWitCount();
  renderReview();
}

function updateWitCount() {
  const W = S.wit, el = $('#witCount');
  if (!el) return;
  const c = witCheck();
  if (!W.anime && !c.valid) { el.innerHTML = ''; return; }
  const n = W.sel ? W.sel.size : 0;
  const tot = W.eps ? W.eps.length : 0;
  el.innerHTML = `<b>${n}</b> of ${plural(tot, 'episode')} selected`;
}

function toggleWitEp(ep, shift) {
  const W = S.wit;
  ep = Number(ep);
  if (shift && W.last && W.eps.includes(W.last)) {
    const a = W.eps.indexOf(W.last), b = W.eps.indexOf(ep), [lo, hi] = a < b ? [a, b] : [b, a], on = !W.sel.has(ep);
    W.eps.slice(lo, hi + 1).forEach(k => on ? W.sel.add(k) : W.sel.delete(k));
  } else {
    W.sel.has(ep) ? W.sel.delete(ep) : W.sel.add(ep);
  }
  W.last = ep;
  W.specNote = '';
  syncWitChips();
  renderWitSpecNote();
}

function selectAllWit() {
  S.wit.sel = new Set(S.wit.eps);
  S.wit.specNote = '';
  syncWitChips();
  renderWitSpecNote();
}

function clearSelWit() {
  S.wit.sel = new Set();
  S.wit.specNote = '';
  syncWitChips();
  renderWitSpecNote();
}

function applyWitSpec() {
  const W = S.wit, inp = $('#witSpec'), text = (inp ? inp.value : W.spec || '').trim();
  W.spec = text;
  if (!text) return;
  const r = parseWitSpec(text);
  if (!r.ok) {
    W.specNote = { kind: 'err', text: r.error };
    renderWitSpecNote();
    return;
  }
  if (W.eps && W.eps.length) {
    const avail = new Set(W.eps);
    const matched = r.eps.filter(e => avail.has(e));
    if (matched.length) {
      W.sel = new Set(matched);
      W.specNote = { kind: 'ok', text: `${plural(matched.length, 'episode')} selected.` };
    } else {
      W.specNote = { kind: 'warn', text: `None of those episodes exist in this anime (${W.eps[0]} to ${W.eps[W.eps.length - 1]}).` };
    }
  } else {
    W.eps = r.eps;
    W.sel = new Set(r.eps);
    W.specNote = { kind: 'ok', text: `${plural(r.eps.length, 'episode')} selected.` };
  }
  syncWitChips();
  renderWitSpecNote();
}

function witSelectionText() {
  const W = S.wit;
  if (!W.sel || !W.sel.size) return 'No episodes selected';
  const arr = Array.from(W.sel).sort((a, b) => a - b);
  if (W.eps && arr.length === W.eps.length && W.eps.length > 1) {
    return `All ${arr.length} episodes (${arr[0]} to ${arr[arr.length - 1]})`;
  }
  const ranges = [];
  let start = arr[0], prev = arr[0];
  for (let i = 1; i < arr.length; i++) {
    if (arr[i] === prev + 1) {
      prev = arr[i];
    } else {
      ranges.push(start === prev ? String(start) : `${start}-${prev}`);
      start = prev = arr[i];
    }
  }
  ranges.push(start === prev ? String(start) : `${start}-${prev}`);
  return `${arr.length} ${plural(arr.length, 'episode')} (${ranges.join(', ')})`;
}

// ---------------------------------------------------------------------------------------- servers (shared)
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
  [pr[a], pr[b]] = [pr[b], pr[a]]; set({ server_priority: pr }); renderAdvanced(); if (S.screen === 'settings') renderSettings();
}

// ---------------------------------------------------------------------------------------- shared rows
const row = (label, desc, ctl, cls = '') => `<div class="row ${cls}"><div class="txt"><div class="lbl">${label}</div>${desc ? `<div class="desc">${desc}</div>` : ''}</div><div class="ctl">${ctl}</div></div>`;
const sw = (key, extra = '') => `<label class="switch"><input type="checkbox" data-set="${key}" ${S.st[key] ? 'checked' : ''} ${extra}><span class="track"></span></label>`;
const browserSelect = () => `<select class="select sm" style="width:250px" data-set="browser" aria-label="Browser">${(S.meta.browsers || []).map(b => `<option value="${b.id}" ${S.st.browser === b.id ? 'selected' : ''}>${esc(b.label)}</option>`).join('')}</select>`;

// ---------------------------------------------------------------------------------------- advanced
function advancedCount() {
  const D = S.meta.defaults || {}; let n = 0;
  if (S.source === 'wit') {
    n += JSON.stringify(S.st.server_checks) !== JSON.stringify(D.server_checks);
    n += JSON.stringify(S.st.server_priority) !== JSON.stringify(D.server_priority);
    n += S.st.parallel !== D.parallel; n += S.st.unzip !== D.unzip; n += !!S.st.keep_zip; n += !!S.st.links_only;
  } else n += !!S.st.idx_links_only;
  n += S.st.browser !== 'auto'; n += !!S.st.detailed; n += !!S.st.show_browser;
  return n;
}
function renderAdvanced() {
  const wit = S.source === 'wit', lk = wit ? 'links_only' : 'idx_links_only';
  const links = row('Only collect download links', 'Does not download anything. Saves the links in a file (links.txt).', sw(lk));
  const trouble = `<div class="group-title">Troubleshooting</div>${links}
    ${row('Auto-detect audio languages', 'Automatically check audio languages when viewing episode versions.', sw('auto_audio_check'))}
    ${row('Detailed log', 'Saves extra information in a “debug” folder next to your downloads.', sw('detailed'))}
    ${row('Keep the browser window visible', 'Normally the browser works hidden in the background.', sw('show_browser'))}`;
  const browser = `<div class="group-title">Browser</div>${row('Browser to use', 'Downloads run in a browser window of their own.', browserSelect())}`;
  let h = '';
  if (wit) {
    h += `<div class="group-title">Download servers</div>${serversBlock()}`;
    h += `<div class="group-title">Files</div>${row('Extract ZIP files automatically', 'When this is on, each one is unzipped as soon as it finishes.', sw('unzip'))}`;
    if (S.st.unzip) h += row('Keep the ZIP file after extracting', 'Uses about double the disk space.', sw('keep_zip'), 'sub');
  }
  h += browser + trouble;
  const body = $('#advBody'); const sc = $('#newScroll').scrollTop;
  body.innerHTML = h; $('#newScroll').scrollTop = sc;
  const n = advancedCount();
  $('#advBadge').innerHTML = S.st[lk] ? '<span class="pill warn">Collect links only</span>' : n ? `<span class="pill accent">${n} changed</span>` : '';
}

// ---------------------------------------------------------------------------------------- destination
async function checkDest() {
  const key = S.source, path = S.st[destKey()] || '';
  const r = await call('validate_folder', path);
  S.destCheck[key] = r; renderDestFb(); renderReview();
}
const checkDestSoon = debounce(checkDest, 250);
function renderDestFb() {
  const r = S.destCheck[S.source], fb = $('#destFb'), inp = $('#destPath');
  inp.classList.toggle('invalid', !!r && !r.ok);
  if (!r) { fb.className = 'feedback info'; fb.innerHTML = ''; return; }
  if (!r.ok) { fb.className = 'feedback err'; fb.innerHTML = `${icon('alert', 'sm')}<span>${esc(r.message)}</span>`; }
  else { fb.className = 'feedback info'; fb.innerHTML = `${icon(r.exists ? 'circle-check' : 'info', 'sm')}<span>${r.exists ? 'Folder found.' : esc(r.message)}${r.free_text ? ` ${esc(r.free_text)} free on this drive.` : ''}</span>`; }
}
function renderDestExtra() {
  const el = $('#destExtra');
  if (S.source === 'wit') {
    const c = witCheck(), base = (S.st.dir || '').replace(/[\\/]+$/, '');
    el.innerHTML = `<p class="help">${c.valid ? `Episodes will be saved in a folder named <b>${esc(c.slug)}</b> inside this folder.` : 'Each anime gets its own folder inside this folder.'}
      ${S.st.unzip ? ' Episodes arrive as ZIP files and are <b>extracted automatically</b>.' : ' <b>ZIP files will be kept as they are</b>.'}</p>`;
    return;
  }
  const show = S.idx.show ? S.idx.show.show : 'Show Name';
  const choice = (grp, id, t, d) => `<button class="choice" role="radio" aria-checked="${(grp === 'naming' ? S.st.idx_naming === id : S.st.idx_layout === id)}" data-act="${grp}" data-id="${esc(id)}"><span class="radio"></span><span><span class="t">${t}</span><span class="d" style="display:block">${d}</span></span></button>`;
  el.innerHTML = `<div class="group-title" style="margin-top:18px">Folder organization</div><div class="choice-grid" role="radiogroup" aria-label="Folder organization">
      ${choice('layout', 'flat', 'One folder per show', `<span class="mono small">${esc(show)}/</span>`)}
      ${choice('layout', 'plex', 'Separate season folders (Plex / Jellyfin)', `<span class="mono small">${esc(show)}/Season 01/</span>`)}</div>
    <div class="group-title">Filename format</div><div class="choice-grid" role="radiogroup" aria-label="Filename format">
      ${choice('naming', (S.meta.naming && S.meta.naming.clean) || '{show} - S{season:02d}E{episode:02d}', 'Clean episode names', `<span class="mono small">${esc(show)} - S01E01.mkv</span>`)}
      ${choice('naming', 'original', 'Original filenames', 'Keep the names used on the website.')}</div>`;
}

// ---------------------------------------------------------------------------------------- 111477: search / results
const CATS = [['auto', 'Auto (all categories)'], ['tvs', 'TV series'], ['kdrama', 'Korean drama'], ['asiandrama', 'Asian drama'], ['movies', 'Movies'], ['misc', 'Other']];
const tmdbMeta = c => `${c.year ? `<span>${esc(c.year)}</span>` : ''}${c.rating ? `<span class="rate">${icon('star', 'sm')}${esc(c.rating)}</span>` : ''}`;
function tmdbCardHtml(c, i) {
  return `<button class="acard" data-act="tmdbcard" data-i="${i}" title="${esc(c.title)}">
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
  return `<button class="result" role="radio" aria-checked="${I.cand === i}" data-act="cand" data-i="${i}"><span class="radio"></span>
    <span class="rname"><b title="${esc(c.name)}">${esc(c.name)}</b>${tmdb && sub ? `<small>${esc(sub)}</small>` : ''}</span>
    ${tmdb ? `<span class="pill">${esc(c.kind || 'Folder')}${c.ext ? ' .' + esc(c.ext) : ''}${c.size_label ? ' · ' + esc(c.size_label) : ''}</span>` : ''}
    ${tmdb && c.year ? `<span class="pill">${esc(c.year)}</span>` : ''}
    <span class="pill">${esc(c.category_label)}</span>
    ${tmdb ? `<span class="pill ${scoreCls(c.score)}" title="How well the name fits">${Math.round(c.score)}%</span>` : ''}</button>`;
}
function renderIdxFind() {
  const I = S.idx, h = S.helper, tm = I.tm, busy = !!(h && h.running && h.kind !== 'langs');
  $('#idxFind').disabled = busy || tm.phase === 'searching'; $('#idxFind').innerHTML = busy || tm.phase === 'searching' ? '<span class="spinner"></span>Working' : `${icon('search', 'sm')}Find`;
  const fb = $('#idxFindFb'), res = $('#idxResults');
  fb.className = 'feedback info'; fb.innerHTML = '';
  if (I.error) { fb.className = 'feedback warn'; fb.innerHTML = `${icon('alert', 'sm')}<span>${esc(I.error)}</span>`; }
  const head = tm.ref ? tmdbSelectedHtml(tm.ref) : '';
  if (busy) {
    const msg = h.robot_check ? 'A robot check needs you. Solve it in the browser window.' : (h.message || 'Working...');
    const title = h.kind === 'match' ? 'Looking for it on 111477...' : h.kind === 'find' ? 'Searching the site...' : 'Reading the list of episodes...';
    res.innerHTML = `<div class="panel loading"><span class="spinner lg"></span><div style="flex:1;min-width:0"><div style="font-weight:600">${title}</div><div class="muted small" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${h.robot_check ? icon('shield', 'sm') + ' ' : ''}${esc(msg)}</div></div><button class="btn sm" data-act="idxcancel">Cancel</button></div>`;
    return;
  }
  if (tm.phase === 'searching') { res.innerHTML = `<div class="panel loading"><span class="spinner lg"></span><div><div style="font-weight:600">Searching TMDB...</div><div class="muted small">Looking for “${esc(tm.q)}”</div></div></div>`; return; }
  if (!tm.ref && tm.phase === 'results') {
    res.innerHTML = `<div class="muted small" style="margin:0 2px 10px">${plural(tm.results.length, 'result')} for “${esc(tm.q)}”. Click the right one.</div><div class="acards tmdb">${tm.results.map(tmdbCardHtml).join('')}</div>
      <div class="help" style="margin-top:12px">Not what you are looking for? <button class="linkbtn" data-act="idxclassic">Search folder names for “${esc(tm.q)}” instead</button></div>`;
    loadPosters(); return;
  }
  if (!tm.ref && tm.phase === 'none') {
    res.innerHTML = `<div class="panel empty"><div class="ico">${icon('search', 'lg')}</div><h3>No show found for “${esc(tm.q)}”</h3><p>Try fewer words or another spelling.</p><div style="margin-top:14px"><button class="btn" data-act="idxclassic">Search folder names</button></div></div>`; return;
  }
  if (!tm.ref && tm.phase === 'failed') {
    res.innerHTML = `<div class="panel empty"><div class="ico">${icon('alert', 'lg')}</div><h3>The TMDB search did not work</h3><p>${esc(tm.error)}</p><div style="margin-top:14px"><button class="btn" data-act="tmdbretry">${icon('rotate', 'sm')}Try again</button></div></div>`; return;
  }
  if (I.phase === 'choose' && I.cands.length) {
    res.innerHTML = `${head}<div class="muted small" style="margin:0 2px 8px">${plural(I.cands.length, 'match', 'matches')} found. Pick the right one:</div>
      <div class="panel results" role="radiogroup" aria-label="Search results">${I.cands.map((c, i) => matchRowHtml(c, i, I)).join('')}</div>
      <div style="margin-top:12px"><button class="btn primary" data-act="canduse" ${I.cand === null ? 'disabled' : ''}>Use this show</button></div>`;
    if (head) loadPosters();
    return;
  }
  if (I.phase === 'none') {
    res.innerHTML = `${head}<div class="panel empty"><div class="ico">${icon('search', 'lg')}</div><h3>Nothing found</h3><p>No show with that name was found on 111477.</p></div>`;
    if (head) loadPosters();
    return;
  }
  res.innerHTML = '';
}
function showSeasonControl() {
  const I = S.idx, d = I.show; if (!d) return '';
  if (I.movie) return `<span class="pill">Movie</span>`;
  const opts = d.seasons.map(s => [s.number, s.label]);
  if (opts.length > 1) opts.unshift(['all', 'All seasons']);
  if (opts.length === 1) return `<span class="pill">${esc(opts[0][1])}</span>`;
  const cur = String(I.scope);
  if (opts.length <= 6) return `<div class="seg" role="radiogroup" aria-label="Season">${opts.map(([v, l]) => `<button role="radio" aria-checked="${String(v) === cur}" data-act="scope" data-v="${v}">${esc(l)}</button>`).join('')}</div>`;
  return `<select class="select" style="width:220px" data-act-change="scope" aria-label="Season">${opts.map(([v, l]) => `<option value="${v}" ${String(v) === cur ? 'selected' : ''}>${esc(l)}</option>`).join('')}</select>`;
}
function renderIdxLoaded() {
  const I = S.idx; $('#idxLoaded').hidden = !I.show; if (!I.show) return;
  const d = I.show;
  $('#idxShowHead').innerHTML = `<div class="panel show-head"><div class="ico">${icon(I.movie ? 'film' : 'tv', 'lg')}</div><div style="flex:1;min-width:0"><div class="name">${esc(d.show)}</div>
    <div class="muted small">${esc(d.category_label || '')}${d.category_label ? ' &middot; ' : ''}${I.movie ? 'Movie' : plural(d.seasons.length, 'season')}</div></div>
    <div style="display:flex;gap:6px">
      <button class="btn ghost sm" data-act="addwatchlistidx">${icon('bookmark', 'sm')}Watchlist</button>
      <button class="btn ghost sm" data-act="changeshow">Change show</button>
    </div></div>`;
  $('#idxSeason').innerHTML = `<div style="display:flex;align-items:center;gap:12px;flex-wrap:wrap"><span class="muted">Season</span>${showSeasonControl()}</div>`;
  $('#idxEpisodes').closest('.step').hidden = I.movie;
  renderSmartProfileBox(); renderVersions(); renderEpisodes();
}
function langChip(v) {
  const a = S.audio[v.id] || { state: 'pending', text: 'Not checked yet' };
  const tip = { unknown: 'The file does not say which language it has.', failed: 'Check refused.', checking: 'Reading audio track...', pending: '' }[a.state] || '';
  if (a.state === 'checking') return `<span class="chip-lang checking" title="${tip}"><span class="spinner"></span>Checking</span>`;
  const cls = a.state === 'known' ? 'known' : a.state === 'failed' ? 'failed' : '';
  return `<span class="chip-lang ${cls}" title="${tip}">${esc(a.text)}</span>`;
}
function renderVersions() {
  const I = S.idx, box = $('#idxVersions');
  if (!I.versions.length) { box.innerHTML = `<div class="panel empty"><div class="ico">${icon('film', 'lg')}</div><h3>No versions found</h3><p>This season has no downloadable video files recognized.</p></div>`; return; }
  box.innerHTML = `<div class="panel vtable"><div class="vhead"><span></span><span>Version</span><span>Audio</span><span>Episodes</span><span>Size</span></div><div class="vbody" role="radiogroup" aria-label="Release version">${I.versions.map(v => {
    const res = v.resolution ? v.resolution + 'p' : 'Unknown', det = [v.codec, v.container, v.group].filter(Boolean).join(' · ');
    return `<button class="vrow" role="radio" aria-checked="${I.vid === v.id}" data-act="version" data-id="${esc(v.id)}"><span class="radio"></span>
      <span class="vmain"><span class="l1"><span class="res">${res}</span> ${esc(v.source || '')}</span><span class="l2">${esc(det) || '&nbsp;'}</span></span>
      <span class="vcell" data-lang="${esc(v.id)}">${langChip(v)}</span>
      <span class="vcell"><div class="l1">${v.episodes} of ${I.total}</div><div class="l2">${v.complete ? 'All episodes' : `<span style="color:var(--warn)">Incomplete</span> &middot; ${esc(v.coverage)}`}</div></span>
      <span class="vcell"><div class="l1">${v.avg_text ? '≈ ' + esc(v.avg_text) + ' each' : 'Size unknown'}</div><div class="l2">${v.total_text ? esc(v.total_text) + ' in total' : ''}</div></span></button>`;
  }).join('')}</div></div>`;
}
function updateLangChips() { $$('[data-lang]').forEach(el => { const v = S.idx.versions.find(x => x.id === el.dataset.lang); if (v) { const h = langChip(v); if (el.innerHTML !== h) el.innerHTML = h; } }); }

// ---------------------------------------------------------------------------------------- SMART PROFILES
async function evalSmartProfile(scope, versions) {
  if (!versions || !versions.length) { S.smartProfile = null; renderSmartProfileBox(); return; }
  const r = await call('idx_eval_profile', scope, versions);
  if (r.ok) {
    S.smartProfile = r;
    if (!S.idx.vid && r.chosen_id) {
      S.idx.vid = r.chosen_id;
    }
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
  const alts = sp.alternatives && sp.alternatives.length ? `<div class="sp-alt" style="margin-top:4px;font-size:12px;color:var(--muted)"><b>Alternatives:</b> ${esc(sp.alternatives.join(' · '))}</div>` : '';
  box.innerHTML = `
    <div class="smart-profile-box" style="margin-bottom:14px">
      <div class="sp-header" style="display:flex;align-items:center;margin-bottom:8px">
        <span class="pill accent">${icon('sparkles', 'sm')} Profile: ${esc(profName)}</span>
        <span style="flex:1"></span>
        <select class="select sm" style="width:140px" data-act-change="changeprofile">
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
    </div>
  `;
}

// ---------------------------------------------------------------------------------------- 111477: episodes
const epAvail = () => S.idx.eps.filter(e => e.available);
function renderEpisodes() {
  const I = S.idx, box = $('#idxEpisodes');
  if (I.movie) { box.innerHTML = ''; return; }
  if (!I.vid) { box.innerHTML = `<div class="panel empty"><h3>Choose a version first</h3><p>The episodes you can pick depend on the version.</p></div>`; updateCount(); return; }
  const bySeason = new Map(); I.eps.forEach(e => { const k = e.season ?? 'n'; if (!bySeason.has(k)) bySeason.set(k, []); bySeason.get(k).push(e); });
  const multi = bySeason.size > 1;
  const chips = [...bySeason.entries()].map(([s, list]) => `${multi ? `<div class="season-label">${s === 0 ? 'Specials' : s === 'n' ? 'Episodes' : 'Season ' + s}<span class="sp"></span><button class="btn ghost sm" data-act="selseason" data-s="${s}">Select season</button></div>` : ''}<div class="eps">${list.map(e => `<button class="ep ${e.available ? '' : 'na'}" data-act="ep" data-k="${e.key}" aria-pressed="${I.sel.has(e.key)}" ${e.available ? '' : 'disabled'} title="${e.available ? `${multi ? 'S' + e.season + ' ' : ''}Episode ${e.episode}${e.title ? ' - ' + esc(e.title) : ''}` : 'Not available'}">${pad2(e.episode)}</button>`).join('')}</div>`).join('');
  box.innerHTML = `<div class="panel"><div class="toolbar"><button class="btn sm" data-act="selall">Select all</button><button class="btn sm" data-act="clearsel">Clear selection</button><span class="grow"></span>
      <label class="muted small" for="idxSpec">Custom range</label><input id="idxSpec" class="input sm" style="width:200px" placeholder="${I.absolute ? 'e.g. 1-6, S2E3' : 'e.g. 1-6, 9, 11'}" value="${esc(I.spec)}" autocomplete="off" spellcheck="false"><button class="btn sm" id="specApply" data-act="applyspec">Apply</button></div>
    <div class="feedback info" id="idxSpecFb" style="padding:0 16px;margin:6px 0 0" title="${esc(I.hint)}"></div>
    <div class="eps-wrap">${chips}</div></div>`;
  renderSpecNote(); updateCount();
}
function renderSpecNote() {
  const fb = $('#idxSpecFb'); if (!fb) return;
  if (S.idx.specNote) { fb.className = 'feedback ' + (S.idx.specNote.kind || 'warn'); fb.innerHTML = `${icon(S.idx.specNote.kind === 'err' ? 'alert' : 'info', 'sm')}<span>${esc(S.idx.specNote.text)}</span>`; }
  else { fb.className = 'feedback info'; fb.innerHTML = `<span class="faint">${esc(S.idx.hint)}</span>`; }
}
function syncChips() { $$('.ep', $('#idxEpisodes')).forEach(b => b.setAttribute('aria-pressed', String(S.idx.sel.has(b.dataset.k)))); updateCount(); renderReview(); refreshSummary(); }
function updateCount() {
  const I = S.idx, el = $('#idxCount'); if (!I.vid || I.movie) { el.innerHTML = ''; return; }
  const n = I.sel.size, tot = epAvail().length;
  const local = I.eps.filter(e => I.sel.has(e.key)).reduce((a, e) => a + (e.size || 0), 0);
  const size = local || (n && I.summary ? I.summary.size : 0);
  el.innerHTML = `<b>${n}</b> of ${plural(tot, 'episode')} selected${size ? ` &middot; ≈ ${fmtSize(size)}` : ''}`;
}
let sumToken = 0;
async function refreshSummary() {
  const I = S.idx, tok = ++sumToken; if (!I.vid) { I.summary = null; renderReview(); return; }
  const r = await call('idx_summary', I.vid, [...I.sel]);
  if (tok !== sumToken) return; I.summary = r.ok ? r : null; updateCount(); renderReview();
}
function selectKeys(keys) { S.idx.sel = new Set(keys); S.idx.specNote = ''; syncChips(); }
async function applySpec() {
  const I = S.idx, text = ($('#idxSpec').value || '').trim(); I.spec = text; if (!text) return;
  const r = await call('idx_parse_spec', text);
  if (!r.ok) { I.specNote = { kind: 'err', text: r.error }; renderSpecNote(); return; }
  const avail = new Set(epAvail().map(e => e.key)), keys = r.keys.filter(k => avail.has(k));
  I.sel = new Set(keys);
  I.specNote = keys.length ? { kind: 'ok', text: `${plural(keys.length, 'episode')} selected.` } : { kind: 'warn', text: 'None of those episodes exist in this version.' };
  syncChips(); renderSpecNote();
}
function toggleEp(key, shift) {
  const I = S.idx, avail = epAvail().map(e => e.key);
  if (shift && I.last && avail.includes(I.last)) {
    const a = avail.indexOf(I.last), b = avail.indexOf(key), [lo, hi] = a < b ? [a, b] : [b, a], on = !I.sel.has(key);
    avail.slice(lo, hi + 1).forEach(k => on ? I.sel.add(k) : I.sel.delete(k));
  } else I.sel.has(key) ? I.sel.delete(key) : I.sel.add(key);
  I.last = key; I.specNote = ''; syncChips(); renderSpecNote();
}

// ---------------------------------------------------------------------------------------- 111477: loading data
async function startFind() {
  const q = $('#idxQuery').value.trim(); if (!q) { S.idx.error = 'Type a show name or paste a link first.'; renderIdxFind(); $('#idxQuery').focus(); return; }
  const I = S.idx; Object.assign(I, { error: '', phase: 'finding', cands: [], cand: null, show: null, vid: null, versions: [], eps: [], sel: new Set(), summary: null });
  set({ idx_query: q }); renderIdxFind(); renderIdxLoaded(); renderReview();
  const r = await call('idx_find', q, S.st.idx_category, S.st.browser, !!S.st.show_browser);
  if (!r.ok) { I.phase = 'idle'; I.error = r.error || 'Could not start the search.'; renderIdxFind(); toast(I.error, 'err'); }
  else { S.helper = { ...(S.helper || {}), running: true, kind: q.toLowerCase().startsWith('http') ? 'list' : 'find', message: 'Starting...' }; renderIdxFind(); }
}
function resetIdxChoice() { Object.assign(S.idx, { error: '', phase: 'idle', cands: [], cand: null, show: null, vid: null, versions: [], eps: [], sel: new Set(), summary: null }); }
async function smartFind() {
  const q = $('#idxQuery').value.trim();
  if (!q) { S.idx.error = 'Type a title or paste a link first.'; renderIdxFind(); $('#idxQuery').focus(); return; }
  if (/^https?:/i.test(q)) { S.idx.tm.tok++; S.idx.tm.ref = null; S.idx.tm.phase = 'idle'; return startFind(); }
  return tmdbSearch(q);
}
async function tmdbSearch(q) {
  const I = S.idx, tm = I.tm, tok = ++tm.tok;
  if (S.helper && S.helper.running && S.helper.kind === 'match') await call('idx_cancel');
  resetIdxChoice(); Object.assign(tm, { phase: 'searching', q, ref: null, results: [], error: '', skipped: [], problem: '' });
  set({ idx_query: q }); renderIdxFind(); renderIdxLoaded(); renderReview();
  const r = await call('tmdb_search', q);
  if (tok !== tm.tok) return;
  if (!r.ok) { tm.phase = 'failed'; tm.error = r.error || 'Could not reach TMDB.'; }
  else { tm.results = r.results; tm.phase = r.results.length ? 'results' : 'none'; }
  renderIdxFind();
}
const tmdbSoon = debounce(() => { const q = $('#idxQuery').value.trim(); if (q.length >= 3 && !/^https?:/i.test(q) && S.screen === 'new' && S.source === 'idx' && !(S.job && S.job.status === 'running')) tmdbSearch(q); }, 450);
async function tmdbPick(i, deep = false) {
  const I = S.idx, tm = I.tm, c = deep ? tm.ref : tm.results[i]; if (!c) return;
  resetIdxChoice(); tm.ref = c; tm.skipped = []; tm.problem = ''; I.phase = 'finding';
  S.helper = { ...(S.helper || {}), running: true, kind: 'match', message: 'Starting...' }; renderIdxFind(); renderIdxLoaded(); renderReview();
  const r = await call('tmdb_pick', c.media_type, c.id, S.st.idx_category || 'auto', !!deep, S.st.browser, !!S.st.show_browser);
  if (!r.ok) { I.phase = 'idle'; tm.ref = null; S.helper = null; I.error = r.error || 'Could not start the search.'; renderIdxFind(); toast(I.error, 'err'); return; }
  tm.helperId = r.id;
}
async function onHelperResult(res, hid) {
  const I = S.idx; if (!res) return;
  if (res.cancelled) { I.phase = 'idle'; renderIdxFind(); return; }
  if (res.kind === 'match') {
    if (!I.tm.ref || I.tm.helperId !== hid) return;
    I.cands = res.candidates || []; I.tm.skipped = res.skipped_labels || []; I.tm.problem = res.problem || '';
    I.cand = null;
    I.phase = I.cands.length ? 'choose' : 'none'; renderIdxFind(); return;
  }
  if (res.kind === 'find') {
    I.cands = res.candidates || [];
    if (!I.cands.length) { I.phase = 'none'; renderIdxFind(); return; }
    if (I.cands.length === 1 && I.cands[0].score >= 100) { await loadShow(I.cands[0].url); return; }
    I.phase = 'choose'; I.cand = 0; renderIdxFind();
  } else if (res.kind === 'list') {
    if (res.error) { I.phase = 'idle'; I.error = 'Could not read that folder. ' + res.error; renderIdxFind(); return; }
    I.show = res; I.movie = !!res.movie_mode; I.phase = 'ready'; I.error = '';
    const real = res.seasons.filter(s => s.number >= 1);
    const first = (real[0] || res.seasons[0]);
    I.scope = I.movie || res.seasons.length === 1 ? res.seasons[0].number : first.number;
    renderSource(); renderIdxFind(); renderDestExtra(); await loadScope(I.scope);
    setTimeout(() => $('#idxLoaded').scrollIntoView({ behavior: 'smooth', block: 'start' }), 60);
  }
}
async function loadShow(url) {
  S.idx.phase = 'loading'; S.helper = { running: true, kind: 'list', message: 'Starting...' }; renderIdxFind();
  const r = await call('idx_load', url, S.st.browser, !!S.st.show_browser);
  if (!r.ok) { S.idx.phase = 'idle'; S.idx.error = r.error; renderIdxFind(); toast(r.error, 'err'); }
}
async function loadScope(scope) {
  const I = S.idx; I.scope = scope;
  const r = await call('idx_versions', scope, S.st.browser, !!S.st.show_browser);
  if (!r.ok) { toast(r.error || 'Could not read the versions.', 'err'); return; }
  I.versions = r.versions; I.absolute = r.absolute; I.hint = r.hint; I.total = r.total_episodes; I.movie = r.movie_mode;
  if (!I.versions.some(v => v.id === I.vid)) { I.vid = I.versions.length === 1 ? I.versions[0].id : null; I.eps = []; I.sel = new Set(); I.spec = ''; I.specNote = ''; }
  await evalSmartProfile(scope, I.versions);
  if (I.vid) await loadEpisodes(false); else { renderIdxLoaded(); refreshSummary(); }
}
async function loadEpisodes(selectAll = true) {
  const I = S.idx, r = await call('idx_episodes', I.vid);
  if (!r.ok) { toast(r.error, 'err'); return; }
  I.eps = r.eps || r.episodes; I.absolute = r.absolute;
  const avail = new Set(epAvail().map(e => e.key));
  I.sel = selectAll ? avail : new Set([...I.sel].filter(k => avail.has(k)));
  if (selectAll) { I.spec = ''; I.specNote = ''; }
  renderIdxLoaded(); renderSource(); refreshSummary();
}

// ---------------------------------------------------------------------------------------- review + footer
function idxSelectionText() {
  const I = S.idx, s = I.summary; if (!I.vid || !s) return null;
  if (I.movie) return 'The movie';
  return `${plural(s.episodes, 'episode')}` + (s.describe ? ` (${s.describe})` : '');
}
function idxDest() {
  const base = (S.st.dir_idx || '').replace(/[\\/]+$/, ''), sep = base.includes('\\') ? '\\' : '/', show = S.idx.show ? S.idx.show.show : '';
  return show ? `${base}${sep}${show}${S.st.idx_layout === 'plex' ? sep + 'Season 01' : ''}` : base;
}
function readiness() {
  if (S.job && S.job.status === 'running') return { ok: false, text: 'A download is currently in progress.', link: true };
  const dc = S.destCheck[S.source];
  if (S.source === 'wit') {
    const c = witCheck(); if (!c.valid) return { ok: false, text: 'Search for an anime and choose it to continue.' };
    if (!S.wit.sel || !S.wit.sel.size) return { ok: false, text: 'Select at least one episode to continue.' };
    if (!Object.values(S.st.server_checks || {}).some(Boolean)) return { ok: false, text: 'Turn on at least one download server in Advanced settings.' };
    if (!S.st.dir || (dc && !dc.ok)) return { ok: false, text: 'Choose a valid folder to save the files.' };
    return { ok: true, text: `Ready: <b>${esc(witTitle())}</b>` };
  }
  const I = S.idx, h = S.helper;
  if (h && h.running && h.kind !== 'langs') return { ok: false, text: 'Please wait while the site is being read...' };
  if (!I.show) return { ok: false, text: 'Find a show to continue.' };
  if (!I.vid) return { ok: false, text: 'Choose a version to continue.' };
  if (!I.sel.size) return { ok: false, text: 'Select at least one episode.' };
  if (!S.st.dir_idx || (dc && !dc.ok)) return { ok: false, text: 'Choose a valid folder to save the files.' };
  return { ok: true, text: `Ready: <b>${esc(I.show.show)}</b>` };
}
function renderReview() {
  const R = (k, v, sub) => `<div class="rv"><div class="k">${k}</div><div class="v ${v ? '' : 'missing'}">${v || 'Not chosen yet'}${sub ? `<span class="sub">${sub}</span>` : ''}</div></div>`;
  let h;
  if (S.source === 'wit') {
    const c = witCheck();
    const eps = witSelectionText();
    const base = (S.st.dir || '').replace(/[\\/]+$/, ''), sep = base.includes('\\') ? '\\' : '/';
    h = R('Show', c.valid ? esc(witTitle()) : '') + R('Source', 'WitAnime') + R('Episodes', esc(eps)) +
      R('Quality', esc(S.st.quality), S.st.allow_lower ? 'Uses a lower quality if this one is not available' : '') +
      R('Saved to', esc(c.valid ? base + sep + c.slug : base), '') + (S.st.links_only ? R('Mode', 'Collect links only', 'Nothing will be downloaded') : '');
  } else {
    const I = S.idx, v = I.versions.find(x => x.id === I.vid), s = I.summary;
    const ver = v ? `${v.resolution ? v.resolution + 'p' : ''} ${esc(v.source || '')} ${esc(v.codec || '')}`.trim() : '';
    h = R('Show', I.show ? esc(I.show.show) : '') + R('Source', '111477') + R('Version', ver, v ? esc([v.container, v.group].filter(Boolean).join(' · ')) : '') +
      R('Episodes', idxSelectionText()) + R('Estimated size', s && s.size ? '≈ ' + esc(fmtSize(s.size)) : (s && s.files ? 'Not available' : ''), '') +
      R('Saved to', esc(idxDest()), '') + (S.st.idx_links_only ? R('Mode', 'Collect links only', 'Nothing will be downloaded') : '');
  }
  $('#review').innerHTML = h;
  const rd = readiness(), why = $('#why'), btn = $('#startBtn'), qbtn = $('#queueBtn');
  why.className = 'why ' + (rd.ok ? 'ready' : ''); why.innerHTML = rd.ok ? icon('circle-check', 'sm') + ' ' + rd.text : esc(rd.text) + (rd.link ? ' <button class="btn ghost sm" data-act="nav" data-to="downloads">View</button>' : '');
  btn.disabled = !rd.ok;
  if (qbtn) qbtn.disabled = !rd.ok;
  const lo = S.source === 'wit' ? S.st.links_only : S.st.idx_links_only;
  $('#startLbl').textContent = lo ? 'Collect Links' : 'Start Download';
}
function renderAll() {
  renderSource(); renderWitSearch(); renderWitUrl(); renderWitChoices(); renderAdvanced(); renderDestFb(); renderDestExtra(); renderIdxFind(); renderIdxLoaded(); renderReview();
}

// ---------------------------------------------------------------------------------------- START & QUEUE
async function startDownload() {
  const btn = $('#startBtn'); if (btn.disabled) return;
  btn.disabled = true;
  let r, src = S.source;
  if (src === 'wit') {
    const c = witCheck();
    const selArr = Array.from(S.wit.sel || []).sort((a, b) => a - b);
    if (!selArr.length) { toast('Please select at least one episode to download.', 'err'); return; }
    const start = selArr[0], end = selArr[selArr.length - 1];
    const o = { url: c.url, mode: 'range', start, end, episodes: selArr, quality: S.st.quality, allow_lower: S.st.allow_lower, servers: S.st.server_checks,
      title: c.valid ? witTitle() : '', priority: S.st.server_priority, parallel: S.st.parallel, browser: S.st.browser, unzip: S.st.unzip, keep_zip: S.st.keep_zip, links_only: S.st.links_only,
      detailed: S.st.detailed, show_browser: S.st.show_browser, dir: S.st.dir };
    set({ url: c.url });
    S.lastStart = { src, o }; r = await call('wit_start', o);
  } else {
    const o = { version_id: S.idx.vid, keys: [...S.idx.sel], dir: S.st.dir_idx, naming: S.st.idx_naming, layout: S.st.idx_layout, links_only: S.st.idx_links_only,
      detailed: S.st.detailed, browser: S.st.browser, show_browser: S.st.show_browser };
    S.lastStart = { src, o }; r = await call('idx_start', o);
    if (!r.ok && r.code === 'low_space') {
      const yes = await confirmDialog({ title: 'Not enough free space', message: `${r.error} Download episodes in order and stop when the disk is full?`, ok: 'Download anyway' });
      if (yes) { o.accept_low_space = true; r = await call('idx_start', o); } else { renderReview(); return; }
    }
  }
  if (!r.ok) {
    toast(r.error || 'Could not start.', 'err', 7000);
    renderReview(); return;
  }
  S.logSeq = 0; S.logText = ''; S.jobStarted = null; S.openWhy.clear();
  await pollNow(); go('downloads');
}
async function addToQueue() {
  const rd = readiness();
  if (!rd.ok) { toast(rd.text, 'err'); return; }
  let r, src = S.source;
  if (src === 'wit') {
    const c = witCheck();
    const selArr = Array.from(S.wit.sel || []).sort((a, b) => a - b);
    if (!selArr.length) { toast('Please select at least one episode to queue.', 'err'); return; }
    const start = selArr[0], end = selArr[selArr.length - 1];
    const o = { url: c.url, mode: 'range', start, end, episodes: selArr, quality: S.st.quality, allow_lower: S.st.allow_lower,
      servers: S.st.server_checks, title: c.valid ? witTitle() : '', priority: S.st.server_priority, parallel: S.st.parallel,
      browser: S.st.browser, unzip: S.st.unzip, keep_zip: S.st.keep_zip, links_only: S.st.links_only, detailed: S.st.detailed,
      show_browser: S.st.show_browser, dir: S.st.dir, poster_url: S.wit.anime ? S.wit.anime.poster : '' };
    r = await call('queue_add_wit', o);
  } else {
    const o = { version_id: S.idx.vid, keys: [...S.idx.sel], dir: S.st.dir_idx, naming: S.st.idx_naming, layout: S.st.idx_layout,
      links_only: S.st.idx_links_only, detailed: S.st.detailed, browser: S.st.browser, show_browser: S.st.show_browser,
      poster_url: S.idx.tm.ref ? S.idx.tm.ref.poster : '' };
    r = await call('queue_add_idx', o);
  }
  if (!r.ok) {
    toast(r.error || 'Could not add to queue.', 'err');
  } else {
    toast('Added to download queue!', 'ok', 3500);
    const q = await call('queue_list');
    if (q.ok) S.queue = q.items || [];
    updateDot();
  }
}
async function retryLast() {
  const l = S.lastStart; if (!l) { go('new'); return; }
  const o = { ...l.o, accept_low_space: true };
  const r = await call(l.src === 'wit' ? 'wit_start' : 'idx_start', o);
  if (!r.ok) { toast(r.error || 'Could not start.', 'err', 7000); return; }
  S.logSeq = 0; S.logText = ''; S.jobStarted = null; S.openWhy.clear(); await pollNow();
}

// ---------------------------------------------------------------------------------------- QUEUE SCREEN
async function renderQueue() {
  const box = $('#queuePage');
  const r = await call('queue_list');
  if (r.ok) S.queue = r.items || [];
  updateDot();
  const items = S.queue || [];
  const failedN = items.filter(x => x.status === 'failed').length;
  const doneN = items.filter(x => x.status === 'completed').length;

  let content = '';
  if (!items.length) {
    content = `<div class="panel empty"><div class="ico">${icon('list', 'lg')}</div><h3>Download Queue is Empty</h3><p>Configure downloads in Discover and click <b>Add to Queue</b> to queue multiple items.</p><div style="margin-top:14px"><button class="btn primary" data-act="nav" data-to="new">${icon('plus', 'sm')}Add Downloads</button></div></div>`;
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
              const prog = item.progress || 0;
              const isRun = item.status === 'running', isP = item.status === 'pending', isFail = item.status === 'failed';
              return `<tr>
                <td class="mono small">${idx + 1}</td>
                <td>
                  <div style="font-weight:600">${esc(item.title)}</div>
                  <div class="muted small">${esc(item.subtitle || '')}</div>
                </td>
                <td><span class="source-badge ${esc(item.source)}">${esc(item.source === 'wit' ? 'WitAnime' : '111477')}</span></td>
                <td><span class="pill ${pillCls}">${esc(item.status)}</span></td>
                <td style="min-width:110px">
                  <div class="bar sm"><i style="width:${prog}%"></i></div>
                  <div class="muted small" style="margin-top:2px">${prog}%</div>
                </td>
                <td>
                  <select class="select sm" data-act-change="qpriority" data-id="${item.id}" style="width:90px">
                    <option value="20" ${item.priority >= 20 ? 'selected' : ''}>High</option>
                    <option value="10" ${item.priority === 10 ? 'selected' : ''}>Normal</option>
                    <option value="0" ${item.priority <= 0 ? 'selected' : ''}>Low</option>
                  </select>
                </td>
                <td style="text-align:right;white-space:nowrap">
                  <button class="btn icon ghost sm" data-act="qmove" data-id="${item.id}" data-dir="-1" title="Move Up" ${idx === 0 ? 'disabled' : ''}>${icon('arrow-up', 'sm')}</button>
                  <button class="btn icon ghost sm" data-act="qmove" data-id="${item.id}" data-dir="1" title="Move Down" ${idx === items.length - 1 ? 'disabled' : ''}>${icon('arrow-down', 'sm')}</button>
                  ${isRun || isP ? `<button class="btn ghost sm" data-act="qpause" data-id="${item.id}">Pause</button>` : ''}
                  ${item.status === 'paused' ? `<button class="btn ghost sm" data-act="qresume" data-id="${item.id}">Resume</button>` : ''}
                  ${isFail ? `<button class="btn ghost sm" data-act="qretry" data-id="${item.id}">Retry</button>` : ''}
                  ${isRun || isP ? `<button class="btn ghost sm danger" data-act="qcancel" data-id="${item.id}">Cancel</button>` : ''}
                  ${!isRun ? `<button class="btn icon ghost sm danger" data-act="qremove" data-id="${item.id}" title="Remove">${icon('x', 'sm')}</button>` : ''}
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
    ${content}
  `;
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
            ${item.poster_url ? `<img data-remote="${esc(item.poster_url)}" alt="">` : ''}
            <span class="badge ${item.source}">${esc(item.source === 'wit' ? 'WitAnime' : '111477')}</span>
            ${hasNew ? `<span class="pill ok" style="position:absolute;top:8px;right:8px;font-size:10px;font-weight:700">NEW</span>` : ''}
          </div>
          <div class="content">
            <div class="title" title="${esc(item.title)}">${esc(item.title)}</div>
            <div class="muted small">${item.latest_episode ? `Latest: Episode ${item.latest_episode}` : 'Checking episodes...'}</div>
            <div class="muted small">Last checked: ${esc(item.last_checked ? new Date(item.last_checked * 1000).toLocaleDateString() : 'Never')}</div>
            <div style="margin-top:8px;display:flex;align-items:center;justify-content:space-between">
              <label class="switch sm" title="Auto-Queue new episodes"><input type="checkbox" data-act-change="wlautoqueue" data-id="${item.id}" ${item.auto_queue ? 'checked' : ''}><span class="track"></span></label>
              <span class="small muted">Auto-Queue</span>
            </div>
            <div style="margin-top:12px;display:flex;gap:6px">
              <button class="btn sm" style="flex:1" data-act="wlcheck" data-id="${item.id}">${icon('rotate', 'sm')}Check</button>
              <button class="btn sm icon ghost danger" data-act="wlremove" data-id="${item.id}" title="Remove">${icon('x', 'sm')}</button>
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
async function renderLibrary() {
  const box = $('#libraryPage');
  const r = await call('library_list', S.libraryCat || 'all', S.librarySearch || '');
  if (r.ok) S.library = r.items || [];
  const items = S.library || [];

  let filtered = items;
  if (S.libraryMissingOnly) {
    filtered = filtered.filter(x => (x.missing_count || 0) > 0);
  }

  let cards = '';
  if (!filtered.length) {
    cards = `<div class="panel empty"><div class="ico">${icon('library', 'lg')}</div><h3>No Media Found</h3><p>Scan your download folders to index your local series, movies, and episodes.</p><div style="margin-top:14px"><button class="btn primary" data-act="libscan">${icon('rotate', 'sm')}Scan Library Folders</button></div></div>`;
  } else {
    cards = `<div class="cards-grid">${filtered.map(item => {
      const missing = item.missing_count || 0;
      return `
        <div class="media-card" data-act="libdetail" data-id="${item.id}">
          <div class="poster">
            <span class="ph">${icon(item.category === 'movie' ? 'film' : 'tv', 'xl')}</span>
            <span class="badge">${esc(item.category || 'media')}</span>
          </div>
          <div class="content">
            <div class="title" title="${esc(item.title)}">${esc(item.title)}</div>
            <div class="muted small">${item.season_count || 1} seasons · ${item.episode_count || 0} episodes</div>
            <div style="margin-top:8px">
              ${missing > 0 ? `<span class="pill warn">${missing} Missing</span>` : `<span class="pill ok">Complete</span>`}
            </div>
            <div class="muted small mono" style="margin-top:6px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(item.path)}</div>
          </div>
        </div>
      `;
    }).join('')}</div>`;
  }

  box.innerHTML = `
    <header class="page-head">
      <div style="display:flex;align-items:center;justify-content:space-between">
        <div>
          <h1>Media Library</h1>
          <p class="muted">Safe, read-only scanner detecting seasons, episode gaps, and completeness.</p>
        </div>
        <div>
          <button class="btn primary sm" data-act="libscan" ${S.libraryScanning ? 'disabled' : ''}>
            ${S.libraryScanning ? '<span class="spinner sm"></span>Scanning...' : icon('rotate', 'sm') + 'Rescan Folders'}
          </button>
        </div>
      </div>
      <div class="lib-toolbar" style="margin-top:14px;display:flex;gap:12px;align-items:center;flex-wrap:wrap">
        <div class="pills-row" id="libPills">
          <button class="pill-btn ${S.libraryCat === 'all' ? 'active' : ''}" data-act="libcat" data-cat="all">All</button>
          <button class="pill-btn ${S.libraryCat === 'anime' ? 'active' : ''}" data-act="libcat" data-cat="anime">Anime</button>
          <button class="pill-btn ${S.libraryCat === 'tv' ? 'active' : ''}" data-act="libcat" data-cat="tv">TV</button>
          <button class="pill-btn ${S.libraryCat === 'movie' ? 'active' : ''}" data-act="libcat" data-cat="movie">Movies</button>
        </div>
        <div class="input-wrap" style="width:240px">
          <input class="input sm" id="libSearch" placeholder="Filter titles..." value="${esc(S.librarySearch || '')}">
        </div>
        <label class="switch sm" style="margin-left:auto"><input type="checkbox" id="libMissingToggle" ${S.libraryMissingOnly ? 'checked' : ''}><span class="track"></span></label>
        <span class="small muted">Missing episodes only</span>
      </div>
    </header>
    ${cards}
  `;
}
async function showLibraryDetail(itemId) {
  const r = await call('library_episodes', itemId);
  if (!r.ok) return;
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
  $('#missingDlg').showModal();
}

// ---------------------------------------------------------------------------------------- downloads screen
const STATUS_PILL = { running: ['Downloading', 'accent'], completed: ['Completed', 'ok'], needs_attention: ['Needs attention', 'warn'], failed: ['Failed', 'err'], stopped: ['Stopped', ''] };
let lastDlHtml = '';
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
  const playBtn = ((e.status === 'completed' || e.status === 'skipped') && e.file_path)
    ? ` <button class="btn sm primary btn-play" data-act="playfile" data-path="${esc(e.file_path)}" style="margin-left:auto;padding:3px 8px;font-size:11.5px">${icon('play', 'sm')}Play</button>`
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
          ${err.can_retry !== false ? `<button class="btn sm primary" data-act="retry" style="margin-left:auto">${icon('rotate', 'sm')}Retry</button>` : ''}
        </div>
        ${err.technical ? `
          <details class="error-diagnostics" style="margin-top:8px">
            <summary>Technical diagnostics</summary>
            <pre>${esc(err.technical)}</pre>
          </details>` : ''}
      </div>`;
  }

  return `<div class="eprow ${e.status}"><span class="st">${ic}</span><span class="nm">${label}</span><span class="info">${info}${hasWhy ? ` <button class="why-btn" data-act="why" data-id="${esc(e.id)}">${open ? 'Hide details' : 'How to fix'}</button>` : ''}</span>${playBtn}${errBox}</div>`;
}
const srvName = id => srvLabel(id);
function renderDownloads(force) {
  const j = S.job, top = $('#dlTop'), tech = $('#techBox');
  if (!j) {
    const h = `<header class="page-head"><h1>Downloads</h1></header><div class="panel empty"><div class="ico">${icon('download', 'lg')}</div><h3>No downloads yet</h3><p>When you start a download, you can follow its progress here.</p><div style="margin-top:16px"><button class="btn primary" data-act="nav" data-to="new">${icon('plus', 'sm')}New Download</button></div></div>`;
    if (h !== lastDlHtml) { top.innerHTML = h; lastDlHtml = h; } tech.hidden = true; return;
  }
  tech.hidden = false;
  const running = j.status === 'running', c = j.counts || { total: 0, completed: 0, skipped: 0, failed: 0, attention: 0, pending: 0, active: 0 }, total = c.total;
  const [pt, pc] = running ? (j.robot_check ? ['Needs attention', 'warn'] : [j.stage_text || 'Working', 'accent']) : (STATUS_PILL[j.status] || ['Ready', '']);
  const okN = c.completed + c.skipped, badN = c.failed + c.attention;
  let ban = '';
  if (running && j.robot_check) ban += `<div class="banner warn">${icon('shield')}<div class="b-txt"><div class="b-title">A robot check needs your help</div><div class="b-body">A browser window has opened. Complete the check there.</div></div></div>`;
  if (j.error && j.status !== 'completed') {
    const err = j.error;
    ban += `
      <div class="error-card">
        <div class="error-card-head">
          <svg class="i lg"><use href="#i-alert"/></svg>
          <div style="flex:1">
            <div class="error-card-title">${esc(err.title || 'Download Issue')}</div>
            <div class="error-card-body" style="margin-top:2px">${esc(err.friendly || 'Something interrupted the download.')}</div>
          </div>
        </div>
        <div class="safety-badge"><svg class="i sm"><use href="#i-shield"/></svg> ${esc(err.safety || 'Your files are safe. Any completed episodes have been saved.')}</div>
        <div class="error-action-row">
          <div class="error-action-text"><svg class="i sm"><use href="#i-info"/></svg> <b>What you can do:</b> ${esc(err.action || 'Click Retry to try again.')}</div>
          ${err.can_retry !== false ? `<button class="btn primary sm" data-act="retry"><svg class="i sm"><use href="#i-rotate"/></svg>Retry Download</button>` : ''}
        </div>
        ${err.technical ? `
          <details class="error-diagnostics">
            <summary>Show technical diagnostics</summary>
            <pre>${esc(err.technical)}</pre>
          </details>` : ''}
      </div>`;
  }
  if (!running) {
    if (j.status === 'completed') ban += `<div class="banner ok">${icon('circle-check')}<div class="b-txt"><div class="b-title">${j.links_only ? 'Links collected' : (okN === 1 ? 'Your episode is ready' : `All ${okN} episodes are ready`)}</div></div></div>`;
    if (j.status === 'needs_attention') ban += `<div class="banner warn">${icon('alert')}<div class="b-txt"><div class="b-title">Finished with issues</div><div class="b-body">Some episodes need attention. See below for details on how to fix each.</div></div></div>`;
  }
  let cur = '';
  if (running) {
    let line = esc(j.stage_text || 'Working'), bar = '<div class="bar indet"><i></i></div>', extra = '';
    if (j.stage === 'downloading') {
      if (j.percent != null) { bar = `<div class="bar"><i style="width:${j.percent}%"></i></div>`; extra = `${j.percent.toFixed(1)}%${j.mb ? ' · ' + fmtMB(j.mb) : ''}${j.speed ? ' · ' + j.speed.toFixed(1) + ' MB/s' : ''}`; }
      else if (j.mb) { extra = `${fmtMB(j.mb)} downloaded`; }
    }
    cur = `<div class="cur"><div class="who">${j.robot_check ? `<span class="ic-warn">${icon('shield')}</span>` : '<span class="spinner" style="color:var(--accent)"></span>'}<span>${j.current_label ? esc(j.current_label) + ' &ndash; ' : ''}${line}</span></div>${extra ? `<div class="stage">${esc(extra)}</div>` : ''}${bar}</div>`;
  }
  const pct = total ? Math.round(j.done * 100 / total) : 0;
  const prog = total ? `<div class="prog-line"><span class="big">${j.done} of ${plural(total, 'episode')}</span><span class="muted small">${pct}%</span></div><div class="bar"><i style="width:${pct}%"></i></div>` : '';
  const acts = running
    ? `<button class="btn" data-act="togglebrowser">${icon('monitor', 'sm')}${j.browser_visible ? 'Hide' : 'Show'} browser</button><button class="btn" data-act="openfolder">${icon('folder-open', 'sm')}Open folder</button><button class="btn danger" data-act="stop">${icon('stop', 'sm')}Stop</button>`
    : `<button class="btn" data-act="openfolder">${icon('folder-open', 'sm')}Open download folder</button><button class="btn primary" data-act="retry">${icon('rotate', 'sm')}Run again</button><button class="btn" data-act="nav" data-to="new">${icon('plus', 'sm')}New download</button>`;
  const list = j.episodes && j.episodes.length ? `<div class="panel eplist" style="margin-top:16px"><div class="step-head" style="padding:12px 18px;margin:0;border-bottom:1px solid var(--border)"><h2>Episodes</h2></div><div class="body">${j.episodes.map(e => epRow(e, j)).join('')}</div></div>` : '';
  const html = `<header class="page-head"><h1>Downloads</h1></header>${ban}
    <div class="panel"><div class="job-head"><div style="min-width:0;flex:1"><div class="job-title">${esc(j.title)}</div><div class="muted" style="margin-top:2px">${esc(j.subtitle || '')}</div>
      <div class="muted small" style="margin-top:6px;display:flex;gap:6px;align-items:center">${icon('folder', 'sm')}<span class="mono" style="word-break:break-all">${esc(j.dest)}</span></div></div>
      <span class="pill ${pc}" style="margin-top:3px">${esc(pt)}</span></div>
      <div class="job-head" style="padding-top:0"><div class="job-actions" style="margin-left:0">${acts}</div></div>
      <div class="prog">${prog}${cur}</div>
      <div class="stats"><div class="stat ok"><div class="n">${okN}</div><div class="l">Completed</div></div><div class="stat ${badN ? 'err' : ''}"><div class="n">${badN}</div><div class="l">Need attention</div></div><div class="stat"><div class="n">${c.pending + c.active}</div><div class="l">Remaining</div></div><div class="stat"><div class="n">${total}</div><div class="l">Total</div></div></div></div>${list}`;
  if (force || html !== lastDlHtml) {
    top.innerHTML = html; lastDlHtml = html;
  }
}
function appendLog(lines) {
  if (!lines.length) return; const pre = $('#logPre'); if (!pre) return;
  const stick = pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 20;
  const add = lines.map(l => l[1]).join('\n') + '\n'; S.logText += add; pre.textContent += add; if (stick) pre.scrollTop = pre.scrollHeight;
}

// ---------------------------------------------------------------------------------------- SETTINGS SCREEN
function renderSettings() {
  const st = S.st, pathCtl = key => `<div class="path-ctl"><input class="input sm" data-path="${key}" value="${esc(st[key] || '')}" aria-label="Folder"><button class="btn sm" data-act="browse" data-key="${key}">Browse...</button></div>`;
  const seg = (key, opts) => `<div class="seg" role="radiogroup">${opts.map(([v, l]) => `<button role="radio" aria-checked="${String(st[key]) === String(v)}" data-act="setseg" data-key="${key}" data-v="${esc(v)}">${l}</button>`).join('')}</div>`;

  $('#setPage').innerHTML = `
    <header class="page-head">
      <h1>Settings</h1>
      <p class="muted">Changes are saved automatically and applied to your downloads.</p>
    </header>

    <!-- First-Time Setup Wizard Banner -->
    <div class="panel" style="padding:16px 20px;margin-bottom:20px;display:flex;align-items:center;justify-content:space-between;background:color-mix(in srgb, var(--accent) 8%, var(--surface));border:1px solid color-mix(in srgb, var(--accent) 30%, transparent);border-radius:12px;flex-wrap:wrap;gap:12px">
      <div>
        <div style="font-weight:700;font-size:14.5px;color:var(--text)">First-Time Setup Wizard</div>
        <div class="muted small" style="margin-top:2px">Want to run through the friendly 3-step setup again?</div>
      </div>
      <button class="btn primary sm" data-act="runwizard"><svg class="i sm"><use href="#i-rotate"/></svg>Run Setup Wizard</button>
    </div>

    <!-- General Preferences -->
    <div class="set-group">
      <h2>General Preferences</h2>
      <div class="panel">
        ${row('Appearance', 'Choose light, dark, or follow your Windows theme.', seg('theme', [['light', 'Light'], ['dark', 'Dark'], ['system', 'Same as Windows']]))}
        ${row('Download folder', 'Where anime episodes are saved on your computer.', pathCtl('dir'))}
        ${row('Preferred video quality', 'Default resolution for new downloads.', seg('quality', [['FHD', '1080p FHD'], ['HD', '720p HD'], ['SD', '480p SD']]))}
        ${row('Smart quality fallback', 'If an episode does not offer your quality, automatically use the next best resolution.', sw('allow_lower'))}
        ${row('Preferred audio language', 'When releases offer multiple audio tracks, prioritize this language.', seg('pref_audio', [['Japanese', '🇯🇵 Japanese'], ['Arabic', '🇸🇦 Arabic'], ['English', '🇬🇧 English'], ['', '🌐 Any']]))}
        ${row('Extract ZIP archives automatically', 'Unpack episodes automatically upon download completion.', sw('unzip'))}
      </div>
    </div>

    <!-- Advanced Settings for Experienced Users -->
    <details class="adv-settings-box">
      <summary class="adv-settings-summary">
        <div style="display:flex;align-items:center;gap:10px">
          <svg class="i sm"><use href="#i-settings"/></svg>
          <span>Advanced Settings (For Experienced Users)</span>
        </div>
        <span class="muted small" style="font-weight:normal">Servers, Plex, Codecs, Browser &amp; Troubleshooting</span>
      </summary>
      <div class="adv-settings-content">
        <div class="set-group" style="margin-bottom:0">
          <h3 style="font-size:14px;margin-bottom:8px">111477 Folder &amp; Smart Profiles</h3>
          <div class="panel">
            ${row('111477 download folder', 'Where series, dramas and movies are saved.', pathCtl('dir_idx'))}
            ${row('Default release profile', 'Balances video quality against download file size.', seg('profile_name', [['balanced', 'Balanced (1080p)'], ['best', 'Best Quality (Remux/BluRay)'], ['smallest', 'Smallest Size']]))}
            ${row('Target resolution', 'Target resolution for 111477 releases.', seg('preferred_resolution', [['1080p', '1080p'], ['2160p', '4K (2160p)'], ['720p', '720p']]))}
            ${row('Preferred video codec', 'Modern codecs like x265 or AV1 offer smaller file sizes.', seg('preferred_codec', [['x265', 'x265 / HEVC'], ['x264', 'x264 / AVC'], ['av1', 'AV1']]))}
          </div>
        </div>

        <div class="set-group" style="margin-bottom:0">
          <h3 style="font-size:14px;margin-bottom:8px">Subtitles &amp; Additional Providers</h3>
          <div class="panel">
            ${row('Auto-download subtitles', 'Automatically look for subtitles for completed videos.', sw('sub_auto_download'))}
            ${row('Preferred languages', 'Comma-separated language codes, e.g. "ar, en".', `<input class="input sm" style="width:200px" data-set="sub_langs_str" value="${esc(Array.isArray(st.sub_langs) ? st.sub_langs.join(', ') : (st.sub_langs || 'ar, en'))}">`)}
            ${row('Subtitle provider', 'External service for fetching subtitle tracks.', seg('sub_provider', [['opensubtitles', 'OpenSubtitles'], ['subdl', 'Subdl']]))}
          </div>
        </div>

        <div class="set-group" style="margin-bottom:0">
          <h3 style="font-size:14px;margin-bottom:8px">Media Server Integration</h3>
          <div class="panel">
            ${row('Media server type', 'Notify your home media server after downloads finish.', seg('ms_type', [['none', 'None'], ['plex', 'Plex'], ['jellyfin', 'Jellyfin']]))}
            ${row('Server URL', 'e.g. http://localhost:32400 (Plex) or http://localhost:8096 (Jellyfin)', `<input class="input sm" style="width:280px" data-set="ms_url" value="${esc(st.ms_url || '')}">`)}
            ${row('API Token / Key', 'Encrypted securely with Windows DPAPI.', `<div style="display:flex;gap:6px"><input type="password" id="msTokenInput" class="input sm" style="width:200px" placeholder="Paste token..."><button class="btn sm" data-act="mssavetoken">Save Token</button></div>`)}
            ${row('Connection test', 'Verify connection to your server.', `<button class="btn sm" data-act="mstest">Test Connection</button>`)}
            ${row('Auto-refresh library', 'Trigger server library scan when a download finishes.', sw('ms_auto_refresh'))}
          </div>
        </div>

        <div class="set-group" style="margin-bottom:0">
          <h3 style="font-size:14px;margin-bottom:8px">Download Servers (WitAnime)</h3>
          <div class="panel" style="padding-top:14px;padding-bottom:10px">${serversBlock()}</div>
        </div>

        <div class="set-group" style="margin-bottom:0">
          <h3 style="font-size:14px;margin-bottom:8px">Browser Engine</h3>
          <div class="panel">
            ${row('Browser to use', 'Downloads run in an automated browser instance.', browserSelect())}
            ${row('Keep the browser window visible', 'Normally runs hidden in the background.', sw('show_browser'))}
          </div>
        </div>

        <div class="set-group" style="margin-bottom:0">
          <h3 style="font-size:14px;margin-bottom:8px">File Organization</h3>
          <div class="panel">
            ${row('Folder layout', 'Arrangement on disk.', seg('idx_layout', [['flat', 'One folder per show'], ['plex', 'Season folders (Plex / Jellyfin)']]))}
            ${row('File naming', 'Naming format for episodes.', seg('idx_naming', [[(S.meta.naming && S.meta.naming.clean) || '{show} - S{season:02d}E{episode:02d}', 'Clean names'], ['original', 'Original names']]))}
            ${row('Keep archive after unzipping', 'Keep original .zip file alongside video (uses 2x space).', sw('keep_zip'))}
          </div>
        </div>

        <div class="set-group" style="margin-bottom:0">
          <h3 style="font-size:14px;margin-bottom:8px">Troubleshooting &amp; Diagnostics</h3>
          <div class="panel">
            ${row('Detailed debug logging', 'Saves verbose debug logs for troubleshooting.', sw('detailed'))}
            ${row('Open program folder', 'Open the folder containing application files.', '<button class="btn sm" data-act="appdir">Open Folder</button>')}
            ${row('Reset all settings', 'Restores factory defaults and re-enables the setup wizard.', '<button class="btn sm danger" data-act="reset">Reset Settings...</button>')}
          </div>
        </div>
      </div>
    </details>
  `;
}

// ---------------------------------------------------------------------------------------- events
const actions = {
  nav: el => go(el.dataset.to),
  async source(el) { S.source = el.dataset.source; set({ source: S.source }); renderAll(); checkDest(); },
  witep: (el, e) => toggleWitEp(el.dataset.k, e.shiftKey),
  witselall: selectAllWit,
  witclearsel: clearSelWit,
  applywitspec: applyWitSpec,
  quality(el) { set({ quality: el.dataset.id }); renderWitChoices(); renderReview(); },
  srvmove: el => moveServer(el.dataset.id, +el.dataset.dir),
  layout(el) { set({ idx_layout: el.dataset.id }); renderDestExtra(); renderReview(); },
  naming(el) { set({ idx_naming: el.dataset.id }); renderDestExtra(); renderReview(); },
  witcard: el => witPick(+el.dataset.i),
  witchange: witClear,
  witretry: witSearch,
  tmdbcard: el => tmdbPick(+el.dataset.i),
  tmdbdeep: () => tmdbPick(0, true),
  tmdbretry: () => { const q = S.idx.tm.q; if (q) tmdbSearch(q); },
  tmdbchange() { const I = S.idx; I.tm.ref = null; I.tm.tok++; resetIdxChoice(); I.tm.phase = I.tm.results.length ? 'results' : 'idle'; renderIdxFind(); renderIdxLoaded(); renderReview(); },
  idxclassic() { const q = S.idx.tm.q || $('#idxQuery').value.trim(); if (q) $('#idxQuery').value = q; S.idx.tm.ref = null; S.idx.tm.phase = 'idle'; startFind(); },
  cand(el) { S.idx.cand = +el.dataset.i; renderIdxFind(); },
  canduse() { const c = S.idx.cands[S.idx.cand]; if (c) loadShow(c.url); },
  idxcancel: async () => { await call('idx_cancel'); S.idx.phase = 'idle'; S.helper = null; renderIdxFind(); },
  changeshow() { S.idx.tm.ref = null; S.idx.tm.phase = S.idx.tm.results.length ? 'results' : 'idle'; Object.assign(S.idx, { show: null, phase: 'idle', vid: null, versions: [], eps: [], sel: new Set(), summary: null, cands: [] }); renderAll(); $('#idxQuery').focus(); },
  scope: el => { const v = el.dataset.v; loadScope(v === 'all' ? 'all' : +v); },
  version(el) { if (S.idx.vid === el.dataset.id) return; S.idx.vid = el.dataset.id; renderVersions(); renderSmartProfileBox(); loadEpisodes(true); },
  ep: (el, e) => toggleEp(el.dataset.k, e.shiftKey),
  selall() { selectKeys(epAvail().map(e => e.key)); renderSpecNote(); },
  clearsel() { selectKeys([]); renderSpecNote(); },
  selseason(el) { const s = el.dataset.s, keys = epAvail().filter(e => String(e.season ?? 'n') === s).map(e => e.key); const all = keys.every(k => S.idx.sel.has(k)); keys.forEach(k => all ? S.idx.sel.delete(k) : S.idx.sel.add(k)); syncChips(); },
  applyspec: applySpec,
  start: startDownload,
  queueadd: addToQueue,
  async stop() {
    const ok = await confirmDialog({ title: 'Stop this download?', message: 'The file downloading right now will be left unfinished. Finished episodes are kept.', ok: 'Stop download', cancel: 'Keep downloading', danger: true });
    if (ok) { const r = await call('stop'); if (!r.ok) toast(r.error, 'err'); pollNow(); }
  },
  async togglebrowser() { const r = await call('toggle_browser'); if (!r.ok) toast(r.error, 'err'); },
  async openfolder() { const r = await call('open_folder', S.job ? S.job.dest : S.st[destKey()]); if (!r.ok) toast(r.error || 'Could not open the folder.', 'err'); },
  retry: retryLast,
  async playfile(el) {
    const p = el.dataset.path;
    if (p) {
      const r = await call('open_file', p);
      if (!r.ok) toast(r.error || 'Could not open media file.', 'err');
    }
  },
  runwizard() { openWizard(); },
  why(el) { const id = el.dataset.id; S.openWhy.has(id) ? S.openWhy.delete(id) : S.openWhy.add(id); renderDownloads(true); },
  async copylog() { try { await navigator.clipboard.writeText(S.logText); toast('Copied the technical log.', 'ok'); } catch { const ta = document.createElement('textarea'); ta.value = S.logText; document.body.appendChild(ta); ta.select(); document.execCommand('copy'); ta.remove(); toast('Copied the technical log.', 'ok'); } },
  setseg(el) { const k = el.dataset.key; set({ [k]: el.dataset.v }); if (k === 'theme') applyTheme(); renderSettings(); },
  browse(el) { return browse(el.dataset.key); },
  async reset() {
    if (await confirmDialog({ title: 'Reset all settings?', message: 'Every setting goes back to its original value.', ok: 'Reset settings', danger: true })) {
      const r = noteSave(await call('reset_settings')); if (r.ok) { S.st = r.settings; applyTheme(); renderSettings(); renderAll(); toast('Settings were reset.', 'ok'); checkDest(); }
    }
  },
  async appdir() { const r = await call('open_folder', S.meta.app_dir); if (!r.ok) toast(r.error, 'err'); },

  // Unified Search
  unifpick: el => unifPick(+el.dataset.i),
  chooseunifsrc: el => {
    const i = +el.dataset.i, src = el.dataset.src;
    const c = S.unif.results[i];
    if (c) applyUnifiedSource(c, src);
  },

  // Smart Profiles
  applysmartver: el => {
    const vid = el.dataset.id;
    if (vid) {
      S.idx.vid = vid;
      renderVersions();
      renderSmartProfileBox();
      loadEpisodes(true);
      toast('Recommended version applied.', 'ok', 2000);
    }
  },

  // Watchlist Actions
  async addwatchlistwit() {
    const a = S.wit.anime; if (!a) return;
    const r = await call('watchlist_add', { source: 'wit', title: a.title, url: a.watch_url, poster_url: a.poster || '', latest_episode: a.last || 1, total_episodes: a.declared || a.count });
    if (r.ok) toast(`Added "${a.title}" to Watchlist!`, 'ok');
    else toast(r.error || 'Could not add to watchlist.', 'err');
  },
  async addwatchlistidx() {
    const d = S.idx.show; if (!d) return;
    const r = await call('watchlist_add', { source: 'idx', title: d.show, url: d.url || '', poster_url: (S.idx.tm.ref && S.idx.tm.ref.poster) || '', latest_episode: S.idx.total || 1 });
    if (r.ok) toast(`Added "${d.show}" to Watchlist!`, 'ok');
    else toast(r.error || 'Could not add to watchlist.', 'err');
  },
  async wlcheck(el) {
    const sid = el.dataset.id;
    toast('Checking for new episodes...', 'info', 2000);
    const r = await call('watchlist_check', sid);
    if (r.ok) {
      if (r.has_new) toast(`New episodes detected for ${r.title}!`, 'ok', 4000);
      else toast(`No new episodes found for ${r.title}.`, 'info', 3000);
      renderWatchlist();
    } else toast(r.error || 'Check failed.', 'err');
  },
  async wlcheckall() {
    toast('Checking all watchlist shows...', 'info', 3000);
    const r = await call('watchlist_check_all');
    if (r.ok) {
      const n = (r.results || []).filter(x => x.has_new).length;
      if (n > 0) toast(`Found new episodes for ${n} show(s)!`, 'ok', 4000);
      else toast('Watchlist is up to date.', 'info', 3000);
      renderWatchlist();
    } else toast(r.error || 'Check all failed.', 'err');
  },
  async wlremove(el) {
    const sid = el.dataset.id;
    if (await confirmDialog({ title: 'Remove from Watchlist?', message: 'This show will no longer be tracked for new episodes.', ok: 'Remove', danger: true })) {
      const r = await call('watchlist_remove', sid);
      if (r.ok) { toast('Removed from watchlist.', 'ok'); renderWatchlist(); }
    }
  },

  // Queue Actions
  async qmove(el) {
    const id = el.dataset.id, dir = +el.dataset.dir;
    await call('queue_move', id, dir);
    renderQueue();
  },
  async qpause(el) {
    await call('queue_pause', el.dataset.id);
    renderQueue();
  },
  async qresume(el) {
    await call('queue_resume', el.dataset.id);
    renderQueue();
  },
  async qretry(el) {
    await call('queue_retry', el.dataset.id);
    renderQueue();
  },
  async qcancel(el) {
    await call('queue_cancel', el.dataset.id);
    renderQueue();
  },
  async qremove(el) {
    await call('queue_remove', el.dataset.id);
    renderQueue();
  },
  async qretryall() {
    await call('queue_retry_all');
    renderQueue();
  },
  async qcleardone() {
    await call('queue_clear');
    renderQueue();
  },

  // Media Library Actions
  async libscan() {
    S.libraryScanning = true; renderLibrary();
    toast('Scanning library folders...', 'info', 3000);
    const r = await call('library_scan');
    S.libraryScanning = false;
    if (r.ok) toast(`Library scan complete: ${r.found_items || 0} shows/movies found.`, 'ok');
    else toast(r.error || 'Library scan failed.', 'err');
    renderLibrary();
  },
  libdetail: el => showLibraryDetail(el.dataset.id),
  libcat: el => {
    S.libraryCat = el.dataset.cat;
    renderLibrary();
  },

  // Media Server
  async mssavetoken() {
    const inp = $('#msTokenInput');
    const token = (inp.value || '').trim();
    if (!token) { toast('Type or paste a token first.', 'warn'); return; }
    const r = await call('mediaserver_save', S.st.ms_type || 'plex', S.st.ms_url || '', token, S.st.ms_library_id || '', !!S.st.ms_auto_refresh);
    if (r.ok) { inp.value = ''; toast('Server token encrypted and saved securely with DPAPI.', 'ok'); }
    else toast(r.error || 'Could not save token.', 'err');
  },
  async mstest() {
    toast('Testing server connection...', 'info', 2000);
    const inp = $('#msTokenInput');
    const token = inp ? inp.value.trim() : '';
    const r = await call('mediaserver_test', S.st.ms_type || 'plex', S.st.ms_url || '', token || undefined);
    if (r.ok) toast(`Connected successfully! Server: ${r.server_name || 'Media Server'} (v${r.version || '?'})`, 'ok', 5000);
    else toast(`Connection test failed: ${r.error || 'Check URL and Token.'}`, 'err', 6000);
  }
};

async function browse(key) {
  const cur = S.st[key]; let r = await call('browse_folder', cur);
  if (r.ok && r.path) { set({ [key]: r.path }); if (S.screen === 'settings') renderSettings(); else { $('#destPath').value = r.path; renderDestExtra(); } checkDest(); }
}

document.addEventListener('click', e => {
  const el = e.target.closest('[data-act]'); if (!el || el.disabled) return;
  const fn = actions[el.dataset.act]; if (fn) fn(el, e);
});
document.addEventListener('change', async e => {
  const t = e.target;
  if (t.dataset.srv) { S.st.server_checks[t.dataset.srv] = t.checked; set({ server_checks: S.st.server_checks }); renderAdvanced(); renderReview(); if (S.screen === 'settings') renderSettings(); return; }
  if (t.dataset.actChange === 'scope') { loadScope(t.value === 'all' ? 'all' : +t.value); return; }
  if (t.dataset.actChange === 'changeprofile') {
    set({ profile_name: t.value });
    await evalSmartProfile(S.idx.scope, S.idx.versions);
    return;
  }
  if (t.dataset.actChange === 'qpriority') {
    await call('queue_set_priority', t.dataset.id, +t.value);
    renderQueue();
    return;
  }
  if (t.dataset.actChange === 'wlautoqueue') {
    await call('watchlist_update', t.dataset.id, true, t.checked);
    return;
  }
  if (t.id === 'libMissingToggle') {
    S.libraryMissingOnly = t.checked;
    renderLibrary();
    return;
  }
  if (t.dataset.path) { set({ [t.dataset.path]: t.value }); checkDest(); return; }
  if (t.dataset.set) {
    let v = t.type === 'checkbox' ? t.checked : t.value;
    if (t.dataset.set === 'sub_langs_str') {
      const arr = v.split(',').map(s => s.trim().toLowerCase()).filter(Boolean);
      set({ sub_langs: arr });
      return;
    }
    const patch = { [t.dataset.set]: v };
    set(patch);
    if (S.screen === 'settings') renderSettings();
  }
});

// ---------------------------------------------------------------------------------------- first-run wizard
let wizStep = 1;
const WIZ_TOTAL_STEPS = 4;

function openWizard() {
  wizStep = 1;
  const st = S.st;
  $('#wizDestPath').value = st.dir || '';
  checkWizDisk(st.dir || '');

  const q = st.quality || 'FHD';
  $$('.wiz-option-card').forEach(el => {
    const isQ = el.dataset.qual === q;
    el.classList.toggle('active', isQ);
    const radio = el.querySelector('input');
    if (radio) radio.checked = isQ;
  });
  $('#wizAllowLower').checked = st.allow_lower !== false;

  const aud = st.pref_audio || 'Japanese';
  $$('.wiz-pill-card').forEach(el => {
    const isA = el.dataset.audio === aud;
    el.classList.toggle('active', isA);
    const radio = el.querySelector('input');
    if (radio) radio.checked = isA;
  });
  const langs = Array.isArray(st.sub_langs) ? st.sub_langs : ['ar', 'en'];
  $('#wizSubAr').checked = langs.includes('ar');
  $('#wizSubEn').checked = langs.includes('en');
  $('#wizSubAuto').checked = !!st.sub_auto;

  updateWizStepView();
  $('#wizardDlg').showModal();
}

async function checkWizDisk(path) {
  const el = $('#wizDiskText');
  if (!el) return;
  if (!path) { el.textContent = 'Please select a download folder.'; return; }
  const v = await call('validate_folder', path);
  if (v.ok && v.valid) {
    el.textContent = `${v.free_text || ''} free space available on this drive.`;
  } else {
    el.textContent = v.reason || 'Will be created automatically.';
  }
}

function updateWizStepView() {
  for (let i = 1; i <= WIZ_TOTAL_STEPS; i++) {
    const stepEl = $(`#wizStep${i}`);
    if (stepEl) stepEl.hidden = (i !== wizStep);
  }
  $$('.step-dot').forEach(el => {
    const s = +el.dataset.step;
    el.classList.toggle('active', s === wizStep);
    el.classList.toggle('done', s < wizStep);
  });

  $('#wizBackBtn').style.display = (wizStep > 1) ? 'inline-flex' : 'none';
  $('#wizSkipBtn').style.display = (wizStep < WIZ_TOTAL_STEPS) ? 'inline-flex' : 'none';

  if (wizStep === WIZ_TOTAL_STEPS) {
    $('#wizNextBtn').textContent = 'Finish & Start Exploring';
    renderWizSummary();
  } else {
    $('#wizNextBtn').innerHTML = 'Next &rarr;';
  }
}

function renderWizSummary() {
  const dest = $('#wizDestPath').value.trim() || S.st.dir || '';
  const qual = ($('input[name="wizQual"]:checked') || {}).value || 'FHD';
  const audio = ($('input[name="wizAudio"]:checked') || {}).value || 'Japanese';
  const subs = [];
  if ($('#wizSubAr').checked) subs.push('Arabic');
  if ($('#wizSubEn').checked) subs.push('English');

  $('#wizSummaryText').innerHTML = `
    <div style="display:flex;flex-direction:column;gap:8px">
      <div><b>📁 Download Location:</b> <span class="mono">${esc(dest)}</span></div>
      <div><b>🎬 Video Quality:</b> ${qual === 'FHD' ? '1080p Full HD' : (qual === 'HD' ? '720p HD' : '480p SD')} (${$('#wizAllowLower').checked ? 'fallback enabled' : 'strict'})</div>
      <div><b>🎧 Audio Language:</b> ${esc(audio || 'Any / Original')}</div>
      <div><b>💬 Subtitles:</b> ${subs.length ? subs.join(', ') : 'None'}</div>
    </div>
  `;
}

async function saveWizardPrefs() {
  const dest = $('#wizDestPath').value.trim() || S.st.dir;
  const qual = ($('input[name="wizQual"]:checked') || {}).value || 'FHD';
  const audio = ($('input[name="wizAudio"]:checked') || {}).value || '';
  const subLangs = [];
  if ($('#wizSubAr').checked) subLangs.push('ar');
  if ($('#wizSubEn').checked) subLangs.push('en');

  const prefs = {
    dir: dest,
    quality: qual,
    allow_lower: $('#wizAllowLower').checked,
    pref_audio: audio,
    sub_auto: $('#wizSubAuto').checked,
    sub_langs: subLangs,
    pref_target_res: qual === 'FHD' ? 1080 : (qual === 'HD' ? 720 : 480)
  };

  const res = await call('complete_wizard', prefs);
  if (res.ok && res.settings) {
    Object.assign(S.st, res.settings);
    renderAll();
    checkDest();
  }
  $('#wizardDlg').close();
  toast('Preferences saved! Welcome to WitAnime Downloader.', 'ok');
}

function bindStatic() {
  $('#witQuery').addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); witSearch(); } });
  $('#witQuery').addEventListener('input', () => { if (S.wit.error && S.wit.phase !== 'failed') { S.wit.error = ''; renderWitSearch(); } });
  $('#witQuery').addEventListener('paste', () => {
    setTimeout(() => {
      const val = ($('#witQuery').value || '').trim();
      if (parseWitUrl(val)) {
        witSearch();
      }
    }, 50);
  });
  $('#witSearch').addEventListener('click', witSearch);
  if ($('#witUrl')) {
    $('#witUrl').addEventListener('input', () => {
      set({ url: $('#witUrl').value });
      const c = witCheck(); if (S.wit.anime && (!c.valid || c.slug !== S.wit.anime.slug)) { S.wit.anime = null; S.wit.eps = []; S.wit.sel = new Set(); renderWitSearch(); }
      renderWitUrl(); renderWitChoices(); renderDestExtra(); renderReview();
    });
  }
  if ($('#witPaste')) {
    $('#witPaste').addEventListener('click', async () => {
      let text = ''; const r = await call('paste'); if (r.ok) text = r.text;
      if (!text) try { text = (await navigator.clipboard.readText()).trim(); } catch { }
      if (!text) { toast('Nothing in clipboard to paste.', 'err'); return; }
      $('#witQuery').value = text;
      $('#witQuery').dispatchEvent(new Event('input'));
      $('#witQuery').focus();
      if (parseWitUrl(text)) {
        witSearch();
      }
    });
  }
  if ($('#witFrom')) $('#witFrom').addEventListener('input', () => { set({ start: $('#witFrom').value }); renderReview(); });
  if ($('#witTo')) $('#witTo').addEventListener('input', () => { set({ end: $('#witTo').value }); renderReview(); });
  $('#witFallback').addEventListener('change', e => { set({ allow_lower: e.target.checked }); renderReview(); });
  $('#destPath').addEventListener('input', e => { set({ [destKey()]: e.target.value }); renderReview(); checkDestSoon(); renderDestExtra(); });
  $('#destBrowse').addEventListener('click', () => browse(destKey()));
  $('#idxQuery').addEventListener('keydown', e => { if (e.key === 'Enter') smartFind(); });
  $('#idxQuery').addEventListener('input', () => { if (S.idx.error) { S.idx.error = ''; renderIdxFind(); } tmdbSoon(); });
  $('#idxFind').addEventListener('click', smartFind);
  $('#idxCat').innerHTML = CATS.map(([v, l]) => `<option value="${v}">${l}</option>`).join('');
  $('#idxCat').addEventListener('change', e => set({ idx_category: e.target.value }));
  $('#startBtn').addEventListener('click', startDownload);
  $('#queueBtn').addEventListener('click', addToQueue);

  // Unified Search Elements
  $('#unifQuery').addEventListener('keydown', e => { if (e.key === 'Enter') runUnifiedSearch(); });
  $('#unifSearchBtn').addEventListener('click', runUnifiedSearch);
  $$('#unifPills .pill-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      $$('#unifPills .pill-btn').forEach(b => b.classList.toggle('active', b === btn));
      S.unif.cat = btn.dataset.cat || 'all';
      if ($('#unifQuery').value.trim()) runUnifiedSearch();
    });
  });

  // Dialogs
  $('#srcDlgClose').addEventListener('click', () => $('#sourceDlg').close());
  $('#missingDlgClose').addEventListener('click', () => $('#missingDlg').close());
  $('#missingDlgSearch').addEventListener('click', () => {
    $('#missingDlg').close();
    if (S.activeMissing) {
      $('#unifQuery').value = S.activeMissing.title;
      go('new');
      runUnifiedSearch();
    }
  });

  // Library Search
  document.addEventListener('input', debounce(e => {
    if (e.target.id === 'libSearch') {
      S.librarySearch = e.target.value.trim();
      renderLibrary();
    }
  }, 300));

  $$('[data-nav]').forEach(b => b.addEventListener('click', () => go(b.dataset.nav)));
  $$('.source').forEach(b => b.addEventListener('click', () => actions.source(b)));
  $('#helpBtn').addEventListener('click', () => { $('#aboutInfo').textContent = `WitAnime Media Manager ${S.meta.version || ''} · ${S.meta.app_dir || ''}`; $('#helpDlg').showModal(); });
  $('#helpClose').addEventListener('click', () => $('#helpDlg').close());
  $('#openAppDir').addEventListener('click', actions.appdir);
  document.addEventListener('keydown', e => {
    if (e.key === 'Enter') {
      if (e.target.id === 'idxSpec') applySpec();
      else if (e.target.id === 'witSpec') applyWitSpec();
    }
  });
  document.addEventListener('input', e => {
    if (e.target.id === 'idxSpec') S.idx.spec = e.target.value;
    else if (e.target.id === 'witSpec') S.wit.spec = e.target.value;
  });

  // Keyboard navigation
  document.addEventListener('keydown', e => {
    if (!['ArrowDown', 'ArrowUp', 'ArrowLeft', 'ArrowRight'].includes(e.key)) return;
    const g = e.target.closest('[role=radiogroup]'); if (!g || e.target.getAttribute('role') !== 'radio') return;
    const items = $$('[role=radio]', g), i = items.indexOf(e.target), d = (e.key === 'ArrowDown' || e.key === 'ArrowRight') ? 1 : -1, n = items[(i + d + items.length) % items.length];
    if (n) { e.preventDefault(); n.focus(); n.click(); n.focus(); }
  });

  $('#dlPage').innerHTML = `<div id="dlTop"></div><details class="collapse tech" id="techBox" hidden><summary>${icon('terminal')}<span>Technical details</span><span class="muted small" style="font-weight:400">Activity log</span>${icon('chevron-down', 'chev')}</summary><div class="tools"><button class="btn sm" data-act="copylog">${icon('copy', 'sm')}Copy log</button></div><pre id="logPre" tabindex="0" aria-label="Activity log"></pre></details>`;

  // Wizard Listeners
  const wizBrowse = $('#wizDestBrowse');
  if (wizBrowse) {
    wizBrowse.addEventListener('click', async () => {
      const cur = $('#wizDestPath').value.trim() || S.st.dir;
      const r = await call('browse_folder', cur);
      if (r.ok && r.path) {
        $('#wizDestPath').value = r.path;
        checkWizDisk(r.path);
      }
    });
  }
  const wizPathInp = $('#wizDestPath');
  if (wizPathInp) {
    wizPathInp.addEventListener('input', e => checkWizDisk(e.target.value.trim()));
  }
  $$('.wiz-option-card').forEach(card => {
    card.addEventListener('click', () => {
      $$('.wiz-option-card').forEach(c => c.classList.toggle('active', c === card));
      const radio = card.querySelector('input');
      if (radio) radio.checked = true;
    });
  });
  $$('.wiz-pill-card').forEach(card => {
    card.addEventListener('click', () => {
      $$('.wiz-pill-card').forEach(c => c.classList.toggle('active', c === card));
      const radio = card.querySelector('input');
      if (radio) radio.checked = true;
    });
  });
  const wizNext = $('#wizNextBtn');
  if (wizNext) {
    wizNext.addEventListener('click', () => {
      if (wizStep < WIZ_TOTAL_STEPS) {
        wizStep++;
        updateWizStepView();
      } else {
        saveWizardPrefs();
      }
    });
  }
  const wizBack = $('#wizBackBtn');
  if (wizBack) {
    wizBack.addEventListener('click', () => {
      if (wizStep > 1) {
        wizStep--;
        updateWizStepView();
      }
    });
  }
  const wizSkip = $('#wizSkipBtn');
  if (wizSkip) {
    wizSkip.addEventListener('click', saveWizardPrefs);
  }
}

// ---------------------------------------------------------------------------------------- polling
let pollTimer = null;
const pollNow = () => { clearTimeout(pollTimer); return poll(); };
async function poll() {
  let delay = 1200;
  try {
    const r = await call('poll', S.logSeq);
    if (r.ok) {
      const j = r.job;
      if (j && j.started !== S.jobStarted) { S.jobStarted = j.started; S.logSeq = 0; S.logText = ''; $('#logPre').textContent = ''; return poll(); }
      const prev = S.job && S.job.status; S.job = j;
      if (j) {
        S.logSeq = j.seq; appendLog(j.log || []);
        if (prev === 'running' && j.status !== 'running') {
          if (S.screen !== 'downloads') { S.unseen = j.status; }
          toast(j.status === 'completed' ? 'Download finished.' : j.status === 'stopped' ? 'Download stopped.' : 'Download finished - some episodes need attention.', j.status === 'completed' ? 'ok' : '', 5000);
          renderReview();
          if (S.screen === 'queue') renderQueue();
        }
        if (S.screen === 'downloads') renderDownloads(); else if (j.status === 'running') renderReview();
        if (j.status === 'running') delay = 450;
      }
      
      // Queue update
      if (r.queue) {
        if (S.screen === 'queue' && r.queue.running) renderQueue();
      }
      
      updateDot();
      S.cooldowns = r.cooldowns || {};
      const h = r.helper; const prevH = S.helper; S.helper = h; S.audio = r.audio || {};
      if (h && h.running) delay = Math.min(delay, 500);
      if (h && h.done && h.id !== S.handledHelper) { S.handledHelper = h.id; await onHelperResult(h.result, h.id); renderReview(); }
      else if (S.source === 'idx' && S.screen === 'new' && ((h && h.running) || (prevH && prevH.running))) renderIdxFind();
      if (S.source === 'idx' && S.screen === 'new') updateLangChips();
    }
  } catch (e) { console.error(e); }
  pollTimer = setTimeout(poll, delay);
}

// ---------------------------------------------------------------------------------------- init
async function init() {
  const r = await call('get_state');
  if (!r.ok) { document.body.innerHTML = `<div style="padding:40px">${esc(r.error)}</div>`; return; }
  S.st = r.settings || {}; S.meta = r; S.source = S.st.source || 'wit';
  applyTheme(); bindStatic();
  $('#witQuery').value = S.st.wit_query || ''; if ($('#witUrl')) $('#witUrl').value = S.st.url || ''; if ($('#witLinkBox')) $('#witLinkBox').open = !!(S.st.url && witCheck().valid); $('#witFrom').value = S.st.start || ''; $('#witTo').value = S.st.end || '';
  $('#idxQuery').value = S.st.idx_query || ''; $('#idxCat').value = S.st.idx_category || 'auto';
  S.st.detailed = !!(S.st.detailed || S.st.idx_detailed);
  renderAll(); checkDest();

  // First-run onboarding wizard
  if (!S.st.wizard_completed) {
    setTimeout(openWizard, 300);
  }

  // Load initial Queue & Watchlist
  call('queue_list').then(res => { if (res.ok) { S.queue = res.items || []; updateDot(); } });
  call('watchlist_list').then(res => { if (res.ok) { S.watchlist = res.items || []; updateDot(); } });

  poll();
}
if (window.pywebview && window.pywebview.api) init(); else window.addEventListener('pywebviewready', init, { once: true });
