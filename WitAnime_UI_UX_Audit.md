# WitAnime Downloader — UI/UX Audit & Implementation Specification

**Review basis:** `index.html`, `styles.css`, and `app.js` from the supplied `ui.rar` archive  
**Scope:** front-end interface, interaction logic, accessibility semantics, responsive behavior, and user feedback  
**Review date:** 29 November 2026

## Executive result

The application already has a sensible product structure: a primary download workflow, separate Queue / Watchlist / Library / Downloads / History screens, a Settings page with progressive disclosure, and a first-run wizard. Its visual language is reasonably consistent and has both light and dark themes. I would **keep that structure and improve it incrementally**, rather than replace it with a new visual design.

The most important weaknesses are in interaction reliability and accessibility:

1. The Library search can lose focus because its own input is destroyed after the debounce.
2. Settings re-renders can close Advanced Settings and remove the focused control.
3. Downloads polling can repeatedly replace the area containing the user's focused action and reset the visual context.
4. Start Download and Add to Queue are not protected by one shared busy lock, so rapid or overlapping clicks can submit duplicate work.
5. Several queue actions and settings saves can fail without clear feedback.
6. Many controls have only visual labels, empty switch labels, or incomplete radio-group keyboard behavior.
7. Per-download progress is visually rendered but is not exposed as a properly labelled progress indicator.
8. The 7-column Queue table and multiple row actions are too dense for smaller windows.

The recommended direction is a **reliability-first refinement**: retain the current design, stabilize the DOM, improve semantic HTML and keyboard behavior, and then polish responsive layouts and feedback. This produces a more dependable application with less implementation risk than a wholesale redesign.

### Approaches considered

| Approach | Effectiveness | Reliability / risk | Effort | Decision |
|---|---|---|---|---|
| Full visual redesign of every screen | Could modernize appearance, but does not inherently fix the underlying state, focus, or API-feedback bugs. | High regression risk; likely to disturb working flows and backend assumptions. | High | Not recommended as the first move. |
| Focused, screen-by-screen refinement of the existing UI | Directly fixes the observed failures while preserving the familiar task flow and current design language. | Lowest risk when changes are small and covered by workflow tests. | Medium | **Recommended.** |
| Rewrite the front end in a new framework/component system | Could improve long-term component architecture if the app is expected to grow significantly. | Requires migration, new runtime/build assumptions, and broad regression testing; not justified by the current evidence. | Very high | Consider only as a later product/engineering decision. |

The intended audience is not explicitly defined in the source. I assume a general Windows desktop audience with mixed technical ability, not only power users. That is why common tasks should stay obvious and advanced options should remain available through progressive disclosure.

## 1. Scope, assumptions, and quality bar

### What was supplied

The archive contains application source code rather than a separate design-description document:

- `index.html` — app shell, screens, dialogs, and setup wizard.
- `styles.css` — visual tokens, layout, components, dark mode, and responsive rules.
- `app.js` — state, screen rendering, UI actions, polling, and calls to `window.pywebview.api`.

I therefore reviewed the code as the source of truth. The Python WebView backend, packaging/runtime configuration, and real user research were not included.

### Assumptions used

- This is primarily a Windows desktop application running in a WebView, but it should remain usable at narrow window sizes and with keyboard-only input.
- The two download sources and their backend API contracts must remain intact.
- Existing users should not lose saved settings, selected shows, or download history during the UI changes.
- Settings are intended to save automatically; the interface should make save state visible.
- “Library” is read-only with respect to files, as its current description promises.

### Success criteria

Treat the redesign as successful when:

- A user can search, select a title, choose episodes, review the destination, queue or start exactly once, and understand the outcome without guessing.
- No ordinary control change unexpectedly resets focus, scroll position, an open section, or the user's selection.
- Every input, switch, radio group, progress indicator, dialog, and dynamic status has a meaningful accessible name/role/state.
- All key actions work with mouse and keyboard.
- Queue, Library, Downloads, Settings, and the setup wizard remain usable at 1280px, 1024px, 768px, and 620px widths, and at 200% text zoom.
- Backend errors are visible, specific, recoverable where possible, and never reported as success.
- Light and dark themes maintain readable text and control contrast.

## 2. Priority model

- **P0 — workflow correctness:** can cause lost input, duplicate jobs, silent failure, or blocked workflows. Fix before visual polish.
- **P1 — accessibility and responsive usability:** important for broad usability and WCAG 2.2 AA alignment.
- **P2 — refinement:** improves discoverability, content clarity, consistency, and maintainability.

## 3. P0 — workflow correctness (implement first)

### 3.1 Fix the Library search so typing never loses focus

