import unittest
from unittest.mock import MagicMock, patch

from weather_service import WeatherError, fetch_weather


class WeatherServiceTests(unittest.TestCase):
    def test_city_lookup_returns_current_conditions_and_six_future_hours(self):
        geocoding = MagicMock()
        geocoding.ok = True
        geocoding.json.return_value = {
            "results": [
                {
                    "name": "Chicago",
                    "admin1": "Illinois",
                    "country": "United States",
                    "latitude": 41.88,
                    "longitude": -87.63,
                    "timezone": "America/Chicago",
                }
            ]
        }
        forecast = MagicMock()
        forecast.ok = True
        forecast.json.return_value = {
            "timezone": "America/Chicago",
            "current": {
                "time": "2026-12-04T10:00",
                "temperature_2m": 38,
                "apparent_temperature": 33,
                "weather_code": 2,
            },
            "hourly": {
                "time": [
                    "2026-12-04T10:00",
                    "2026-12-04T11:00",
                    "2026-12-04T12:00",
                    "2026-12-04T13:00",
                    "2026-12-04T14:00",
                    "2026-12-04T15:00",
                    "2026-12-04T16:00",
                    "2026-12-04T17:00",
                ],
                "temperature_2m": [38, 39, 40, 41, 42, 43, 44, 45],
                "precipitation_probability": [0, 0, 10, 20, 30, 40, 50, 60],
                "weather_code": [2, 1, 0, 3, 61, 2, 0, 1],
            },
        }
        with patch(
            "weather_service.requests.get",
            side_effect=[geocoding, forecast],
        ) as get:
            result = fetch_weather("Chicago, IL", "fahrenheit")

        self.assertEqual(result["location"], "Chicago, Illinois, United States")
        self.assertEqual(result["current"]["description"], "Partly cloudy")
        self.assertEqual(len(result["hours"]), 6)
        self.assertEqual(result["hours"][0]["time"], "2026-12-04T11:00")
        self.assertEqual(result["hours"][-1]["temperature"], 44)
        self.assertEqual(
            get.call_args_list[1].kwargs["params"]["temperature_unit"],
            "fahrenheit",
        )

    def test_unmatched_city_reports_actionable_error(self):
        response = MagicMock()
        response.ok = True
        response.json.return_value = {"results": []}
        with patch("weather_service.requests.get", return_value=response):
            with self.assertRaisesRegex(WeatherError, "No weather location matched"):
                fetch_weather("Nowhere city")

    def test_city_state_selects_the_matching_us_result(self):
        geocoding = MagicMock()
        geocoding.ok = True
        geocoding.json.return_value = {
            "results": [
                {
                    "name": "Sampletown",
                    "admin1": "Iowa",
                    "country_code": "US",
                    "latitude": 42.0,
                    "longitude": -95.3,
                    "timezone": "America/Chicago",
                },
                {
                    "name": "Sampletown",
                    "admin1": "Texas",
                    "country_code": "US",
                    "latitude": 33.76,
                    "longitude": -96.54,
                    "timezone": "America/Chicago",
                },
            ]
        }
        forecast = MagicMock()
        forecast.ok = True
        forecast.json.return_value = {
            "current": {
                "time": "2026-12-04T10:00",
                "temperature_2m": 50,
                "apparent_temperature": 49,
                "weather_code": 0,
            },
            "hourly": {"time": [], "temperature_2m": [], "weather_code": []},
        }
        with patch(
            "weather_service.requests.get",
            side_effect=[geocoding, forecast],
        ) as get:
            result = fetch_weather("Sampletown, TX")

        self.assertIn("Sampletown, Texas", result["location"])
        self.assertEqual(
            get.call_args_list[0].kwargs["params"]["name"], "Sampletown"
        )
        self.assertEqual(
            get.call_args_list[0].kwargs["params"]["countryCode"],
            "US",
        )
        self.assertEqual(
            get.call_args_list[1].kwargs["params"]["latitude"],
            33.76,
        )

    def test_city_state_without_a_matching_result_does_not_pick_another_state(self):
        geocoding = MagicMock()
        geocoding.ok = True
        geocoding.json.return_value = {
            "results": [
                {
                    "name": "Sampletown",
                    "admin1": "Iowa",
                    "country_code": "US",
                    "latitude": 42.0,
                    "longitude": -95.3,
                }
            ]
        }
        with patch("weather_service.requests.get", return_value=geocoding):
            with self.assertRaisesRegex(WeatherError, "No weather location matched"):
                fetch_weather("Sampletown Texas")

    def test_empty_location_is_rejected_without_network_access(self):
        with patch("weather_service.requests.get") as get:
            with self.assertRaisesRegex(WeatherError, "Enter a city"):
                fetch_weather("")
        get.assert_not_called()


if __name__ == "__main__":
    unittest.main()
