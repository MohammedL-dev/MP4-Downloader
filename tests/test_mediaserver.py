import unittest
from unittest.mock import patch, MagicMock
import requests
from mediaserver_client import MediaServerClient
import security


class TestMediaServerClient(unittest.TestCase):
    def test_dpapi_token_protection(self):
        client = MediaServerClient(server_type="plex", server_url="http://localhost:32400")
        client.set_token("super_secret_plex_token")
        self.assertNotEqual(client.encrypted_token, "super_secret_plex_token")
        # Ensure DPAPI or obfuscated header
        self.assertTrue(client.encrypted_token.startswith("RFBB") or client.encrypted_token.startswith("T0JGV"))
        # Unprotect gives original token
        self.assertEqual(client.token, "super_secret_plex_token")

    @patch.object(requests.Session, "get")
    def test_plex_connection_success(self, mock_get):
        # Mock /identity
        mock_resp_id = MagicMock()
        mock_resp_id.status_code = 200
        mock_resp_id.json.return_value = {
            "MediaContainer": {"machineIdentifier": "My Plex Server", "version": "1.32.0"}
        }

        # Mock /library/sections
        mock_resp_sections = MagicMock()
        mock_resp_sections.status_code = 200
        mock_resp_sections.json.return_value = {
            "MediaContainer": {"Directory": [{"key": "1", "title": "Anime", "type": "show"}]}
        }

        mock_get.side_effect = [mock_resp_id, mock_resp_sections]

        client = MediaServerClient(server_type="plex", server_url="http://192.168.1.100:32400")
        client.set_token("valid_token")

        res = client.test_connection()
        self.assertTrue(res["ok"])
        self.assertEqual(res["server_name"], "My Plex Server")
        self.assertEqual(len(res["libraries"]), 1)
        self.assertEqual(res["libraries"][0]["name"], "Anime")

    @patch.object(requests.Session, "get")
    def test_plex_invalid_token_401(self, mock_get):
        mock_resp = MagicMock()
        mock_resp.status_code = 401
        mock_get.return_value = mock_resp

        client = MediaServerClient(server_type="plex", server_url="http://192.168.1.100:32400")
        client.set_token("wrong_token")

        res = client.test_connection()
        self.assertFalse(res["ok"])
        self.assertIn("Unauthorized", res["error"])

    @patch.object(requests.Session, "get")
    def test_server_unreachable_graceful_error(self, mock_get):
        mock_get.side_effect = requests.exceptions.ConnectionError("Connection refused")

        client = MediaServerClient(server_type="plex", server_url="http://invalid.host:32400")
        client.set_token("any_token")

        res = client.test_connection()
        self.assertFalse(res["ok"])
        self.assertIn("Could not connect", res["error"])

    @patch.object(requests.Session, "post")
    def test_jellyfin_refresh(self, mock_post):
        mock_resp = MagicMock()
        mock_resp.status_code = 204
        mock_post.return_value = mock_resp

        client = MediaServerClient(server_type="jellyfin", server_url="http://localhost:8096")
        client.set_token("valid_jellyfin_key")

        res = client.refresh_library()
        self.assertTrue(res["ok"])
        self.assertIn("Jellyfin library scan initiated", res["message"])


if __name__ == "__main__":
    unittest.main()
