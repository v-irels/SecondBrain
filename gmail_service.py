"""Google OAuth and Gmail API access for the local SecondBrain desktop app."""

import base64
import binascii
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
import json
import logging
import os
import re
from typing import Callable

import keyring
from keyring.errors import KeyringError
import requests
from google.auth.exceptions import RefreshError
from google.auth.transport.requests import AuthorizedSession
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow, WSGITimeoutError
from oauthlib.oauth2 import OAuth2Error


GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "").strip()
GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "").strip()
GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
KEYRING_SERVICE = "SecondBrain Gmail"
KEYRING_ACCOUNT = "oauth-credentials"
OAUTH_KEYRING_SERVICE = "SecondBrain OAuth"
GOOGLE_SECRET_ACCOUNT = "google-client-secret"
GMAIL_API = "https://gmail.googleapis.com/gmail/v1/users/me"
TOKEN_REVOKE_URL = "https://oauth2.googleapis.com/revoke"
MAX_RESULTS = 25
_WHITESPACE = re.compile(r"\s+")


class GmailError(Exception):
    """An expected Gmail connection, OAuth, or API error."""


class GmailAuthError(GmailError):
    """The user must connect their Google account again."""


def _google_client_secret() -> str:
    secret = os.environ.get("GOOGLE_CLIENT_SECRET", GOOGLE_CLIENT_SECRET).strip()
    if not secret:
        try:
            secret = keyring.get_password(
                OAUTH_KEYRING_SERVICE, GOOGLE_SECRET_ACCOUNT
            ) or ""
        except KeyringError as error:
            raise GmailError(
                "Could not read the Google OAuth client secret from Windows "
                f"Credential Manager: {error}"
            ) from error
    if not secret:
        raise GmailError(
            "Google requires the OAuth client secret for this sign-in. Set "
            "GOOGLE_CLIENT_SECRET or enter the secret when connecting Gmail."
        )
    return secret


def has_google_client_secret() -> bool:
    if os.environ.get("GOOGLE_CLIENT_SECRET", GOOGLE_CLIENT_SECRET).strip():
        return True
    try:
        return bool(
            keyring.get_password(OAUTH_KEYRING_SERVICE, GOOGLE_SECRET_ACCOUNT)
        )
    except KeyringError as error:
        raise GmailError(
            "Could not check Windows Credential Manager for the Google OAuth "
            f"client secret: {error}"
        ) from error


def save_google_client_secret(secret: str) -> None:
    secret = secret.strip()
    if not secret:
        raise GmailError("The Google OAuth client secret cannot be blank.")
    try:
        keyring.set_password(
            OAUTH_KEYRING_SERVICE, GOOGLE_SECRET_ACCOUNT, secret
        )
    except KeyringError as error:
        raise GmailError(
            "Could not securely save the Google OAuth client secret in Windows "
            f"Credential Manager: {error}"
        ) from error


def _client_config() -> dict:
    if not GOOGLE_CLIENT_ID:
        raise GmailError("Set GOOGLE_CLIENT_ID before connecting Gmail.")
    return {
        "installed": {
            "client_id": GOOGLE_CLIENT_ID,
            "client_secret": _google_client_secret(),
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": ["http://127.0.0.1"],
        }
    }


class _TimedInstalledAppFlow(InstalledAppFlow):
    def fetch_token(self, **kwargs):
        kwargs.pop("audience", None)
        kwargs["timeout"] = (5, 30)
        kwargs["include_client_id"] = True
        kwargs["client_secret"] = self.client_config["client_secret"]
        kwargs.setdefault("code_verifier", self.code_verifier)
        return self.oauth2session.fetch_token(
            self.client_config["token_uri"], **kwargs
        )


def _save_credentials(credentials: Credentials) -> None:
    try:
        keyring.set_password(KEYRING_SERVICE, KEYRING_ACCOUNT, credentials.to_json())
    except KeyringError as error:
        raise GmailError(
            f"Could not securely save Gmail credentials in Windows Credential Manager: {error}"
        ) from error