**Current behavior:** `bindStatic()` debounces `#libSearch` input and calls `renderLibrary()`. `renderLibrary()` replaces all of `#libraryPage.innerHTML`, including the search input that the user is typing into. The input can therefore lose focus after the first debounce. Concurrent `library_list` requests can also finish out of order and show results for an older query.

**Change:** make the Library toolbar persistent and update only a dedicated results container.

**Implementation:**

1. Render the Library header, category filters, search box, and “Missing episodes only” switch once.
2. Add a stable `<section id="libResults" aria-live="off">` below the toolbar. All searches and rescans should update this region only.
3. Add a monotonically increasing request token, for example `S.libraryRequestId`. Capture the token and query before calling `library_list`; discard the response when its token is no longer current.
4. Update `aria-busy="true"` on `#libResults` while a search/scan is pending, and remove it when the latest response is rendered.
5. Debounce search by roughly 250–300ms, but update the state/token immediately on each input event so that older responses are invalidated at once.
6. Do not assign a new value to `#libSearch` during results updates. Preserve the user's text and caret naturally by keeping the input node alive.
7. Preserve the selected category and missing-only checkbox when results change. Update category buttons with `aria-pressed="true|false"`.
8. Show separate empty states: “No media has been scanned yet” with a Scan button; “No titles match this search” with a Clear search action; and “No titles have missing episodes” when the missing-only filter is active.

**Acceptance checks:** type a 10-character query continuously without clicking back into the input; the caret must remain in the field. Type quickly and confirm that a slower earlier request cannot overwrite the newest results. Change categories and the missing-only filter without losing the query.

### 3.2 Preserve Settings focus, scroll, and Advanced disclosure state

**Current behavior:** `renderSettings()` replaces `#setPage.innerHTML`. Segmented-option handlers, some select changes, server toggles, and other setting changes call it. This can destroy the focused element and collapse `<details class="adv-settings-box">` even though the user was working inside it.

**Best solution:** stop rebuilding the entire Settings page for a single setting change. Update the selected state in place and render only dependent controls.

**Implementation:**

1. For segmented controls, update the chosen option's `aria-checked`, selected styling, and stored setting in place. Do not call `renderSettings()` just to change a radio option.
2. For dependent settings (`unzip` → “Keep ZIP file”; media-server type → URL/token fields), update only the relevant subsection.
3. Keep the existing Advanced `<details>` node mounted while the user changes controls inside it.
4. For any unavoidable full render, capture and restore: `.scroll` scrollTop, each `details.open` state, and a stable focus key for the active control (`id`, `data-set`, `data-key` + `data-v`, or `data-srv`). Restore focus with `focus({preventScroll:true})` after rendering.
5. Keep current focus on the changed control unless the control disappears because its parent option was disabled. In that case move focus to the nearest meaningful surviving control.

**Acceptance checks:** open Advanced Settings, change a server toggle, change Appearance, and change a select. The section must stay open, the page must not jump to the top, and keyboard focus must remain visible on the control or a clearly related replacement.

### 3.3 Stop downloads polling from stealing focus

**Current behavior:** `poll()` runs about every 450ms for a running job and calls `renderDownloads()`. `renderDownloads()` may replace `#dlTop.innerHTML` whenever progress/status text changes. If the user is focused on Stop, Show/Hide Browser, Open Folder, Retry, or an error-detail control, the focused node can be detached repeatedly.

**Change:** render the Downloads screen as stable components, not as one HTML string rebuilt on every progress update.

**Implementation:**

1. Keep the page header, action toolbar, episode list, error-detail areas, and technical-log controls mounted.
2. When the job identity changes, render the screen structure once. During polling, update only the status text, counts, progress values, current episode, and changed episode rows.
3. Use stable item IDs as keys when updating episode rows; do not replace the entire list for a percentage change.
4. Preserve the episode-list scroll position when a row changes.
5. Do not announce every 450ms percentage to assistive technology. Announce meaningful milestones (started, an episode completed, attention needed, stopped, completed) and allow users to read exact progress in the visual UI.
6. Keep the Stop action available only while the job is running, and make its effect explicit (for example, “Stop after the current episode” versus “Stop now” if the backend supports those distinct behaviors).

**Acceptance checks:** start a mocked/real download, focus Stop, and let at least 20 poll cycles pass. Focus must remain on Stop and it must remain operable. Repeat with Open Folder and an episode Retry button.

### 3.4 Prevent duplicate Start / Add to Queue submissions

**Current behavior:** `startDownload()` disables only `#startBtn`. `addToQueue()` has no equivalent lock. Both actions can be triggered before the WebView API responds; a user can queue and start the same selection concurrently.

**Change:** add one shared in-flight action guard for the download selection.

**Implementation:**

