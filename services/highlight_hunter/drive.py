from __future__ import annotations

import json
import mimetypes
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


API = "https://www.googleapis.com/drive/v3"
UPLOAD = "https://www.googleapis.com/upload/drive/v3"


class DriveClient:
    def __init__(self, access_token, timeout=30):
        if not access_token:
            raise RuntimeError("Google Drive access token is not configured.")
        self.token = access_token
        self.timeout = timeout

    @classmethod
    def from_config(cls, config):
        token = config.drive_access_token
        if not token and all((config.drive_client_id, config.drive_client_secret,
                              config.drive_refresh_token)):
            body = urllib.parse.urlencode({
                "client_id": config.drive_client_id,
                "client_secret": config.drive_client_secret,
                "refresh_token": config.drive_refresh_token,
                "grant_type": "refresh_token",
            }).encode("utf-8")
            request = urllib.request.Request(
                "https://oauth2.googleapis.com/token", data=body, method="POST",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            try:
                with urllib.request.urlopen(request, timeout=30) as response:
                    token = json.loads(response.read(1024 * 1024))["access_token"]
            except (urllib.error.URLError, KeyError, json.JSONDecodeError) as exc:
                raise RuntimeError("Unable to refresh the Google Drive access token.") from exc
        return cls(token)

    def _request(self, method, url, body=None, headers=None, max_bytes=2 * 1024 * 1024):
        values = {"Authorization": f"Bearer {self.token}", **(headers or {})}
        request = urllib.request.Request(url, data=body, method=method, headers=values)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                data = response.read(max_bytes)
                return response.status, dict(response.headers), data
        except urllib.error.HTTPError as exc:
            detail = exc.read(4096).decode("utf-8", "replace")
            raise RuntimeError(f"Google Drive returned HTTP {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Google Drive request failed: {exc.reason}") from exc

    def ensure_folder(self, name, parent_id=None):
        escaped = str(name).replace("'", "\\'")
        query = f"name='{escaped}' and mimeType='application/vnd.google-apps.folder' and trashed=false"
        if parent_id:
            query += f" and '{parent_id}' in parents"
        url = API + "/files?" + urllib.parse.urlencode({"q": query, "fields": "files(id,name)"})
        _, _, body = self._request("GET", url)
        files = json.loads(body or b"{}").get("files", [])
        if files:
            return files[0]["id"]
        metadata = {"name": name, "mimeType": "application/vnd.google-apps.folder"}
        if parent_id:
            metadata["parents"] = [parent_id]
        url = API + "/files?fields=id"
        _, _, body = self._request("POST", url, json.dumps(metadata).encode(),
                                   {"Content-Type": "application/json"})
        return json.loads(body)["id"]

    def begin_upload(self, path, parent_id, candidate_id, session_id):
        path = Path(path)
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        metadata = {
            "name": path.name, "parents": [parent_id],
            "appProperties": {"questlogClipId": candidate_id, "questlogSessionId": session_id},
        }
        url = UPLOAD + "/files?" + urllib.parse.urlencode({
            "uploadType": "resumable", "fields": "id,name,size,md5Checksum",
        })
        _, headers, _ = self._request("POST", url, json.dumps(metadata).encode(), {
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Type": mime,
            "X-Upload-Content-Length": str(path.stat().st_size),
        })
        location = headers.get("Location") or headers.get("location")
        if not location or not location.startswith("https://www.googleapis.com/"):
            raise RuntimeError("Drive did not return a valid resumable session URL.")
        return location

    def upload(self, session_uri, path, offset=0, chunk_size=8 * 1024 * 1024, progress=None):
        parsed = urllib.parse.urlsplit(str(session_uri or ""))
        if (parsed.scheme != "https" or parsed.hostname != "www.googleapis.com"
                or parsed.username or parsed.password):
            raise RuntimeError("Refusing an invalid Drive resumable session URL.")
        path = Path(path)
        total = path.stat().st_size
        if offset:
            status_request = urllib.request.Request(session_uri, data=b"", method="PUT", headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Length": "0", "Content-Range": f"bytes */{total}",
            })
            try:
                with urllib.request.urlopen(status_request, timeout=self.timeout) as response:
                    if response.status in {200, 201}:
                        return json.loads(response.read(2 * 1024 * 1024) or b"{}")
            except urllib.error.HTTPError as exc:
                if exc.code != 308:
                    detail = exc.read(4096).decode("utf-8", "replace")
                    raise RuntimeError(f"Drive upload status failed with HTTP {exc.code}: {detail}") from exc
                range_value = exc.headers.get("Range", "")
                offset = (
                    int(range_value.split("-")[-1]) + 1
                    if range_value.startswith("bytes=0-") else 0
                )
                if progress:
                    progress(offset, total)
        with path.open("rb") as handle:
            handle.seek(offset)
            while offset < total:
                chunk = handle.read(min(chunk_size, total - offset))
                end = offset + len(chunk) - 1
                request = urllib.request.Request(session_uri, data=chunk, method="PUT", headers={
                    "Authorization": f"Bearer {self.token}",
                    "Content-Length": str(len(chunk)),
                    "Content-Range": f"bytes {offset}-{end}/{total}",
                })
                try:
                    with urllib.request.urlopen(request, timeout=max(self.timeout, 120)) as response:
                        body = response.read(2 * 1024 * 1024)
                        offset = end + 1
                        if progress:
                            progress(offset, total)
                        if response.status in {200, 201}:
                            return json.loads(body or b"{}")
                except urllib.error.HTTPError as exc:
                    if exc.code == 308:
                        range_value = exc.headers.get("Range", "")
                        if range_value.startswith("bytes=0-"):
                            offset = int(range_value.split("-")[-1]) + 1
                            handle.seek(offset)
                            if progress:
                                progress(offset, total)
                            continue
                    detail = exc.read(4096).decode("utf-8", "replace")
                    raise RuntimeError(f"Drive upload failed with HTTP {exc.code}: {detail}") from exc
        raise RuntimeError("Drive upload ended without a file resource.")

    def make_public(self, file_id):
        list_url = API + f"/files/{urllib.parse.quote(file_id, safe='')}/permissions?fields=permissions(id,type,role)"
        _, _, body = self._request("GET", list_url)
        permissions = json.loads(body or b"{}").get("permissions", [])
        if any(item.get("type") == "anyone" and item.get("role") == "reader" for item in permissions):
            return
        url = API + f"/files/{urllib.parse.quote(file_id, safe='')}/permissions"
        self._request("POST", url, json.dumps({"type": "anyone", "role": "reader"}).encode(),
                      {"Content-Type": "application/json"})

    def remove_public_access(self, file_id):
        """Remove every anonymous-reader permission from an owned clip."""
        encoded = urllib.parse.quote(file_id, safe="")
        permissions = []
        page_token = None
        seen = set()
        while True:
            query = {"fields": "nextPageToken,permissions(id,type,role)", "pageSize": 100}
            if page_token:
                query["pageToken"] = page_token
            list_url = API + f"/files/{encoded}/permissions?" + urllib.parse.urlencode(query)
            _, _, body = self._request("GET", list_url)
            page = json.loads(body or b"{}")
            permissions.extend(page.get("permissions", []))
            page_token = page.get("nextPageToken")
            if not page_token:
                break
            if page_token in seen:
                raise RuntimeError("Drive permission cursor did not advance")
            seen.add(page_token)
        removed = 0
        for permission in permissions:
            if permission.get("type") != "anyone":
                continue
            permission_id = urllib.parse.quote(str(permission.get("id") or ""), safe="")
            if not permission_id:
                continue
            self._request("DELETE", API + f"/files/{encoded}/permissions/{permission_id}")
            removed += 1
        return removed

    def metadata(self, file_id):
        fields = "id,name,size,md5Checksum,trashed,ownedByMe,parents,appProperties,capabilities(canDownload),videoMediaMetadata(durationMillis),webViewLink"
        url = API + f"/files/{urllib.parse.quote(file_id, safe='')}?" + urllib.parse.urlencode({"fields": fields})
        _, _, body = self._request("GET", url)
        return json.loads(body)

    def public_preview_ready(self, file_id):
        metadata = self.metadata(file_id)
        duration = (metadata.get("videoMediaMetadata") or {}).get("durationMillis")
        if metadata.get("trashed") or not duration or not (metadata.get("capabilities") or {}).get("canDownload"):
            return False, metadata
        url = f"https://drive.google.com/file/d/{urllib.parse.quote(file_id, safe='')}/preview"
        request = urllib.request.Request(url, method="GET", headers={"Range": "bytes=0-0"})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                ready = response.status in {200, 206} and "accounts.google.com" not in response.geturl()
        except urllib.error.URLError:
            ready = False
        return ready, metadata

    def trash(self, file_id):
        url = API + f"/files/{urllib.parse.quote(file_id, safe='')}?fields=id,trashed"
        _, _, body = self._request("PATCH", url, b'{"trashed":true}', {"Content-Type": "application/json"})
        return json.loads(body)

    def delete(self, file_id):
        url = API + f"/files/{urllib.parse.quote(file_id, safe='')}"
        self._request("DELETE", url)