def _forget_credentials() -> None:
    try:
        saved = keyring.get_password(KEYRING_SERVICE, KEYRING_ACCOUNT)
        if saved:
            keyring.delete_password(KEYRING_SERVICE, KEYRING_ACCOUNT)
    except KeyringError as error:
        raise GmailError(
            f"Could not remove Gmail credentials from Windows Credential Manager: {error}"
        ) from error


def _load_credentials() -> Credentials:
    try:
        saved = keyring.get_password(KEYRING_SERVICE, KEYRING_ACCOUNT)
    except KeyringError as error:
        raise GmailError(
            f"Could not read Gmail credentials from Windows Credential Manager: {error}"
        ) from error
    if not saved:
        raise GmailAuthError("Connect your Google account to view Gmail.")
    try:
        credentials = Credentials.from_authorized_user_info(
            json.loads(saved), scopes=[GMAIL_SCOPE]
        )
    except (TypeError, ValueError, json.JSONDecodeError) as error:
        raise GmailAuthError(
            "Saved Google authorization is invalid. Disconnect and connect again."
        ) from error
    return credentials


def has_gmail_credentials() -> bool:
    try:
        return bool(keyring.get_password(KEYRING_SERVICE, KEYRING_ACCOUNT))
    except KeyringError as error:
        raise GmailError(
            f"Could not read Gmail credentials from Windows Credential Manager: {error}"
        ) from error


def _revoke_and_forget(credentials: Credentials) -> str:
    _forget_credentials()
    if not credentials.refresh_token:
        return "Disconnected from this app."
    try:
        response = requests.post(
            TOKEN_REVOKE_URL,
            data={"token": credentials.refresh_token},
            timeout=10,
        )
    except requests.RequestException:
        return "Disconnected locally. Google could not be contacted to revoke access."
    if not response.ok:
        return "Disconnected locally. Google did not confirm token revocation."
    return "Disconnected from this app and revoked Google access."


def disconnect_gmail() -> str:
    """Removes the saved credential and asks Google to revoke it."""
    try:
        saved = keyring.get_password(KEYRING_SERVICE, KEYRING_ACCOUNT)
    except KeyringError as error:
        raise GmailError(
            f"Could not read Gmail credentials from Windows Credential Manager: {error}"
        ) from error
    if not saved:
        return "No Google account is connected."
    try:
        credentials = Credentials.from_authorized_user_info(
            json.loads(saved), scopes=[GMAIL_SCOPE]
        )
    except (TypeError, ValueError, json.JSONDecodeError) as error:
        _forget_credentials()
        raise GmailError(
            "Saved Google authorization was invalid and has been removed. Connect again."
        ) from error
    return _revoke_and_forget(credentials)


def connect_gmail(progress_callback: Callable[[str], None] | None = None) -> str:
    """Runs Desktop OAuth with PKCE and stores credentials in the OS keyring."""
    try:
        flow = _TimedInstalledAppFlow.from_client_config(
            _client_config(),
            scopes=[GMAIL_SCOPE],
            autogenerate_code_verifier=True,
        )
        credentials = flow.run_local_server(
            host="127.0.0.1",
            port=0,
            timeout_seconds=300,
            access_type="offline",
            prompt="consent",
            success_message=(
                "Google approved access. Return to SecondBrain while it finishes "
                "checking your Gmail connection."
            ),
        )
    except (
        OSError,
        OAuth2Error,
        requests.RequestException,
        ValueError,
        WSGITimeoutError,
    ) as error:
        raise GmailError(f"Google sign-in did not complete: {error}") from error

    if progress_callback:
        progress_callback("Google approved access. Checking Gmail connection…")
    if not credentials.refresh_token:
        raise GmailAuthError(
            "Google did not return a refresh token. Disconnect SecondBrain in your "
            "Google Account permissions, then connect again."
        )

    client = GmailClient(credentials, persist=False)
    profile = client._get_json("/profile")
    address = profile.get("emailAddress")
    if not address:
        raise GmailError("Gmail did not return an account address.")
    _save_credentials(credentials)
    return address


