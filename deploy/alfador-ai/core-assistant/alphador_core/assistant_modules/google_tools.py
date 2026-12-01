"""Owner-scoped Calendar and YouTube tools. OAuth is injected by Core."""

import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from hashlib import sha256
from urllib.parse import quote
from uuid import uuid4
from zoneinfo import ZoneInfo

from aiohttp import ClientError, ClientTimeout

CALENDAR = "https://www.googleapis.com/calendar/v3"
YOUTUBE = "https://www.googleapis.com/youtube/v3"
ANALYTICS = "https://youtubeanalytics.googleapis.com/v2/reports"
VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
METRICS = ("views", "estimatedMinutesWatched", "averageViewDuration")


class ProviderUnavailable(RuntimeError):
    pass


class GoogleClient:
    def __init__(self, session, grant_for):
        self.session = session
        self.grant_for = grant_for

    async def json(self, subject, scope, method, url, *, expected=(200,), **kwargs):
        token = await self.grant_for(subject, scope)
        if not token:
            raise ProviderUnavailable("No current authorization for this Google capability")
        try:
            async with self.session.request(
                method, url, headers={"Authorization": "Bearer " + token},
                allow_redirects=False, timeout=ClientTimeout(total=10), **kwargs,
            ) as response:
                if response.status not in expected:
                    raise ProviderUnavailable(f"Google returned HTTP {response.status}")
                raw = bytearray()
                async for chunk in response.content.iter_chunked(8192):
                    raw.extend(chunk)
                    if len(raw) > 512 * 1024:
                        raise ProviderUnavailable("Google response was too large")
                value = json.loads(raw)
                if not isinstance(value, dict):
                    raise ProviderUnavailable("Google returned an invalid response")
                return response.status, value
        except (ClientError, TimeoutError, ValueError) as exc:
            raise ProviderUnavailable("Google connection failed") from exc


def validate_range(start, end, max_days):
    if start.utcoffset() is None or end.utcoffset() is None:
        raise ValueError("An explicit time zone is required")
    if not 0 < end.timestamp() - start.timestamp() <= max_days * 86400:
        raise ValueError("Invalid time range")


@dataclass(frozen=True)
class Appointment:
    subject: str
    calendar: str
    title: str
    start: str
    end: str
    time_zone: str
    event_id: str

    @property
    def digest(self):
        return sha256(json.dumps(self.__dict__, sort_keys=True).encode()).hexdigest()


class Calendar:
    def __init__(self, client, subject, calendars):
        self.client = client
        self.subject = subject
        self.calendars = frozenset(calendars)

    async def free_busy(self, calendars, start, end):
        validate_range(start, end, 31)
        ids = tuple(dict.fromkeys(calendars))
        if not ids or len(ids) > 10 or not self.calendars.issuperset(ids):
            raise ValueError("Select authorized calendars")
        _, payload = await self.client.json(self.subject, "calendar.events.freebusy", "POST",
                                            CALENDAR + "/freeBusy", json={
            "timeMin": start.isoformat(), "timeMax": end.isoformat(), "items": [{"id": item} for item in ids],
        })
        values = payload.get("calendars", {})
        result = {}
        for item in ids:
            state = values.get(item, {})
            busy = state.get("busy")
            result[item] = {"state": "known", "busy": busy} if (
                isinstance(busy, list) and not state.get("errors")
            ) else {"state": "unavailable"}
        return result

    def draft(self, calendar, title, start: datetime, end: datetime, time_zone):
        validate_range(start, end, 7)
        if calendar not in self.calendars or not 0 < len(title.strip()) <= 200:
            raise ValueError("Select an authorized calendar and a short title")
        zone = ZoneInfo(time_zone)
        return Appointment(self.subject, calendar, title.strip(), start.astimezone(zone).isoformat(),
                           end.astimezone(zone).isoformat(), time_zone, uuid4().hex)

    async def create_confirmed(self, appointment, confirm):
        """Invoke only from a trusted UI confirmation handler, never as a model tool."""
        if (appointment.subject != self.subject or appointment.calendar not in self.calendars
                or not await confirm(self.subject, appointment.digest)):
            raise PermissionError("Appointment confirmation required")
        route = CALENDAR + "/calendars/" + quote(appointment.calendar, safe="") + "/events"
        body = {
            "id": appointment.event_id, "summary": appointment.title,
            "start": {"dateTime": appointment.start, "timeZone": appointment.time_zone},
            "end": {"dateTime": appointment.end, "timeZone": appointment.time_zone},
            "extendedProperties": {"private": {"alfadorDraft": appointment.digest}},
        }
        status, value = await self.client.json(
            self.subject, "calendar.events", "POST", route, expected=(200, 201, 409), json=body,
        )
        if status == 409:
            _, value = await self.client.json(
                self.subject, "calendar.events", "GET", route + "/" + appointment.event_id,
            )
        if (value.get("id") != appointment.event_id
                or value.get("extendedProperties", {}).get("private", {}).get("alfadorDraft") != appointment.digest
                or value.get("status") == "cancelled"):
            raise ProviderUnavailable("Calendar did not verify the exact appointment")
        return {"id": appointment.event_id, "calendar": appointment.calendar, "title": appointment.title,
                "start": appointment.start, "end": appointment.end, "time_zone": appointment.time_zone}


