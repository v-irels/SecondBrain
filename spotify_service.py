"""Spotify Web API access for the local SecondBrain desktop app."""

import base64
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import logging
import os
import secrets
import time
from urllib.parse import parse_qs, urlencode, urlsplit
import webbrowser

import keyring
from keyring.errors import KeyringError
import requests


SPOTIFY_CLIENT_ID = os.environ.get("SPOTIFY_CLIENT_ID", "").strip()
SPOTIFY_REDIRECT_URI = "http://127.0.0.1:8888/callback"
SPOTIFY_SCOPES = (
    "user-read-playback-state "
    "user-read-currently-playing "
    "user-modify-playback-state "
    "playlist-read-private "
    "playlist-modify-private"
)
SPOTIFY_AUTH_URL = "https://accounts.spotify.com/authorize"
SPOTIFY_TOKEN_URL = "https://accounts.spotify.com/api/token"
SPOTIFY_API_URL = "https://api.spotify.com/v1"
KEYRING_SERVICE = "SecondBrain Spotify"
KEYRING_ACCOUNT = "oauth-credentials"
CALLBACK_TIMEOUT_SECONDS = 300
_REDIRECT = urlsplit(SPOTIFY_REDIRECT_URI)


class SpotifyError(Exception):
    """An expected Spotify authorization or API error."""


class SpotifyAuthError(SpotifyError):
    """Spotify authorization must be renewed."""


class _SpotifyCallbackServer(HTTPServer):
    allow_reuse_address = True

    def __init__(self):
        super().__init__((_REDIRECT.hostname, _REDIRECT.port), _SpotifyRedirectHandler)
        self.callback_result = None


class _SpotifyRedirectHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urlsplit(self.path)
        if parsed.path != _REDIRECT.path:
            self.send_error(404)
            return

        query = parse_qs(parsed.query)
        self.server.callback_result = {
            "code": (query.get("code") or [""])[0],
            "state": (query.get("state") or [""])[0],
            "error": (query.get("error") or [""])[0],
        }
        body = (
            b"<!doctype html><title>Spotify connected</title>"
            b"<p>Spotify authorization is complete. You can return to SecondBrain.</p>"
        )
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, _format, *_args):
        return


def _authorization_url(state: str, verifier: str) -> str:
    challenge = base64.urlsafe_b64encode(
        sha256(verifier.encode("ascii")).digest()
    ).decode("ascii").rstrip("=")
    params = {
        "client_id": SPOTIFY_CLIENT_ID,
        "response_type": "code",
        "redirect_uri": SPOTIFY_REDIRECT_URI,
        "scope": SPOTIFY_SCOPES,
        "state": state,
        "code_challenge_method": "S256",
        "code_challenge": challenge,
    }
    return f"{SPOTIFY_AUTH_URL}?{urlencode(params)}"


def _store_tokens(token_data: dict, existing: dict | None = None) -> dict:
    access_token = token_data.get("access_token")
    if not access_token:
        raise SpotifyAuthError("Spotify did not return an access token.")
    expires_in = token_data.get("expires_in")
    try:
        expires_at = time.time() + int(expires_in)
    except (TypeError, ValueError, OverflowError) as error:
        raise SpotifyAuthError("Spotify returned an invalid token expiry.") from error

    credentials = {
        "access_token": str(access_token),
        "refresh_token": token_data.get("refresh_token")
        or (existing or {}).get("refresh_token", ""),
        "expires_at": expires_at,
        "scope": token_data.get("scope", (existing or {}).get("scope", "")),
        "token_type": token_data.get(
            "token_type", (existing or {}).get("token_type", "Bearer")
        ),
    }
    try:
        keyring.set_password(
            KEYRING_SERVICE,
            KEYRING_ACCOUNT,
            json.dumps(credentials),
        )
    except KeyringError as error:
        raise SpotifyError(
            "Could not securely save Spotify authorization in Windows Credential "
            f"Manager: {error}"
        ) from error
    return credentials


