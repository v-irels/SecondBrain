"""Read-only checks for published SecondBrain GitHub releases."""

import requests


GITHUB_RELEASES_API_URL = (
    "https://api.github.com/repos/v-irels/SecondBrain/releases/latest"
)
GITHUB_RELEASES_PAGE_URL = "https://github.com/v-irels/SecondBrain/releases"


class UpdateCheckError(ValueError):
    """Raised when GitHub returns an unusable release response."""


def get_latest_release():
    response = requests.get(
        GITHUB_RELEASES_API_URL,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "SecondBrain",
        },
        timeout=(3, 10),
    )
    if response.status_code == 404:
        return None
    response.raise_for_status()

    try:
        payload = response.json()
    except ValueError as error:
        raise UpdateCheckError("GitHub returned invalid release data.") from error
    if not isinstance(payload, dict):
        raise UpdateCheckError("GitHub returned invalid release data.")

    tag_name = payload.get("tag_name")
    if not isinstance(tag_name, str) or not tag_name.strip():
        raise UpdateCheckError("The latest GitHub release has no version tag.")

    release_name = payload.get("name")
    if not isinstance(release_name, str) or not release_name.strip():
        release_name = tag_name

    return {
        "tag_name": tag_name.strip(),
        "name": release_name.strip(),
    }
