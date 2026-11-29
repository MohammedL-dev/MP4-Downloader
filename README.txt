SEARCH (WitAnime)
-----------------
WitAnime no longer needs a pasted link: type an anime title or keyword and press Search. The results appear as cards
(poster, title, type, year, rating). Click one: the program opens its page on the site (witanime.site/anime/NAME), reads the
episode list and fills in the first episode link for you. Everything after that (episode range, quality, servers, download)
is exactly as before. Pasting an episode link still works ("Already have an episode link?").
 * New file: wit_search.py (search + page reading, no new packages). Tests: tests/test_search.py (+ tests/fixtures).

NEW WINDOW (version 2.0)
------------------------
The program now opens a modern window (HTML interface shown with Microsoft Edge WebView2, through "pywebview").
 * Needs: the pywebview package (added to requirements.txt - the setup/repair step must install it) and the
   Edge WebView2 runtime (part of Windows 11 and of up-to-date Windows 10).
 * If either is missing, the classic window opens instead - the program always starts.
   Force the classic window with the environment variable WITDL_CLASSIC=1.
 * The download engines (witanime_dl.py, index_dl.py, index_core.py) are unchanged, and so is the command line.
   Saved settings (settings.json) from the old window are read as before.
 * New files: app.py (starts the window), app_backend.py (bridge), ui/ (the interface),
   dev_server.py (the same interface in a normal browser: python dev_server.py, open http://localhost:5173).
 * Tests: python -m unittest discover -s tests

WITANIME DOWNLOADER - how to use
================================

Works on Windows 10 / 11. You do NOT need to install Python or anything else.
It has its own browser inside - it does not use (or care about) the browser
you normally use (Brave, Chrome, Edge...).


STEP 1 - Unzip this package
---------------------------
1. Do NOT open the program from inside the zip file.
2. Right-click the zip file > Properties > tick "Unblock" (if you see it) > OK.
3. Right-click the zip file > "Extract All..." > Extract.
   Tip: put it in a simple folder like your Desktop or C:\WitAnime.


STEP 2 - Start it
-----------------
Double-click:   Start WitAnime Downloader.bat

* If Windows says "Windows protected your PC": click "More info",
  then "Run anyway". (It says this for any program it does not know.)
* The FIRST time only, a black window installs the needed parts and
  downloads a browser (about 150 MB). It takes 3-10 minutes.
  Do not close it. When it finishes, the program window opens.
* Next times it opens right away.


STEP 3 - Download
-----------------
1. Open the anime on WitAnime in your normal browser, go to any episode,
   copy the link from the address bar, and paste it in the program.
   Example: https://witanime.site/watch/chii-fuyo/1
2. Choose which episodes (or leave empty for all), the quality, and the
   folder where files will be saved.
3. Click START.

What you will see:
- The program works with a HIDDEN browser. No browser window pops up.
  Just leave the computer alone and watch the messages in the program.
- Each episode is UNZIPPED automatically as soon as it finishes downloading
  (you get the video file directly; the .zip is deleted after it has been
  unzipped successfully).
- If a website asks "are you a robot?", the browser window opens BY ITSELF.
  Solve the check in it - the window hides again afterwards.
- You can open/close the hidden browser window yourself with the button
  "Show / hide browser window" (only needed if you are curious or stuck).
- Ad pop-ups are closed automatically. If the browser window gets closed by
  accident, the program reopens it and continues.
- If the internet drops in the middle of a download, it continues from
  where it stopped.

At the end the program lists which episodes worked and which did not
(deleted file, quality missing, etc.). Click "Open folder" to see your files.
Run it again for the same anime and finished episodes are skipped.

Files are named like:  E01 - <name>.mkv   (E01 = episode 1)


SERVERS
-------
Tick the servers you allow and choose the order they are tried in.
- Mediafire, Workupload, Gofile: the download starts as soon as the page opens.
- Wahmi: makes you wait about 60 seconds before the download button appears.
  The program does NOT sit through that wait once per episode. It opens the
  Wahmi page of episode 1, leaves that tab counting down, goes on to episode 2,
  then 3 ... and comes back to each tab the moment its timer is over.
  "Wahmi: episodes at once" = how many tabs count down at the same time
  (default 3; a lower number is gentler on the site, you can raise it to 8).
  While one file is being saved, the other tabs keep counting down.
- Mp4upload and Hexload are EXPERIMENTAL (not ticked by default). The program
  could not see their real download pages yet, so it just looks for a download
  button / file link and tries. If one fails: tick "Detailed log", run it
  again and send the "debug" folder to the person who gave you this program.
- If a server is dead or fails for an episode, the next ticked server is tried.
- Wahmi, Gofile, Mp4upload and Hexload downloads have no percentage bar: the
  window says "downloading..." until the file is complete.


OPTIONS
-------
- Browser to use: "Automatic" is fine. (Brave / Edge / Chrome also work if
  they are installed on this PC; if the choice is missing, it picks another.)
- "If it fails, try a lower quality": FHD -> HD -> SD.
- "Unzip each episode automatically": on by default.
- "Keep the .zip file after unzipping": off by default (saves disk space).
- "Only collect download links": does not download anything. It saves the
  links in a file (links.txt) that you can paste into Free Download Manager.
  (Workupload, Gofile, Wahmi, Mp4upload and Hexload cannot be sent to a download
  manager: their page links go to links_manual.txt - open those in a browser.)
- "Keep the browser window visible all the time": only for troubleshooting.
- "Detailed log": turn on ONLY if something goes wrong. It creates a "debug"
  folder inside the anime's download folder. Zip that folder and send it to
  the person who gave you this program.


PROBLEMS?
---------
- Setup failed / program will not open: double-click "Repair setup.bat".
- The window closes immediately or shows an error: send the file
  gui_error.log (in this folder) to the person who gave you this program.
- A zip could not be unzipped (password, damaged, or not a real zip): the
  program says so, keeps the file untouched, and lists the episode under
  "Episodes that need attention".
- Antivirus complains: this program contains its own Python and drives a
  browser, which some antivirus tools do not like. It is not a virus; you may
  need to allow the folder.
- To remove the program: just delete the whole folder.


=====================================================================
SECOND SOURCE: 111477  (series & movies, many versions)   [NEW]
=====================================================================
At the top of the window choose "Download from:  111477 ...".

STEP 1 - Find the show
  Type the show name (example: Ben 10) and press Find, OR paste the link of
  the show's folder from the site (example: https://a.111477.xyz/tvs/Ben%2010/).
  A link of ONE season also works. Pasting the link is the most reliable way.
  If you type a name, the program tries the exact folder name first, then a
  smart search of the site's title list (saved for a day, so only slow once).
  If several shows match, pick the right one and press "Use this one".

STEP 2 - Choose the version and the episodes
  The program looks at ALL the files of the show and groups them into versions
  (for example: "1080p | WEB-DL | x265 | MKV | GROUP", 12 episodes).
  1. Click ONE version in the list (nothing is selected until you click).
  2. Write which episodes you want from it:  1-12   or   1,3,5-8
     (leave empty = every episode of that version).
  If the show has several seasons, pick the season first (or "All seasons").
  With "All seasons" you can write:  30, 31  (counted over all seasons in a row),
  or  S1E2, S3E10   S1E2-S1E5   S2 (a whole season)   S1-S2.
  The "Audio language" column is filled in a few seconds after the list appears:
  the program reads the first bytes (about 2 MB) of ONE episode of each version
  and looks at the language written inside the file (for example Hebrew or English).
  If the column says "unknown", the file does not say - download one episode to see.
  Under the list you see how many episodes and how many GB you selected.
  If an episode you asked for does not exist in that version, it is listed
  as "Not in this version".

STEP 3 - Folder, names, Start
  Names: "Show - S01E01.mkv" (clean) or the original names from the site.
  Folders: one folder per show, or Show / Season 01 (Plex, Jellyfin).
  Press Start. If the disk has less free space than you selected, it downloads
  the episodes in order and STOPS when the disk is full (it tells you which
  ones are left). Finished episodes are skipped on the next run; interrupted
  files continue where they stopped (when the direct link is allowed).

IF THE SITE BANS YOU ("Error 1015 - You are being rate limited")
  The program stops by itself and tells you. Wait 30-60 minutes (sometimes a few
  hours) and do NOT keep trying - that makes the ban longer. Show/season lists are
  remembered for a day, so pressing Find again does not ask the site again.

ROBOT CHECK
  The site is protected by Cloudflare. When a check appears, the browser window
  opens by itself - tick the box there; the window hides again. The program
  first tries to download directly with the cookies from your check (fast, can
  resume). If the site refuses that, it automatically switches to downloading
  through the browser (slower, cannot resume a half file, may ask again).

IF IT DOES NOT WORK
  Tick "Detailed log" and run again: a folder "debug_111477" is created.
  Command line help:   python index_dl.py --help
  Diagnostics:         python index_dl.py --probe <show or file link> --out probe
  (writes probe_report.txt - send it to the person who gave you this program)

Files added: index_core.py, index_dl.py, gui_index.py, tests/.
WitAnime itself was not changed (only the browser profile folder is now configurable).

=====================================================================
111477: SEARCH BY TMDB  [NEW]
=====================================================================
At "Find a show or movie" type a title: matching movies / TV shows from TMDB appear as cards (poster, title,
original title, year, type, description). Click the right one; the program then looks for its folder on 111477
using the title, the original / alternative titles, a punctuation-free form and, last, distinctive keywords,
ranked by title similarity and release year. It NEVER picks for you: choose the right folder, press
"Use this show", and everything after that is the same as before.
 * The directory selector still narrows the search. In "Auto" the TMDB type only sets the ORDER (a movie looks
   in movies first, a Korean show in kdrama first); every directory can still be searched.
 * Cheap first: the saved directory lists (valid for a day), then a few exact-name requests, and a directory
   list is downloaded only when needed. "Search all directories too" reads the rest. A ban is never retried.
 * Pasting a folder link, or "Search folder names instead", works exactly as before.
 * TMDB key: tmdb_config.json (token / api_key) or the environment variables TMDB_TOKEN / TMDB_API_KEY.
 * New files: tmdb_client.py, tmdb_match.py, tmdb_config.json, tests/test_tmdb.py.
   Changed: index_dl.py (--tmdb-match), app_backend.py, ui/*, tests/fake_engine.py.

WINDOWS EXECUTABLE BUILD (UPDATED ICON)
---------------------------------------
The Windows app, uninstaller, and setup installer use ui/icon.ico. This is the
sparkles download icon. After changing the Python or UI source, rebuild the
Windows executables on Windows (not Linux/macOS):

  1. Install the packages from requirements.txt.
  2. Run: python build_distribution.py
  3. The rebuilt executables are written to dist/ and the main app/uninstaller
     are copied into the project folder.

The pre-existing .exe files in an update archive are not automatically rebuilt
when the source code changes. Run this build step to make the executable include
these updates and the sparkles icon.
