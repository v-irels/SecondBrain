import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from pages.music import MusicPage, SPOTIFY_DASHBOARD_URL
import spotify_service


class MusicPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_controls_wait_for_spotify_authorization(self):
        with patch("pages.music.has_spotify_credentials", return_value=False):
            page = MusicPage()

        self.assertFalse(page.play_button.isEnabled())
        self.assertFalse(page.search_button.isEnabled())
        self.assertFalse(page.add_to_playlist_button.isEnabled())
        self.assertIn("not connected", page.connection_status.text().lower())
        self.assertEqual(page.connect_button.text(), "Connect Spotify")

    def test_provider_choice_and_setup_link_are_explicit(self):
        with patch("pages.music.has_spotify_credentials", return_value=False):
            page = MusicPage()
            page.provider_box.setCurrentIndex(1)

            self.assertFalse(page.setup_button.isEnabled())
            self.assertIn("MusicKit", page.connection_status.text())

            page.provider_box.setCurrentIndex(0)
            with patch(
                "pages.music.QDesktopServices.openUrl", return_value=True
            ) as open_url:
                page.setup_button.click()

        self.assertEqual(
            open_url.call_args.args[0].toString(), SPOTIFY_DASHBOARD_URL
        )

    def test_public_client_configuration_uses_the_registered_callback(self):
        with patch.object(
            spotify_service, "SPOTIFY_CLIENT_ID", "test-client-id"
        ):
            query = spotify_service._authorization_url(
                "state", "verifier"
            ).split("?", 1)[1]
        self.assertIn("client_id=test-client-id", query)
        self.assertEqual(
            spotify_service.SPOTIFY_REDIRECT_URI,
            "http://127.0.0.1:8888/callback",
        )


if __name__ == "__main__":
    unittest.main()
