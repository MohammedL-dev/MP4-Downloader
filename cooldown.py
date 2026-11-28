"""
cooldown.py - shared, persistent, per-host rate-limit cooldown state.

Design goals (Improvement 4):
  * Per source-host cooldown (WitAnime and 111477 are independent).
  * Shared across the main process and all helper/engine subprocesses.
  * Survives application restarts (persisted to a JSON file with atomic writes).
  * Before every outbound request, check the host's cooldown.
  * Respect Retry-After headers and explicit reset times.
  * Conservative configurable fallback when no explicit duration is given.
  * No tight retry loops; a single controlled request when cooldown ends.
"""
import json
import os
import re
import time
from email.utils import parsedate_to_datetime
from pathlib import Path
from threading import Lock

# Where the state file is written — in the application directory, NOT the source repo.
_APP_DIR = Path(os.environ.get("WITDL_APP_DIR") or Path(__file__).resolve().parent)
_STATE_DIR = Path(os.environ.get("WITDL_STATE_DIR") or str(_APP_DIR))
STATE_FILE = _STATE_DIR / "cooldown_state.json"

# Default cooldown durations (seconds) when no server hint is given.
DEFAULT_COOLDOWN = 60 * 30          # 30 minutes
MIN_COOLDOWN = 60                    # never less than 1 minute
MAX_COOLDOWN = 24 * 3600             # never more than 24 hours
RENEWAL_BACKOFF = 1.5                # multiply fallback on consecutive triggers

_lock = Lock()

# In-memory cache; refreshed from disk on read.
_cache = {}   # host -> {expires, reason, code, estimated, set_at, fallback_seconds}


def _host_key(host_or_url):
    """Normalize a host or URL to a cache key."""
    h = (host_or_url or "").strip().lower()
    if "://" in h:
        from urllib.parse import urlparse
        h = urlparse(h).hostname or h
    # strip www. prefix
    if h.startswith("www."):
        h = h[4:]
    return h


def _load():
    """Read the on-disk state file (may have been updated by another process)."""
    global _cache
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            now = time.time()
            # Drop expired entries on load
            _cache = {k: v for k, v in data.items()
                      if isinstance(v, dict) and v.get("expires", 0) > now}
            return
    except Exception:
        pass
    _cache = {}


def _save():
    """Atomically write the current state to disk."""
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(_cache, indent=1, ensure_ascii=False), encoding="utf-8")
        tmp.replace(STATE_FILE)
    except OSError:
        pass


def _parse_retry_after(value):
    """Parse a Retry-After header value (seconds or HTTP-date) -> seconds to wait, or None."""
    if not value:
        return None
    value = value.strip()
    # Try as integer seconds
    try:
        s = int(value)
        if 0 < s <= MAX_COOLDOWN:
            return s
        return min(s, MAX_COOLDOWN) if s > 0 else None
    except ValueError:
        pass
    # Try as HTTP date
    try:
        dt = parsedate_to_datetime(value)
        wait = dt.timestamp() - time.time()
        if wait > 0:
            return min(wait, MAX_COOLDOWN)
    except Exception:
        pass
    return None


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def is_cooled_down(host_or_url):
    """Return True if the given host is currently in a cooldown period."""
    key = _host_key(host_or_url)
    if not key:
        return False
    with _lock:
        _load()
        entry = _cache.get(key)
        if not entry:
            return False
        return entry.get("expires", 0) > time.time()


def cooldown_info(host_or_url):
    """Return cooldown details for a host, or None if not cooling down.

    Returns: {expires, reason, code, estimated, remaining} or None.
    """
    key = _host_key(host_or_url)
    if not key:
        return None
    with _lock:
        _load()
        entry = _cache.get(key)
        if not entry or entry.get("expires", 0) <= time.time():
            return None
        result = dict(entry)
        result["remaining"] = max(0, entry["expires"] - time.time())
        return result