def _exchange_code(code: str, verifier: str) -> dict:
    try:
        response = requests.post(
            SPOTIFY_TOKEN_URL,
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": SPOTIFY_REDIRECT_URI,
                "client_id": SPOTIFY_CLIENT_ID,
                "code_verifier": verifier,
            },
            timeout=(5, 30),
        )
    except requests.RequestException as error:
        raise SpotifyError(f"Could not reach Spotify's token service: {error}") from error
    if not response.ok:
        raise SpotifyAuthError(
            f"Spotify token exchange failed ({response.status_code}): "
            f"{_response_error(response)}"
        )
    try:
        token_data = response.json()
    except ValueError as error:
        raise SpotifyAuthError("Spotify returned an unreadable token response.") from error
    return _store_tokens(token_data)


def connect_spotify() -> str:
    """Runs Spotify's Authorization Code with PKCE flow on the loopback URI."""
    if not SPOTIFY_CLIENT_ID:
        raise SpotifyError(
            "Set SPOTIFY_CLIENT_ID before connecting Spotify."
        )
    verifier = secrets.token_urlsafe(64)
    state = secrets.token_urlsafe(32)
    authorization_url = _authorization_url(state, verifier)
    try:
        server = _SpotifyCallbackServer()
    except OSError as error:
        raise SpotifyError(
            f"Could not listen on {_REDIRECT.hostname}:{_REDIRECT.port} for Spotify "
            "sign-in. Close any "
            "other app using that port and try again."
        ) from error

    with server:
        if not webbrowser.open(authorization_url, new=1, autoraise=True):
            raise SpotifyError(
                "Could not open Spotify sign-in in your browser. Check your "
                "Windows default-browser settings and try again."
            )
        deadline = time.monotonic() + CALLBACK_TIMEOUT_SECONDS
        while server.callback_result is None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise SpotifyError(
                    "Spotify sign-in timed out. Connect again and finish the "
                    "consent screen in your browser."
                )
            server.timeout = min(1.0, remaining)
            server.handle_request()

    callback = server.callback_result
    if callback["state"] != state:
        raise SpotifyAuthError(
            "Spotify sign-in could not be verified. Please connect again."
        )
    if callback["error"]:
        raise SpotifyAuthError(
            f"Spotify did not authorize SecondBrain: {callback['error']}."
        )
    if not callback["code"]:
        raise SpotifyAuthError(
            "Spotify did not return an authorization code. Please connect again."
        )
    _exchange_code(callback["code"], verifier)
    return "Spotify connected."


def _response_error(response) -> str:
    try:
        data = response.json()
    except (ValueError, AttributeError):
        return str(getattr(response, "reason", "Unknown error"))
    error = data.get("error", {})
    if isinstance(error, dict):
        return str(error.get("message") or error.get("error_description") or error)
    return str(error)


def has_spotify_credentials() -> bool:
    try:
        return bool(keyring.get_password(KEYRING_SERVICE, KEYRING_ACCOUNT))
    except KeyringError as error:
        raise SpotifyError(
            "Could not read Spotify authorization from Windows Credential "
            f"Manager: {error}"
        ) from error


def disconnect_spotify() -> str:
    """Removes this Windows user's locally saved Spotify authorization."""
    try:
        saved = keyring.get_password(KEYRING_SERVICE, KEYRING_ACCOUNT)
        if saved:
            keyring.delete_password(KEYRING_SERVICE, KEYRING_ACCOUNT)
    except KeyringError as error:
        raise SpotifyError(
            "Could not remove Spotify authorization from Windows Credential "
            f"Manager: {error}"
        ) from error
    return "Spotify sign-in removed locally."


