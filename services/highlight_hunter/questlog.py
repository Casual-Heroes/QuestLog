from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request


class QuestLogClient:
    def __init__(self, base_url, token, timeout=15):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout

    def _request(self, method, path, payload=None, idempotency_key=None):
        if not self.token:
            raise RuntimeError("QuestLog token is not configured.")
        body = None if payload is None else json.dumps(payload).encode("utf-8")
        headers = {"Authorization": f"Bearer {self.token}", "Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key[:120]
        request = urllib.request.Request(
            self.base_url + path, data=body, method=method, headers=headers,
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                data = response.read(1024 * 1024)
                return json.loads(data.decode("utf-8") or "{}")
        except urllib.error.HTTPError as exc:
            detail = exc.read(4096).decode("utf-8", "replace")
            raise RuntimeError(f"QuestLog returned HTTP {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"QuestLog request failed: {exc.reason}") from exc

    def start_session(self, row, feed_limit=5):
        return self._request("POST", "/api/v1/highlights/sessions/", {
            "session_id": row["id"], "title": row["title"],
            "started_at_ms": row["started_at_ms"], "feed_limit": feed_limit,
        }, f"session-start:{row['id']}")

    def complete_session(self, row):
        return self._request(
            "POST", f"/api/v1/highlights/sessions/{urllib.parse.quote(row['id'], safe='')}/complete/",
            {"ended_at_ms": row["ended_at_ms"]}, f"session-complete:{row['id']}",
        )

    def create_clip(self, candidate, session):
        return self._request("POST", "/api/v1/highlights/clips/", {
            "clip_id": candidate["id"], "session_id": session["id"],
            "title": candidate["title"], "duration_seconds": candidate["duration_seconds"],
            "captured_at_ms": candidate["captured_at_ms"], "score": candidate["score"],
            "score_explanation": candidate["explanation"], "state": candidate["state"],
            "approval_actor": candidate["decision_actor"], "decided_at": candidate["decided_at"],
        }, f"clip-create:{candidate['id']}:{candidate['state']}")

    def transition_clip(self, clip_id, state, payload=None):
        value = dict(payload or {})
        value["state"] = state
        quoted = urllib.parse.quote(clip_id, safe="")
        return self._request("POST", f"/api/v1/highlights/clips/{quoted}/", value,
                             f"clip-transition:{clip_id}:{state}:{value.get('availability_checked_at','')}" )

    def deliveries(self):
        return self._request("GET", "/api/v1/highlights/deliveries/")

    def state(self):
        clips = []
        after = 0
        while True:
            page = self._request("GET", f"/api/v1/highlights/state/?after_id={after}")
            clips.extend(page.get("clips", []))
            following = page.get("next_after_id")
            if following is None:
                return {"clips": clips}
            following = int(following)
            if following <= after:
                raise RuntimeError("Highlight state cursor did not advance")
            after = following

    def update_delivery(self, delivery_id, delivered, error=None):
        return self._request("POST", f"/api/v1/highlights/deliveries/{int(delivery_id)}/",
                             {"delivered": bool(delivered), "error": error},
                             f"delivery:{delivery_id}:{'done' if delivered else 'retry'}")

    def retention_audit(self, payload):
        clip_id = payload["clip_id"]
        action = payload["action"]
        stamp = payload.get("audit_id") or payload.get("created_at") or "current"
        return self._request("POST", "/api/v1/highlights/retention-audit/", payload,
                             f"retention:{clip_id}:{action}:{stamp}")

    def authorize_cleanup(self, payload):
        clip_id = payload["clip_id"]
        action = payload["action"]
        return self._request("POST", "/api/v1/highlights/cleanup-authorize/", payload,
                             f"cleanup-authorize:{clip_id}:{action}:{time.time_ns()}")