1. Add a state flag such as `S.downloadActionPending`.
2. At the start of both `startDownload()` and `addToQueue()`, return immediately if the flag is already true.
3. Set it before the first `await`; disable both `#startBtn` and `#queueBtn`; change the active button label to a clear busy state (e.g. “Starting…” / “Adding…”).
4. Put all logic inside `try/finally`; always clear the flag in `finally`, including validation errors, low-space confirmation cancellation, backend rejection, and thrown exceptions.
5. Recompute readiness and re-enable controls in `finally`; do not rely on an old button state.
6. Consider backend idempotency as a second line of defense, but do not assume it exists because the Python backend was not supplied.

**Acceptance checks:** double-click Start, double-click Add to Queue, and click each action rapidly in alternating order. Exactly one backend operation should be submitted; the controls should recover after both success and failure.

### 3.5 Surface every queue-action failure

**Current behavior:** `qmove`, `qpause`, `qresume`, `qretry`, `qcancel`, `qremove`, `qretryall`, and `qcleardone` await the backend and then redraw Queue without checking whether the API returned `{ok:false}`. `qpriority` and Watchlist auto-queue also ignore failure.

**Change:** funnel mutations through one result-aware helper.

**Implementation:**

1. Create `runQueueAction(actionName, apiName, args)`.
2. Disable the initiating button/select while the request is pending, and prevent repeat activation.
3. If the response is missing or `ok !== true`, show an error toast or inline message with the backend error; retain the last known queue state and do not show a success state.
4. If successful, refresh Queue and show a short confirmation only when it helps users understand the result.
5. Apply the same result handling to `queue_set_priority` and `watchlist_update` for auto-queue.
6. On failure, restore the initiating control's enabled state and current value.

**Acceptance checks:** simulate `{ok:false}` for each queue mutation and confirm that the user receives an error and the UI does not pretend the action succeeded.

### 3.6 Fix settings-save failure detection and add save status

**Current behavior:** `noteSave()` reports only `r.ok && r.saved === false`. If `save_settings` returns `{ok:false}`, the UI silently ignores the failure. Autosave has no visible “saving/saved/failed” status.

**Change:** make save state explicit and persistent.

**Implementation:**

1. Treat both `!r` / `!r.ok` and `r.saved === false` as failure.
2. Add a small status near the Settings heading: `Saving…`, `Saved`, or `Couldn’t save — Retry`.
3. “Saved” should include a time label such as “Saved just now” and update only after the backend confirms success.
4. On failure, keep the edited values in memory, show a persistent inline warning with Retry, and clearly state whether changes will be lost when the program closes.
5. Prevent older autosave responses from overwriting a newer save status: use a save sequence number or serialize save requests.
6. Keep toasts for brief confirmation; do not rely on a disappearing toast for a persistent settings-save problem.

**Acceptance checks:** test success, thrown exception, `{ok:false}`, and `{ok:true,saved:false}` responses. Each must produce the correct visible state.

### 3.7 Preserve separate source selections when switching sources

**Current behavior:** `setSource()` calls `resetShowData('wit')` and `resetShowData('idx')`, discarding the selected show and episode selection for both sources. The source selector is still available after a show is chosen.

**Change:** retain source-specific workflow state independently.

**Implementation:**

1. Do not reset both source objects when changing source.
2. Switch `S.source`, update the query/category controls, then render the active source's saved workflow (`renderAll()`).
3. Store the search query and selected category per source as already partly represented by `wit_query`, `idx_query`, and `idx_category`.
4. If a workflow truly cannot be retained because the data has expired, clear only the invalid data and show a small explanation.
5. If the product intentionally wants switching source to reset the selected show, make the source switch itself confirm that destructive change. Preserving the work is the preferred default.

**Acceptance checks:** select a show and five episodes on WitAnime, switch to 111477, then switch back. The WitAnime selection should still be present. Repeat in the other direction.

## 4. P1 — accessibility and interaction semantics

### 4.1 Give every field a real accessible name

**Current gaps found in the source:** Settings' visual `.lbl` text is not associated with many controls; `sw()` produces an empty label around a checkbox; the Library search is placeholder-only; the missing-only switch has its visible text outside the label; Watchlist Auto-Queue text is separate from its checkbox; Queue priority has no title-specific label; API token inputs have placeholders but no labels; path controls use the same generic accessible name (“Folder”).

**Implementation:**

- Prefer `<label for="id">Visible label</label>` with a matching unique `id`.
- For grouped options use `<fieldset><legend>Visible group label</legend>…</fieldset>` where possible.
- For existing custom controls use `aria-labelledby` pointing to the visible `.lbl` and `aria-describedby` pointing to helper or validation text.
- Give path controls distinct names: “WitAnime download folder” and “111477 download folder”.
- Give the Library search the name “Filter media library by title”; give the toggle “Show only titles with missing episodes”.
- Give Queue selects names such as “Priority for [show title]”.
- Give subtitle and media-server token controls visible labels; do not rely on placeholder text.
- Give each Watchlist checkbox a name such as “Automatically queue new episodes of [show title]”.
- Map each Settings switch to the exact corresponding visible label (Smart quality fallback, Keep ZIP file after extracting, Auto-download subtitles, etc.).

