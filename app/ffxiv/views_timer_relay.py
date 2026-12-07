"""Server-side FFXIV delivery to configured Discord and Fluxer channels."""
import hashlib
import hmac
import json
import logging
import re
import time

import requests
from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from django_ratelimit.core import is_ratelimited
from sqlalchemy.exc import IntegrityError

from app.db import get_db_session
from app.ffxiv.discord_timer_boards import (
    BOARD_EVENTS, GATHERING, GATHER_URL, OCEAN, OCEAN_URL, RESETS, RESET_URL,
    gathering_snapshot, ocean_snapshot, reset_snapshot, stored_settings,
)
from app.fluxer_guild.models import WebFluxerGuildChannel, WebFluxerWebhookConfig
from app.lfg.lfg_delivery import read_webhook_secret
from app.questlog_web.models import WebSiteConfig

logger = logging.getLogger(__name__)
BODY_LIMIT = 8192
DISCORD_WEBHOOK = re.compile(r"https://(?:discord\.com|discordapp\.com)/api/(?:v[0-9]+/)?webhooks/[0-9]+/[A-Za-z0-9_-]+")
SNOWFLAKE = re.compile(r"[0-9]{1,20}")
MENTION = re.compile(r"@(?:everyone|here)\b|<@[!&]?[0-9]+>", re.I)
TIMER_URLS = {
    GATHERING: GATHER_URL,
    OCEAN: OCEAN_URL,
    RESETS: RESET_URL,
}


def _text(value, limit):
    return (isinstance(value, str) and 0 < len(value) <= limit
            and not MENTION.search(value)
            and not any(ord(char) < 32 and char not in "\n\t" for char in value))


def _valid_embed(event, embed):
    if not isinstance(embed, dict) or set(embed) != {"title", "url", "description", "color", "fields", "footer"}:
        return False
    if (embed["url"] != TIMER_URLS[event] or not _text(embed["title"], 256)
            or not _text(embed["description"], 1500)
            or type(embed["color"]) is not int or not 0 <= embed["color"] <= 0xFFFFFF):
        return False
    footer, fields = embed["footer"], embed["fields"]
    if not (isinstance(footer, dict) and set(footer) == {"text"} and _text(footer["text"], 256)
            and isinstance(fields, list) and 0 < len(fields) <= 6
            and all(isinstance(field, dict) and set(field) == {"name", "value", "inline"}
                    and _text(field["name"], 256) and _text(field["value"], 1024)
                    and type(field["inline"]) is bool for field in fields)):
        return False
    total = len(embed["title"]) + len(embed["description"]) + len(footer["text"])
    return total + sum(len(field["name"]) + len(field["value"]) for field in fields) <= 6000


def _claim(key, occurrence, now):
    # The unique key serializes the initial row creation. Subsequent attempts
    # lock that row only for the claim transaction, never during HTTP delivery.
    for attempt in range(2):
        try:
            with get_db_session() as db:
                row = db.query(WebSiteConfig).filter_by(key=key).with_for_update().first()
                if row:
                    saved = json.loads(row.value)
                    if saved["at"] > occurrence:
                        return "stale"
                    if saved["at"] == occurrence and saved["state"] != "retry":
                        return saved["state"]
                    if saved["at"] == occurrence and now < saved.get("after", 0):
                        return "rate_limited"
                else:
                    row = WebSiteConfig(key=key)
                    db.add(row)
                row.value = json.dumps({"at": occurrence, "state": "claimed"})
                row.updated_at = now
                db.flush()
            return "send"
        except IntegrityError:
            if attempt:
                raise


def _finish(key, occurrence, state, *, after=0):
    with get_db_session() as db:
        row = db.query(WebSiteConfig).filter_by(key=key).with_for_update().one()
        if json.loads(row.value)["at"] == occurrence:
            row.value = json.dumps({"at": occurrence, "state": state, "after": after})
            row.updated_at = int(time.time())


def _board_claim(key, fingerprint, now):
    """Serialize sends while preserving the last confirmed message ID."""
    for attempt in range(2):
        try:
            with get_db_session() as db:
                row = db.query(WebSiteConfig).filter_by(key=key).with_for_update().first()
                if row:
                    saved = json.loads(row.value)
                    if saved.get("creating"):
                        return "creation_unconfirmed", None
                    if max(saved.get("until", 0), saved.get("retry_at", 0)) > now:
                        return "in_progress", None
                    if saved.get("fingerprint") == fingerprint:
                        return "unchanged", None
                else:
                    row = WebSiteConfig(key=key)
                    db.add(row)
                    saved = {}
                message_id = saved.get("message")
                saved.update(at=now, until=now + 25, creating=not message_id)
                row.value = json.dumps(saved)
                row.updated_at = now
                db.flush()
            return "send", message_id
        except IntegrityError:
            if attempt:
                raise


def _board_finish(key, now, **values):
    with get_db_session() as db:
        row = db.query(WebSiteConfig).filter_by(key=key).with_for_update().one()
        saved = json.loads(row.value)
        if saved["at"] == now:
            saved.update(creating=False, until=0, **values)
            row.value = json.dumps(saved)
            row.updated_at = now