def _load_tokens() -> dict:
    try:
        saved = keyring.get_password(KEYRING_SERVICE, KEYRING_ACCOUNT)
    except KeyringError as error:
        raise SpotifyError(
            "Could not read Spotify authorization from Windows Credential "
            f"Manager: {error}"
        ) from error
    if not saved:
        raise SpotifyAuthError("Connect your Spotify account to use Music.")
    try:
        credentials = json.loads(saved)
    except (TypeError, ValueError) as error:
        raise SpotifyAuthError(
            "Saved Spotify authorization is invalid. Disconnect and connect again."
        ) from error
    if not isinstance(credentials, dict):
        raise SpotifyAuthError(
            "Saved Spotify authorization is invalid. Disconnect and connect again."
        )
    return credentials


class SpotifyClient:
    def __init__(self, credentials: dict | None = None):
        self.credentials = credentials or _load_tokens()

    def _refresh_access_token(self) -> str:
        refresh_token = self.credentials.get("refresh_token")
        if not refresh_token:
            raise SpotifyAuthError(
                "Spotify authorization expired. Disconnect and connect again."
            )
        try:
            response = requests.post(
                SPOTIFY_TOKEN_URL,
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": refresh_token,
                    "client_id": SPOTIFY_CLIENT_ID,
                },
                timeout=(5, 30),
            )
        except requests.RequestException as error:
            raise SpotifyError(
                f"Could not refresh Spotify authorization: {error}"
            ) from error
        if not response.ok:
            if response.status_code in (400, 401):
                raise SpotifyAuthError(
                    "Spotify authorization expired or was revoked. Disconnect "
                    "and connect again."
                )
            raise SpotifyError(
                f"Spotify token refresh failed ({response.status_code}): "
                f"{_response_error(response)}"
            )
        try:
            token_data = response.json()
        except ValueError as error:
            raise SpotifyAuthError(
                "Spotify returned an unreadable refresh response."
            ) from error
        self.credentials = _store_tokens(token_data, existing=self.credentials)
        return self.credentials["access_token"]

    def _access_token(self) -> str:
        expires_at = self.credentials.get("expires_at", 0)
        try:
            expires_at = float(expires_at)
        except (TypeError, ValueError, OverflowError):
            expires_at = 0
        if expires_at <= time.time() + 60:
            return self._refresh_access_token()
        token = self.credentials.get("access_token")
        if not token:
            raise SpotifyAuthError(
                "Saved Spotify authorization is incomplete. Connect again."
            )
        return str(token)

    def request(self, method: str, path: str, params=None, body=None):
        url = f"{SPOTIFY_API_URL}{path}"
        for attempt in range(2):
            headers = {"Authorization": f"Bearer {self._access_token()}"}
            try:
                response = requests.request(
                    method,
                    url,
                    headers=headers,
                    params=params,
                    json=body,
                    timeout=(5, 30),
                )
            except requests.RequestException as error:
                raise SpotifyError(f"Could not reach Spotify: {error}") from error
            if response.status_code == 401 and attempt == 0:
                self._refresh_access_token()
                continue
            if response.status_code == 204:
                return None
            if not response.ok:
                detail = _response_error(response)
                if response.status_code == 429:
                    retry_after = response.headers.get("Retry-After", "a short time")
                    raise SpotifyError(
                        f"Spotify rate limit reached. Try again in {retry_after} "
                        f"seconds. Details: {detail}"
                    )
                if response.status_code in (401, 403):
                    raise SpotifyAuthError(
                        f"Spotify did not allow this request ({response.status_code}): "
                        f"{detail}"
                    )
                raise SpotifyError(
                    f"Spotify API error ({response.status_code}): {detail}"
                )
            try:
                return response.json()
            except ValueError as error:
                raise SpotifyError(
                    "Spotify returned an unreadable API response."
                ) from error
        raise SpotifyAuthError(
            "Spotify authorization expired. Disconnect and connect again."
        )

    def current_playback(self):
        return self.request("GET", "/me/player")

    def queue(self) -> list[dict]:
        data = self.request("GET", "/me/player/queue")
        return data.get("queue", []) if data else []

    def search_tracks(self, query: str) -> list[dict]:
        query = query.strip()
        if not query:
            raise SpotifyError("Enter a song, artist, or album to search.")
        data = self.request(
            "GET",
            "/search",
            params={"q": query, "type": "track", "limit": 10},
        )
        return data.get("tracks", {}).get("items", []) if data else []

    def private_playlists(self) -> list[dict]:
        playlists = []
        offset = 0
        while True:
            page = self.request(
                "GET",
                "/me/playlists",
                params={"limit": 50, "offset": offset},
            )
            if not page:
                break
            items = page.get("items", [])
            playlists.extend(
                playlist for playlist in items if playlist.get("public") is False
            )
            offset += len(items)
            if not page.get("next") or not items:
                break
        return playlists

    def add_to_queue(self, track_uri: str):
        if not track_uri.startswith("spotify:track:"):
            raise SpotifyError("Select a Spotify track before adding it to the queue.")
        return self.request(
            "POST",
            "/me/player/queue",
            params={"uri": track_uri},
        )

    def add_to_playlist(self, playlist_id: str, track_uri: str):
        if not playlist_id or any(
            char not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
            for char in playlist_id
        ):
            raise SpotifyError("Select a valid Spotify playlist.")
        if not track_uri.startswith("spotify:track:"):
            raise SpotifyError("Select a Spotify track before adding it to a playlist.")
        return self.request(
            "POST",
            f"/playlists/{playlist_id}/items",
            body={"uris": [track_uri]},
        )

    def playback_command(self, command: str, position_ms: int | None = None):
        endpoints = {
            "play": ("PUT", "/me/player/play"),
            "pause": ("PUT", "/me/player/pause"),
            "next": ("POST", "/me/player/next"),
            "previous": ("POST", "/me/player/previous"),
        }
        if command == "seek":
            if position_ms is None or position_ms < 0:
                raise SpotifyError("Choose a valid position in the track.")
            return self.request(
                "PUT",
                "/me/player/seek",
                params={"position_ms": position_ms},
            )
        if command not in endpoints:
            raise SpotifyError("That Spotify playback command is not supported.")
        method, path = endpoints[command]
        return self.request(method, path)