Do not use a generic `aria-label="Folder"` for multiple fields. A screen-reader user must be able to tell which folder is being edited.

### 4.2 Correct all custom radio groups

**Current behavior:** several custom groups use `role="radiogroup"` and button children with `role="radio"`, but options do not have a managed roving `tabindex`. The document-level Arrow-key handler moves focus and then clicks the original element; some handlers immediately replace the button, which can leave focus on a detached node. Settings radiogroups do not have a group label.

**Preferred implementation:** use native `<fieldset><legend>` and `<input type="radio">` controls for source, quality, layout, appearance, release profile, season, and version selection wherever practical.

**If retaining custom ARIA buttons:** follow the WAI-ARIA APG radio pattern exactly:

- The group has an accessible name (`aria-labelledby` or `aria-label`).
- Only the checked radio has `tabindex="0"`; all other radios have `tabindex="-1"`.
- Tab enters/exits the group once.
- Space checks the focused option.
- Arrow keys move focus and selection together, with wrapping at either end.
- After a render, focus the corresponding new radio element rather than the old detached node.

Apply this consistently to `.source-segmented`, `seg()`, naming options, candidate results, season selectors, and release versions.

### 4.3 Make Library cards keyboard-operable

**Current behavior:** Library media cards are clickable `<div>` elements with `data-act="libdetail"`. They have no keyboard role, focusability, or native button behavior.

**Change:** render each item as an `<article>` containing a real button such as “View episodes for [title]”. The button may visually cover the card, but it must remain a real button with visible focus styling. Keep decorative poster and metadata outside the button's accessible name when necessary.

**Acceptance checks:** Tab to every card, activate with Enter and Space, and verify that the dialog opens. The dialog must return focus to the card's button when closed.

### 4.4 Improve episode-grid semantics and keyboard efficiency

The episode grid can contain many controls, each currently a separate button. Keep the current click and Shift-range behavior, but:

1. Give each button an accessible name that explains season, episode, availability, on-disk/downloaded state, and selected state. Example: “Season 2, episode 4, available, already on disk, not selected.”
2. Keep the visible legend for states such as selected, on disk, previously downloaded, unavailable, and missing.
3. Never rely on color alone to communicate state; pair colors with text, an icon, a pattern, or a label.
4. Consider a grid keyboard pattern or a single-tab-stop grid if very large shows make normal Tab navigation exhausting. If implementing a composite grid, follow the ARIA grid pattern rather than adding ad hoc arrow handling.
5. Preserve Shift-range selection and announce the resulting count in the existing status area (for example “12 episodes selected”).

### 4.5 Expose downloads and scans as accessible progress

**Current behavior:** progress is represented by a styled bar and text, but the bar has no programmatic progress role/value/name. Current stage, Library scan, and search state are not consistently announced.

**Implementation:**

- Prefer a native `<progress max="100" value="…">` with an associated label.
- For a custom progress bar, provide `role="progressbar"`, `aria-valuemin="0"`, `aria-valuemax="100"`, and a current `aria-valuenow` when known, plus an accessible name such as “Download progress for [title]”.
- For unknown progress, use an indeterminate state and omit `aria-valuenow`.
- Set `aria-busy="true"` on the content region while a scan/search is active, and remove it when finished.
- Add a stable `role="status" aria-live="polite" aria-atomic="true"` region for messages such as “Searching…”, “18 results found”, “Library scan complete”, and “Download completed”.
- Reserve `role="alert"` for important errors that need immediate attention; do not make routine progress updates assertive.
- Do not update live text for every polling tick. Announce meaningful milestone changes only.

### 4.6 Label, focus, and size every dialog correctly

**Current state:** the native `<dialog>` elements have headings, but their dialog accessible names/descriptions are not explicitly connected. Modal focus restoration is not consistently managed across custom dialog triggers.

**Implementation:**

- Add `aria-labelledby` for `#dlg`, `#helpDlg`, `#wizardDlg`, and `#missingDlg`, pointing to the visible heading IDs.
- Add `aria-describedby` where a short explanation is present and useful.
- When a dialog opens, move focus to its first meaningful control or heading with `tabindex="-1"`; retain native modal focus containment.
- On close, return focus to the element that opened it. For `showLibraryDetail()`, this requires the card's real button to be the trigger.
- Give dialog close buttons precise names and ensure every action can be reached with keyboard.
- Constrain dialog content to the available viewport (`max-height: calc(100dvh - 32px)`) and use an internally scrollable body on short windows. The wizard must not overflow vertically on laptop-sized displays.
- Do not add nested dialogs; keep the interaction in one focused surface.