def _retry_after(result):
    try:
        return max(1, min(120, float(result.json().get("retry_after", 5))))
    except (AttributeError, TypeError, ValueError):
        return 5


def _board_error(result, key, now, message_id):
    if result.status_code == 429:
        _board_finish(key, now, retry_at=now + _retry_after(result))
        return JsonResponse({"error": "Provider rate limited the board"}, status=429)
    if result.status_code == 404 and message_id:
        try:
            missing = result.json().get("code") in (10008, "UNKNOWN_MESSAGE")
        except (ValueError, AttributeError):
            missing = False
        if missing:
            _board_finish(key, now, message=None, fingerprint=None, retry_at=0)
            return JsonResponse({"error": "Board message deleted"}, status=409)
    if 400 <= result.status_code < 500:
        _board_finish(key, now, retry_at=now + 120)
    return JsonResponse({"error": "Provider rejected board delivery"}, status=502)


def _update_board(key, destination, payload, now, event, *, fluxer_headers=None):
    platform = "Fluxer" if fluxer_headers else "Discord"
    fingerprint = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    claim, message_id = _board_claim(key, fingerprint, now)
    if claim == "creation_unconfirmed":
        return JsonResponse({"error": "Verify the initial board delivery in the configured channel"}, status=409)
    if claim != "send":
        return JsonResponse({"ok": True, "delivery": claim})
    try:
        kwargs = {"json": payload, "timeout": (3, 5), "allow_redirects": False}
        if fluxer_headers:
            kwargs["headers"] = fluxer_headers
        if message_id:
            edit_base = destination if fluxer_headers else f"{destination}/messages"
            result = requests.patch(f"{edit_base}/{message_id}", **kwargs)
        else:
            if not fluxer_headers:
                kwargs["params"] = {"wait": "true"}
            result = requests.post(destination, **kwargs)
        if not 200 <= result.status_code < 300:
            logger.warning("FFXIV %s board rejected event=%s status=%s", platform, event, result.status_code)
            return _board_error(result, key, now, message_id)
        if not message_id:
            message_id = result.json().get("id")
            if not isinstance(message_id, str) or not SNOWFLAKE.fullmatch(message_id):
                raise ValueError("Missing board message ID")
    except (requests.RequestException, ValueError, AttributeError) as error:
        logger.warning("FFXIV %s board delivery unconfirmed event=%s action=%s error=%s",
                       platform, event, "edit" if message_id else "create", type(error).__name__)
        return JsonResponse({"error": "Board delivery could not be confirmed"}, status=502)
    _board_finish(key, now, message=message_id, fingerprint=fingerprint, retry_at=0)
    return JsonResponse({"ok": True, "delivery": "updated"})