def _download_artwork(playback) -> bytes:
    if not playback:
        return b""
    item = playback.get("item") or {}
    images = item.get("album", {}).get("images", [])
    if not images or not images[0].get("url"):
        return b""
    try:
        response = requests.get(images[0]["url"], timeout=(5, 15))
    except requests.RequestException as error:
        logging.getLogger(__name__).warning("Could not load Spotify album art: %s", error)
        return b""
    if not response.ok:
        logging.getLogger(__name__).warning(
            "Spotify album art request failed with status %s",
            response.status_code,
        )
        return b""
    return response.content


def load_music_snapshot() -> dict:
    client = SpotifyClient()
    snapshot = {"playback": None, "queue": [], "playlists": [], "errors": {}}
    for key, operation in (
        ("playback", client.current_playback),
        ("queue", client.queue),
        ("playlists", client.private_playlists),
    ):
        try:
            snapshot[key] = operation()
        except SpotifyAuthError:
            raise
        except SpotifyError as error:
            snapshot["errors"][key] = str(error)
    snapshot["artwork"] = _download_artwork(snapshot["playback"])
    return snapshot


def get_current_playback() -> tuple[dict | None, bytes]:
    playback = SpotifyClient().current_playback()
    return playback, _download_artwork(playback)


def search_tracks(query: str) -> list[dict]:
    return SpotifyClient().search_tracks(query)


def get_queue() -> list[dict]:
    return SpotifyClient().queue()


def get_private_playlists() -> list[dict]:
    return SpotifyClient().private_playlists()


def add_to_queue(track_uri: str):
    return SpotifyClient().add_to_queue(track_uri)


def add_to_playlist(playlist_id: str, track_uri: str):
    return SpotifyClient().add_to_playlist(playlist_id, track_uri)


def playback_command(command: str, position_ms: int | None = None):
    return SpotifyClient().playback_command(command, position_ms)

