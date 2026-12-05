import unittest
from unittest.mock import Mock, patch

from update_service import UpdateCheckError, get_latest_release


class UpdateServiceTests(unittest.TestCase):
    @patch("update_service.requests.get")
    def test_no_published_release_returns_none(self, get):
        get.return_value = Mock(status_code=404)

        self.assertIsNone(get_latest_release())
        get.assert_called_once()

    @patch("update_service.requests.get")
    def test_latest_release_returns_its_tag_and_display_name(self, get):
        response = Mock(status_code=200)
        response.json.return_value = {
            "tag_name": "v1.2.0",
            "name": "SecondBrain 1.2",
        }
        get.return_value = response

        self.assertEqual(
            get_latest_release(),
            {"tag_name": "v1.2.0", "name": "SecondBrain 1.2"},
        )
        response.raise_for_status.assert_called_once()

    @patch("update_service.requests.get")
    def test_missing_release_tag_is_reported_as_invalid_data(self, get):
        response = Mock(status_code=200)
        response.json.return_value = {"name": "Unversioned release"}
        get.return_value = response

        with self.assertRaisesRegex(UpdateCheckError, "no version tag"):
            get_latest_release()

    @patch("update_service.requests.get")
    def test_release_request_uses_timeout(self, get):
        response = Mock(status_code=200)
        response.json.return_value = {"tag_name": "v1.0.0"}
        get.return_value = response

        get_latest_release()

        self.assertEqual(get.call_args.kwargs["timeout"], (3, 10))


if __name__ == "__main__":
    unittest.main()