@csrf_exempt
@require_POST
def api_ffxiv_timer_discord_relay(request):
    secret = settings.FFXIV_TIMER_RELAY_SECRET
    provided = request.headers.get("X-FFXIV-Timer-Secret", "")
    other_credentials = (
        settings.BOT_INTERNAL_SECRET,
        settings.QUEST_CONTROL_FLUXER_SECRET,
        settings.QUEST_CONTROL_DISCORD_SECRET,
    )
    if (len(secret) < 32 or secret in other_credentials or len(provided) != len(secret)
            or not hmac.compare_digest(secret.encode(), provided.encode())):
        return JsonResponse({"error": "Unauthorized"}, status=401)
    if is_ratelimited(request=request, group="ffxiv.timer.discord.relay",
                      key=lambda *_: "fluxer", rate="360/m", increment=True):
        return JsonResponse({"error": "Rate limited"}, status=429)
    if request.content_type != "application/json":
        return JsonResponse({"error": "Expected JSON"}, status=415)
    raw = request.read(BODY_LIMIT + 1)
    if len(raw) > BODY_LIMIT:
        return JsonResponse({"error": "Request too large"}, status=413)
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return JsonResponse({"error": "Invalid JSON"}, status=400)
    if not isinstance(data, dict) or set(data) != {"event", "guild_id", "channel_id", "slot", "occurrence", "embed"}:
        return JsonResponse({"error": "Invalid timer request"}, status=400)
    event, guild, channel, slot, occurrence, embed = (data[name] for name in (
        "event", "guild_id", "channel_id", "slot", "occurrence", "embed",
    ))
    board = slot in ("board", "fluxer-board")
    fluxer = slot == "fluxer-board"
    webhook_only = slot == "board" and guild == channel == ""
    has_binding = all(isinstance(value, str) and SNOWFLAKE.fullmatch(value) for value in (guild, channel))
    if (not isinstance(event, str) or event not in TIMER_URLS
            or not (has_binding or webhook_only)
            or type(occurrence) is not int
            or (board and (event not in BOARD_EVENTS or embed is not None))
            or (not board and (event != OCEAN or slot != "ocean" or not _valid_embed(event, embed)))):
        return JsonResponse({"error": "Invalid timer request"}, status=400)

    with get_db_session() as db:
        # Each allowlisted event has one saved configuration. A Discord-only
        # request must match a configuration that has no Fluxer binding.
        cfg = db.query(WebFluxerWebhookConfig).filter_by(event_type=event, is_enabled=True).first()
        if (cfg is None or (cfg.guild_id or "") != guild or (cfg.channel_id or "") != channel
                or (not fluxer and not cfg.discord_webhook_url)):
            return JsonResponse({"error": "Timer destination not available"}, status=404)
        if has_binding and not db.query(WebFluxerGuildChannel).filter_by(
                guild_id=guild, channel_id=channel).first():
            return JsonResponse({"error": "Timer destination not available"}, status=404)
        now = int(time.time())
        options = stored_settings(event, cfg.message_template, cfg.embed_title, fluxer=fluxer)
        if board:
            if not -5 <= now - occurrence <= 90:
                return JsonResponse({"error": "Board request expired"}, status=409)
        elif (occurrence - 1593302400) % 7200 != 0 or not -900 <= now - occurrence < 0:
            return JsonResponse({"error": "Timer occurrence expired or invalid"}, status=409)
        # During a rolling update the older bot can still request an
        # individual Discord registration alert for this occurrence.
        if options["mode"] == "off" or (not board and options["mode"] != "digest"):
            return JsonResponse({"ok": True, "delivery": "disabled"})
        webhook = None if fluxer else read_webhook_secret(cfg.discord_webhook_url)

    fluxer_headers = None
    platform = "Fluxer" if fluxer else "Discord"
    if fluxer:
        base = settings.FLUXER_API_BASE.rstrip("/")
        version = str(settings.FLUXER_API_VERSION)
        token = settings.FLUXER_BOT_TOKEN
        if not token or not base.startswith("https://") or not version.isdecimal():
            logger.warning("FFXIV Fluxer timer destination unavailable event=%s guild=%s", event, guild)
            return JsonResponse({"error": "Timer destination not available"}, status=503)
        destination = f"{base}/v{version}/channels/{channel}/messages"
        fluxer_headers = {"Authorization": f"Bot {token}"}
    elif webhook and DISCORD_WEBHOOK.fullmatch(webhook):
        destination = webhook
    else:
        logger.warning("FFXIV Discord timer destination unavailable event=%s guild=%s", event, guild)
        return JsonResponse({"error": "Timer destination not available"}, status=503)

    if board:
        snapshot = {GATHERING: gathering_snapshot, RESETS: reset_snapshot, OCEAN: ocean_snapshot}[event](options, now)
        if snapshot is None:
            return JsonResponse({"ok": True, "delivery": "no_changes"})
        embed, occurrence = snapshot

    payload = {"embeds": [embed], "allowed_mentions": {"parse": []}}
    # Retain the old Discord registration-alert receipt if that mode is
    # selected, so a restart during registration cannot post it twice.
    scope = "ocean" if event == OCEAN and options["mode"] == "digest" else event
    digest = hashlib.sha256(f"{guild}:{channel}:{scope}:{destination}".encode()).hexdigest()
    if board and options["mode"] == "live":
        key = f"ffxiv_{platform.lower()}_board:{digest}"
        return _update_board(key, destination, payload, now, event, fluxer_headers=fluxer_headers)

    key = f"ffxiv_{platform.lower()}_relay:{digest}"
    claim = _claim(key, occurrence, now)
    if claim == "sent":
        return JsonResponse({"ok": True, "delivery": "already_sent"})
    if claim == "rate_limited":
        return JsonResponse({"error": "Rate limited"}, status=429)
    if claim != "send":
        return JsonResponse({"error": "Timer occurrence already claimed or expired"}, status=409)

    # A network timeout or an upstream 5xx can occur after Discord accepts the
    # post. Preserve the claim for this occurrence to avoid duplicate alerts.
    try:
        kwargs = {"headers": fluxer_headers} if fluxer else {}
        result = requests.post(destination, json=payload, timeout=(3, 5),
                               allow_redirects=False, **kwargs)
    except requests.RequestException as error:
        logger.warning("FFXIV %s timer delivery unconfirmed event=%s guild=%s error=%s",
                       platform, event, guild, type(error).__name__)
        return JsonResponse({"error": "Timer delivery could not be confirmed"}, status=502)
    if result.status_code == 429:
        _finish(key, occurrence, "retry", after=time.time() + _retry_after(result))
        return JsonResponse({"error": "Provider rate limited the alert"}, status=429)
    if not 200 <= result.status_code < 300:
        logger.warning("FFXIV %s timer rejected event=%s guild=%s status=%s", platform, event, guild, result.status_code)
        return JsonResponse({"error": "Provider rejected timer delivery"}, status=502)
    _finish(key, occurrence, "sent")
    logger.info("FFXIV %s timer delivered event=%s guild=%s occurrence=%s", platform, event, guild, occurrence)
    return JsonResponse({"ok": True, "delivery": "sent"})
