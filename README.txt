WitAnime Downloader - Git backup safety fix

REPLACE:
  Copy git_backup_safety.py from this ZIP into the root of your WitAnime Downloader project,
  overwriting the existing git_backup_safety.py.

WHAT THIS FIXES:
  - Accepts already-staged `git rm --cached` deletions only when the path is classified
    as private and the local working copy still exists.
  - Rejects unrelated staged additions, edits, and ordinary deletions.
  - Preserves the existing allowlist, staged-content credential scan, outgoing-history audit,
    and release-auto commit/push safeguards.

TESTED:
  - Simulated staged private-file untracking was accepted; the local file remained present;
    the safe commit was audited and pushed to a local test remote.
  - A staged unrelated modification was rejected without committing or pushing.
  - Python syntax compilation passed.
