"""Server-side Battle.net authorization and bounded Forever character discovery."""

import json
import os
from urllib.parse import urlencode

import requests


CALLBACK_URL = "https://questlog.casual-heroes.com/mmo/wow-forever/my-character/callback/"
OAUTH_ORIGIN = "https://oauth.battle.net"
AUTHORIZE_URL = OAUTH_ORIGIN + "/authorize"
REGIONS = {"us": "Americas", "eu": "Europe"}
MAX_RESPONSE_BYTES = 1024 * 1024


class BattleNetUnavailable(Exception):
    pass


def client_credentials():
    client_id = os.environ.get("BLIZZARD_CLIENT_ID", "").strip()
    secret = os.environ.get("BLIZZARD_CLIENT_SECRET", "").strip()
    return (client_id, secret) if client_id and secret else None


def authorization_url(client_id, state):
    return AUTHORIZE_URL + "?" + urlencode({
        "response_type": "code",
        "client_id": client_id,
        "scope": "wow.profile",
        "state": state,
        "redirect_uri": CALLBACK_URL,
    })


def _read_json(response):
    if response.status_code != 200:
        raise BattleNetUnavailable()
    body = bytearray()
    for chunk in response.iter_content(chunk_size=8192):
        body.extend(chunk)
        if len(body) > MAX_RESPONSE_BYTES:
            raise BattleNetUnavailable()
    result = json.loads(body)
    if not isinstance(result, dict):
        raise BattleNetUnavailable()
    return result


def read_characters(credentials, code, region):
    if region not in REGIONS:
        raise BattleNetUnavailable()
    try:
        with requests.Session() as session:
            session.trust_env = False
            with session.post(
                OAUTH_ORIGIN + "/token",
                auth=credentials,
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": CALLBACK_URL,
                },
                timeout=(3, 5), allow_redirects=False, stream=True,
            ) as response:
                token = _read_json(response).get("access_token")
            if not isinstance(token, str) or not token or len(token) > 4096 or any(
                not 33 <= ord(c) <= 126 for c in token
            ):
                raise BattleNetUnavailable()
            with session.get(
                f"https://{region}.api.blizzard.com/profile/user/wow",
                params={"namespace": f"profile-forever-{region}", "locale": "en_US"},
                headers={"Authorization": f"Bearer {token}"},
                timeout=(3, 5), allow_redirects=False, stream=True,
            ) as response:
                profile = _read_json(response)
        return _project_characters(profile)
    except (requests.RequestException, ValueError, RecursionError):
        raise BattleNetUnavailable() from None


def _project_characters(profile):
    accounts = profile.get("wow_accounts")
    if not isinstance(accounts, list):
        raise BattleNetUnavailable()
    choices = {}
    for account in accounts:
        if not isinstance(account, dict):
            raise BattleNetUnavailable()
        characters = account.get("characters", [])
        if not isinstance(characters, list):
            raise BattleNetUnavailable()
        for character in characters:
            if not isinstance(character, dict):
                raise BattleNetUnavailable()
            identifier = character.get("id")
            name, surname = character.get("name"), character.get("surname")
            if (
                type(identifier) is not int or not 0 < identifier < 2**63
                or any(not isinstance(part, str) or not 1 <= len(part) <= 64
                       or not part.isalpha() for part in (name, surname))
            ):
                continue
            row = {"id": identifier, "name": f"{name} {surname}"}
            level = character.get("level")
            if type(level) is int and 1 <= level <= 100:
                row["level"] = level
            for source, field in (("playable_class", "class_name"), ("playable_race", "race"), ("faction", "faction")):
                attribute = character.get(source)
                label = attribute.get("name") if isinstance(attribute, dict) else None
                if isinstance(label, str) and 1 <= len(label) <= 64 and label.isprintable():
                    row[field] = label
            choices.setdefault(identifier, row)
    if len(choices) > 250:
        raise BattleNetUnavailable()
    return sorted(choices.values(), key=lambda row: row["name"].casefold())
