from __future__ import annotations

import json
import urllib.error
import urllib.request


class ManualCaptureAdapter:
    name = "manual"

    def request_capture(self, candidate):
        return {"requested": True, "detail": "Use Meld's Clip button or configured hotkey."}


class StreamerBotCaptureAdapter:
    name = "streamerbot"

    def __init__(self, base_url, action_name, timeout=5):
        self.endpoint = base_url.rstrip("/") + "/DoAction"
        self.action_name = action_name
        self.timeout = timeout

    def request_capture(self, candidate):
        body = json.dumps({
            "action": {"name": self.action_name},
            "args": {
                "highlightHunterCandidateId": candidate["id"],
                "highlightHunterDuration": 90,
            },
        }).encode("utf-8")
        request = urllib.request.Request(
            self.endpoint, data=body, method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                if response.status != 204:
                    raise RuntimeError(f"Streamer.bot returned HTTP {response.status}")
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Streamer.bot capture failed: {exc.reason}") from exc
        return {"requested": True, "detail": "Streamer.bot action accepted."}


def capture_adapter(config):
    if config.capture_adapter == "streamerbot":
        return StreamerBotCaptureAdapter(config.streamerbot_url, config.streamerbot_action)
    return ManualCaptureAdapter()
