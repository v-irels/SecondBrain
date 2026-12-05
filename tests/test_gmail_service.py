import base64
from datetime import datetime, timezone
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from google.auth.exceptions import RefreshError
from google_auth_oauthlib.flow import InstalledAppFlow

import database
import gmail_service
from gmail_service import (
    GmailAuthError,
    GmailClient,
    GmailError,
    _TimedInstalledAppFlow,
)


class GmailServiceTests(unittest.TestCase):
    def test_desktop_flow_uses_pkce_and_runtime_client_secret(self):
        with (
            patch.object(gmail_service, "GOOGLE_CLIENT_ID", "test-client-id"),
            patch.dict(os.environ, {"GOOGLE_CLIENT_SECRET": "local-test-secret"}),
        ):
            config = gmail_service._client_config()
        self.assertEqual(config["installed"]["client_id"], "test-client-id")
        self.assertEqual(config["installed"]["client_secret"], "local-test-secret")

        flow = InstalledAppFlow.from_client_config(
            config,
            scopes=[gmail_service.GMAIL_SCOPE],
            autogenerate_code_verifier=True,
        )
        authorization_url, _state = flow.authorization_url(
            access_type="offline", prompt="consent"
        )

        self.assertIn("code_challenge=", authorization_url)
        self.assertIn("code_challenge_method=S256", authorization_url)
        self.assertTrue(flow.code_verifier)

    def test_token_exchange_includes_runtime_secret_and_timeout(self):
        with (
            patch.object(gmail_service, "GOOGLE_CLIENT_ID", "test-client-id"),
            patch.dict(os.environ, {"GOOGLE_CLIENT_SECRET": "local-test-secret"}),
        ):
            flow = _TimedInstalledAppFlow.from_client_config(
                gmail_service._client_config(),
                scopes=[gmail_service.GMAIL_SCOPE],
                autogenerate_code_verifier=True,
            )
            flow.authorization_url()
            flow.oauth2session.fetch_token = MagicMock(
                return_value={"access_token": "ok"}
            )

            flow.fetch_token(authorization_response="http://127.0.0.1:1234/")

        kwargs = flow.oauth2session.fetch_token.call_args.kwargs
        self.assertEqual(kwargs["timeout"], (5, 30))
        self.assertTrue(kwargs["include_client_id"])
        self.assertEqual(kwargs["client_secret"], "local-test-secret")
        self.assertNotIn("audience", kwargs)

    def test_missing_secret_fails_before_opening_google_sign_in(self):
        with (
            patch.dict(os.environ, {"GOOGLE_CLIENT_SECRET": ""}),
            patch.object(gmail_service, "GOOGLE_CLIENT_ID", "test-client-id"),
            patch.object(gmail_service, "GOOGLE_CLIENT_SECRET", ""),
            patch.object(gmail_service.keyring, "get_password", return_value=None),
        ):
            with self.assertRaisesRegex(GmailError, "requires the OAuth client secret"):
                gmail_service.connect_gmail()

    def test_oauth_secret_can_be_loaded_from_windows_credential_manager(self):
        with (
            patch.dict(os.environ, {"GOOGLE_CLIENT_SECRET": ""}),
            patch.object(gmail_service, "GOOGLE_CLIENT_ID", "test-client-id"),
            patch.object(gmail_service, "GOOGLE_CLIENT_SECRET", ""),
            patch.object(
                gmail_service.keyring,
                "get_password",
                return_value="saved-secret",
            ) as get_password,
        ):
            config = gmail_service._client_config()

        self.assertEqual(config["installed"]["client_secret"], "saved-secret")
        get_password.assert_called_once_with(
            gmail_service.OAUTH_KEYRING_SERVICE,
            gmail_service.GOOGLE_SECRET_ACCOUNT,
        )

    def test_oauth_secret_is_saved_to_windows_credential_manager(self):
        with patch.object(gmail_service.keyring, "set_password") as set_password:
            gmail_service.save_google_client_secret(" saved-secret ")

        set_password.assert_called_once_with(
            gmail_service.OAUTH_KEYRING_SERVICE,
            gmail_service.GOOGLE_SECRET_ACCOUNT,
            "saved-secret",
        )

    def test_message_summary_includes_headers_and_gmail_snippet(self):
        summary = gmail_service._message_summary(
            {
                "id": "message_123",
                "snippet": "  A useful preview of this message.  ",
                "labelIds": ["INBOX", "IMPORTANT"],
                "payload": {
                    "headers": [
                        {"name": "From", "value": "Sender <sender@example.com>"},
                        {"name": "Subject", "value": "A Gmail subject"},
                        {"name": "Date", "value": "Thu, 3 Dec 2026 10:00:00 +0000"},
                    ]
                },
            }
        )
        self.assertEqual(summary["uid"], "message_123")
        self.assertEqual(summary["sender"], "Sender <sender@example.com>")
        self.assertEqual(summary["subject"], "A Gmail subject")
        self.assertEqual(summary["preview"], "A useful preview of this message.")
        self.assertTrue(summary["important"])
        self.assertEqual(summary["received_at"], "2026-12-03T10:00:00+00:00")

    def test_message_body_decodes_plain_text_and_html_fallback(self):
        plain = base64.urlsafe_b64encode(b"Readable plain text").decode().rstrip("=")
        self.assertEqual(
            gmail_service._message_body(
                {"mimeType": "text/plain", "body": {"data": plain}}
            ),
            "Readable plain text",
        )
        html = base64.urlsafe_b64encode(
            b"<html><body><p>Readable</p><p>HTML</p></body></html>"
        ).decode().rstrip("=")
        self.assertEqual(
            gmail_service._message_body(
                {"mimeType": "text/html", "body": {"data": html}}
            ),
            "Readable\nHTML",
        )
        latin = base64.urlsafe_b64encode("café".encode("iso-8859-1")).decode().rstrip("=")
        self.assertEqual(
            gmail_service._message_body(
                {
                    "mimeType": "text/plain",
                    "headers": [
                        {
                            "name": "Content-Type",
                            "value": "text/plain; charset=iso-8859-1",
                        }
                    ],
                    "body": {"data": latin},
                }
            ),
            "café",
        )

    def test_sync_loads_one_page_at_a_time_and_skips_deleted_messages(self):
        client = GmailClient.__new__(GmailClient)
        requests = []

        def fake_get(path, params=None, missing_ok=False):
            requests.append((path, params, missing_ok))
            if path == "/messages" and not params.get("pageToken"):
                return {
                    "messages": [{"id": "first"}, {"id": "deleted"}],
                    "nextPageToken": "next",
                }
            if path == "/messages":
                return {"messages": [{"id": "last"}]}
            if path.endswith("/deleted"):
                return None
            message_id = path.rsplit("/", 1)[-1]
            return {
                "id": message_id,
                "snippet": message_id,
                "payload": {"headers": [{"name": "Subject", "value": message_id}]},
            }

        client._get_json = fake_get
        first_page = client.sync_inbox()
        second_page = client.sync_inbox(first_page["next_page_token"])

        self.assertEqual(
            [email["uid"] for email in first_page["emails"]], ["first"]
        )
        self.assertEqual(first_page["next_page_token"], "next")
        self.assertEqual(
            [email["uid"] for email in second_page["emails"]], ["last"]
        )
        self.assertEqual(
            [request[1].get("pageToken") for request in requests if request[0] == "/messages"],
            [None, "next"],
        )
        self.assertTrue(
            all(
                request[1]["maxResults"] == 25
                for request in requests
                if request[0] == "/messages"
            )
        )

    def test_new_mail_sync_queries_only_messages_after_the_previous_launch(self):
        client = GmailClient.__new__(GmailClient)
        requests = []
        internal_date = int(
            datetime(2026, 12, 3, 10, tzinfo=timezone.utc).timestamp() * 1000
        )

        def fake_get(path, params=None, missing_ok=False):
            requests.append((path, params, missing_ok))
            if path == "/messages":
                return {"messages": [{"id": "new_message"}]}
            return {
                "id": "new_message",
                "internalDate": str(internal_date),
                "payload": {
                    "headers": [
                        {"name": "From", "value": "Sender <sender@example.com>"},
                        {"name": "Subject", "value": "New"},
                        {"name": "Date", "value": "Mon, 1 Jan 2001 00:00:00 +0000"},
                    ]
                },
            }

        client._get_json = fake_get
        result = client.sync_new_messages("2026-12-03T09:00:00+00:00")

        list_request = requests[0][1]
        self.assertEqual(list_request["labelIds"], "INBOX")
        self.assertEqual(
            list_request["q"],
            f"after:{int(datetime(2026, 12, 3, 9, tzinfo=timezone.utc).timestamp())}",
        )
        self.assertEqual(
            result["emails"][0]["received_at"], "2026-12-03T10:00:00+00:00"
        )

    def test_quota_errors_explain_when_and_how_to_retry(self):
        client = GmailClient.__new__(GmailClient)
        client.credentials = MagicMock()
        client.persist = False
        response = MagicMock()
        response.status_code = 403
        response.ok = False
        response.reason = "Forbidden"
        response.json.return_value = {
            "error": {"message": "Quota exceeded for units per minute per user"}
        }
        session = MagicMock()
        session.__enter__.return_value = session
        session.get.return_value = response

        with patch.object(gmail_service, "AuthorizedSession", return_value=session):
            with self.assertRaisesRegex(GmailError, "Wait about a minute"):
                client._get_json("/messages")

    def test_sync_persists_gmail_message_identifiers_and_snippets(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "secondbrain.db"
            with patch.object(database, "DB_PATH", path):
                database.init_db()
                database.replace_cached_emails(
                    [
                        {
                            "uid": "gmail_message",
                            "sender": "sender@example.com",
                            "subject": "Subject",
                            "received_at": "2026-12-03T10:00:00+00:00",
                            "preview": "Snippet text",
                            "important": True,
                        }
                    ]
                )
                emails = database.list_cached_emails(limit=1)
        self.assertEqual(emails[0]["uid"], "gmail_message")
        self.assertEqual(emails[0]["preview"], "Snippet text")
        self.assertTrue(emails[0]["important"])

    def test_loading_an_older_page_keeps_recent_cached_messages(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "secondbrain.db"
            with patch.object(database, "DB_PATH", path):
                database.init_db()
                database.replace_cached_emails(
                    [
                        {
                            "uid": "recent",
                            "sender": "recent@example.com",
                            "subject": "Recent",
                            "received_at": "2026-12-03T10:00:00+00:00",
                            "preview": "Recent message",
                        }
                    ]
                )
                database.cache_emails(
                    [
                        {
                            "uid": "older",
                            "sender": "older@example.com",
                            "subject": "Older",
                            "received_at": "2026-11-03T10:00:00+00:00",
                            "preview": "Older message",
                        }
                    ]
                )
                emails = database.list_cached_emails()

        self.assertEqual({email["uid"] for email in emails}, {"recent", "older"})

    def test_database_initialization_creates_a_missing_parent_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "new-data" / "secondbrain.db"
            with patch.object(database, "DB_PATH", path):
                database.init_db()
                self.assertTrue(path.is_file())
                with database.get_connection() as conn:
                    self.assertIsNotNone(
                        conn.execute(
                            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='preferences'"
                        ).fetchone()
                    )

    def test_expired_refresh_credentials_are_removed_and_reported(self):
        credentials = MagicMock()
        credentials.token = "expired-access-token"
        credentials.refresh_token = "refresh-token"
        client = GmailClient.__new__(GmailClient)
        client.credentials = credentials
        client.persist = True
        session = MagicMock()
        session.__enter__.return_value = session
        session.get.side_effect = RefreshError("expired")

        with (
            patch.object(gmail_service, "AuthorizedSession", return_value=session),
            patch.object(gmail_service, "_forget_credentials") as forget,
        ):
            with self.assertRaises(GmailAuthError):
                client._get_json("/profile")

        forget.assert_called_once_with()

    def test_connect_requests_only_readonly_scope_and_stores_after_profile(self):
        flow = MagicMock()
        credentials = MagicMock()
        credentials.refresh_token = "refresh-token"
        flow.run_local_server.return_value = credentials
        with (
            patch.object(
                gmail_service.InstalledAppFlow,
                "from_client_config",
                return_value=flow,
            ) as create_flow,
            patch.object(gmail_service, "GOOGLE_CLIENT_ID", "test-client-id"),
            patch.dict(os.environ, {"GOOGLE_CLIENT_SECRET": "local-test-secret"}),
            patch.object(
                GmailClient,
                "_get_json",
                return_value={"emailAddress": "user@example.com"},
            ),
            patch.object(gmail_service, "_save_credentials") as save,
        ):
            progress = []
            address = gmail_service.connect_gmail(progress.append)

        self.assertEqual(address, "user@example.com")
        self.assertEqual(progress, ["Google approved access. Checking Gmail connection…"])
        self.assertEqual(create_flow.call_args.kwargs["scopes"], [gmail_service.GMAIL_SCOPE])
        self.assertTrue(create_flow.call_args.kwargs["autogenerate_code_verifier"])
        self.assertEqual(flow.run_local_server.call_args.kwargs["host"], "127.0.0.1")
        self.assertEqual(flow.run_local_server.call_args.kwargs["port"], 0)
        self.assertEqual(flow.run_local_server.call_args.kwargs["timeout_seconds"], 300)
        save.assert_called_once_with(credentials)


if __name__ == "__main__":
    unittest.main()
