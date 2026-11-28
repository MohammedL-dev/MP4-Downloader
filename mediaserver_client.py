"""
mediaserver_client.py - Integration with Plex and Jellyfin media servers.

Features:
  - Connection testing and media library enumeration for both Plex and Jellyfin.
  - Secure credential storage via security.py (Windows DPAPI).
  - Targeted or full library scan/refresh triggers.
  - Post-download automatic refresh hook.
  - Non-blocking, fault-tolerant: server errors never fail downloads.
"""
import logging
from typing import Dict, List, Optional, Any
import requests

import security

logger = logging.getLogger("mediaserver_client")


class MediaServerClient:
    def __init__(self, server_type: str = "plex", server_url: str = "", encrypted_token: str = ""):
        self.server_type = (server_type or "plex").lower()
        self.server_url = (server_url or "").rstrip("/")
        self.encrypted_token = encrypted_token or ""
        self.session = requests.Session()
        self.session.headers.update({"Accept": "application/json"})

    @property
    def token(self) -> str:
        """Decrypt token on-demand using Windows DPAPI."""
        return security.unprotect(self.encrypted_token)

    def set_token(self, plaintext_token: str):
        """Encrypt and store token securely."""
        self.encrypted_token = security.protect(plaintext_token)

    def test_connection(self) -> Dict[str, Any]:
        """
        Verify connection and authentication with the server.
        Returns: {"ok": bool, "server_name": str, "version": str, "libraries": list, "error": str}
        """
        if not self.server_url:
            return {"ok": False, "error": "Server address is required."}
        tok = self.token
        if not tok:
            return {"ok": False, "error": "API token or key is required."}

        try:
            if self.server_type == "plex":
                # Plex endpoint: /identity or /servers
                headers = {"X-Plex-Token": tok, "Accept": "application/json"}
                url = f"{self.server_url}/identity"
                resp = self.session.get(url, headers=headers, timeout=6)
                if resp.status_code == 401:
                    return {"ok": False, "error": "Invalid Plex token (HTTP 401 Unauthorized)."}
                if resp.status_code != 200:
                    return {"ok": False, "error": f"Plex returned HTTP status {resp.status_code}."}
                
                data = resp.json().get("MediaContainer", {})
                libs = self.get_libraries()
                return {
                    "ok": True,
                    "server_type": "plex",
                    "server_name": data.get("machineIdentifier", "Plex Media Server"),
                    "version": data.get("version", "Unknown"),
                    "libraries": libs.get("libraries", [])
                }

            elif self.server_type == "jellyfin":
                # Jellyfin endpoint: /System/Info
                headers = {"X-Emby-Token": tok}
                url = f"{self.server_url}/System/Info"
                resp = self.session.get(url, headers=headers, timeout=6)
                if resp.status_code == 401:
                    return {"ok": False, "error": "Invalid Jellyfin API key (HTTP 401 Unauthorized)."}
                if resp.status_code != 200:
                    return {"ok": False, "error": f"Jellyfin returned HTTP status {resp.status_code}."}

                data = resp.json()
                libs = self.get_libraries()
                return {
                    "ok": True,
                    "server_type": "jellyfin",
                    "server_name": data.get("ServerName", "Jellyfin Server"),
                    "version": data.get("Version", "Unknown"),
                    "libraries": libs.get("libraries", [])
                }
            else:
                return {"ok": False, "error": f"Unsupported server type '{self.server_type}'."}

        except requests.exceptions.ConnectionError:
            return {"ok": False, "error": "Could not connect to the media server. Check that the server is running."}
        except requests.exceptions.Timeout:
            return {"ok": False, "error": "Connection to the media server timed out."}
        except Exception as e:
            return {"ok": False, "error": f"Connection failed: {e}"}

    def get_libraries(self) -> Dict[str, Any]:
        """Fetch list of libraries on the server."""
        if not self.server_url:
            return {"ok": False, "libraries": [], "error": "Server URL missing"}
        tok = self.token
        if not tok:
            return {"ok": False, "libraries": [], "error": "API token missing"}

        try:
            if self.server_type == "plex":
                headers = {"X-Plex-Token": tok, "Accept": "application/json"}
                url = f"{self.server_url}/library/sections"
                resp = self.session.get(url, headers=headers, timeout=6)
                if resp.status_code != 200:
                    return {"ok": False, "libraries": [], "error": f"HTTP {resp.status_code}"}
                dirs = resp.json().get("MediaContainer", {}).get("Directory", [])
                libs = [{"id": str(d.get("key")), "name": d.get("title"), "type": d.get("type")} for d in dirs]
                return {"ok": True, "libraries": libs}

            elif self.server_type == "jellyfin":
                headers = {"X-Emby-Token": tok}
                url = f"{self.server_url}/Library/MediaFolders"
                resp = self.session.get(url, headers=headers, timeout=6)
                if resp.status_code != 200:
                    return {"ok": False, "libraries": [], "error": f"HTTP {resp.status_code}"}
                items = resp.json().get("Items", [])
                libs = [{"id": str(i.get("Id")), "name": i.get("Name"), "type": i.get("CollectionType", "movies")} for i in items]
                return {"ok": True, "libraries": libs}

        except Exception as e:
            return {"ok": False, "libraries": [], "error": str(e)}

        return {"ok": False, "libraries": []}

    def refresh_library(self, library_id: Optional[str] = None) -> Dict[str, Any]:
        """
        Trigger a library scan on Plex or Jellyfin.
        If library_id is provided, refreshes that section; otherwise triggers global refresh.
        """
        if not self.server_url:
            return {"ok": False, "error": "Server address is not configured."}
        tok = self.token
        if not tok:
            return {"ok": False, "error": "API token is not configured."}

        try:
            if self.server_type == "plex":
                headers = {"X-Plex-Token": tok}
                if library_id:
                    url = f"{self.server_url}/library/sections/{library_id}/refresh"
                else:
                    url = f"{self.server_url}/library/sections/all/refresh"
                resp = self.session.get(url, headers=headers, timeout=8)
                if resp.status_code in (200, 204):
                    return {"ok": True, "message": "Plex library scan initiated."}
                return {"ok": False, "error": f"Plex returned HTTP {resp.status_code}"}

            elif self.server_type == "jellyfin":
                headers = {"X-Emby-Token": tok}
                url = f"{self.server_url}/Library/Refresh"
                resp = self.session.post(url, headers=headers, timeout=8)
                if resp.status_code in (200, 204):
                    return {"ok": True, "message": "Jellyfin library scan initiated."}
                return {"ok": False, "error": f"Jellyfin returned HTTP {resp.status_code}"}

        except requests.exceptions.RequestException as e:
            logger.warning(f"Media server library refresh failed: {e}")
            return {"ok": False, "error": f"Could not reach server: {e}"}

        return {"ok": False, "error": "Unknown server type"}
