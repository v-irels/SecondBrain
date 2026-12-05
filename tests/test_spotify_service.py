import base64
from hashlib import sha256
import unittest
from urllib.parse import parse_qs, urlsplit
from unittest.mock import MagicMock, patch

import spotify_service
from spotify_service import SpotifyClient, SpotifyError, SpotifyAuthError


class SpotifyServiceTests(unittest.TestCase):
    def test_oauth_callback_validates_state_before_exchanging_code(self):
        class FakeCallbackServer:
            callback_result = None
            timeout = None

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def handle_request(self):
                self.callback_result = {
                    "code": "auth-code",
                    "state": "expected-state",
                    "error": "",
                }

        server = FakeCallbackServer()
        with (
            patch.object(spotify_service, "SPOTIFY_CLIENT_ID", "test-client-id"),
            patch.object(
                spotify_service.secrets,
                "token_urlsafe",
                side_effect=["verifier", "expected-state"],
            ),
            patch.object(
                spotify_service, "_SpotifyCallbackServer", return_value=server
            ),
            patch.object(spotify_service.webbrowser, "open", return_value=True) as open_browser,
            patch.object(spotify_service, "_exchange_code") as exchange,
        ):
            result = spotify_service.connect_spotify()

        self.assertEqual(result, "Spotify connected.")
        exchange.assert_called_once_with("auth-code", "verifier")
        query = parse_qs(urlsplit(open_browser.call_args.args[0]).query)
        self.assertIn(
            spotify_service.SPOTIFY_REDIRECT_URI,
            query["redirect_uri"],
        )

    def test_oauth_callback_rejects_mismatched_state(self):
        class FakeCallbackServer:
            callback_result = None
            timeout = None

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def handle_request(self):
                self.callback_result = {
                    "code": "auth-code",
                    "state": "wrong-state",
                    "error": "",
                }

        with (
            patch.object(spotify_service, "SPOTIFY_CLIENT_ID", "test-client-id"),
            patch.object(
                spotify_service.secrets,
                "token_urlsafe",
                side_effect=["verifier", "expected-state"],
            ),
            patch.object(
                spotify_service,
                "_SpotifyCallbackServer",
                return_value=FakeCallbackServer(),
            ),
            patch.object(spotify_service.webbrowser, "open", return_value=True),
            patch.object(spotify_service, "_exchange_code") as exchange,
        ):
            with self.assertRaises(SpotifyAuthError):
                spotify_service.connect_spotify()

        exchange.assert_not_called()

    def test_authorization_url_uses_pkce_and_has_no_client_secret(self):
        with patch.object(spotify_service, "SPOTIFY_CLIENT_ID", "test-client-id"):
            url = spotify_service._authorization_url(
                "state-value", "verifier-value"
            )
        query = parse_qs(urlsplit(url).query)
        expected_challenge = base64.urlsafe_b64encode(
            sha256(b"verifier-value").digest()
        ).decode("ascii").rstrip("=")

        self.assertEqual(query["client_id"], ["test-client-id"])
        self.assertEqual(query["redirect_uri"], [spotify_service.SPOTIFY_REDIRECT_URI])
        self.assertEqual(query["state"], ["state-value"])
        self.assertEqual(query["code_challenge_method"], ["S256"])
        self.assertEqual(query["code_challenge"], [expected_challenge])
        self.assertNotIn("client_secret", query)

    def test_connection_requires_a_configured_client_id(self):
        with patch.object(spotify_service, "SPOTIFY_CLIENT_ID", ""):
            with self.assertRaisesRegex(SpotifyError, "SPOTIFY_CLIENT_ID"):
                spotify_service.connect_spotify()

    def test_code_exchange_uses_pkce_without_a_secret_and_saves_tokens(self):
        response = MagicMock()
        response.ok = True
        response.json.return_value = {
            "access_token": "access",
            "refresh_token": "refresh",
            "expires_in": 3600,
            "scope": spotify_service.SPOTIFY_SCOPES,
        }
        with (
            patch("spotify_service.requests.post", return_value=response) as post,
            patch("spotify_service.keyring.set_password") as save,
        ):
            credentials = spotify_service._exchange_code("auth-code", "verifier")

        data = post.call_args.kwargs["data"]
        self.assertEqual(data["grant_type"], "authorization_code")
        self.assertEqual(data["code"], "auth-code")
        self.assertEqual(data["code_verifier"], "verifier")
        self.assertEqual(data["client_id"], spotify_service.SPOTIFY_CLIENT_ID)
        self.assertNotIn("client_secret", data)
        self.assertEqual(credentials["refresh_token"], "refresh")
        save.assert_called_once()

    def test_refresh_reuses_refresh_token_without_client_secret(self):
        client = SpotifyClient(
            {
                "access_token": "expired",
                "refresh_token": "refresh",
                "expires_at": 0,
            }
        )
        response = MagicMock()
        response.ok = True
        response.json.return_value = {
            "access_token": "new-access",
            "expires_in": 3600,
        }
        with (
            patch("spotify_service.requests.post", return_value=response) as post,
            patch("spotify_service.keyring.set_password"),
        ):
            self.assertEqual(client._access_token(), "new-access")

        data = post.call_args.kwargs["data"]
        self.assertEqual(data["grant_type"], "refresh_token")
        self.assertEqual(data["refresh_token"], "refresh")
        self.assertEqual(client.credentials["refresh_token"], "refresh")
        self.assertNotIn("client_secret", data)

    def test_search_uses_track_endpoint_and_escapes_query_via_params(self):
        client = SpotifyClient(
            {
                "access_token": "access",
                "refresh_token": "refresh",
                "expires_at": 4_000_000_000,
            }
        )
        response = MagicMock()
        response.ok = True
        response.status_code = 200
        response.json.return_value = {"tracks": {"items": [{"id": "track-id"}]}}
        with patch("spotify_service.requests.request", return_value=response) as request:
            result = client.search_tracks("songs & artists")

        self.assertEqual(result, [{"id": "track-id"}])
        self.assertEqual(request.call_args.args[:2], ("GET", "https://api.spotify.com/v1/search"))
        self.assertEqual(
            request.call_args.kwargs["params"],
            {"q": "songs & artists", "type": "track", "limit": 10},
        )

    def test_add_to_private_playlist_uses_current_items_endpoint(self):
        client = SpotifyClient(
            {
                "access_token": "access",
                "refresh_token": "refresh",
                "expires_at": 4_000_000_000,
            }
        )
        response = MagicMock()
        response.ok = True
        response.status_code = 201
        response.json.return_value = {"snapshot_id": "snapshot"}
        with patch("spotify_service.requests.request", return_value=response) as request:
            client.add_to_playlist("playlist123", "spotify:track:track123")

        self.assertEqual(
            request.call_args.args[:2],
            ("POST", "https://api.spotify.com/v1/playlists/playlist123/items"),
        )
        self.assertEqual(
            request.call_args.kwargs["json"],
            {"uris": ["spotify:track:track123"]},
        )

    def test_invalid_playlist_and_track_values_are_rejected(self):
        client = SpotifyClient(
            {
                "access_token": "access",
                "refresh_token": "refresh",
                "expires_at": 4_000_000_000,
            }
        )
        with self.assertRaises(SpotifyError):
            client.add_to_playlist("../bad", "spotify:track:track123")
        with self.assertRaises(SpotifyError):
            client.add_to_queue("https://open.spotify.com/track/track123")

    def test_invalid_refresh_token_is_reported_as_reconnect_required(self):
        client = SpotifyClient(
            {
                "access_token": "expired",
                "refresh_token": "invalid",
                "expires_at": 0,
            }
        )
        response = MagicMock()
        response.ok = False
        response.status_code = 400
        response.json.return_value = {"error": "invalid_grant"}
        with patch("spotify_service.requests.post", return_value=response):
            with self.assertRaises(SpotifyAuthError):
                client._access_token()


if __name__ == "__main__":
    unittest.main()
