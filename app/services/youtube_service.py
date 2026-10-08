"""
YouTube API Service

Handles YouTube Data API v3 operations:
- OAuth2 authentication flow
- Channel information retrieval
- Live stream status checking
- Video/VOD fetching
- Token refresh handling
"""

import requests
import json
import time
from typing import Optional, Dict, Any, List
from defusedxml import ElementTree
from django.conf import settings
from urllib.parse import urlencode
import logging

from app.security_logging import safe_exception_summary
from app.utils.secure_http import google_api_headers

logger = logging.getLogger(__name__)


class YouTubeAPIError(Exception):
    """Custom exception for YouTube API errors."""

    def __init__(self, message: str, *, reason: str = "", details: str = "",
                 provider_reason: str = "", retry_after: int = 0):
        super().__init__(message)
        self.reason = reason
        self.details = str(details or "")[:500]
        self.provider_reason = str(provider_reason or "")[:120]
        self.retry_after = max(0, int(retry_after or 0))


def classify_youtube_api_failure(provider_reason: str = "", details: str = "") -> str:
    """Turn provider errors into retry policies without guessing daily quota."""
    raw_reason = str(provider_reason or "").strip()
    reason = raw_reason.lower().replace("-", "_")
    message = str(details or "").lower()
    combined = f"{reason} {message}"

    if "live_chat_ended" in combined or "livechatended" in combined:
        return "live_chat_ended"
    if reason in {"quotaexceeded", "dailylimitexceeded", "daily_limit_exceeded"}:
        return "daily_quota_exhausted"
    if any(marker in combined for marker in (
        "per day", "daily quota", "daily limit", "exceeded your quota",
        "quota metric 'read requests' and limit 'read requests per day'",
    )):
        return "daily_quota_exhausted"
    if reason in {
        "ratelimitexceeded", "userratelimitexceeded", "rate_limit_exceeded",
        "user_rate_limit_exceeded",
    } or any(marker in combined for marker in (
        "rate limit", "too many requests", "per minute", "concurrent",
    )):
        return "rate_limited"
    if reason == "resource_exhausted":
        return "resource_exhausted"
    return reason or "youtube_api_error"


def _http_api_error(response, message: str) -> YouTubeAPIError:
    """Preserve Google's machine-readable reason and safe retry information."""
    provider_reason = ""
    details = ""
    try:
        error = (response.json().get("error") or {})
        details = str(error.get("message") or "")
        errors = error.get("errors") or []
        if errors:
            provider_reason = str((errors[0] or {}).get("reason") or "")
    except (AttributeError, TypeError, ValueError):
        pass
    if not details:
        details = f"HTTP {getattr(response, 'status_code', 'error')}"
    try:
        retry_after = int(response.headers.get("Retry-After") or 0)
    except (AttributeError, TypeError, ValueError):
        retry_after = 0
    return YouTubeAPIError(
        message,
        reason=classify_youtube_api_failure(provider_reason, details),
        details=details,
        provider_reason=provider_reason,
        retry_after=retry_after,
    )