### 4.7 Review contrast and target sizes

The following token pairs were calculated directly from the supplied CSS values:

| Token pair | Contrast | Recommendation |
|---|---:|---|
| Light `--faint #8a94a4` on white | 3.06:1 | Too low for ordinary placeholder/small text. Darken, or restrict it to decorative/non-text use. |
| Dark `--faint #7a8494` on `#1e222a` | 4.22:1 | Slightly below the 4.5:1 body-text target. Darken/lighten to provide headroom. |
| Light `--ok #138a47` on white | 4.42:1 | Just below 4.5:1 for small text. Adjust slightly darker. |
| Light `--accent #2f6bff` on white | 4.50:1 | At the threshold; use a small safety margin for rendering variability. |
| Light `--muted #626d7e` on white | 5.24:1 | Passes for ordinary text. |
| Dark `--muted #9aa4b4` on `#1e222a` | 6.33:1 | Passes for ordinary text. |

These are token-to-background checks, not a complete contrast audit of every surface and state. Recheck each token against all surfaces, including `surface-2`, borders, badges, disabled states, and hover/focus variants, in both themes.

Also:

- Keep a visible focus indicator with adequate contrast and offset.
- Ensure focused items are not entirely hidden behind sticky or fixed content.
- Meet WCAG 2.2 AA target size: at least 24×24 CSS px or sufficient spacing under the criterion's exceptions. For frequent/touch-friendly actions, aim for about 40–44px.
- Test text resizing to 200% and ensure the interface reflows without clipped controls or lost functionality.

## 5. P1 — screen-by-screen improvements

### 5.1 Download / Discover

**Keep:** the two-source model, title search, poster-based result selection, and the review panel with explicit destination and selected episode summary.

**Change:**

1. Put the search field and search action inside a semantic `<form role="search">`; Enter should submit and the search button should work. Use `type="search"`, a persistent visible label, and a clear button when text exists.
2. Keep `#mainResults` stable while updating result content. Set `aria-busy` during searches and use a polite status message for result count / no results.
3. Ensure result cards have a clear, unique action name (for example “Select [title]”). Keep the selected result state visible and exposed programmatically.
4. When a show is selected, make the selected show header, source, season, quality/version, and episode selection visually distinct as a coherent flow.
5. Keep one dominant primary action in the review footer. “Add to Queue” should be the secondary action; avoid making both actions equally prominent.
6. Keep the explanation for a disabled action visible: state exactly what the user must do (select a show, select a version, choose episodes, select a server, or fix the destination).
7. If the user switches source after making selections, preserve the old source's state as described in §3.7.
8. If a recommendation is chosen, provide a clear route back to the original show without losing its state.

**Acceptance checks:** submit with Enter; paste a supported URL; search with no results; select a result; change source and return; use keyboard to select an episode and begin queueing.

### 5.2 Queue

**Current behavior:** a 7-column table includes multiple row actions (move up/down, pause/resume, retry, cancel, remove) and a priority select. The table is placed inside the same 880px page width as settings and forms.

**Change:** give Queue a wider layout and progressively reduce action density.

**Desktop implementation:**

- Use a wider content variant (roughly 1100–1200px) for Queue, Downloads, and History while retaining narrower form width for Settings.
- Keep title, source, status, progress, and priority visible.
- Put secondary row operations in one “More actions” menu per row, or reduce the number of simultaneously visible actions based on status.
- Use explicit action names: “Move [title] earlier”, “Move [title] later”, “Pause [title]”, “Resume [title]”, “Cancel [title]”, “Remove [title]”.
- Add an accessible name to the Priority control.
- Show readable status labels (“Waiting”, “Downloading”, “Paused”, “Completed”, “Failed”, “Cancelled”) instead of exposing raw internal enum values.
- Use a progressbar with a title-specific label.

**Narrow-window implementation:** at widths where seven columns no longer fit, switch to stacked queue cards: title and status first; progress and priority next; one More actions control at the end. Do not merely force horizontal scrolling as the only mobile adaptation.

**Acceptance checks:** queue 10 items; test all status states; use keyboard to reach every action; resize to 768px and 620px; verify there is no clipped priority or hidden action.

### 5.3 Watchlist

**Keep:** the show cards, new-episode state, check and remove actions, and per-show auto-queue preference.

**Change:**

- Associate the Auto-Queue visible label with its checkbox (clicking the words should toggle the switch).
- Give each checkbox the accessible name “Automatically queue new episodes of [title]”.
- Show a small inline busy state during per-show Check and Check All; disable the initiating action during the request.
- Check every `watchlist_update` result and display failure rather than silently ignoring it.
- Make Remove an icon button with `aria-label="Remove [title] from Watchlist"`, not a title-only icon.
- Keep “NEW” paired with text/icon, not color alone.

