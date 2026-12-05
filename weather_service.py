"""City-based weather lookups using the Open-Meteo public APIs."""

import requests


GEOCODING_API = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_API = "https://api.open-meteo.com/v1/forecast"
USER_AGENT = "SecondBrain/1.0"

_US_STATES = {
    "al": "Alabama",
    "ak": "Alaska",
    "az": "Arizona",
    "ar": "Arkansas",
    "ca": "California",
    "co": "Colorado",
    "ct": "Connecticut",
    "de": "Delaware",
    "fl": "Florida",
    "ga": "Georgia",
    "hi": "Hawaii",
    "id": "Idaho",
    "il": "Illinois",
    "in": "Indiana",
    "ia": "Iowa",
    "ks": "Kansas",
    "ky": "Kentucky",
    "la": "Louisiana",
    "me": "Maine",
    "md": "Maryland",
    "ma": "Massachusetts",
    "mi": "Michigan",
    "mn": "Minnesota",
    "ms": "Mississippi",
    "mo": "Missouri",
    "mt": "Montana",
    "ne": "Nebraska",
    "nv": "Nevada",
    "nh": "New Hampshire",
    "nj": "New Jersey",
    "nm": "New Mexico",
    "ny": "New York",
    "nc": "North Carolina",
    "nd": "North Dakota",
    "oh": "Ohio",
    "ok": "Oklahoma",
    "or": "Oregon",
    "pa": "Pennsylvania",
    "ri": "Rhode Island",
    "sc": "South Carolina",
    "sd": "South Dakota",
    "tn": "Tennessee",
    "tx": "Texas",
    "ut": "Utah",
    "vt": "Vermont",
    "va": "Virginia",
    "wa": "Washington",
    "wv": "West Virginia",
    "wi": "Wisconsin",
    "wy": "Wyoming",
    "dc": "District of Columbia",
}

_WEATHER_CODES = {
    0: "Clear sky",
    1: "Mainly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Fog",
    48: "Depositing rime fog",
    51: "Light drizzle",
    53: "Moderate drizzle",
    55: "Dense drizzle",
    56: "Freezing drizzle",
    57: "Heavy freezing drizzle",
    61: "Light rain",
    63: "Moderate rain",
    65: "Heavy rain",
    66: "Freezing rain",
    67: "Heavy freezing rain",
    71: "Light snow",
    73: "Moderate snow",
    75: "Heavy snow",
    77: "Snow grains",
    80: "Light rain showers",
    81: "Moderate rain showers",
    82: "Violent rain showers",
    85: "Snow showers",
    86: "Heavy snow showers",
    95: "Thunderstorm",
    96: "Thunderstorm with hail",
    99: "Severe thunderstorm with hail",
}


class WeatherError(Exception):
    """An expected weather lookup or API error."""


def _get_json(url: str, *, params: dict) -> dict:
    try:
        response = requests.get(
            url,
            params=params,
            headers={"User-Agent": USER_AGENT},
            timeout=(5, 20),
        )
    except requests.RequestException as error:
        raise WeatherError(f"Could not reach the weather service: {error}") from error
    if not response.ok:
        raise WeatherError(
            f"Weather service returned HTTP {response.status_code}: "
            f"{getattr(response, 'reason', 'request failed')}"
        )
    try:
        data = response.json()
    except ValueError as error:
        raise WeatherError("Weather service returned an unreadable response.") from error
    if not isinstance(data, dict):
        raise WeatherError("Weather service returned an unexpected response.")
    if data.get("error"):
        raise WeatherError(str(data.get("reason") or "Weather request failed."))
    return data


def _weather_description(code) -> str:
    try:
        return _WEATHER_CODES.get(int(code), "Conditions unavailable")
    except (TypeError, ValueError):
        return "Conditions unavailable"


def _split_us_city_state(location: str) -> tuple[str, str] | None:
    parts = location.rsplit(",", 1)
    if len(parts) == 1:
        parts = location.rsplit(" ", 1)
    if len(parts) != 2:
        return None

    city, state_input = (part.strip() for part in parts)
    state_key = state_input.casefold()
    state_name = _US_STATES.get(state_key)
    if state_name is None:
        state_name = next(
            (
                name
                for name in _US_STATES.values()
                if name.casefold() == state_key
            ),
            None,
        )
    return (city, state_name) if city and state_name else None


def fetch_weather(location: str, unit: str = "fahrenheit") -> dict:
    """Returns current conditions and six forecast hours for a city or postal code."""
    location = location.strip()
    if len(location) < 2:
        raise WeatherError("Enter a city or postal code in Settings to get weather.")
    if unit not in ("fahrenheit", "celsius"):
        raise WeatherError("Choose Fahrenheit or Celsius in Settings.")

    city_state = _split_us_city_state(location)
    geocoding_params = {
        "name": city_state[0] if city_state else location,
        "count": 20 if city_state else 1,
        "language": "en",
        "format": "json",
    }
    if city_state:
        geocoding_params["countryCode"] = "US"

    geocoding = _get_json(
        GEOCODING_API,
        params=geocoding_params,
    )
    results = geocoding.get("results") or []
    if city_state:
        requested_state = city_state[1].casefold()
        results = [
            result
            for result in results
            if str(result.get("admin1") or "").casefold() == requested_state
            and str(result.get("country_code") or "US").upper() == "US"
        ]
    if not results:
        raise WeatherError(
            f"No weather location matched “{location}”. Check the city or postal code."
        )
    place = results[0]
    latitude = place.get("latitude")
    longitude = place.get("longitude")
    if latitude is None or longitude is None:
        raise WeatherError("The weather service did not return location coordinates.")

    forecast = _get_json(
        FORECAST_API,
        params={
            "latitude": latitude,
            "longitude": longitude,
            "current": "temperature_2m,apparent_temperature,weather_code",
            "hourly": "temperature_2m,precipitation_probability,weather_code",
            "temperature_unit": unit,
            "timezone": place.get("timezone") or "auto",
            "forecast_days": 2,
        },
    )
    current = forecast.get("current") or {}
    hourly = forecast.get("hourly") or {}
    times = hourly.get("time") or []
    temperatures = hourly.get("temperature_2m") or []
    precipitation = hourly.get("precipitation_probability") or []
    codes = hourly.get("weather_code") or []
    hourly_values = []
    for index, timestamp in enumerate(times):
        if timestamp <= current.get("time", ""):
            continue
        if index >= len(temperatures) or index >= len(codes):
            continue
        hourly_values.append(
            {
                "time": timestamp,
                "temperature": temperatures[index],
                "precipitation_probability": (
                    precipitation[index] if index < len(precipitation) else None
                ),
                "description": _weather_description(codes[index]),
            }
        )
        if len(hourly_values) == 6:
            break
    if not current:
        raise WeatherError("The weather service returned no current conditions.")

    location_parts = [place.get("name", location)]
    admin = place.get("admin1")
    country = place.get("country")
    if admin and admin != location_parts[0]:
        location_parts.append(admin)
    if country:
        location_parts.append(country)
    return {
        "location": ", ".join(location_parts),
        "timezone": forecast.get("timezone") or place.get("timezone") or "UTC",
        "unit": unit,
        "current": {
            "temperature": current.get("temperature_2m"),
            "apparent_temperature": current.get("apparent_temperature"),
            "description": _weather_description(current.get("weather_code")),
            "time": current.get("time", ""),
        },
        "hours": hourly_values,
        "attribution": "Weather data by Open-Meteo.com",
    }
