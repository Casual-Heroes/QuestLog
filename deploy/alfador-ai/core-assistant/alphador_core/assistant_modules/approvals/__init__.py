"""FFXIV review notification and dialogue state for Alfador Core."""

from collections.abc import Iterable
from dataclasses import dataclass
from sqlite3 import Connection
from typing import Any


def review_context(card: dict[str, Any]) -> dict[str, Any]:
    """Structured tool result for Core to answer naturally from current facts."""
    if card.get("schema") != "questlog.ffxiv-assistant-handoff.v1":
        raise ValueError("Unsupported handoff snapshot")
    return {
        key: card[key] for key in (
            "title", "game", "scope", "acceptance_case", "artifact", "sender", "target",
            "requested_action", "status", "blocker", "steps", "required_evidence", "review",
        )
    }


def confirm_review(candidates: Iterable[dict[str, Any]], selected: str | None = None) -> dict:
    """Resolve a review for confirmation. QuestLog owns the actual decision."""
    eligible = {
        card["review"]["id"]: card for card in candidates
        if card.get("status") == "ready" and card.get("review")
        and any(event.get("type") == "review_ready" for event in card.get("events", ()))
    }
    if selected is None and len(eligible) > 1:
        return {"state": "choose", "reviews": [review_context(card) for card in eligible.values()]}
    card = eligible.get(selected) if selected is not None else next(iter(eligible.values()), None)
    if card is None:
        return {"state": "unavailable"}
    return {"state": "confirm_in_questlog", "review": review_context(card)}


def claim_ready_notice(db: Connection, subject: str, card: dict[str, Any]) -> str | None:
    """Reserve a one-time announcement across bodies and process restarts."""
    if card.get("status") != "ready":
        return None
    context = review_context(card)
    event = next((item for item in card["events"] if item["type"] == "review_ready"), None)
    if not event:
        return None
    with db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS assistant_review_notices "
            "(subject TEXT NOT NULL, event_id TEXT NOT NULL, PRIMARY KEY (subject, event_id))"
        )
        inserted = db.execute(
            "INSERT INTO assistant_review_notices (subject, event_id) VALUES (?, ?) "
            "ON CONFLICT(subject, event_id) DO NOTHING",
            (subject, event["id"]),
        ).rowcount
    if inserted:
        return (
            f"The {context['title']} is ready. It targets {context['target']}. "
            f"{context['requested_action']}"
        )
    return None


@dataclass
class FollowUp:
    """One instance per authenticated output body. All times are monotonic."""

    voice_id: str | None = None
    user_speaking: bool = False
    opened: bool = False
    quiet_since: float | None = None

    def active(self, now: float) -> bool:
        return self.opened and (
            self.quiet_since is None or now < self.quiet_since + 2 + 90
        )

    def playback_started(self, response_id: str) -> None:
        self.voice_id = response_id
        self.opened = True
        self.quiet_since = None

    def playback_ended(self, response_id: str, now: float) -> None:
        if self.voice_id != response_id:
            return
        self.voice_id = None
        if not self.user_speaking:
            self.quiet_since = now

    def speech_started(self, now: float) -> bool:
        admitted = self.active(now)
        if not admitted:
            self.close()
        self.user_speaking = True
        self.quiet_since = None
        return admitted

    def speech_ended(self, now: float) -> None:
        if not self.user_speaking:
            return
        self.user_speaking = False
        if self.opened and self.voice_id is None:
            self.quiet_since = now

    def close(self) -> None:
        self.voice_id = None
        self.user_speaking = False
        self.opened = False
        self.quiet_since = None