def set_cooldown(host_or_url, seconds=None, reason="", code="", retry_after=None,
                 response_body=None):
    """Activate a cooldown for the given host.

    Parameters:
      seconds:        Explicit wait time. If None, uses retry_after or fallback.
      reason:         Human-readable reason (e.g. "HTTP 429", "Cloudflare 1015").
      code:           Machine-readable code (e.g. "429", "1015", "1027").
      retry_after:    Raw Retry-After header value (string).
      response_body:  Response body text (used to detect 1027 reset hints).
    """
    key = _host_key(host_or_url)
    if not key:
        return

    with _lock:
        _load()
        old = _cache.get(key, {})

        # Determine wait time
        wait = None
        estimated = True

        # 1. Explicit seconds
        if seconds is not None and seconds > 0:
            wait = min(seconds, MAX_COOLDOWN)
            estimated = False

        # 2. Retry-After header
        if wait is None and retry_after:
            parsed = _parse_retry_after(retry_after)
            if parsed:
                wait = parsed
                estimated = False

        # 3. Try to find a reset time hint in the response body (1027 specifically)
        if wait is None and response_body and "1027" in str(code):
            # Look for explicit reset time mentions; don't assume midnight UTC
            # without evidence from the actual response
            pass  # No assumption — fall through to conservative default

        # 4. Conservative fallback with backoff on repeated triggers
        if wait is None:
            prev_fallback = old.get("fallback_seconds", DEFAULT_COOLDOWN)
            if old.get("expires", 0) > time.time():
                # Still in cooldown and triggered again — back off
                wait = min(prev_fallback * RENEWAL_BACKOFF, MAX_COOLDOWN)
            else:
                wait = DEFAULT_COOLDOWN
            estimated = True

        wait = max(wait, MIN_COOLDOWN)

        # Never shorten an existing explicit (non-estimated) cooldown
        if old.get("expires", 0) > time.time() and not old.get("estimated", True):
            if time.time() + wait < old["expires"]:
                return  # Keep the longer explicit cooldown

        _cache[key] = {
            "expires": time.time() + wait,
            "reason": reason or old.get("reason", "Rate limited"),
            "code": str(code) if code else old.get("code", ""),
            "estimated": estimated,
            "set_at": time.time(),
            "fallback_seconds": wait,
        }
        _save()


def clear_cooldown(host_or_url):
    """Remove cooldown for a host (e.g. after a successful request post-cooldown)."""
    key = _host_key(host_or_url)
    if not key:
        return
    with _lock:
        _load()
        if key in _cache:
            del _cache[key]
            _save()


def check_and_raise(host_or_url, error_class=None):
    """If the host is cooling down, raise an exception (or return the info).

    If error_class is provided, raises error_class(message).
    Otherwise returns cooldown_info() result (None if not cooling down).
    """
    info = cooldown_info(host_or_url)
    if info is None:
        return None
    remaining = info.get("remaining", 0)
    reason = info.get("reason", "Rate limited")
    estimated = info.get("estimated", True)

    if remaining > 3600:
        time_str = f"about {remaining / 3600:.0f} hour(s)"
    elif remaining > 60:
        time_str = f"about {remaining / 60:.0f} minute(s)"
    else:
        time_str = f"about {remaining:.0f} seconds"

    qualifier = " (estimated)" if estimated else ""
    msg = (f"The site is limiting requests ({reason}). "
           f"Retrying is paused for {time_str}{qualifier}. "
           f"Cached results are still available.")

    if error_class:
        raise error_class(msg)
    return info


def on_successful_request(host_or_url):
    """Call after a successful request post-cooldown to clear the cooldown state."""
    clear_cooldown(host_or_url)


def from_response(host_or_url, status_code, headers=None, body="", error_class=None):
    """Detect rate limiting from an HTTP response and set cooldown if needed.

    Returns True if rate limiting was detected, False otherwise.
    If error_class is provided and rate limiting is detected, raises it.
    """
    headers = headers or {}
    body_lower = (body or "")[:8000].lower()
    code = ""
    reason = ""

    if status_code == 429:
        code = "429"
        reason = "HTTP 429 Too Many Requests"
    elif "error 1015" in body_lower or "you are being rate limited" in body_lower:
        code = "1015"
        reason = "Cloudflare 1015 — too many requests"
    elif "error 1027" in body_lower or "temporarily rate limited" in body_lower:
        code = "1027"
        reason = "Cloudflare 1027 — site-wide daily limit"
    else:
        return False

    # Extract Retry-After
    retry_after = None
    for k, v in (headers.items() if isinstance(headers, dict) else []):
        if k.lower() == "retry-after":
            retry_after = v
            break

    set_cooldown(host_or_url, reason=reason, code=code,
                 retry_after=retry_after, response_body=body)

    if error_class:
        check_and_raise(host_or_url, error_class)
    return True