**Acceptance checks:** toggle Auto-Queue with keyboard and by clicking its label; simulate a failed save; check one show and all shows; verify busy controls recover.

### 5.4 Media Library

In addition to the persistent search fix in §3.1:

- Convert clickable card containers to `<article>` with an explicit “View episodes” button.
- Add `aria-pressed` to category filter buttons and ensure the active filter is not conveyed by color alone.
- Connect the missing-only switch to its visible label.
- Distinguish first-run empty, no search matches, and filter-empty states.
- Display scan progress in the header and keep the Rescan button disabled while scanning.
- Give scan failures an inline message with Retry; do not leave users with an empty-looking page.
- Add a “Clear filters” action when category/search/missing-only filters produce no results.
- Keep the “read-only scanner” promise clear; never label an action in a way that implies files will be modified.

### 5.5 Downloads

In addition to stable rendering and semantic progress in §3.3 / §4.5:

- Make the current episode/phase the main status line; show completed, skipped, failed, and attention-needed counts as secondary information.
- Provide both visual progress and concise text (for example, “6 of 24 episodes complete · 25%”).
- Present error details with three clear parts: what happened, what is safe, and the next action. The existing structure is a good base; keep it and simplify repeated technical wording.
- Keep Retry next to the relevant episode error and give it a name containing the episode number/title.
- Keep the technical log collapsed by default, but provide a clear Copy log action and a status confirmation when copied.
- Explain what Stop does before the user confirms, especially whether the current file may be partial or whether completed files remain.
- Do not announce every progress tick; announce meaningful state transitions.

### 5.6 History

**Keep:** grouped history by title and the explicit confirmation that removing a history record does not delete downloaded files.

**Enhance:**

- Add search by title and a sort control (most recently downloaded, title A–Z, most episodes).
- Provide a clear empty state for never-downloaded users and a separate empty state when filters return no results.
- Make episode details keyboard accessible and give each Play button a filename/title-specific accessible name.
- Keep the destructive distinction explicit: “Remove from History” is not “Delete downloaded files”. Maintain the current confirmation wording that says files are kept.
- If the history list can grow large, paginate or virtualize it rather than rendering every group at once.

### 5.7 Settings

**Keep:** the current top-level groups and the Advanced Settings disclosure. This progressive-disclosure model is appropriate for a mix of basic and expert options.

**Change:**

1. Add the save status described in §3.6 beside the Settings heading.
2. Ensure every visible setting row is programmatically connected to its control (see §4.1).
3. Keep segmented controls keyboard-correct and give every group a visible/programmatic label.
4. For folder controls, label both the input and Browse button specifically; e.g. “Browse for WitAnime download folder”.
5. Add show/hide controls for API keys and server tokens, with accessible names that change when toggled. Keep the value masked by default.
6. Put credential fields under a clearly named Integrations section and explain which settings require a key. Show inline saved/invalid/connection-test results next to the relevant field, not only a toast.
7. When `ms_type` is `none`, hide or disable its URL, token, and connection-test fields; when Plex/Jellyfin is selected, show only relevant fields and examples.
8. Explain dependent options in place (for example, “Keep ZIP” only applies when automatic extraction is on).
9. Keep Reset Settings visually separated from ordinary preferences and require confirmation with a clear explanation that the setup wizard will run again.
10. Consider adding a Settings search only if user testing shows the page is difficult to scan; do not add a search box before fixing labels and grouping.
11. Keep destructive or high-impact actions deliberate: Reset Settings must require confirmation; canceling a running queue item should confirm if it can interrupt or discard work; clearing finished queue records should explain that it removes queue entries, not downloaded files. For reversible removals, prefer a short-lived Undo action rather than a confirmation dialog for every small action.

### 5.8 First-run setup wizard

The wizard is a useful, friendly onboarding flow, but several correctness details should be fixed.

1. **Rename “Skip to defaults”:** the current `wizSkipBtn` calls `saveWizardPrefs()` using the form's current values; it does not necessarily apply defaults. Rename it to “Finish with current choices” or change the handler so it really applies documented recommended defaults.
2. **Validate before completion:** wait for the latest folder validation. Disable Finish while validation is pending or invalid; do not complete the wizard based solely on the status text.
3. **Represent both download destinations:** the app has `dir` and `dir_idx`, but the wizard only writes `dir`. Either add a step/field for the 111477 folder or explicitly explain that this is only the WitAnime folder and retain a separate, clearly surfaced 111477 destination setting.
4. **Preserve “Any / Original”:** `openWizard()` currently uses `pref_audio || 'Japanese'`, which turns a legitimate empty-string value into Japanese. Default only when the setting is missing (`null` / `undefined`), not when it is intentionally empty.
5. Add a step indicator that communicates both step number and step name (for example, “Step 2 of 5: Video quality”), not just unlabeled dots.
6. Give each radio group a real group label or `<fieldset><legend>`.
7. Keep Back/Next labels consistent; on the final step use “Finish setup”.
8. On completion, return focus to the control that opened the wizard and announce success in the global status region.

