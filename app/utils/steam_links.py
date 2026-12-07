"""Canonical Steam Store links for catalog entries."""
import re
from urllib.parse import urlsplit


def canonical_steam_store_url(value: str | None) -> str | None:
    if not isinstance(value, str) or not value or len(value) > 500 or any(
        character.isspace() or ord(character) < 32 or ord(character) == 127 or character == "\\"
        for character in value
    ):
        return None
    try:
        url = urlsplit(value)
        if (url.scheme != "https" or url.hostname != "store.steampowered.com"
                or url.port not in (None, 443) or url.username is not None or url.password is not None):
            return None
    except ValueError:
        return None
    match = re.fullmatch(r"/app/([0-9]{1,10})(?:/[^/]+)?/?", url.path)
    if not match:
        return None
    app_id = int(match.group(1))
    if 0 < app_id <= 2**32 - 1:
        return f"https://store.steampowered.com/app/{app_id}/"
    return None
