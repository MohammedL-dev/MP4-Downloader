# WitAnime Downloader — Project Progress & Next LLM Handover Guide

> **Date:** November 29, 2026  
> **Workspace:** `c:\Users\Hajar\OneDrive\Documents\watch\anime\test\WitAnime-Downloader`  
> **Target Goal:** Unified UI, Subtitle Discovery for 111477, Limited-Storage Batch Workflow, Settings Relocation, and Removal of Global Search & Decorative Numbering.

---

## Table of Contents
1. [Original User Request & Requirements](#1-original-user-request--requirements)
2. [Completed Work Summary](#2-completed-work-summary)
3. [Current Status & Key Files Modified](#3-current-status--key-files-modified)
4. [Exact Next Steps for the Next LLM](#4-exact-next-steps-for-the-next-llm)
5. [Ready-to-Use Code & Implementation Details for `ui/app.js`](#5-ready-to-use-code--implementation-details-for-uiappjs)
6. [Testing & Verification Guide](#6-testing--verification-guide)

---

## 1. Original User Request & Requirements

Below is the verbatim prompt provided by the user:

```markdown
# WitAnime Downloader — Unified UI, Subtitle Discovery & User Experience Improvements

Act as a senior desktop application developer, UI/UX designer, and software architect.

Your task is to improve the existing WitAnime Downloader application. Do not just suggest changes or produce a plan. Inspect the current project, understand how everything works, implement the improvements, and test them.

The goal is to make the application feel like **one polished, simple, consistent downloader**, rather than two separate tools placed inside the same application.

Prioritize usability, simplicity, reliability, and preserving existing functionality.

## 1. First: inspect the existing project

Before changing anything:

- Inspect the current UI, backend, search systems, download logic, subtitle functionality, settings, and configuration storage.
- Understand how WitAnime and 111477 currently work.
- Identify which sections and components are shared and which are provider-specific.
- Check the changes that have already been made.

### Important changes that are already completed

Do not undo or reintroduce these:

- The URL prompt asking whether the user has a URL has already been removed.
- The unnecessary From/To controls in the WitAnime section have already been removed.
- The episode-selection system in WitAnime has already been changed to match the one in 111477.

Preserve these changes. Improve them only if there is a genuine usability or reliability issue.

Do not rewrite working systems unnecessarily.

---

## 2. Unify the WitAnime and 111477 interfaces

Currently, WitAnime and 111477 have separate sections, even though most of their interface is the same.

I want them to become **one shared section**, not two separate sections.

### Recommended approach: choose the source before searching

At the top of the shared search area, add a clear source selector:

- WitAnime
- 111477

The user must choose a source before performing a search.

Use a clean segmented control or another suitable UI component. Make the selected source visually obvious.

Below it, show the search controls.

The two sources have different search systems, so do not attempt to force them into one search implementation.

Instead:

- Keep the existing WitAnime search logic.
- Keep the existing 111477 search logic.
- Connect both to the same shared search interface.
- Display their results using a consistent design.
- Keep source-specific search options where they are actually needed.

For example, 111477 currently has options such as "Auto", "TV Series", and other search types. Preserve useful options like these, but organize them intelligently.

Do not display irrelevant controls when the selected source does not support them.

### After selecting a show

Once the user selects a show, the experience should be shared as much as possible.

Both providers should use the same:

- Show information layout.
- Episode-selection interface.
- Download controls.
- Progress presentation.
- General interaction patterns.

There may be differences between the providers after show selection. That is fine.

Keep genuinely provider-specific features in their own small sections or components. Do not duplicate the entire interface just because a provider has a unique feature.

**Important architectural decision:** unify the user experience, not necessarily the underlying provider implementations. Keep the search engines separate unless there is a reliable technical reason to combine them.

---

## 3. Add subtitle discovery for 111477

I want subtitle discovery to become part of the normal show-selection process.

### WitAnime

For WitAnime, do not add this new subtitle-search prompt.

The shows already have subtitles available through their existing source, so the application should continue using the existing WitAnime subtitle behavior.

Do not unnecessarily search external subtitle websites for WitAnime.

### 111477

For 111477, after the user selects a show:

1. Automatically check whether subtitles are available through the subtitle sources or websites already supported by the application.
2. Identify the available subtitle languages.
3. Show the user a clear message explaining what was found.
4. Ask whether they want to add subtitles.

Example interaction:

**Subtitles found**

Available languages:
- English
- French
- Arabic

Would you like to download subtitles with the episodes?

[Add subtitles] [No subtitles]

When the user chooses to add subtitles, let them select one or more available languages.

### Important details

- Do not automatically download subtitles without the user's choice.
- Make skipping subtitles easy.
- Display only languages that are actually available.
- If no subtitles are found, clearly say so without showing an unnecessary selection dialog.
- If availability differs between episodes, show the coverage accurately. For example: "English subtitles available for 8 of 12 selected episodes."
- Do not assume that a subtitle found for one episode exists for every episode.
- If possible, check availability for the show first, then verify coverage for the episodes the user actually selects.
- Avoid slowing down the interface while searching. Use background work and show a small loading/status indicator.
- Cache subtitle discovery results where appropriate, so the same show is not repeatedly searched unnecessarily.
- Handle failed subtitle websites gracefully. A failed search must not crash or block the normal download process.

Inspect the existing subtitle implementation before building anything new. Reuse existing compatible code and providers wherever possible.

If the current project does not have a reliable way to search a subtitle source, do not fake availability or display languages that were not confirmed. Implement the appropriate provider integration only after understanding the existing architecture.

### Subtitle download behavior

Check that downloaded subtitles are:

- Correctly associated with their episode.
- Saved in the appropriate location.
- Named consistently with the episode file.
- In a format supported by the existing media organization system, where possible.

Avoid overwriting existing subtitle files without a good reason.

---

## 4. Remove unnecessary settings from the main interface

The following options should no longer appear in the normal show-selection or downloading interface.

They should be available in:

1. The Settings section.
2. The first-time setup wizard.

Do not remove the actual functionality. Move it.

### A. Download location

Remove this section from the main interface:

**"Where should the files be saved?"**

Keep the download location setting in Settings and include it in first-time setup.

### B. Folder organization

Remove the following section from the main interface:

**Folder organization**

- One folder per show  
  `Show Name/`
- Separate season folders (Plex / Jellyfin)  
  `Show Name/Season 01/`

Move these options to Settings and first-time setup.

Preserve the current options and their behavior.

### C. Filename format

Remove the following section from the main interface:

**Filename format**

- Clean episode names  
  `Show Name - S01E01.mkv`
- Original filenames  
  Keep the names used on the website.

Move these options to Settings and first-time setup.

### D. Quality

Remove the following section from the main interface:

**Quality**

- FHD — Recommended  
  Best quality, largest files.
- HD  
  Good quality, smaller files.
- SD  
  Lowest quality, smallest files.

Move these options to Settings and first-time setup.

Preserve the existing quality-selection logic.

### E. Quality fallback

Move this option to Settings and first-time setup as well:

**If a quality is not available, use a lower one.**

Description:

"Some episodes do not offer every quality. When this is on, the downloader tries Full HD, HD, then SD instead of skipping."

Preserve its current behavior.

### Settings and first-time setup requirements

Organize these options into clear settings categories, for example:

- Download location
- Folder and filename organization
- Quality preferences

The first-time setup should allow users to configure these preferences before their first download.

Use sensible defaults based on the application's current behavior.

The setup should be simple and should not overwhelm beginners. Include a recommended/default option and make it easy to continue.

After setup:

- All choices must remain editable in Settings.
- Settings must persist after restarting the application.
- Do not ask the user to configure them again every time the application opens.
- Do not reset existing user settings when upgrading the application.
- Existing users should retain their current configuration.

---

## 5. Remove Global Search

The current Global Search feature does not work.

Remove it from the application.

This includes:

- Its interface section or button.
- Any unnecessary navigation entries.
- Related unused UI elements.
- Dead event handlers or backend code, but only when confirmed to be unused elsewhere.

Do not confuse Global Search with the normal provider-specific search.

The new source selector and shared search interface described earlier must remain.

---

## 6. Clean up the numbered sections

The interface currently uses numbered labels such as:

- 1. Discover
- 2. Find
- And similar labels.

Evaluate whether these numbers provide genuine value.

My preference is to remove decorative numbering when it adds no useful information.

Use clear section titles instead.

However, if the application genuinely needs to communicate a sequence of steps, keep a subtle progress indicator or other suitable visual cue.

Do not remove useful guidance just to remove numbers.

The goal is a cleaner, less cluttered interface.

---

## 7. Improve the episode-selection workflow for limited storage

This is an important part of how I personally use the application.

My usual workflow is:

1. Download episodes 1–7.
2. Watch them.
3. Delete the episodes I have finished watching to free up storage.
4. When I reach episode 7, download episodes 8 onward.
5. Repeat this process as I continue through the show.

I do not want to keep all episodes on my drive at the same time.

Currently, the interface can make this workflow clumsy:

- It is easy to lose track of which episodes were already downloaded.
- Checking the destination folder does not always tell the full story, because finished episodes have already been deleted.
- Selecting the next batch requires manually remembering the last episode and unchecking/checking individual episodes.

### Requirements for the limited-storage workflow

Make this workflow smooth and intuitive:

1. Track download history in the application, not just by looking at files currently on disk.
2. Clearly distinguish between:
   - Episodes currently on disk.
   - Episodes that were downloaded previously (even if the user deleted them).
   - Episodes that have not been downloaded yet.
3. Make it easy to select the next batch of episodes with minimal effort. For example:
   - "Select next 5 episodes"
   - "Select next 7 episodes"
   - Or a configurable batch size.
4. Allow the user to reset progress for a show if they want to re-download from the beginning.
5. Keep manual selection flexible. If the user wants to pick specific episodes manually, that must remain possible.

### Important details

- Do not automatically delete files from the user's computer. The user should remain in control of file deletion.
- Do not make assumptions about external storage.
- Download tracking should persist across application restarts.
- Store this history cleanly in the existing storage system.

### Batch size setting

Add a setting for the default batch size.

Include this setting in:

- Settings
- First-time setup

Use a sensible default, such as 5 or 7 episodes.
```

---

## 2. Completed Work Summary

### 1. Database Schema & Migrations (`db.py`)
- Upgraded database `SCHEMA_VERSION = 2`.
- Added migration 2 creating table `download_history`:
  - Columns: `id INTEGER PRIMARY KEY AUTOINCREMENT`, `source TEXT NOT NULL`, `show_id TEXT NOT NULL`, `show_title TEXT`, `season INTEGER DEFAULT 1`, `episode INTEGER`, `episode_end INTEGER`, `episode_key TEXT`, `file_path TEXT`, `downloaded_at TEXT NOT NULL`.
  - Created composite index: `idx_dl_history_lookup ON download_history(source, show_id)`.
- Added database helper functions:
  - `record_download(source, show_id, show_title, season, episode, episode_end=None, episode_key=None, file_path=None)`
  - `get_download_history(source, show_id)` (returns list of row dicts)
  - `clear_download_history(source, show_id)` (allows resetting history)
- Tested with `python -c "import db; db.init_db()"` -> Schema version 2 initialized successfully.

### 2. Subtitle Manager (`subtitle_manager.py`)
- Added `LANG_NAMES` mapping (e.g. `ar` -> Arabic, `en` -> English, `fr` -> French, `es` -> Spanish, etc.) and helper function `lang_display_name(code)`.
- Added `parse_lang_from_filename(name)` to reliably detect language tags in sidecar filenames (`.en.srt`, `[Arabic].ass`, etc.).
- Implemented `discover_subtitles(show_title, season, episode_numbers, native_subtitles=None)` on `SubtitleManager`:
  - In-memory caching using `_discovery_cache` by `(title.lower(), season)` to avoid repeated searches.
  - Coverage calculation: computes how many episodes are covered for each language (e.g. "available for 8 of 12 episodes", or "available for all episodes").
  - Inspects native sidecar files first, then external subtitle services (OpenSubtitles/Subdl).
  - Graceful fallback: handles missing API keys, network timeouts, or errors without crashing or blocking the download.
- Extended `_fetch_subtitle_content()` to support raw direct downloading from sidecar URLs.

### 3. 111477 Downloader Core (`index_dl.py`)
- Added `extract_subtitles_from_entries(entries, base_url)` to find sidecar subtitle files (`.srt`, `.ass`, `.vtt`, `.sub`) in directory listings.
- Updated `collect()` in `index_dl.py` to collect sidecar subtitle files directly into `data["subtitles"]` from show folders, season folders, and dedicated `Subs/` or `Subtitles/` directories.

### 4. Backend API (`app_backend.py`)
- Added `"batch_size": 7` to `DEFAULTS` in `SettingsManager`.
- Updated `complete_wizard()` to save `idx_layout`, `idx_naming`, and `batch_size`.
- Added automatic history recording:
  - In `_launch_job`: on job exit, calls `_record_tracker_history(tracker)` and `_download_subtitles_for_tracker(tracker)`.
  - In `_on_download_complete`: calls `_record_queue_item_history(item)`.
- Added API endpoints exposed to frontend:
  - `subtitles_discover(show_title, season=1, episodes=None, source="idx")`:
    - If `source == "wit"`: returns `{ "ok": True, "source": "wit", "found": True, "languages": [{"code": "ar", "name": "Arabic", "coverage_text": "Built-in with video"}], "message": "WitAnime episodes include built-in Arabic subtitles." }`
    - If `source == "idx"`: calls `SubtitleManager.discover_subtitles` and returns found languages and coverage.
  - `get_show_history(source, show_id, dest_dir=None)`: returns `{ "ok": True, "downloaded_keys": [...], "on_disk_keys": [...], "history": [...] }`, distinguishing episodes on disk, downloaded in history, and unseen.
  - `clear_show_history(source, show_id)`: clears SQLite history for that show.
- Removed dead Global Search (`unified_search` method and unused `UnifiedSearch` instance).

### 5. UI Markup (`ui/index.html`)
- Replaced separate `#witPanel` and `#idxPanel` and broken `#unifQuery` with a single unified `#view-new` section:
  - `.source-segmented`: Segmented buttons for `WitAnime` and `111477`.
  - `.search-section`: Shared `#mainQuery`, category select `#idxCat` (only visible for 111477), `#mainPaste`, `#mainSearchBtn`, `#mainSearchFb`, `#mainResults`.
  - `#showWorkflow`:
    - `#selectedShowCard`: Shows poster, title, source badge, metadata, and "Change Show" button.
    - `#idxSpecificSection`: Versions, smart profiles, and Subtitle Discovery card (`#subDiscoveryBox`).
    - `#witSpecificSection`: Subtle note that Arabic subtitles are built into WitAnime video episodes.
    - `#storageStatusBar`: Storage bar showing on-disk, previously downloaded, remaining episodes, and batch size controls.
    - `#episodesContainer`: Unified episode picker with toolbar and chips grid.
    - `#review`: Review panel.
  - Removed decorative numbered labels (`.step-no`).
  - Removed download location, folder layout, file naming, and quality controls from the main screen.
  - Updated `#wizardDlg` to a 5-step wizard (adding Step 3: Folder Organization & Filename Format).

### 6. UI Styling (`ui/styles.css`)
- Appended styling rules for:
  - `.source-segmented`, `.source-seg-btn`, `.source-seg-btn.active`
  - `.show-header-panel`, `.show-poster-wrap`, `.show-meta-wrap`, `.show-title-row`
  - `.sub-discovery-card`, `.sub-lang-pill`, `.sub-coverage-badge`
  - `.storage-workflow-bar`, `.storage-stats`, `.stat-pill`, `.stat-dot`
  - `.ep.on-disk` (green dot / border)
  - `.ep.downloaded` (blue/muted history styling)

---

## 3. Current Status & Key Files Modified

- Working copy of `ui/app.js` is backed up at `ui/app.js.bak`.
- `ui/index.html` is updated and validated.
- `ui/styles.css` is updated and validated.
- `app_backend.py`, `db.py`, `subtitle_manager.py`, `index_dl.py` are tested and working.
- **The remaining task is updating `ui/app.js`** to wire the unified UI, subtitle discovery, limited storage workflow, and 5-step wizard settings.

---

## 4. Exact Next Steps for the Next LLM

You need to update `ui/app.js` to complete the integration. Specifically:

1. **State `S`**:
   - Add `subDiscovery: { phase: 'idle', checking: false, found: false, languages: [], coverage: {}, selectedLangs: [], confirmed: false, skipped: false, error: '' }`.
   - Add `history: { downloadedKeys: new Set(), onDiskKeys: new Set(), batchSize: 7 }`.
   - Add `subLangs: []` to `S.idx`.
   - Remove unused `unif`.

2. **Source Selection & Search Handling**:
   - Implement `renderSource()`:
     - Toggles `.active` and `aria-checked` on `.source-seg-btn[data-source]`.
     - Shows/hides `#idxCat` (`style.display = S.source === 'idx' ? 'inline-block' : 'none'`).
     - Updates `#mainQuery` placeholder:
       - WitAnime: `"Type an anime title (e.g. Solo Leveling) or paste a link"`
       - 111477: `"Type a show or movie title (e.g. Breaking Bad) or paste a link"`
   - Implement `setSource(src)`: updates `S.source`, calls `set({ source: src })`, re-renders.
   - Implement `runMainSearch()`:
     - If `S.source === 'wit'`: calls `witSearch()`.
     - If `S.source === 'idx'`: calls `smartFind()`.

3. **Search Results in `#mainResults`**:
   - `witSearch()` and `tmdbSearch()` render results into `#mainResults` as `.acard` buttons.
   - Clicking a WitAnime card calls `witPick(i)` -> opens anime -> calls `onShowSelected('wit')`.
   - Clicking a 111477 card calls `tmdbPick(i)` -> matches show -> calls `onShowSelected('idx')`.

4. **Show Workflow (`onShowSelected` and `clearActiveShow`)**:
   - `onShowSelected(source)`:
     - Un-hides `#showWorkflow`.
     - Hides `#mainResults`.
     - Renders `#selectedShowCard` with poster, title, badge ("WitAnime" or "111477"), metadata, and "Change Show" button (`data-act="changeshow"`).
     - If WitAnime: shows `#witSpecificSection`, hides `#idxSpecificSection`.
     - If 111477: shows `#idxSpecificSection`, hides `#witSpecificSection`, renders versions & smart profile, calls `runSubtitleDiscovery()`.
     - Calls `fetchShowHistory()` and `renderStorageAndEpisodes()`.
     - Calls `renderReview()`.
   - `clearActiveShow()`:
     - Resets anime/show data.
     - Hides `#showWorkflow`.
     - Shows `#mainResults`.
     - Focuses `#mainQuery`.
     - Calls `renderReview()`.

5. **Subtitle Discovery for 111477 (`runSubtitleDiscovery` & `renderSubDiscovery`)**:
   - Automatic background check for 111477: `call('subtitles_discover', showTitle, season, eps, 'idx')`.
   - Renders into `#subDiscoveryBox`:
     - Spinner while loading.
     - If subtitles found: displays available languages, coverage badge, checkboxes, `[Add subtitles]` button (`data-act="subadd"`), and `[No subtitles]` button (`data-act="subskip"`).
     - When user clicks `Add subtitles`: sets `S.idx.subLangs = selectedLangs`, displays confirmation pill with `[Change]` button.
     - When user clicks `No subtitles`: sets `S.idx.subLangs = []`, displays skipped note with `[Add Subtitles]` button.
     - If no subtitles found: displays clean info message (no intrusive dialogs).
   - In `startDownload` and `addToQueue`: passes `sub_langs: S.idx.subLangs || []` in the options for `idx_start` / `queue_add_idx`.

6. **Limited Storage Workflow (`fetchShowHistory`, `renderStorageAndEpisodes`)**:
   - Fetches history: `call('get_show_history', S.source, showId)`.
   - Stores `downloadedKeys` (Set) and `onDiskKeys` (Set).
   - For every episode, determines status:
     - `onDisk`: present in local download folder.
     - `downloaded`: in database history, but deleted from disk (watched!).
     - `unseen`: not on disk and not in history.
   - Storage Status Bar (`#storageStatusBar`):
     - Displays: `X on disk`, `Y watched / history`, `Z remaining`.
     - Batch size control: `Batch size: [ 7 ]` (updates `S.history.batchSize` and saves `set({ batch_size: val })`).
   - Toolbar buttons:
     - `[Select Next Batch (${batchSize})]` (`data-act="selbatch"`): Selects next $N$ unseen episodes (or un-downloaded episodes).
     - `[Select Remaining]` (`data-act="selremaining"`): Selects all un-downloaded episodes.
     - `[Select All]` (`data-act="selall"`)
     - `[Clear Selection]` (`data-act="clearsel"`)
     - Custom Range input + `[Apply]` (`data-act="applyrange"`): parses e.g. `1-7` or `S01E01-S01E07`.
     - `[Reset History]` (`data-act="resethistory"`): confirms and calls `call('clear_show_history', S.source, showId)`.
   - Chips: rendered with classes `.on-disk` and `.downloaded` and accurate tooltips.
   - Count badge `#episodesCount`: displays `X of Y episodes selected`.

7. **Settings View (`renderSettings`)**:
   - Clean, organized categories:
     1. Download Locations (`dir`, `dir_idx`)
     2. Video Quality Preferences (`quality`: FHD, HD, SD; `allow_lower`)
     3. Folder & Filename Organization (`idx_layout`: flat vs plex; `idx_naming`: clean vs original; `unzip`, `keep_zip`)
     4. Limited Storage & Batch Downloads (`batch_size`)
     5. Audio & Subtitles (`pref_audio`, `sub_auto_download`, `sub_langs_str`, `sub_provider`)
     6. Advanced Settings (`<details class="adv-settings-box">`): Release Profiles, Media Server (Plex/Jellyfin), WitAnime Servers, Browser Engine, Appearance, Troubleshooting & Diagnostics.

8. **First-Time Setup Wizard**:
   - Update `WIZ_TOTAL_STEPS = 5`.
   - Step 1: Download Location (`dir`)
   - Step 2: Video Quality & Fallback (`quality`, `allow_lower`)
   - Step 3: Folder Layout & Filename Format (`idx_layout`, `idx_naming`)
   - Step 4: Audio Language & Subtitles (`pref_audio`, `sub_auto`, `sub_langs`)
   - Step 5: Summary Review & Finish
   - Save handler: `saveWizardPrefs()` saves `batch_size: 7`, `idx_layout`, `idx_naming`, `dir`, `quality`, `allow_lower`, `pref_audio`, `sub_auto`, `sub_langs`.

9. **Event Binding (`actions` and `bindStatic`)**:
   - Wire segmented source buttons: `.source-seg-btn`.
   - Wire `#mainQuery`, `#mainSearchBtn`, `#mainPaste`.
   - Wire `#batchSizeInp`, `#epRangeInp`.
   - Wire `data-act` actions: `changeshow`, `subadd`, `subskip`, `subedit`, `selbatch`, `selremaining`, `resethistory`, `epchip`, `applyrange`, `witcard`, `tmdbcard`.

---

## 5. Ready-to-Use Code & Implementation Details for `ui/app.js`

Here are the exact JavaScript functions designed for `ui/app.js`:

### A. Subtitle Discovery Implementation
```javascript
async function runSubtitleDiscovery() {
  const box = $('#subDiscoveryBox');
  if (!box || S.source !== 'idx' || !S.idx.show) return;
  const I = S.idx;
  const showTitle = I.show.show || (I.tm.ref && I.tm.ref.title) || '';
  const season = I.scope || 1;
  const episodes = I.eps.map(e => e.episode || e.number).filter(Boolean);
  
  const sub = S.subDiscovery;
  sub.phase = 'checking';
  sub.showTitle = showTitle;
  renderSubDiscovery();
  
  const r = await call('subtitles_discover', showTitle, season, episodes, 'idx');
  if (!r.ok || !r.found || !r.languages || !r.languages.length) {
    sub.phase = 'none';
    sub.found = false;
    sub.languages = [];
    renderSubDiscovery();
    return;
  }
  
  sub.phase = 'found';
  sub.found = true;
  sub.languages = r.languages;
  sub.coverage = r.coverage || {};
  
  const prefLangs = Array.isArray(S.st.sub_langs) ? S.st.sub_langs : ['en'];
  const matching = r.languages.filter(l => prefLangs.includes(l.code)).map(l => l.code);
  sub.selectedLangs = matching.length ? matching : [r.languages[0].code];
  
  if (S.st.sub_auto_download) {
    sub.confirmed = true;
    sub.skipped = false;
    S.idx.subLangs = [...sub.selectedLangs];
  } else {
    sub.confirmed = false;
    sub.skipped = false;
  }
  renderSubDiscovery();
  renderReview();
}

function renderSubDiscovery() {
  const box = $('#subDiscoveryBox');
  if (!box) return;
  const sub = S.subDiscovery;
  
  if (sub.phase === 'checking') {
    box.innerHTML = `
      <div class="sub-discovery-card loading">
        <span class="spinner"></span>
        <div>
          <div style="font-weight:600">Checking for subtitles...</div>
          <div class="muted small">Looking for available subtitle tracks for this show</div>
        </div>
      </div>
    `;
    return;
  }
  
  if (sub.phase === 'none') {
    box.innerHTML = `
      <div class="sub-discovery-card empty">
        <div style="display:flex;align-items:center;gap:8px">
          <svg class="i sm muted"><use href="#i-info"/></svg>
          <span class="muted small">No external subtitles found for this show.</span>
        </div>
      </div>
    `;
    return;
  }
  
  if (sub.phase === 'found') {
    if (sub.confirmed) {
      const names = sub.languages.filter(l => sub.selectedLangs.includes(l.code)).map(l => l.name).join(', ');
      box.innerHTML = `
        <div class="sub-discovery-card confirmed">
          <div style="display:flex;align-items:center;justify-content:space-between;width:100%">
            <div style="display:flex;align-items:center;gap:8px">
              <svg class="i sm" style="color:var(--success, #22c55e)"><use href="#i-check"/></svg>
              <span><b>Subtitles added:</b> ${esc(names)} will be downloaded with episodes.</span>
            </div>
            <button class="btn sm ghost" data-act="subedit">Change</button>
          </div>
        </div>
      `;
      return;
    }
    
    if (sub.skipped) {
      box.innerHTML = `
        <div class="sub-discovery-card skipped">
          <div style="display:flex;align-items:center;justify-content:space-between;width:100%">
            <span class="muted small">No subtitles will be downloaded.</span>
            <button class="btn sm ghost" data-act="subedit">Add Subtitles</button>
          </div>
        </div>
      `;
      return;
    }
    
    const langChips = sub.languages.map(l => {
      const checked = sub.selectedLangs.includes(l.code);
      return `
        <label class="sub-lang-pill ${checked ? 'active' : ''}">
          <input type="checkbox" data-act-change="sublangtoggle" data-lang="${esc(l.code)}" ${checked ? 'checked' : ''}>
          <span class="sub-lang-name">${esc(l.name)}</span>
          ${l.coverage_text ? `<span class="sub-cov-badge">${esc(l.coverage_text)}</span>` : ''}
        </label>
      `;
    }).join('');
    
    box.innerHTML = `
      <div class="sub-discovery-card">
        <div class="sub-card-head">
          <div style="display:flex;align-items:center;gap:8px">
            <svg class="i sm" style="color:var(--accent)"><use href="#i-message-square"/></svg>
            <b>Subtitles found</b>
          </div>
          <span class="muted small">Available for download</span>
        </div>
        <div class="sub-card-body">
          <div style="font-size:13px;margin-bottom:8px">Would you like to download subtitles with the episodes?</div>
          <div class="sub-lang-chips">${langChips}</div>
          <div class="sub-card-actions" style="margin-top:10px;display:flex;gap:8px">
            <button class="btn primary sm" data-act="subadd">Add subtitles</button>
            <button class="btn sm" data-act="subskip">No subtitles</button>
          </div>
        </div>
      </div>
    `;
  }
}
```

### B. Limited Storage & Episode Selection Implementation
```javascript
async function fetchShowHistory() {
  const isWit = (S.source === 'wit');
  const showId = isWit ? (S.wit.anime && S.wit.anime.slug) : (S.idx.show && S.idx.show.show);
  if (!showId) return;
  const dest = isWit ? S.st.dir : S.st.dir_idx;
  const r = await call('get_show_history', S.source, showId, dest);
  if (r && r.ok) {
    S.history.downloadedKeys = new Set((r.downloaded_keys || []).map(String));
    S.history.onDiskKeys = new Set((r.on_disk_keys || []).map(String));
  }
  S.history.batchSize = S.st.batch_size || 7;
}

function getEpisodeItems() {
  const isWit = (S.source === 'wit');
  const epsList = isWit ? (S.wit.eps || []) : (S.idx.eps || []);
  const hist = S.history;
  
  return epsList.map(ep => {
    let key, num, avail = true, title = '';
    if (isWit) {
      num = typeof ep === 'number' ? ep : parseInt(ep, 10);
      key = String(num);
    } else {
      num = ep.episode || ep.number;
      key = ep.key || String(num);
      avail = (ep.available !== false);
      title = ep.title || '';
    }
    const keyStr = String(key), numStr = String(num);
    const onDisk = hist.onDiskKeys.has(keyStr) || hist.onDiskKeys.has(numStr);
    const downloaded = !onDisk && (hist.downloadedKeys.has(keyStr) || hist.downloadedKeys.has(numStr));
    const unseen = !onDisk && !downloaded;
    return { ep, key, num, avail, title, onDisk, downloaded, unseen };
  });
}

function renderStorageAndEpisodes() {
  const isWit = (S.source === 'wit');
  const epContainer = $('#episodesContainer');
  const statusBar = $('#storageStatusBar');
  if (!epContainer) return;
  
  const items = getEpisodeItems();
  if (!items.length) {
    epContainer.innerHTML = `<div class="panel empty"><p class="muted">No episodes found for this show.</p></div>`;
    if (statusBar) statusBar.innerHTML = '';
    return;
  }
  
  let onDiskN = 0, downloadedN = 0, unseenN = 0;
  items.forEach(it => {
    if (it.onDisk) onDiskN++;
    else if (it.downloaded) downloadedN++;
    else if (it.unseen) unseenN++;
  });
  
  if (statusBar) {
    statusBar.innerHTML = `
      <div class="storage-bar-inner">
        <div class="storage-stats">
          <span class="stat-pill on-disk" title="Episodes currently saved on your computer">
            <span class="stat-dot green"></span> <b>${onDiskN}</b> on disk
          </span>
          <span class="stat-pill downloaded" title="Episodes downloaded previously (watched & deleted from disk)">
            <span class="stat-dot blue"></span> <b>${downloadedN}</b> watched / history
          </span>
          <span class="stat-pill unseen" title="Episodes not yet downloaded">
            <span class="stat-dot gray"></span> <b>${unseenN}</b> remaining
          </span>
        </div>
        <div class="batch-control-wrap" style="display:flex;align-items:center;gap:6px">
          <label for="batchSizeInp" class="muted small">Batch size:</label>
          <input id="batchSizeInp" class="input sm" type="number" min="1" max="100" value="${S.history.batchSize}" style="width:55px;text-align:center" title="Episodes to download per batch">
        </div>
      </div>
    `;
  }
  
  const selSet = isWit ? S.wit.sel : S.idx.sel;
  const chipsHtml = items.map(it => {
    const isSel = isWit ? selSet.has(it.num) : selSet.has(it.key);
    let cls = 'ep';
    if (it.onDisk) cls += ' on-disk';
    else if (it.downloaded) cls += ' downloaded';
    if (!it.avail) cls += ' na';
    
    let tooltip = `Episode ${it.num}`;
    if (it.title) tooltip += ` - ${it.title}`;
    if (it.onDisk) tooltip += ' (Saved on disk)';
    else if (it.downloaded) tooltip += ' (Downloaded previously - watched & deleted)';
    else tooltip += ' (Not yet downloaded)';
    
    return `
      <button class="${cls}" data-act="epchip" data-k="${esc(it.key)}" data-num="${it.num}" aria-pressed="${isSel}" ${it.avail ? '' : 'disabled'} title="${esc(tooltip)}">
        ${pad2(it.num)}
      </button>
    `;
  }).join('');
  
  epContainer.innerHTML = `
    <div class="panel">
      <div class="toolbar" style="flex-wrap:wrap;gap:8px">
        <button class="btn sm primary" data-act="selbatch" title="Select the next ${S.history.batchSize} un-downloaded episodes">
          ${icon('play', 'sm')} Select Next Batch (${S.history.batchSize})
        </button>
        <button class="btn sm" data-act="selremaining" title="Select all un-downloaded episodes">
          Select Remaining (${unseenN})
        </button>
        <button class="btn sm" data-act="selall">Select All</button>
        <button class="btn sm" data-act="clearsel">Clear Selection</button>
        <span class="grow"></span>
        <label class="muted small" for="epRangeInp">Custom range</label>
        <input id="epRangeInp" class="input sm" style="width:140px" placeholder="e.g. 1-7 or 8-14" spellcheck="false" autocomplete="off">
        <button class="btn sm" data-act="applyrange">Apply</button>
        <button class="btn sm ghost danger" data-act="resethistory" title="Clear download history for this show">
          Reset History
        </button>
      </div>
      <div class="feedback info" id="epRangeFb" style="display:none;margin:6px 0 0"></div>
      <div class="eps-wrap"><div class="eps">${chipsHtml}</div></div>
    </div>
  `;
  updateEpCountBadge();
}

function selectNextBatch() {
  const isWit = (S.source === 'wit');
  const items = getEpisodeItems().filter(it => it.avail);
  const batchSize = S.history.batchSize || 7;
  
  let candidates = items.filter(it => it.unseen);
  if (!candidates.length) {
    candidates = items.filter(it => !it.onDisk);
  }
  const chosen = candidates.slice(0, batchSize);
  if (!chosen.length) {
    toast('All available episodes have already been downloaded!', 'info');
    return;
  }
  
  if (isWit) {
    S.wit.sel = new Set(chosen.map(c => c.num));
  } else {
    S.idx.sel = new Set(chosen.map(c => c.key));
  }
  syncEpisodeChips();
  toast(`Selected next batch: ${plural(chosen.length, 'episode')} (${chosen[0].num}–${chosen[chosen.length - 1].num})`, 'ok');
}
```

---

## 6. Testing & Verification Guide

Once `ui/app.js` is updated:

1. **Check Python Backend & Database:**
   ```powershell
   python -c "import db, app_backend; print('Backend loaded successfully')"
   ```
2. **Run Unit Tests:**
   ```powershell
   python -m unittest tests/test_subtitle_manager.py
   python -m unittest tests/test_backend.py
   ```
3. **Verify Settings Persistence:**
   Ensure `settings.json` retains `batch_size: 7`, `idx_layout`, `idx_naming`, `quality`, etc.
4. **GUI Launch Test:**
   ```powershell
   python gui.py
   ```
   - Verify segmented source selector switches between WitAnime and 111477.
   - Verify searching WitAnime displays cards; selecting an anime opens `#showWorkflow`.
   - Verify searching 111477 displays cards; selecting a show runs subtitle discovery and displays available subtitle languages.
   - Verify limited storage status bar shows on-disk vs watched/history counts, and "Select Next Batch" selects the next $N$ episodes.
   - Verify Settings view has the 5 clear categories + collapsible Advanced settings.
   - Verify 5-step First-Time Setup Wizard.

---
*Created by Antigravity Assistant. Ready for immediate execution.*