**Acceptance checks:** try a nonexistent folder; change the folder while validation is pending; complete with Any / Original audio; use Finish and Skip; verify `dir_idx` is not silently overwritten or omitted without explanation.

## 6. P2 — visual system and content refinement

### 6.1 Keep the current design language; standardize its tokens

The existing token-based color system, card surfaces, rounded controls, and light/dark themes provide a reasonable foundation. Do not replace them just to make the app look different.

Do:

- Introduce/standardize spacing tokens (4, 8, 12, 16, 24, 32px), control heights, border radii, and surface elevations.
- Replace repeated inline styles with component classes after behavior changes are complete.
- Keep body text comfortable at the current 14px baseline; raise frequently read helper/metadata text from 10–12px where it carries useful meaning.
- Use consistent button tiers: one primary action per local section; secondary actions outlined/neutral; destructive actions clearly distinct.
- Aim for 40–44px high controls for common actions and keep all interactive targets at least 24×24px or sufficiently spaced.
- Review all empty, loading, error, disabled, hover, selected, and focus states in both themes.
- Remove unused legacy CSS only after confirming its selectors are no longer generated by the current JS.

### 6.2 Use task-oriented, actionable text

Prefer concise labels that describe the result of activating a control:

- “Start Download” / “Collect Links” (current dynamic label is useful).
- “Add to Queue”.
- “View episodes”.
- “Rescan folders”.
- “Retry episode 04”.
- “Open download folder”.

Avoid generic icon-only controls without an accessible name. Keep explanatory copy short and place detailed technical information in expandable sections.

### 6.3 Responsive behavior

The current CSS has responsive rules, but some dense structures still rely on shrinking or horizontal overflow.

Implement these layout rules:

- **1200px and wider:** Queue/Downloads/History may use a wider reading column; Settings and onboarding forms retain a moderate width.
- **900–1200px:** keep the sidebar usable; use icon-only navigation only when its labels remain available to assistive tech and a tooltip is available visually.
- **760–900px:** let the source selector, review summary, and settings controls wrap naturally; avoid fixed-width fields that push the viewport wider.
- **620–760px:** convert Queue table rows into cards; stack the action footer; keep all form controls full-width where needed.
- **Below 620px:** single-column cards, stacked toolbar controls, responsive dialogs, and no horizontal page overflow.
- At 200% text zoom, ensure the user can still reach all actions and read validation/status text.

### 6.4 Navigation and focus movement

The nav buttons already expose `aria-current="page"`, which is good. Add:

- A “Skip to main content” link at the top of the app shell.
- After a screen change, move focus to that screen's `<h1 tabindex="-1">` (or an equivalent page heading) so keyboard and screen-reader users understand the context change.
- Maintain a clear focus ring in both themes.
- When the sidebar is collapsed, preserve visible tooltips and accessible labels; do not rely on a native `title` tooltip as the only way to understand an icon.

## 7. Implementation order

Use this order to reduce regression risk:

| Order | Work package | Files / functions | Priority |
|---:|---|---|---|
| 1 | Persistent Library toolbar + request sequencing | `app.js` — `renderLibrary()`, `bindStatic()` | P0 |
| 2 | Shared Start/Queue action lock | `app.js` — `startDownload()`, `addToQueue()`, `renderReview()` | P0 |
| 3 | Result-aware queue and watchlist mutations | `app.js` — `actions.q*`, `qpriority`, `wlautoqueue` | P0 |
| 4 | Save-state handling | `app.js` — `noteSave()`, `saveNow()`, settings heading | P0 |
| 5 | Stable Settings rendering/focus | `app.js` — `renderSettings()`, `setseg`, settings change handler | P0 |
| 6 | Stable Downloads progress updates | `app.js` — `renderDownloads()`, `poll()` | P0 |
| 7 | Form labels, radio semantics, dialogs | `index.html`, `app.js` | P1 |
| 8 | Progress/status semantics | `app.js`, `index.html`, `styles.css` | P1 |
| 9 | Queue responsive cards and row actions | `app.js` — `renderQueue()`, `styles.css` | P1 |
| 10 | Wizard correctness | `app.js` — `openWizard()`, `saveWizardPrefs()`, `index.html` | P1 |
| 11 | Discover / Watchlist / Library / History polish | `app.js`, `index.html`, `styles.css` | P1/P2 |
| 12 | Token cleanup, responsive refinement, dead CSS cleanup | `styles.css`, then HTML/JS | P2 |