class YouTube:
    def __init__(self, client, subject):
        self.client = client
        self.subject = subject

    async def recent_uploads(self, limit=5):
        if type(limit) is not int or not 1 <= limit <= 10:
            raise ValueError("Choose between one and ten uploads")
        _, channels = await self.client.json(
            self.subject, "youtube.readonly", "GET", YOUTUBE + "/channels",
            params={"mine": "true", "part": "contentDetails", "maxResults": 2},
        )
        items = channels.get("items", [])
        if len(items) != 1:
            raise ProviderUnavailable("Connect exactly one YouTube channel")
        playlist = items[0].get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads")
        if not isinstance(playlist, str) or not playlist:
            raise ProviderUnavailable("No uploads playlist was verified")
        _, uploads = await self.client.json(
            self.subject, "youtube.readonly", "GET", YOUTUBE + "/playlistItems",
            params={"playlistId": playlist, "part": "contentDetails,snippet", "maxResults": limit},
        )
        result = []
        for upload in uploads.get("items", []):
            info = upload.get("contentDetails", {})
            video, published = info.get("videoId"), info.get("videoPublishedAt")
            if isinstance(video, str) and VIDEO_ID.fullmatch(video) and isinstance(published, str):
                result.append({"video": video, "published_at": published,
                               "title": upload.get("snippet", {}).get("title", "")})
        return result

    async def window(self, video, start: date, end: date):
        """Query one video over explicit inclusive YouTube reporting dates."""
        if not VIDEO_ID.fullmatch(video) or not 0 <= (end - start).days <= 30:
            raise ValueError("Invalid video or reporting window")
        _, data = await self.client.json(
            self.subject, "yt-analytics.readonly", "GET", ANALYTICS,
            params={"ids": "channel==MINE", "filters": "video==" + video, "dimensions": "day",
                    "metrics": ",".join(METRICS), "sort": "day",
                    "startDate": start.isoformat(), "endDate": end.isoformat()},
        )
        columns = [item.get("name") for item in data.get("columnHeaders", [])]
        rows = data.get("rows", [])
        if columns != ["day", *METRICS] or any(len(row) != len(columns) for row in rows):
            raise ProviderUnavailable("Unexpected YouTube reporting schema")
        return {"video": video, "requested_start": start.isoformat(), "requested_end": end.isoformat(),
                "last_reported_day": rows[-1][0] if rows else None,
                "daily": [dict(zip(columns, row)) for row in rows]}

    async def compare_uploads(self, limit=3, days=7):
        if type(days) is not int or not 1 <= days <= 30:
            raise ValueError("Choose one to thirty complete reporting days")
        result = []
        reporting_zone = ZoneInfo("America/Los_Angeles")
        for upload in await self.recent_uploads(limit):
            published = datetime.fromisoformat(upload["published_at"].replace("Z", "+00:00"))
            if published.utcoffset() is None:
                raise ProviderUnavailable("Unverified upload timestamp")
            first = published.astimezone(reporting_zone).date() + timedelta(days=1)
            end = first + timedelta(days=days - 1)
            report = await self.window(upload["video"], first, end)
            # A missing reporting day is unknown. Never fill missing data with zero.
            report["complete"] = [row["day"] for row in report["daily"]] == [
                (first + timedelta(days=offset)).isoformat() for offset in range(days)
            ]
            result.append({**upload, **report})
        return {"basis": "first_full_pacific_reporting_days", "days": days, "uploads": result}