class GmailClient:
    def __init__(self, credentials: Credentials | None = None, persist=True):
        self.credentials = credentials or _load_credentials()
        self.persist = persist

    def _get_json(self, path: str, params: dict | None = None, missing_ok=False):
        url = f"{GMAIL_API}{path}"
        old_token = self.credentials.token
        old_refresh_token = self.credentials.refresh_token
        try:
            with AuthorizedSession(self.credentials) as session:
                response = session.get(url, params=params, timeout=(5, 30))
            if missing_ok and response.status_code == 404:
                self._save_if_refreshed(old_token, old_refresh_token)
                return None
            if response.status_code == 401:
                raise GmailAuthError(
                    "Google authorization expired or was revoked. Connect Gmail again."
                )
            if not response.ok:
                try:
                    detail = response.json().get("error", {}).get("message", response.reason)
                except (ValueError, AttributeError):
                    detail = response.reason
                if response.status_code == 403 and (
                    "quota" in str(detail).casefold()
                    or "rate limit" in str(detail).casefold()
                ):
                    raise GmailError(
                        "Gmail API's per-minute quota was reached. Wait about a minute "
                        "before syncing again; SecondBrain now loads inbox messages in "
                        "small pages. If the error continues, check Gmail API quotas in "
                        f"Google Cloud. Details: {detail}"
                    )
                raise GmailError(f"Gmail API error ({response.status_code}): {detail}")
            try:
                result = response.json()
            except ValueError as error:
                raise GmailError("Gmail returned an unreadable API response.") from error
            self._save_if_refreshed(old_token, old_refresh_token)
            return result
        except RefreshError as error:
            try:
                _forget_credentials()
            except GmailError:
                raise
            raise GmailAuthError(
                "Google authorization expired or was revoked. Connect Gmail again."
            ) from error
        except requests.RequestException as error:
            raise GmailError(f"Could not reach Gmail: {error}") from error

    def _save_if_refreshed(self, old_token, old_refresh_token):
        if self.persist and (
            self.credentials.token != old_token
            or self.credentials.refresh_token != old_refresh_token
        ):
            _save_credentials(self.credentials)

    def profile(self) -> dict:
        return self._get_json("/profile")

    def sync_inbox(self, page_token: str | None = None) -> dict:
        params = {"labelIds": "INBOX", "maxResults": MAX_RESULTS}
        if page_token:
            params["pageToken"] = page_token
        page = self._get_json("/messages", params=params)
        return {
            "emails": self._message_summaries(page.get("messages", [])),
            "next_page_token": page.get("nextPageToken", ""),
        }

    def sync_new_messages(self, since_timestamp: str) -> dict:
        """Fetches only inbox messages received after the prior app launch."""
        try:
            since = datetime.fromisoformat(
                since_timestamp.replace("Z", "+00:00")
            ).astimezone()
        except (AttributeError, TypeError, ValueError) as error:
            raise GmailError("The previous app-open time is invalid.") from error
        after = int(since.timestamp())
        page = self._get_json(
            "/messages",
            params={
                "labelIds": "INBOX",
                "maxResults": MAX_RESULTS,
                "q": f"after:{after}",
            },
        )
        return {"emails": self._message_summaries(page.get("messages", []))}

    def _message_summaries(self, messages: list[dict]) -> list[dict]:
        emails = []
        for item in messages:
            message_id = item["id"]
            message = self._get_json(
                f"/messages/{message_id}",
                params={
                    "format": "metadata",
                    "metadataHeaders": ["From", "Subject", "Date"],
                },
                missing_ok=True,
            )
            if message is not None:
                emails.append(_message_summary(message))
        return emails

    def fetch_message_body(self, message_id: str) -> str:
        if not message_id or not re.fullmatch(r"[A-Za-z0-9_-]+", message_id):
            raise GmailError("That Gmail message identifier is invalid.")
        message = self._get_json(f"/messages/{message_id}", params={"format": "full"})
        return _message_body(message.get("payload", {}))


