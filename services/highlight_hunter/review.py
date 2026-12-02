from __future__ import annotations

import html
import json
import mimetypes
import secrets
import urllib.parse
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .files import safe_video_path


def ensure_review_token(state):
    token = state.setting("review_token")
    if not token:
        token = secrets.token_urlsafe(32)
        state.set_setting("review_token", token)
    return token


def _page(title, body):
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="referrer" content="no-referrer"><title>{html.escape(title)}</title>
<style>body{{margin:0;background:#09090b;color:#eee;font:16px system-ui}}main{{max-width:1000px;margin:auto;padding:24px}}article{{border:1px solid #333;border-radius:14px;background:#171717;padding:18px;margin:14px 0}}video{{width:100%;max-height:560px;background:#000}}input,button{{font:inherit;padding:10px;border-radius:8px}}input{{background:#09090b;color:#fff;border:1px solid #555;min-width:60%}}button{{border:0;font-weight:700;cursor:pointer}}.approve{{background:#7c3aed;color:#fff}}.reject{{background:#7f1d1d;color:#fff}}.meta{{color:#aaa;font-size:13px}}.score{{color:#c4b5fd}}a{{color:#c4b5fd}}</style></head><body><main>{body}</main></body></html>"""


class ReviewServer:
    def __init__(self, state, config, engine):
        self.state, self.config, self.engine = state, config, engine
        self.token = ensure_review_token(state)

    def handler(self):
        owner = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "HighlightHunter/0.1"

            def _authorized(self):
                cookies = SimpleCookie()
                try:
                    cookies.load(self.headers.get("Cookie", ""))
                except Exception:
                    cookies = SimpleCookie()
                supplied = self.headers.get("X-Highlight-Review-Token")
                if not supplied and cookies.get("hh_review"):
                    supplied = cookies["hh_review"].value
                return secrets.compare_digest(str(supplied), owner.token)

            def _bootstrap_cookie(self, parsed, params):
                supplied = (params.get("token") or [""])[0]
                if not supplied or not secrets.compare_digest(str(supplied), owner.token):
                    return False
                clean_params = {key: values for key, values in params.items() if key != "token"}
                location = "/" + urllib.parse.quote(parsed.path.lstrip("/"), safe="/%")
                clean_query = urllib.parse.urlencode(clean_params, doseq=True)
                if clean_query:
                    location += "?" + clean_query
                self.send_response(303)
                self.send_header("Location", location.replace("\r", "").replace("\n", ""))
                self.send_header(
                    "Set-Cookie",
                    f"hh_review={owner.token}; HttpOnly; SameSite=Strict; Path=/",
                )
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.end_headers()
                return True

            def _send(self, status, body, content_type="text/html; charset=utf-8", headers=None):
                value = body.encode("utf-8") if isinstance(body, str) else body
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(value)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Security-Policy", "default-src 'self'; media-src 'self'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'")
                for key, item in (headers or {}).items():
                    self.send_header(key, item)
                self.end_headers()
                self.wfile.write(value)

            def _send_file(self, path, start, end, status, content_type, headers=None):
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(end - start + 1))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("X-Content-Type-Options", "nosniff")
                for key, item in (headers or {}).items():
                    self.send_header(key, item)
                self.end_headers()
                remaining = end - start + 1
                with path.open("rb") as handle:
                    handle.seek(start)
                    while remaining:
                        chunk = handle.read(min(1024 * 1024, remaining))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        remaining -= len(chunk)

            def do_GET(self):
                parsed = urllib.parse.urlsplit(self.path)
                params = urllib.parse.parse_qs(parsed.query)
                if self._bootstrap_cookie(parsed, params):
                    return
                if not self._authorized():
                    self._send(403, "Access denied", "text/plain; charset=utf-8")
                    return
                if parsed.path == "/":
                    rows = owner.state.all(
                        "SELECT * FROM candidates WHERE state IN ('captured','approved','rejected','processing','available') "
                        "ORDER BY created_at DESC LIMIT 100"
                    )
                    cards = []
                    for row in rows:
                        escaped_id = urllib.parse.quote(row["id"], safe="")
                        video = ""
                        controls = ""
                        if row["local_path"] and row["state"] == "captured":
                            video = f'<video controls preload="metadata" src="/media/{escaped_id}"></video>'
                            controls = f'''<form method="post" action="/decide/{escaped_id}">
<input name="title" maxlength="200" value="{html.escape(row['title'], quote=True)}" required>
<button class="approve" name="decision" value="approve">Approve and upload</button>
<button class="reject" name="decision" value="reject">Reject</button></form>'''
                        cards.append(f'''<article>{video}<h2>{html.escape(row['title'])}</h2>
<p class="score">Score {row['score']:.1f}</p><p>{html.escape(row['explanation'])}</p>
<p class="meta">{html.escape(row['state'])} · {row['duration_seconds'] or '?'} seconds</p>{controls}</article>''')
                    body = '<h1>Highlight Hunter Review</h1><p>Video stays on this computer until you approve it.</p>' + (''.join(cards) or '<article>No clips are waiting.</article>')
                    self._send(200, _page("Highlight Hunter Review", body))
                    return
                if parsed.path == "/overlay":
                    try:
                        event = json.loads(owner.state.setting("latest_public_event", "{}"))
                    except json.JSONDecodeError:
                        event = {}
                    if event.get("url"):
                        body = (
                            '<meta http-equiv="refresh" content="10">'
                            '<article><p class="score">NEW CLIP AVAILABLE</p>'
                            f'<h1>{html.escape(str(event.get("title") or "New highlight"))}</h1>'
                            f'<p><a href="{html.escape(str(event["url"]), quote=True)}">{html.escape(str(event["url"]))}</a></p></article>'
                        )
                    else:
                        body = '<meta http-equiv="refresh" content="10"><article><h1>Waiting for the next approved clip</h1></article>'
                    self._send(200, _page("Highlight Hunter Overlay", body))
                    return
                if parsed.path.startswith("/media/"):
                    candidate_id = urllib.parse.unquote(parsed.path.split("/", 2)[2])
                    row = owner.state.one("SELECT * FROM candidates WHERE id=?", (candidate_id,))
                    if not row or not row["local_path"] or row["state"] not in {"captured", "approved", "rejected", "processing", "available"}:
                        self._send(404, "Not found", "text/plain")
                        return
                    try:
                        path = safe_video_path(owner.config.output_dir, row["local_path"])
                    except ValueError:
                        self._send(404, "Not found", "text/plain")
                        return
                    size = path.stat().st_size
                    start, end = 0, size - 1
                    range_header = self.headers.get("Range", "")
                    if range_header.startswith("bytes=") and "," not in range_header:
                        left, _, right = range_header[6:].partition("-")
                        try:
                            start = int(left or 0)
                            end = min(size - 1, int(right) if right else size - 1)
                        except ValueError:
                            self._send(416, "Invalid range", "text/plain")
                            return
                    if start < 0 or end < start or start >= size:
                        self._send(416, "Invalid range", "text/plain", {"Content-Range": f"bytes */{size}"})
                        return
                    headers = {"Accept-Ranges": "bytes"}
                    status = 206 if range_header else 200
                    if status == 206:
                        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
                    self._send_file(
                        path, start, end, status,
                        mimetypes.guess_type(path.name)[0] or "application/octet-stream",
                        headers,
                    )
                    return
                if parsed.path == "/overlay-event.json":
                    event = owner.state.setting("latest_public_event", "{}")
                    self._send(200, event, "application/json; charset=utf-8")
                    return
                self._send(404, "Not found", "text/plain")

            def do_POST(self):
                parsed = urllib.parse.urlsplit(self.path)
                params = urllib.parse.parse_qs(parsed.query)
                length = min(int(self.headers.get("Content-Length", "0") or 0), 16 * 1024)
                raw = self.rfile.read(length)
                if parsed.path == "/signal":
                    if not self._authorized():
                        self._send(403, '{"ok":false,"error":"access denied"}', "application/json")
                        return
                    try:
                        payload = json.loads(raw.decode("utf-8"))
                        if not isinstance(payload, dict):
                            raise ValueError("Signal must be an object.")
                        candidate, captured = owner.engine.ingest_signal(payload)
                    except (json.JSONDecodeError, TypeError, ValueError) as exc:
                        self._send(400, json.dumps({"ok": False, "error": str(exc)}), "application/json")
                        return
                    self._send(202, json.dumps({
                        "ok": True, "candidate": candidate, "capture_requested": captured,
                    }), "application/json")
                    return
                form = urllib.parse.parse_qs(raw.decode("utf-8", "replace"))
                if not self._authorized():
                    self._send(403, "Access denied", "text/plain")
                    return
                if not parsed.path.startswith("/decide/"):
                    self._send(404, "Not found", "text/plain")
                    return
                candidate_id = urllib.parse.unquote(parsed.path.split("/", 2)[2])
                decision = (form.get("decision") or [""])[0]
                title = (form.get("title") or [""])[0]
                try:
                    owner.engine.decide(candidate_id, decision == "approve", title=title)
                except ValueError as exc:
                    self._send(409, str(exc), "text/plain")
                    return
                self.send_response(303)
                self.send_header("Location", "/")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()

            def log_message(self, format, *args):
                return

        return Handler

    def serve_forever(self):
        server = ThreadingHTTPServer((self.config.review_host, self.config.review_port), self.handler())
        server.serve_forever()