Do not combine all twelve work packages into one huge rewrite. Ship and test in small, reversible batches.

## 8. Verification plan (must pass before release)

### Functional regression

- Search each source by title and URL.
- Change source back and forth after selecting a show and episodes.
- Select one episode, a range, all, remaining, and a batch.
- Verify on-disk, previously downloaded, unavailable, and failed episode states.
- Try both Add to Queue and Start Download; rapidly double-click each.
- Test low-disk-space confirmation, cancel, retry, and backend error responses.
- Confirm destructive actions explain the consequence before proceeding; confirm non-destructive queue actions do not create unnecessary confirmation friction.
- Test Queue move, pause, resume, retry, cancel, remove, retry-all, and clear-finished.
- Toggle Watchlist auto-queue and simulate an API failure.
- Search, filter, scan, and open episode details in Library.
- Run a download through multiple polling updates while keyboard focus is on each action.
- Remove a history record and confirm the message still states that files are retained.
- Save every setting type and simulate a failed save.
- Complete the wizard with valid and invalid paths and with Any / Original audio selected.

### Accessibility and interaction

- Keyboard-only pass: Tab, Shift+Tab, Enter, Space, arrow keys, Escape.
- Confirm that radio groups enter as one Tab stop and that arrow keys select as they move.
- Confirm every input has a meaningful accessible name and relevant help text.
- Confirm dialog labels, initial focus, focus containment, and focus return.
- Confirm progress labels/values and status announcements with a screen reader.
- Verify focus is never fully hidden behind sticky/fixed content.
- Check contrast for all text and interactive states in light and dark themes.
- Check 200% zoom and 620px / 768px / 1024px / 1280px widths.

### Runtime / backend integration

The supplied archive does not include the Python API implementation, so the review cannot verify the actual meaning or return shape of every backend method, nor test real downloads, file operations, disk validation, token storage, or WebView-specific behavior. Before release, run the above checks against the actual packaged app and its supported WebView version. Confirm that the front-end continues to use the existing API names and argument shapes unless a backend change is deliberately versioned.

## 9. Research basis and implementation references

These are implementation references, not visual templates to copy wholesale. They were selected because they directly cover the patterns used by this program.

- **W3C WAI — Labelling Controls:** labels should identify every field and be explicitly or implicitly associated with the control. This supports the label corrections in Settings, Library, Watchlist, and Queue.  
  https://www.w3.org/WAI/tutorials/forms/labels/
- **WAI-ARIA Authoring Practices — Radio Group Pattern:** defines the correct Tab, Space, and arrow-key behavior; the roving `tabindex` example is the reference for custom segmented controls.  
  https://www.w3.org/WAI/ARIA/apg/patterns/radio/  
  https://www.w3.org/WAI/ARIA/apg/patterns/radio/examples/radio/
- **MDN — HTML `<progress>`:** native progress provides the progressbar role; label it, and set `aria-busy` on the region being updated when appropriate.  
  https://developer.mozilla.org/en-US/docs/Web/HTML/Reference/Elements/progress
- **W3C WCAG 2.2:** relevant criteria include text contrast, text resizing, target size minimum, focus not obscured, labels/instructions, and status messages.  
  https://www.w3.org/TR/WCAG22/  
  https://www.w3.org/WAI/WCAG22/Understanding/target-size-minimum  
  https://www.w3.org/WAI/WCAG22/Understanding/focus-not-obscured-minimum  
  https://www.w3.org/WAI/WCAG22/Understanding/labels-or-instructions
- **W3C — Status Messages (4.1.3):** important search, scan, save, and progress status can be exposed without moving focus.  
  https://www.w3.org/WAI/WCAG21/Understanding/status-messages
- **Microsoft Fluent 2 — Toast usage:** reserve temporary toasts for useful but non-critical information; keep important errors and required action in persistent message surfaces; avoid excessive assertive announcements.  
  https://fluent2.microsoft.design/components/web/react/core/toast/usage/
- **Microsoft Fluent guidance for compact action layouts:** keep primary actions limited, place secondary operations in overflow, and use explicit outcome-oriented labels.  
  https://learn.microsoft.com/en-us/microsoftteams/platform/html-widgets/ux-guidelines

## Final recommendation

Do not redesign the app from scratch. Keep the existing screen model and visual identity. Fix the Library / Settings / Downloads re-render problems, guard submission actions, surface API failures, and correct labels, radio behavior, progress semantics, and dialogs first. Then make Queue responsive and finish the visual-token cleanup. That path delivers the biggest improvement to user trust and day-to-day usability while minimizing backend and regression risk.