class YouTubeService:
    """Service class for interacting with YouTube Data API v3."""

    # API Endpoints
    OAUTH_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
    OAUTH_TOKEN_URL = "https://oauth2.googleapis.com/token"
    API_BASE_URL = "https://www.googleapis.com/youtube/v3"

    def __init__(self):
        """Initialize YouTube service with credentials from settings."""
        self.client_id = settings.YOUTUBE_CLIENT_ID
        self.client_secret = settings.YOUTUBE_CLIENT_SECRET
        self.api_key = settings.YOUTUBE_API_KEY
        self.redirect_uri = settings.YOUTUBE_REDIRECT_URI
        self.scopes = settings.YOUTUBE_OAUTH_SCOPES
        self._active_live_chat_stream = None

        if not all([self.client_id, self.client_secret, self.api_key]):
            logger.warning("YouTube API credentials not fully configured in settings")

    # =========================================================================
    # OAuth2 Flow
    # =========================================================================

    def get_authorization_url(self, state: str) -> str:
        """
        Generate OAuth2 authorization URL for user to grant access.

        Args:
            state: Random state string for CSRF protection

        Returns:
            Authorization URL to redirect user to
        """
        params = {
            'client_id': self.client_id,
            'redirect_uri': self.redirect_uri,
            'response_type': 'code',
            'scope': ' '.join(self.scopes),
            'access_type': 'offline',  # Get refresh token
            'prompt': 'consent',  # Force consent screen to get refresh token
            'state': state,
        }

        return f"{self.OAUTH_AUTH_URL}?{urlencode(params)}"

    def exchange_code_for_tokens(self, code: str) -> Dict[str, Any]:
        """
        Exchange authorization code for access and refresh tokens.

        Args:
            code: Authorization code from OAuth callback

        Returns:
            Dict containing:
                - access_token: OAuth2 access token
                - refresh_token: OAuth2 refresh token
                - expires_in: Token expiration time in seconds
                - token_type: Token type (usually "Bearer")

        Raises:
            YouTubeAPIError: If token exchange fails
        """
        try:
            response = requests.post(self.OAUTH_TOKEN_URL, data={
                'code': code,
                'client_id': self.client_id,
                'client_secret': self.client_secret,
                'redirect_uri': self.redirect_uri,
                'grant_type': 'authorization_code',
            }, timeout=10)

            response.raise_for_status()
            return response.json()

        except requests.RequestException as e:
            logger.error("YouTube token exchange failed: %s", safe_exception_summary(e))
            raise YouTubeAPIError("Failed to exchange code for tokens") from e

    def refresh_access_token(self, refresh_token: str) -> Dict[str, Any]:
        """
        Refresh an expired access token using refresh token.

        Args:
            refresh_token: OAuth2 refresh token

        Returns:
            Dict containing:
                - access_token: New access token
                - expires_in: Token expiration time in seconds
                - token_type: Token type

        Raises:
            YouTubeAPIError: If token refresh fails
        """
        try:
            response = requests.post(self.OAUTH_TOKEN_URL, data={
                'client_id': self.client_id,
                'client_secret': self.client_secret,
                'refresh_token': refresh_token,
                'grant_type': 'refresh_token',
            }, timeout=10)

            response.raise_for_status()
            return response.json()

        except requests.RequestException as e:
            logger.error("YouTube token refresh failed: %s", safe_exception_summary(e))
            raise YouTubeAPIError("Failed to refresh access token") from e

    # =========================================================================
    # Channel Information
    # =========================================================================

    def get_channel_info(self, access_token: str) -> Dict[str, Any]:
        """
        Get authenticated user's channel information.

        Args:
            access_token: OAuth2 access token

        Returns:
            Dict containing channel info:
                - id: Channel ID
                - title: Channel name
                - description: Channel description
                - thumbnail_url: Channel thumbnail URL
                - subscriber_count: Number of subscribers
                - video_count: Number of videos
                - view_count: Total views
                - custom_url: Custom channel URL (if set)

        Raises:
            YouTubeAPIError: If API request fails
        """
        try:
            response = requests.get(
                f"{self.API_BASE_URL}/channels",
                headers={'Authorization': f'Bearer {access_token}'},
                params={
                    'part': 'snippet,statistics',
                    'mine': 'true',
                },
                timeout=10,
            )

            response.raise_for_status()
            data = response.json()

            if not data.get('items'):
                raise YouTubeAPIError("No channel found for this account")

            channel = data['items'][0]
            snippet = channel.get('snippet', {})
            statistics = channel.get('statistics', {})

            return {
                'id': channel.get('id'),
                'title': snippet.get('title'),
                'description': snippet.get('description'),
                'thumbnail_url': snippet.get('thumbnails', {}).get('high', {}).get('url'),
                'custom_url': snippet.get('customUrl'),
                'subscriber_count': int(statistics.get('subscriberCount', 0)),
                'video_count': int(statistics.get('videoCount', 0)),
                'view_count': int(statistics.get('viewCount', 0)),
            }

        except requests.RequestException as e:
            resp_body = getattr(e, 'response', None)
            if resp_body is not None:
                logger.error("YouTube channel info request failed: %s (status=%s, body=%s)",
                             e, resp_body.status_code, resp_body.text[:500])
            else:
                logger.error(f"YouTube channel info request failed: {e}")
            raise _http_api_error(resp_body, "Failed to get YouTube channel info") from e

    # =========================================================================
    # Live Stream Status
    # =========================================================================

    def get_active_live_chat(self, access_token: str) -> Optional[Dict[str, Any]]:
        """Return the authenticated channel's active broadcast and chat IDs."""
        try:
            response = requests.get(
                f"{self.API_BASE_URL}/liveBroadcasts",
                headers={'Authorization': f'Bearer {access_token}'},
                params={
                    'part': 'id,snippet,status',
                    'mine': 'true',
                    'broadcastType': 'all',
                    'maxResults': 50,
                },
                timeout=15,
            )
            if not response.ok:
                raise _http_api_error(
                    response, "Failed to discover active YouTube live chat"
                )
            for broadcast in response.json().get('items', []):
                snippet = broadcast.get('snippet') or {}
                status = broadcast.get('status') or {}
                if status.get('lifeCycleStatus') not in ('live', 'liveStarting', 'testing'):
                    continue
                live_chat_id = snippet.get('liveChatId')
                if live_chat_id:
                    return {
                        'broadcast_id': str(broadcast.get('id') or ''),
                        'live_chat_id': str(live_chat_id),
                        'title': str(snippet.get('title') or ''),
                    }
            return None
        except YouTubeAPIError:
            raise
        except requests.RequestException as exc:
            logger.error("YouTube live chat discovery failed: %s", safe_exception_summary(exc))
            raise YouTubeAPIError(
                "Failed to discover active YouTube live chat",
                reason="transport_error",
                details=safe_exception_summary(exc),
            ) from exc

    def list_live_chat_messages(self, access_token: str, live_chat_id: str,
                                page_token: Optional[str] = None) -> Dict[str, Any]:
        """Read one incremental page of authoritative YouTube live chat."""
        params = {
            'liveChatId': live_chat_id,
            'part': 'id,snippet,authorDetails',
            'maxResults': 200,
        }
        if page_token:
            params['pageToken'] = page_token
        try:
            response = requests.get(
                f"{self.API_BASE_URL}/liveChat/messages",
                headers={'Authorization': f'Bearer {access_token}'},
                params=params,
                timeout=20,
            )
            if not response.ok:
                raise _http_api_error(response, "Failed to read YouTube live chat")
            payload = response.json()
            return {
                'items': payload.get('items') or [],
                'next_page_token': payload.get('nextPageToken') or page_token,
                'polling_interval_ms': max(1000, int(payload.get('pollingIntervalMillis') or 5000)),
                'offline_at': payload.get('offlineAt'),
            }
        except YouTubeAPIError:
            raise
        except requests.RequestException as exc:
            logger.error("YouTube live chat read failed: %s", safe_exception_summary(exc))
            raise YouTubeAPIError(
                "Failed to read YouTube live chat",
                reason="transport_error",
                details=safe_exception_summary(exc),
            ) from exc

    def stream_live_chat_messages(self, access_token: str, live_chat_id: str,
                                  page_token: Optional[str] = None,
                                  timeout: int = 3300):
        """Push live-chat pages over Google's quota-efficient gRPC stream."""
        try:
            from app.questlog_web.youtube_live_chat_stream import (
                live_chat_stream,
                message_to_item,
            )
        except ImportError as exc:
            raise YouTubeAPIError(
                "YouTube live chat streaming dependencies are unavailable",
                reason="stream_dependencies_unavailable",
            ) from exc

        try:
            with live_chat_stream(
                access_token,
                live_chat_id,
                page_token=page_token,
                timeout=timeout,
            ) as responses:
                self._active_live_chat_stream = responses
                try:
                    for response in responses:
                        yield {
                            "items": [message_to_item(item) for item in response.items],
                            "next_page_token": response.next_page_token or page_token,
                            "offline_at": response.offline_at or None,
                        }
                finally:
                    self._active_live_chat_stream = None
        except YouTubeAPIError:
            raise
        except Exception as exc:
            code = getattr(exc, "code", lambda: None)()
            details = getattr(exc, "details", lambda: "")()
            code_name = getattr(code, "name", str(code or "")).lower()
            reason = classify_youtube_api_failure(code_name, details)
            logger.error(
                "YouTube live chat stream failed: %s",
                safe_exception_summary(exc),
            )
            raise YouTubeAPIError(
                "Failed to stream YouTube live chat",
                reason=reason,
                details=details,
                provider_reason=code_name,
            ) from exc

    def stop_live_chat_stream(self):
        """Cancel the active stream so the worker can stop promptly."""
        if self._active_live_chat_stream is not None:
            self._active_live_chat_stream.cancel()

    def get_live_broadcasts(
        self,
        access_token: str,
        channel_id: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        """
        Check if channel is currently live streaming.

        Args:
            access_token: OAuth2 access token

        Returns:
            Dict with live stream info if live, None if not live:
                - title: Stream title
                - description: Stream description
                - thumbnail_url: Stream thumbnail
                - viewer_count: Current viewers
                - started_at: Stream start timestamp
                - game_name: Category/game (if available)

        Raises:
            YouTubeAPIError: If API request fails
        """
        try:
            response = requests.get(
                f"{self.API_BASE_URL}/liveBroadcasts",
                headers={'Authorization': f'Bearer {access_token}'},
                params={
                    'part': 'snippet,status,contentDetails',
                    'mine': 'true',
                    'maxResults': 5,
                },
                timeout=10,
            )

            response.raise_for_status()
            data = response.json()

            items = data.get('items', [])
            if not items:
                return None  # Not currently live

            broadcast = None
            for item in items:
                status = item.get('status', {})
                if status.get('lifeCycleStatus') in ('live', 'liveStarting'):
                    broadcast = item
                    break

            if not broadcast:
                return None

            snippet = broadcast.get('snippet', {})

            # Try to get game/category from snippet
            game_name = None
            if snippet.get('categoryId'):
                game_name = self._get_category_name(snippet['categoryId'])

            return {
                'title': snippet.get('title'),
                'description': snippet.get('description'),
                'thumbnail_url': snippet.get('thumbnails', {}).get('high', {}).get('url'),
                'viewer_count': 0,
                'started_at': snippet.get('actualStartTime'),  # ISO 8601 format
                'game_name': game_name,
            }

        except requests.RequestException as e:
            response = getattr(e, 'response', None)
            if response is not None:
                logger.error(
                    "YouTube live broadcast check failed: %s (status=%s, body=%s)",
                    e,
                    response.status_code,
                    response.text[:500],
                )
            else:
                logger.error(f"YouTube live broadcast check failed: {e}")

            if channel_id and self.api_key:
                try:
                    return self._get_live_broadcasts_by_channel_id(channel_id)
                except YouTubeAPIError:
                    raise
            raise YouTubeAPIError(f"Failed to check live status: {e}")

    def _get_live_broadcasts_by_channel_id(self, channel_id: str) -> Optional[Dict[str, Any]]:
        """
        Fallback live check using channel ID and API key.

        Uses search.list + videos.list to determine if a public live stream is active.
        """
        try:
            search_resp = requests.get(
                f"{self.API_BASE_URL}/search",
                headers=google_api_headers(self.api_key),
                params={
                    'part': 'snippet',
                    'channelId': channel_id,
                    'eventType': 'live',
                    'type': 'video',
                    'maxResults': 1,
                },
                timeout=10,
            )
            search_resp.raise_for_status()
            search_data = search_resp.json()

            if not search_data.get('items'):
                return None

            video_id = search_data['items'][0].get('id', {}).get('videoId')
            if not video_id:
                return None

            video_resp = requests.get(
                f"{self.API_BASE_URL}/videos",
                headers=google_api_headers(self.api_key),
                params={
                    'part': 'snippet,liveStreamingDetails,statistics',
                    'id': video_id,
                },
                timeout=10,
            )
            video_resp.raise_for_status()
            video_data = video_resp.json()
            if not video_data.get('items'):
                return None

            video = video_data['items'][0]
            snippet = video.get('snippet', {})
            live_details = video.get('liveStreamingDetails', {})
            statistics = video.get('statistics', {})

            game_name = None
            if snippet.get('categoryId'):
                game_name = self._get_category_name(snippet['categoryId'])

            viewer_count = live_details.get('concurrentViewers')
            if viewer_count is None:
                viewer_count = statistics.get('viewCount', 0)

            return {
                'title': snippet.get('title'),
                'description': snippet.get('description'),
                'thumbnail_url': snippet.get('thumbnails', {}).get('high', {}).get('url'),
                'viewer_count': int(viewer_count or 0),
                'started_at': live_details.get('actualStartTime'),
                'game_name': game_name,
            }

        except requests.RequestException as e:
            response = getattr(e, 'response', None)
            if response is not None:
                logger.error(
                    "YouTube live fallback check failed: %s (status=%s, body=%s)",
                    e,
                    response.status_code,
                    response.text[:500],
                )
            raise YouTubeAPIError(f"Failed to check live status (fallback): {e}")

    def _get_category_name(self, category_id: str) -> Optional[str]:
        """
        Get category name from category ID.

        Args:
            category_id: YouTube video category ID

        Returns:
            Category name or None if not found
        """
        try:
            response = requests.get(
                f"{self.API_BASE_URL}/videoCategories",
                headers=google_api_headers(self.api_key),
                params={
                    'part': 'snippet',
                    'id': category_id,
                },
                timeout=10,
            )

            response.raise_for_status()
            data = response.json()

            if data.get('items'):
                return data['items'][0]['snippet']['title']

            return None

        except requests.RequestException:
            return None

    # =========================================================================
    # Videos & VODs
    # =========================================================================

    def get_recent_videos_rss(
        self, channel_id: str, max_results: int = 15
    ) -> List[Dict[str, Any]]:
        """Return recent public uploads without consuming YouTube API quota."""
        if not channel_id:
            raise YouTubeAPIError("A connected YouTube channel is required")
        try:
            response = requests.get(
                "https://www.youtube.com/feeds/videos.xml",
                params={"channel_id": channel_id},
                headers={"User-Agent": "QuestLog CreatorOS/1.0"},
                timeout=10,
            )
            response.raise_for_status()
            namespaces = {
                "atom": "http://www.w3.org/2005/Atom",
                "yt": "http://www.youtube.com/xml/schemas/2015",
                "media": "http://search.yahoo.com/mrss/",
            }
            root = ElementTree.fromstring(response.content)
            videos = []
            for entry in root.findall("atom:entry", namespaces)[:max(1, min(max_results, 15))]:
                video_id = entry.findtext("yt:videoId", namespaces=namespaces)
                if not video_id:
                    continue
                group = entry.find("media:group", namespaces)
                thumbnail = group.find("media:thumbnail", namespaces) if group is not None else None
                community = group.find("media:community", namespaces) if group is not None else None
                statistics = community.find("media:statistics", namespaces) if community is not None else None
                description = group.findtext("media:description", namespaces=namespaces) if group is not None else ""
                videos.append({
                    "id": video_id,
                    "title": entry.findtext("atom:title", namespaces=namespaces) or "YouTube video",
                    "description": description or "",
                    "thumbnail_url": thumbnail.get("url") if thumbnail is not None else f"https://img.youtube.com/vi/{video_id}/hqdefault.jpg",
                    "published_at": entry.findtext("atom:published", namespaces=namespaces),
                    "duration": 0,
                    "view_count": int(statistics.get("views") or 0) if statistics is not None else 0,
                    "like_count": 0,
                    "comment_count": 0,
                    "content_kind": "video",
                    "classification": "youtube_rss_quota_fallback",
                    "aspect_ratio": None,
                    "actual_start_time": None,
                    "actual_end_time": None,
                    "privacy_status": "public",
                })
            return videos
        except (requests.RequestException, ElementTree.ParseError, TypeError, ValueError) as exc:
            logger.error("YouTube RSS fallback failed: %s", safe_exception_summary(exc))
            raise YouTubeAPIError("Failed to read the YouTube public upload feed") from exc

    def get_recent_videos(
        self,
        access_token: str,
        max_results: int = 10,
        include_live: bool = False,
        channel_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """
        Get recent videos/VODs from channel.

        Args:
            access_token: OAuth2 access token
            max_results: Maximum number of videos to return
            include_live: Whether to include live streams
            channel_id: Known canonical channel ID. Supplying it avoids a
                redundant authenticated ``channels.list(mine=true)`` request.

        Returns:
            List of video dicts containing:
                - id: Video ID
                - title: Video title
                - description: Video description
                - thumbnail_url: Video thumbnail
                - published_at: Upload timestamp
                - duration: Video duration in seconds
                - view_count: View count
                - like_count: Like count
                - comment_count: Comment count

        Raises:
            YouTubeAPIError: If API request fails
        """
        try:
            # Connected profiles already store their canonical channel ID. Use
            # it when available instead of repeating channels.list(mine=true),
            # which can be rejected for some delegated/brand-account tokens.
            if not channel_id:
                channel_info = self.get_channel_info(access_token)
                channel_id = channel_info['id']

            # Get uploads playlist ID (channel uploads)
            response = requests.get(
                f"{self.API_BASE_URL}/channels",
                headers={'Authorization': f'Bearer {access_token}'},
                params={
                    'part': 'contentDetails',
                    'id': channel_id,
                },
                timeout=10,
            )

            response.raise_for_status()
            data = response.json()

            uploads_playlist_id = data['items'][0]['contentDetails']['relatedPlaylists']['uploads']

            # Get videos from uploads playlist
            playlist_response = requests.get(
                f"{self.API_BASE_URL}/playlistItems",
                headers={'Authorization': f'Bearer {access_token}'},
                params={
                    'part': 'snippet,contentDetails',
                    'playlistId': uploads_playlist_id,
                    'maxResults': max_results,
                },
                timeout=10,
            )

            playlist_response.raise_for_status()
            playlist_data = playlist_response.json()

            if not playlist_data.get('items'):
                return []

            # Get video IDs
            video_ids = [
                item['contentDetails']['videoId']
                for item in playlist_data['items']
            ]

            # Get detailed video info
            videos_response = requests.get(
                f"{self.API_BASE_URL}/videos",
                headers={'Authorization': f'Bearer {access_token}'},
                params={
                    'part': 'snippet,contentDetails,statistics,liveStreamingDetails,fileDetails,status',
                    'id': ','.join(video_ids),
                },
                timeout=10,
            )

            videos_response.raise_for_status()
            videos_data = videos_response.json()

            videos = []
            for video in videos_data.get('items', []):
                snippet = video.get('snippet', {})
                statistics = video.get('statistics', {})
                content_details = video.get('contentDetails', {})
                live_details = video.get('liveStreamingDetails', {})
                file_details = video.get('fileDetails', {})
                video_streams = file_details.get('videoStreams') or []
                aspect_ratio = video_streams[0].get('aspectRatio') if video_streams else None
                duration = self._parse_duration(content_details.get('duration'))
                published_at = snippet.get('publishedAt')

                if live_details.get('actualStartTime') or snippet.get('liveBroadcastContent') in ('live', 'upcoming'):
                    content_kind = 'live'
                    classification = 'youtube_live_details'
                elif (
                    duration and duration <= 180 and aspect_ratio is not None
                    and float(aspect_ratio) <= 1.0 and published_at
                    and published_at >= '2024-10-15T00:00:00Z'
                ):
                    content_kind = 'short'
                    classification = 'youtube_duration_date_aspect_ratio'
                elif duration and duration <= 180:
                    content_kind = 'short_candidate'
                    classification = 'duration_only_needs_aspect_ratio'
                else:
                    content_kind = 'video'
                    classification = 'standard_video'

                # Skip live streams if not wanted
                if not include_live and snippet.get('liveBroadcastContent') == 'live':
                    continue

                videos.append({
                    'id': video.get('id'),
                    'title': snippet.get('title'),
                    'description': snippet.get('description'),
                    'thumbnail_url': snippet.get('thumbnails', {}).get('high', {}).get('url'),
                    'published_at': published_at,
                    'duration': duration,
                    'view_count': int(statistics.get('viewCount', 0)),
                    'like_count': int(statistics.get('likeCount', 0)),
                    'comment_count': int(statistics.get('commentCount', 0)),
                    'content_kind': content_kind,
                    'classification': classification,
                    'aspect_ratio': float(aspect_ratio) if aspect_ratio is not None else None,
                    'actual_start_time': live_details.get('actualStartTime'),
                    'actual_end_time': live_details.get('actualEndTime'),
                    'privacy_status': video.get('status', {}).get('privacyStatus'),
                })

            return videos

        except requests.RequestException as e:
            logger.error(f"YouTube videos request failed: {e}")
            raise _http_api_error(
                getattr(e, 'response', None), "Failed to get recent YouTube videos"
            ) from e

    def _parse_duration(self, duration_str: str) -> int:
        """
        Parse ISO 8601 duration string to seconds.

        Args:
            duration_str: Duration in ISO 8601 format (e.g., "PT1H2M10S")

        Returns:
            Duration in seconds
        """
        if not duration_str:
            return 0

        import re

        # Parse PT1H2M10S format
        pattern = r'PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?'
        match = re.match(pattern, duration_str)

        if not match:
            return 0

        hours = int(match.group(1) or 0)
        minutes = int(match.group(2) or 0)
        seconds = int(match.group(3) or 0)

        return hours * 3600 + minutes * 60 + seconds