def sync_inbox(page_token: str | None = None) -> dict:
    """Loads one recent page of inbox headers and its continuation token."""
    return GmailClient().sync_inbox(page_token)


def sync_new_messages(since_timestamp: str) -> dict:
    """Loads only inbox message headers received since the previous app launch."""
    return GmailClient().sync_new_messages(since_timestamp)


def fetch_message_body(message_id: str) -> str:
    """Loads the readable body of a selected message."""
    return GmailClient().fetch_message_body(message_id)


def _message_summary(message: dict) -> dict:
    headers = message.get("payload", {}).get("headers", [])
    raw_headers = "\r\n".join(
        f"{header.get('name', '')}: {header.get('value', '')}"
        for header in headers
    ).encode("utf-8", errors="replace")
    parsed = BytesParser(policy=policy.default).parsebytes(raw_headers + b"\r\n\r\n")
    received_at = _format_date(str(parsed.get("Date", "")))
    internal_date = message.get("internalDate")
    if internal_date is not None:
        try:
            received_at = datetime.fromtimestamp(
                int(internal_date) / 1000, tz=timezone.utc
            ).isoformat()
        except (TypeError, ValueError, OverflowError, OSError) as error:
            logging.getLogger(__name__).warning(
                "Could not parse Gmail internalDate; using the Date header: %s",
                error,
            )
    snippet = _WHITESPACE.sub(" ", message.get("snippet", "")).strip()
    return {
        "uid": str(message["id"]),
        "sender": str(parsed.get("From", "Unknown sender")),
        "subject": str(parsed.get("Subject", "(no subject)")),
        "received_at": received_at,
        "preview": snippet[:240],
        "important": "IMPORTANT" in message.get("labelIds", []),
    }


def _format_date(raw_date: str) -> str:
    try:
        value = parsedate_to_datetime(raw_date)
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError):
        return raw_date or "Unknown date"


class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        text = data.strip()
        if text:
            self.parts.append(text)


def _decode_body(data: str, payload: dict) -> str:
    padded = data + "=" * (-len(data) % 4)
    try:
        raw = base64.urlsafe_b64decode(padded)
    except (binascii.Error, ValueError) as error:
        raise GmailError("Gmail returned an email body that could not be decoded.") from error
    content_type = next(
        (
            header.get("value", "")
            for header in payload.get("headers", [])
            if header.get("name", "").lower() == "content-type"
        ),
        payload.get("mimeType", "text/plain"),
    )
    parsed_header = BytesParser(policy=policy.default).parsebytes(
        f"Content-Type: {content_type}\r\n\r\n".encode("utf-8", errors="replace")
    )
    charset = parsed_header.get_content_charset() or "utf-8"
    try:
        return raw.decode(charset, errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")


def _walk_body_parts(payload: dict):
    if payload.get("mimeType") in {"text/plain", "text/html"} and not payload.get("filename"):
        yield payload
    for part in payload.get("parts", []):
        yield from _walk_body_parts(part)


def _message_body(payload: dict) -> str:
    plain = []
    html_parts = []
    for part in _walk_body_parts(payload):
        encoded = part.get("body", {}).get("data")
        if not encoded:
            continue
        text = _decode_body(encoded, part)
        if part.get("mimeType") == "text/plain":
            plain.append(text)
        else:
            html_parts.append(text)

    body = "\n\n".join(part for part in plain if part.strip())
    if not body and html_parts:
        extractor = _TextExtractor()
        extractor.feed("\n".join(html_parts))
        body = "\n".join(extractor.parts)
    return (body.strip() or "This email has no readable text body.")[:200_000]
