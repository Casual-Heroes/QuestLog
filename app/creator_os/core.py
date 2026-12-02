"""Private CreatorOS domain services.

CreatorOS stores the creator workflow while existing QuestLog records remain
authoritative for journeys, play sessions, and build revisions.  References are
always owner-scoped so a creator cannot attach somebody else's private journey.
"""

from __future__ import annotations

import json
import secrets
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from django.conf import settings
from dateutil.relativedelta import relativedelta
from sqlalchemy import text

from app.public_errors import PublicInputError, PublicPermissionError
from .operating import AUDIENCE_LADDER, OPERATING_DDL, load_operating_system
from .clip_reel import (
    CLIP_REEL_DDL, clip_reel_schema_available, empty_clip_reel, load_clip_reel,
)
from app.questlog_web.focus_cycles import (
    CREATOR_CYCLE_DDL,
    cycle_schema_available,
    load_focus_cycles,
)


SCHEMA_VERSION = "creator-os.clip-reel.v10"
MARKER_TYPE_LABELS = {
    "clip": "Clip", "highlight": "Highlight", "funny": "Funny moment",
    "reaction": "Reaction", "boss_attempt": "Boss attempt",
    "boss_clear": "Boss clear", "build_explanation": "Build explanation",
    "guide_idea": "Guide idea", "short_idea": "Short-form idea",
    "fix_in_edit": "Fix while editing", "note": "Note",
}
PROJECT_FORMAT_LABELS = {
    "video": "Video", "short": "Short-form video", "clip": "Clip",
    "livestream": "Livestream", "guide": "Guide",
    "social_post": "Social post", "build_breakdown": "Build breakdown",
    "other": "Other",
}
PROJECT_STATUS_LABELS = {
    "idea": "Idea", "planned": "Planned", "recording": "Recording",
    "recorded": "Recorded", "review": "Review", "reviewing": "Reviewing",
    "editing": "Editing", "thumbnail": "Thumbnail", "ready": "Ready",
    "scheduled": "Scheduled", "published": "Published",
    "archived": "Archived",
}
MARKER_TYPES = set(MARKER_TYPE_LABELS)
PROJECT_FORMATS = set(PROJECT_FORMAT_LABELS)
PROJECT_STATUSES = set(PROJECT_STATUS_LABELS)
CALENDAR_KIND_LABELS = {
    "stream": "Livestream",
    "recording": "Recording",
    "prep": "Preparation",
    "long_form": "Long-form",
    "short_form": "Short-form",
    "social_post": "Post",
    "community": "Community",
    "review": "Review",
    "content_work": "Content work",
}
CALENDAR_KIND_TONES = {
    "stream": "cyan", "recording": "sky", "prep": "amber",
    "long_form": "violet", "short_form": "yellow",
    "social_post": "blue", "community": "emerald", "review": "rose",
    "content_work": "fuchsia", "project_due": "red",
}
STREAM_SEGMENT_KEYS = {
    "opening", "setup", "middle", "decision", "closing",
    "long_story", "long_work", "long_mistakes", "long_verdict", "long_arc",
    "short_goal", "short_failure", "short_turn", "short_choice", "short_result",
    "post_promise", "post_prediction", "post_plan", "post_progress", "post_lesson",
    "talk_approach", "talk_tradeoff", "talk_story", "talk_next", "talk_collab",
}
RECURRENCE_FREQUENCIES = {"daily", "weekly", "monthly"}

CORE_DDL = (
    """
    CREATE TABLE IF NOT EXISTS creator_streams (
      id BIGINT NOT NULL AUTO_INCREMENT, public_id VARCHAR(32) NOT NULL,
      user_id INT NOT NULL, title VARCHAR(200) NOT NULL,
      kind VARCHAR(20) NOT NULL DEFAULT 'stream', platform VARCHAR(24) NULL,
      game_key VARCHAR(64) NULL, run_id BIGINT NULL, play_session_id BIGINT NULL,
      planned_build_id BIGINT NULL, status VARCHAR(24) NOT NULL DEFAULT 'planned',
      scheduled_at BIGINT NULL, started_at BIGINT NULL, ended_at BIGINT NULL,
      duration_minutes INT NULL,
      recurrence_group_id VARCHAR(32) NULL, recurrence_frequency VARCHAR(16) NULL,
      recurrence_interval INT NULL, recurrence_position INT NULL,
      recurrence_total INT NULL,
      definition_of_done TEXT NULL, vod_url VARCHAR(1000) NULL, notes TEXT NULL,
      created_at BIGINT NOT NULL,
      updated_at BIGINT NOT NULL, PRIMARY KEY (id),
      UNIQUE KEY uq_creator_stream_public (public_id),
      INDEX idx_creator_stream_owner (user_id, status, scheduled_at),
      INDEX idx_creator_stream_run (user_id, run_id, play_session_id),
      INDEX idx_creator_stream_recurrence (user_id, recurrence_group_id, scheduled_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS creator_stream_segment_notes (
      id BIGINT NOT NULL AUTO_INCREMENT, user_id INT NOT NULL,
      stream_id BIGINT NOT NULL, segment_key VARCHAR(32) NOT NULL,
      notes TEXT NULL, created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL,
      PRIMARY KEY (id),
      UNIQUE KEY uq_creator_stream_segment (user_id,stream_id,segment_key),
      INDEX idx_creator_stream_segment_stream (user_id,stream_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS creator_markers (
      id BIGINT NOT NULL AUTO_INCREMENT, public_id VARCHAR(32) NOT NULL,
      user_id INT NOT NULL, stream_id BIGINT NULL, run_id BIGINT NULL,
      play_session_id BIGINT NULL, marker_type VARCHAR(32) NOT NULL,
      note VARCHAR(1000) NULL, source VARCHAR(32) NOT NULL DEFAULT 'web',
      external_event_id VARCHAR(160) NULL, occurred_at_ms BIGINT NOT NULL,
      stream_offset_ms BIGINT NULL, received_at_ms BIGINT NOT NULL,
      inbox_status VARCHAR(24) NOT NULL DEFAULT 'new', created_at BIGINT NOT NULL,
      updated_at BIGINT NOT NULL, PRIMARY KEY (id),
      UNIQUE KEY uq_creator_marker_public (public_id),
      UNIQUE KEY uq_creator_marker_source (user_id, source, external_event_id),
      INDEX idx_creator_marker_inbox (user_id, inbox_status, occurred_at_ms),
      INDEX idx_creator_marker_stream (user_id, stream_id, occurred_at_ms)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS creator_inbox_items (
      id BIGINT NOT NULL AUTO_INCREMENT, user_id INT NOT NULL,
      marker_id BIGINT NOT NULL, state VARCHAR(24) NOT NULL DEFAULT 'new',
      suggested_format VARCHAR(32) NULL, reviewed_at BIGINT NULL,
      created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL, PRIMARY KEY (id),
      UNIQUE KEY uq_creator_inbox_marker (marker_id),
      INDEX idx_creator_inbox_owner (user_id, state, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS creator_projects (
      id BIGINT NOT NULL AUTO_INCREMENT, public_id VARCHAR(32) NOT NULL,
      user_id INT NOT NULL, title VARCHAR(200) NOT NULL,
      format VARCHAR(32) NOT NULL, status VARCHAR(24) NOT NULL DEFAULT 'idea',
      purpose VARCHAR(500) NULL, audience VARCHAR(500) NULL, promise VARCHAR(500) NULL,
      notes TEXT NULL, due_at BIGINT NULL, published_at BIGINT NULL,
      created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL, PRIMARY KEY (id),
      UNIQUE KEY uq_creator_project_public (public_id),
      INDEX idx_creator_project_owner (user_id, status, due_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS creator_project_sources (
      id BIGINT NOT NULL AUTO_INCREMENT, user_id INT NOT NULL,
      project_id BIGINT NOT NULL, source_type VARCHAR(32) NOT NULL,
      source_id BIGINT NOT NULL, created_at BIGINT NOT NULL, PRIMARY KEY (id),
      UNIQUE KEY uq_creator_project_source (project_id, source_type, source_id),
      INDEX idx_creator_project_source_owner (user_id, source_type, source_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS creator_publications (
      id BIGINT NOT NULL AUTO_INCREMENT, user_id INT NOT NULL,
      project_id BIGINT NOT NULL, platform VARCHAR(32) NOT NULL,
      public_url VARCHAR(1000) NOT NULL, platform_content_id VARCHAR(200) NULL,
      published_at BIGINT NOT NULL, metrics_json TEXT NULL,
      created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL, PRIMARY KEY (id),
      UNIQUE KEY uq_creator_publication_url (user_id, public_url(191)),
      INDEX idx_creator_publication_project (user_id, project_id, published_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS creator_session_reviews (
      id BIGINT NOT NULL AUTO_INCREMENT, user_id INT NOT NULL,
      play_session_id BIGINT NOT NULL,
      state VARCHAR(24) NOT NULL DEFAULT 'pending', notes TEXT NULL,
      reviewed_at BIGINT NULL, created_at BIGINT NOT NULL,
      updated_at BIGINT NOT NULL, PRIMARY KEY (id),
      UNIQUE KEY uq_creator_session_review (user_id, play_session_id),
      INDEX idx_creator_session_review_state (user_id, state, updated_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS creator_calendar_feeds (
      id BIGINT NOT NULL AUTO_INCREMENT, user_id INT NOT NULL,
      token VARCHAR(96) NOT NULL, created_at BIGINT NOT NULL,
      updated_at BIGINT NOT NULL, PRIMARY KEY (id),
      UNIQUE KEY uq_creator_calendar_feed_user (user_id),
      UNIQUE KEY uq_creator_calendar_feed_token (token)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
)
DDL = CORE_DDL + OPERATING_DDL + CLIP_REEL_DDL + CREATOR_CYCLE_DDL


def creator_os_environment_enabled():
    # CreatorOS is an approved production incubation feature. Some production
    # Gunicorn workers are forked from a preloaded settings object, so an older
    # master may not carry the newly-added setting until its next full restart.
    # Keep production enabled in that narrow case; TST/dev still fail closed.
    default_enabled = not getattr(settings, "IS_NON_PRODUCTION", False)
    return bool(getattr(settings, "CREATOR_OS_ENABLED", default_enabled))


def creator_os_user_allowed(user):
    if not creator_os_environment_enabled() or not user:
        return False
    from app.labs.policy import labs_feature_allowed

    return labs_feature_allowed(user, "creator_os")


def ensure_schema(db):
    for statement in DDL:
        db.execute(text(statement))
    recurrence_columns = (
        ("recurrence_group_id", "VARCHAR(32) NULL AFTER duration_minutes"),
        ("recurrence_frequency", "VARCHAR(16) NULL AFTER recurrence_group_id"),
        ("recurrence_interval", "INT NULL AFTER recurrence_frequency"),
        ("recurrence_position", "INT NULL AFTER recurrence_interval"),
        ("recurrence_total", "INT NULL AFTER recurrence_position"),
    )
    for column_name, definition in recurrence_columns:
        if not db.execute(text("""
            SELECT COUNT(*) FROM information_schema.columns
            WHERE table_schema=DATABASE() AND table_name='creator_streams'
              AND column_name=:column
        """), {"column": column_name}).scalar():
            db.execute(text(
                f"ALTER TABLE creator_streams ADD COLUMN {column_name} {definition}"
            ))
    if not db.execute(text("""
        SELECT COUNT(*) FROM information_schema.columns
        WHERE table_schema=DATABASE() AND table_name='creator_streams'
          AND column_name='duration_minutes'
    """)).scalar():
        db.execute(text(
            "ALTER TABLE creator_streams ADD COLUMN duration_minutes INT NULL AFTER ended_at"
        ))
    if not db.execute(text("""
        SELECT COUNT(*) FROM information_schema.columns
        WHERE table_schema=DATABASE() AND table_name='creator_streams'
          AND column_name='definition_of_done'
    """)).scalar():
        db.execute(text(
            "ALTER TABLE creator_streams ADD COLUMN definition_of_done TEXT NULL "
            "AFTER duration_minutes"
        ))
        db.execute(text("""
            UPDATE creator_streams SET definition_of_done=notes, notes=NULL
            WHERE definition_of_done IS NULL AND notes IS NOT NULL AND notes!=''
        """))


def schema_available(db):
    return int(db.execute(text("""
        SELECT COUNT(*) FROM information_schema.tables
        WHERE table_schema=DATABASE()
          AND table_name IN ('creator_projects','creator_workspaces')
    """)).scalar() or 0) == 2


def _public_id():
    return secrets.token_urlsafe(12)[:16]


def _clean(value, limit):
    return " ".join(str(value or "").strip().split())[:limit]


def _duration_minutes(value, current=None):
    if value in (None, ""):
        return current
    try:
        hours = float(value)
    except (TypeError, ValueError) as exc:
        raise PublicInputError("Enter the number of hours you plan to spend.") from exc
    if hours < 0.25 or hours > 24:
        raise PublicInputError("Planned time must be between 0.25 and 24 hours.")
    return int(round(hours * 60))


def _calendar_idea(title, body, item_type, project_format, *, segment_key=None,
                   script_starter=None, talking_prompts=None):
    idea = {
        "title": title,
        "body": body,
        "item_type": item_type,
        "format": project_format,
    }
    if segment_key:
        idea["segment_key"] = segment_key
        idea["script_starter"] = script_starter
        idea["talking_prompts"] = talking_prompts or []
        idea["creator_notes"] = ""
    return idea


def _development_guide(key, starter_label, starter, prompts, notes_label, placeholder):
    return {
        "segment_key": key,
        "starter_label": starter_label,
        "script_starter": starter,
        "talking_prompts": prompts,
        "notes_label": notes_label,
        "notes_placeholder": placeholder,
        "creator_notes": "",
    }


def _calendar_development_guides(objective, done, journey, phase):
    objective = objective.rstrip(" .!?")
    done = done.rstrip(" .!?")
    live_notes = "My talking notes"
    live_placeholder = "Write the exact reminders, stories, names, or chat questions you want visible during this beat."
    project_notes = "My development notes"
    post_notes = "My draft"
    return {
        "live": [
            _development_guide("opening", "Suggested opening",
                f"Tonight's route is clear: {objective}. I am treating '{done}' as the finish line. Before we start, here is why this part of {journey} matters.",
                [f"What happened before this point in {journey}?", "What specific obstacle could stop the plan?", "What should chat notice or predict before the first attempt?"], live_notes, live_placeholder),
            _development_guide("setup", "Suggested setup",
                f"To reach the goal, {objective}, I am starting with [current build or approach]. I expect [specific obstacle] to be the problem, so my backup plan is [adjustment].",
                ["Name the build, route, or resources you are actually using.", "Explain one choice a new viewer would not understand.", f"Say how the setup supports this finish line: {done}"], live_notes, live_placeholder),
            _development_guide("middle", "Suggested checkpoint",
                f"We are now [closer to or farther from] '{done}'. [Specific tactic] worked, [specific tactic] did not, and the next change I am making is [adjustment].",
                ["State what has materially changed since the opening.", "Name the attempt, discovery, or mistake that caused the change.", "Give chat one focused question about the next move."], live_notes, live_placeholder),
            _development_guide("decision", "Suggested decision explanation",
                f"For {objective}, I can choose [option one] or [option two]. I am choosing [choice] because it gives up [cost] in exchange for [advantage].",
                ["Name the two real options on screen.", "Explain the cost using this build or run, not general advice.", "Ask chat what they would choose before revealing the result."], live_notes, live_placeholder),
            _development_guide("closing", "Suggested closing",
                f"We set out to {objective}. The result is [what actually happened]. Compared with '{done}', we [finished it or still need something]. The next chapter is [specific next goal].",
                ["Use visible proof from the stream.", "Name one moment worth clipping or developing.", "Give the next stream a concrete unresolved question."], live_notes, live_placeholder),
        ],
        "long": [
            _development_guide("long_story", "Possible story spine",
                f"The goal was clear: {objective}. I expected [original expectation]. The real story became [unexpected struggle or discovery], and it ended with [result compared with '{done}'].",
                ["What is the strongest cold-open moment from the stream?", "Which failure or discovery changes the direction?", "What payoff proves the title and viewer promise?"], project_notes, "Build the opening, turning point, evidence, ending, and footage you need for this version."),
            _development_guide("long_work", "Possible viewer promise",
                f"This video shows the real work behind this goal: {objective}. That includes [hidden preparation], [costly mistake], and the change that finally moved the run toward '{done}'.",
                ["What work would a viewer never see from the final result alone?", "Which details teach something transferable?", "What should be cut because it is activity without story?"], project_notes, "List the useful steps, proof clips, missing explanation, and final takeaway."),
            _development_guide("long_mistakes", "Possible framing",
                f"This plan nearly failed: {objective}. The reasons were [mistake one], [mistake two], and [wrong assumption]. Here is which one mattered most and how it changed the outcome.",
                ["Which mistake has clear visual evidence?", "Why did the choice seem reasonable at the time?", "What can the viewer do differently after watching?"], project_notes, "Write the mistakes in story order and connect each one to footage and a lesson."),
            _development_guide("long_verdict", "Possible thesis",
                f"The goal was {objective}. I used [specific strategy], and it was [worth it or not worth it] because of [result], [cost], and whether it delivered '{done}'.",
                ["Define the strategy precisely.", "What evidence supports both sides of the verdict?", "Who should and should not use this approach?"], project_notes, "Draft the verdict, strongest evidence, counterpoint, and recommendation."),
            _development_guide("long_arc", "Possible series connection",
                f"This {phase.lower()} of {journey} starts with {objective}, resolves [current question], and creates the next question: [what the audience now needs to see].",
                ["What does a new viewer need from earlier chapters?", "What changes permanently in this chapter?", "What next video naturally continues the promise?"], project_notes, "Connect this episode to the larger series without requiring viewers to know everything."),
        ],
        "short": [
            _development_guide("short_goal", "Hook and payoff draft",
                f"Hook: 'The goal sounded simple: {objective}.' Turn: '[specific complication].' Payoff: '[result compared with {done}].'",
                ["Can the goal be understood in the first two seconds?", "Which single clip proves the complication?", "Does the ending resolve the exact opening question?"], project_notes, "Draft the hook, setup line, clip timestamp, payoff line, and caption."),
            _development_guide("short_failure", "Hook and turn draft",
                f"Hook: 'This mistake almost ended the plan: {objective}.' Reveal: '[mistake].' Turn: 'So I changed [decision], and [result].'",
                ["Show the failure before explaining it.", "Keep only the context needed to understand the mistake.", "End on the adjustment or its immediate result."], project_notes, "Write the exact hook, failure clip, realization, adjustment, and last frame."),
            _development_guide("short_turn", "Moment-first draft",
                f"Start on [turning-point clip]. Then explain: 'Before this, {done} felt [unlikely or distant] because [problem]. This changed when [realization].'",
                ["Which frame makes someone stop scrolling?", "How little setup can still make the moment meaningful?", "What visible reaction or result completes it?"], project_notes, "Note the opening frame, source timestamp, context line, and payoff."),
            _development_guide("short_choice", "Choice draft",
                f"Question: 'The goal is {objective}. Would you choose [option one] or [option two]?' Answer: 'I chose [choice] because [specific tradeoff]. Here is what happened.'",
                ["Make both options understandable on screen.", "Show the choice instead of only narrating it.", "Invite a focused disagreement in the caption."], project_notes, "Draft the question, two options, choice, result, and audience prompt."),
            _development_guide("short_result", "Promise and proof draft",
                f"Opening promise: '{objective}.' Final proof: '[visual evidence of the result].' Closing line: 'The finish line was {done}, and [honest verdict].'",
                ["Use matching before and after visuals.", "Do not hide whether the goal was completed.", "Point interested viewers to the deeper story."], project_notes, "Write the opening text, proof shot, closing verdict, and next-content link."),
        ],
        "post": [
            _development_guide("post_promise", "Draft starter",
                f"Tonight: {objective}. Success means {done}. The part I am least certain about is [specific obstacle]. We start at [time].",
                ["Remove commands and links from the main promise.", "Name one real uncertainty.", "Add the correct time, platform, and link."], post_notes, "Write the final QuestLog, Bluesky, X, or Instagram version here."),
            _development_guide("post_prediction", "Draft starter",
                f"Before I try to {objective}: what stops me first, [option A], [option B], or [option C]? I will come back after the stream with the answer.",
                ["Use outcomes viewers can understand.", "Keep the choices specific to this stream.", "Plan the follow-up post before publishing this one."], post_notes, "Write the prediction choices, platform version, and planned follow-up."),
            _development_guide("post_plan", "Draft starter",
                f"The plan for {objective}: 1) [first step], 2) [second step], 3) [final attempt]. Current build or setup: [details]. What would you change?",
                ["Include one screenshot or useful visual.", "Explain unfamiliar build terms.", "Ask for one kind of feedback, not anything at all."], post_notes, "Draft the numbered plan, visual needed, and audience question."),
            _development_guide("post_progress", "Draft starter",
                f"Progress toward '{done}': completed [result], learned [specific lesson], still blocked by [obstacle]. Next attempt: [next action].",
                ["Lead with the concrete result.", "Use one detail that rewards people who followed live.", "Make the next update easy to recognize."], post_notes, "Write the result, lesson, obstacle, next attempt, and accompanying image or clip."),
            _development_guide("post_lesson", "Draft starter",
                f"One thing {objective} taught me: [specific lesson]. I thought [old assumption], but [evidence] showed [new understanding].",
                ["Make the lesson useful without requiring the VOD.", "Support it with one concrete example.", "End with a focused question or related link."], post_notes, "Draft the standalone lesson and adapt it for each platform."),
        ],
        "discussion": [
            _development_guide("talk_approach", "Conversation starter",
                f"If this were your goal, {objective}, what would your first move be and what would you refuse to do? I am comparing answers before the stream.",
                ["Ask for reasoning, not only a one-word answer.", "Share your own starting position after others respond.", "Bring the best responses into the live setup beat."], post_notes, "Write the question, your initial answer, and where you will continue the conversation."),
            _development_guide("talk_tradeoff", "Conversation starter",
                f"For {objective}, which matters more: [advantage A] or [advantage B]? You cannot keep both because [specific constraint].",
                ["Use a tradeoff that will actually occur.", "Make both choices defensible.", "Plan to show the decision and result afterward."], post_notes, "Define the two choices, constraint, your position, and follow-up."),
            _development_guide("talk_story", "Conversation starter",
                f"Have you tried something like this: {objective}? Share the attempt that failed, the thing you changed, or the moment it finally worked.",
                ["Give people clear types of stories to share.", "Respond with curiosity instead of correcting builds.", "Ask permission before featuring someone else's response."], post_notes, "Write the invitation, example response, and community follow-up plan."),
            _development_guide("talk_next", "Conversation starter",
                f"After this {phase.lower()} of {journey}, should the next chapter focus on [path A], [path B], or [unresolved problem]? Tell me why.",
                ["Offer choices that fit the larger direction.", "Do not promise the winning option automatically.", "Explain the final choice before the next stream."], post_notes, "Draft the possible next chapters and how audience input will affect the decision."),
            _development_guide("talk_collab", "Outreach starter",
                f"I am working toward '{done}' as part of {journey}. You know [specific subject] better than I do. Would you be interested in [clear contribution] for [specific piece or stream]?",
                ["Name why this person is specifically relevant.", "Make the request small and concrete.", "Explain what they receive and how their work will be credited."], post_notes, "Draft the person, specific ask, value exchange, timing, and follow-up."),
        ],
    }


def build_calendar_idea_packs(streams, start_epoch, end_epoch):
    """Create transparent planning prompts from upcoming live commitments."""
    plans = sorted([
        item for item in streams
        if item.get("kind") == "stream"
        and item.get("status") in {"planned", "ready"}
        and start_epoch <= int(item.get("scheduled_at") or 0) < end_epoch
    ], key=lambda item: int(item["scheduled_at"]))
    packs = []
    total = len(plans)
    for index, plan in enumerate(plans, 1):
        objective = plan.get("title") or "the planned stream goal"
        done = plan.get("definition_of_done") or "the planned outcome is reached"
        journey = plan.get("journey_name") or "this creator story"
        if total == 1:
            phase = "Standalone stream"
        elif index == 1:
            phase = f"Setup stream {index} of {total}"
        elif index == total:
            phase = f"Payoff stream {index} of {total}"
        else:
            phase = f"Development stream {index} of {total}"
        shared = f"Built from {phase.lower()} of {journey}. Done means: {done}"
        categories = [
            {
                "key": "live", "label": "Live stream segments",
                "description": "Five beats that give the broadcast shape and preserve useful moments.",
                "ideas": [
                    _calendar_idea(f"Opening beat: establish the stakes for {objective}", f"Explain why today matters, what could go wrong, and what success looks like. {shared}", "story", "livestream", segment_key="opening", script_starter=f"Today I am trying to {objective}. By the end of the stream, I want to be able to say: {done}", talking_prompts=["Why does this goal matter today?", "What makes it difficult or uncertain?", "What should viewers watch for?"]),
                    _calendar_idea("Setup beat: explain the plan before the attempt", f"Walk viewers through the approach, constraints, build, or decision before acting. {shared}", "story", "livestream", segment_key="setup", script_starter="Here is the plan I am starting with, what I expect to work, and where it could fall apart.", talking_prompts=["What is the starting strategy or build?", "What resources, rules, or limits matter?", "What will you try first, and why?"]),
                    _calendar_idea("Middle beat: check progress and adjust", f"Pause after meaningful progress to compare the plan with what actually happened. {shared}", "story", "livestream", segment_key="middle", script_starter="Quick progress check: this is what has worked, this is what has not, and this is what I am changing next.", talking_prompts=["How far have you moved toward the goal?", "What surprised you or changed the plan?", "What is the next adjustment?"]),
                    _calendar_idea("Decision beat: explain one meaningful choice", f"Choose a decision viewers can learn from or debate and explain the tradeoff live. {shared}", "story", "livestream", segment_key="decision", script_starter="I have a choice here. I could do one thing or another, but I am choosing this because of the tradeoff.", talking_prompts=["What are the real options?", "What does each option cost or risk?", "Why are you choosing this one?"]),
                    _calendar_idea("Closing beat: show proof and set the next hook", f"Show whether the definition of done was reached, what changed, and what comes next. {shared}", "story", "livestream", segment_key="closing", script_starter=f"We started with one clear goal: {objective}. Here is what happened, what I learned, and what comes next.", talking_prompts=["Did you reach the definition of done?", "What was the strongest moment or lesson?", "What should viewers return for next time?"]),
                ],
            },
            {
                "key": "long", "label": "Long-form stories",
                "description": "Five possible videos that turn the live work into a complete viewer promise.",
                "ideas": [
                    _calendar_idea(f"The complete story of {objective}", f"Shape the setup, failed approaches, turning point, and result into one narrative. {shared}", "story", "video"),
                    _calendar_idea(f"What it actually took to accomplish this", f"Build a practical story around the choices and effort hidden behind the result. {shared}", "idea", "video"),
                    _calendar_idea(f"The mistakes that nearly stopped the run", f"Use the strongest setbacks to teach through tension instead of listing events. {shared}", "story", "video"),
                    _calendar_idea(f"Was this strategy worth it?", f"Compare the expected plan with the real outcome and give the viewer a clear verdict. {shared}", "idea", "video"),
                    _calendar_idea(f"From opening goal to final payoff", f"Connect this chapter to the larger {journey} arc and end with the next meaningful question. {shared}", "story", "video"),
                ],
            },
            {
                "key": "short", "label": "Shorts from the live",
                "description": "Five mini stories to watch for, each with a setup and payoff.",
                "ideas": [
                    _calendar_idea(f"The goal in 30 seconds", f"State the challenge, show the decisive moment, and land on the result. {shared}", "idea", "short"),
                    _calendar_idea(f"The failure that changed the plan", f"Capture a mistake, the realization it caused, and the immediate adjustment. {shared}", "story", "short"),
                    _calendar_idea(f"The turning point viewers can feel", f"Find the moment the outcome changes and preserve enough setup for it to make sense. {shared}", "story", "short"),
                    _calendar_idea(f"One choice, clearly explained", f"Turn one build or strategy decision into a useful standalone answer. {shared}", "idea", "short"),
                    _calendar_idea(f"Did the stream deliver the promise?", f"Contrast the opening promise with the final proof in one complete mini story. {shared}", "story", "short"),
                ],
            },
            {
                "key": "post", "label": "Posts",
                "description": "Five useful updates that support the work without becoming empty promotion.",
                "ideas": [
                    _calendar_idea(f"Tonight's clear promise", f"Tell people what is happening, why it matters, and when to join. {shared}", "community", "social_post"),
                    _calendar_idea(f"Ask for predictions before going live", f"Invite the audience to predict the outcome or choose between two approaches. {shared}", "question", "social_post"),
                    _calendar_idea(f"Share the plan or loadout", f"Post the starting strategy and ask what experienced viewers would change. {shared}", "community", "social_post"),
                    _calendar_idea(f"Progress report after the stream", f"Share one concrete result, one surprise, and the next step. {shared}", "community", "social_post"),
                    _calendar_idea(f"The lesson worth saving", f"Publish one useful takeaway that stands alone even for someone who missed the stream. {shared}", "idea", "social_post"),
                ],
            },
            {
                "key": "discussion", "label": "Community discussions",
                "description": "Five prompts designed for participation, learning, and return visits.",
                "ideas": [
                    _calendar_idea(f"What would you try first?", f"Ask viewers how they would approach {objective} before revealing the plan. {shared}", "question", "social_post"),
                    _calendar_idea(f"Which tradeoff would you choose?", f"Turn a real strategy decision from the plan into a focused community debate. {shared}", "question", "social_post"),
                    _calendar_idea(f"Share your version of this challenge", f"Invite stories, builds, failures, or screenshots from people pursuing a similar goal. {shared}", "question", "social_post"),
                    _calendar_idea(f"What should happen in the next chapter?", f"Use the result to let the community influence the next stream without surrendering the larger direction. {shared}", "question", "social_post"),
                    _calendar_idea(f"Who could make this better with us?", f"Identify an aligned creator or knowledgeable community member for a useful collaboration. {shared}", "community", "social_post"),
                ],
            },
        ]
        guides = _calendar_development_guides(objective, done, journey, phase)
        for category in categories:
            for idea, guide in zip(category["ideas"], guides[category["key"]]):
                idea.update(guide)
        packs.append({
            "stream_id": plan["id"],
            "title": objective,
            "date_label": datetime.fromtimestamp(int(plan["scheduled_at"])).astimezone().strftime("%A, %b %-d at %-I:%M %p"),
            "phase": phase,
            "journey_name": plan.get("journey_name"),
            "definition_of_done": done,
            "categories": categories,
        })
    return packs


def build_calendar_idea_sources(plans, now_epoch):
    """Present every real calendar plan as an intentional idea source."""
    sources = []
    for plan in plans:
        scheduled = int(plan.get("scheduled_at") or 0)
        if not scheduled or plan.get("status") == "cancelled":
            continue
        kind_label = CALENDAR_KIND_LABELS.get(
            plan.get("kind"), "Calendar block",
        )
        context = [
            f"Calendar event: {kind_label}",
            f"Scheduled: {_time_label(scheduled)}",
        ]
        if plan.get("definition_of_done"):
            context.append(f"Definition of done: {plan['definition_of_done']}")
        if plan.get("notes"):
            context.append(f"Preparation notes: {plan['notes']}")
        if plan.get("journey_name"):
            context.append(f"Journey: {plan['journey_name']}")
        sources.append({
            "id": plan["id"],
            "public_id": plan.get("public_id"),
            "title": plan.get("title") or "Untitled calendar event",
            "body": "\n".join(context),
            "kind": plan.get("kind") or "content_work",
            "kind_label": kind_label,
            "scheduled_at": scheduled,
            "scheduled_label": _time_label(scheduled),
            "is_upcoming": scheduled >= int(now_epoch),
            "has_saved_idea": bool(plan.get("has_direct_idea")),
        })
    return sorted(
        sources,
        key=lambda item: (
            0 if item["is_upcoming"] else 1,
            item["scheduled_at"] if item["is_upcoming"] else -item["scheduled_at"],
        ),
    )


def _safe_url(value):
    cleaned = _clean(value, 1000)
    if not cleaned:
        return None
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise PublicInputError("Use a valid web link beginning with http or https.")
    return cleaned


def _time_label(value):
    if not value:
        return "Time not recorded"
    return datetime.fromtimestamp(int(value)).astimezone().strftime("%b %d, %Y · %I:%M %p").replace(" 0", " ")


def _duration_label(seconds):
    seconds = max(0, int(seconds or 0))
    hours, remainder = divmod(seconds, 3600)
    minutes = remainder // 60
    return f"{hours}h {minutes:02d}m" if hours else f"{minutes}m"


def _datetime_input(value):
    if not value:
        return ""
    return datetime.fromtimestamp(int(value)).astimezone().strftime("%Y-%m-%dT%H:%M")


def _epoch(value):
    """Accept browser datetime-local values without leaking them into SQL."""
    if value in (None, ""):
        return None
    try:
        if str(value).isdigit():
            return int(value)
        parsed = datetime.fromisoformat(str(value))
        if parsed.tzinfo is None:
            parsed = parsed.astimezone()
        return int(parsed.timestamp())
    except (TypeError, ValueError, OverflowError):
        raise PublicInputError("Choose a valid date and time.")


def _decorate_labels(item):
    item["marker_type_label"] = MARKER_TYPE_LABELS.get(
        item.get("marker_type"), "Moment"
    )
    item["format_label"] = PROJECT_FORMAT_LABELS.get(
        item.get("format"), "Other"
    )
    item["status_label"] = PROJECT_STATUS_LABELS.get(
        item.get("status"), str(item.get("status") or "Planned").replace("_", " ").title()
    )
    return item


def owned_journey(db, user_id, run_id):
    if not run_id:
        return None
    return db.execute(text("""
        SELECT id, session_token, build_name, game, game_mode, started_at, ended_at,
               COALESCE(death_count,0) AS death_count, last_attempted_boss
        FROM sl_collection_sessions
        WHERE id=:run_id AND user_id=:user_id
          AND COALESCE(is_archived,0) != 2
        LIMIT 1
    """), {"run_id": int(run_id), "user_id": user_id}).mappings().first()


def load_journeys(db, user_id, limit=50):
    rows = db.execute(text("""
        SELECT s.id, s.session_token, s.build_name, s.game, s.game_mode,
               s.started_at, s.ended_at, s.build_id,
               COALESCE(s.death_count,0) AS death_count,
               s.last_attempted_boss,
               COALESCE(eb.share_token, vb.share_token) AS build_share_token,
               COALESCE(eb.name, vb.name, s.build_name) AS linked_build_name
        FROM sl_collection_sessions s
        LEFT JOIN sl_err_builds eb
          ON s.game_mode='err' AND eb.id=s.build_id AND eb.user_id=s.user_id
        LEFT JOIN sl_er_builds vb
          ON COALESCE(s.game_mode,'vanilla')!='err'
         AND vb.id=s.build_id AND vb.user_id=s.user_id
        WHERE s.user_id=:user_id AND COALESCE(s.is_archived,0) != 2
        ORDER BY COALESCE(ended_at, 9999999999) DESC, started_at DESC LIMIT :limit
    """), {"user_id": user_id, "limit": limit}).mappings().all()
    journeys = []
    for row in rows:
        item = dict(row)
        # Journey rows intentionally retain the name captured when play began,
        # but CreatorOS is a current workspace. Prefer the linked build's live
        # name whenever that build still exists; retain the snapshot only when
        # the source build has been deleted.
        item["historical_build_name"] = item.get("build_name")
        item["build_name"] = (
            item.get("linked_build_name") or item.get("build_name")
            or "Untitled Build"
        )
        item["is_active"] = item.get("ended_at") is None
        item["started_label"] = _time_label(item.get("started_at"))
        item["game_label"] = (
            "Elden Ring Reforged"
            if item.get("game_mode") == "err"
            else str(item.get("game") or "Game").replace("_", " ").title()
        )
        journeys.append(item)
    return journeys


def load_play_sessions(db, user_id, limit=100):
    table_exists = db.execute(text("""
        SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=DATABASE()
        AND table_name='sl_run_play_sessions'
    """)).scalar()
    if not table_exists:
        return []
    rows = db.execute(text("""
        SELECT ps.id, ps.public_id, ps.run_id, ps.status, ps.started_at,
               ps.ended_at, ps.source, ps.tracking_health,
               GREATEST(COALESCE(ps.death_count_end,ps.death_count_start)-ps.death_count_start,0) AS deaths,
               GREATEST(COALESCE(ps.bosses_defeated_end,ps.bosses_defeated_start)-ps.bosses_defeated_start,0) AS bosses_defeated,
               GREATEST(COALESCE(ps.tracked_seconds_end,ps.tracked_seconds_start)-ps.tracked_seconds_start,0) AS tracked_seconds,
               ps.session_longest_life_seconds,
               s.session_token AS journey_token,
               COALESCE(eb.name, vb.name, s.build_name) AS journey_name,
               s.game, s.game_mode, csr.state AS review_state,
               EXISTS(
                 SELECT 1 FROM creator_project_sources cps
                 WHERE cps.user_id=:uid AND cps.source_type='play_session'
                   AND cps.source_id=ps.id
               ) AS used_in_project
        FROM sl_run_play_sessions ps JOIN sl_collection_sessions s
          ON s.id=ps.run_id AND s.user_id=ps.user_id
        LEFT JOIN sl_err_builds eb
          ON s.game_mode='err' AND eb.id=s.build_id AND eb.user_id=s.user_id
        LEFT JOIN sl_er_builds vb
          ON COALESCE(s.game_mode,'vanilla')!='err'
         AND vb.id=s.build_id AND vb.user_id=s.user_id
        LEFT JOIN creator_session_reviews csr
          ON csr.play_session_id=ps.id AND csr.user_id=ps.user_id
        WHERE ps.user_id=:uid AND COALESCE(s.is_archived,0) != 2
        ORDER BY ps.started_at DESC LIMIT :limit
    """), {"uid": user_id, "limit": limit}).mappings().all()
    sessions = []
    for row in rows:
        item = dict(row)
        item["started_label"] = _time_label(item.get("started_at"))
        item["duration_label"] = _duration_label(item.get("tracked_seconds"))
        item["status_label"] = str(item.get("status") or "recorded").replace("_", " ").title()
        # Listener handshakes often produce a few seconds of telemetry without
        # an actual sitting. Do not promote those rows as source material.
        item["has_activity"] = bool(
            int(item.get("tracked_seconds") or 0) >= 60
            or item.get("deaths") or item.get("bosses_defeated")
        )
        sessions.append(item)
    return sessions


def load_session_story(db, user_id, session):
    """Return recorded evidence for one sitting; never manufacture a narrative."""
    from app.questlog_web.soulslike_play_sessions import load_owned_play_sessions

    rich = next((item for item in load_owned_play_sessions(
        db, user_id, session["journey_token"]
    ) if item["id"] == session["public_id"]), None)
    if not rich:
        return session
    database_id = session["id"]
    current_journey_name = session.get("journey_name")
    session.update(rich)
    session["id"] = database_id
    session["public_id"] = rich["id"]
    session["journey_token"] = rich["run_token"]
    session["journey_name"] = current_journey_name or rich["run_name"]
    session["started_label"] = _time_label(rich["started_at"])
    session["duration_label"] = rich["metrics"]["tracked_play_label"]
    session["deaths"] = rich["metrics"]["deaths"]
    session["bosses_defeated"] = rich["metrics"]["bosses_defeated"]
    timeline = []
    for build in rich.get("builds") or []:
        timeline.append({
            "at": int(build.get("starts_at") or rich["started_at"]),
            "kind": "Build", "title": build.get("name") or "Build snapshot",
            "detail": build.get("class_name") or "Build used during this session",
        })
    evidence_end = rich["ended_at"] or int(time.time())
    deaths = db.execute(text("""
        SELECT boss_name,area_name,died_at,life_duration_sec
        FROM sl_death_events WHERE session_id=:run
          AND died_at BETWEEN :started AND :ended ORDER BY died_at
    """), {"run": session["run_id"], "started": rich["started_at"],
             "ended": evidence_end}).mappings().all()
    for death in deaths:
        place = death.get("boss_name") or death.get("area_name") or "Unattributed encounter"
        timeline.append({
            "at": death["died_at"], "kind": "Death", "title": place,
            "detail": f"Life lasted {_duration_label(death.get('life_duration_sec'))}.",
        })
    clears = db.execute(text("""
        SELECT boss_name,defeated_at FROM sl_session_bosses
        WHERE session_id=:run AND is_defeated=1
          AND defeated_at BETWEEN :started AND :ended ORDER BY defeated_at
    """), {"run": session["run_id"], "started": rich["started_at"],
             "ended": evidence_end}).mappings().all()
    for clear in clears:
        timeline.append({
            "at": clear["defeated_at"], "kind": "Boss clear",
            "title": clear.get("boss_name") or "Recorded boss",
            "detail": "QuestLog recorded this clear during the session.",
        })
    markers = db.execute(text("""
        SELECT id,marker_type,note,occurred_at_ms FROM creator_markers
        WHERE user_id=:uid AND play_session_id=:sid
        ORDER BY occurred_at_ms
    """), {"uid": user_id, "sid": session["id"]}).mappings().all()
    for marker in markers:
        timeline.append({
            "at": int(marker["occurred_at_ms"] / 1000), "kind": "Captured moment",
            "title": MARKER_TYPE_LABELS.get(marker["marker_type"], "Moment"),
            "detail": marker.get("note") or "No note was added.",
        })
    media = db.execute(text("""
        SELECT id,public_id,title,provider,asset_type,external_id,public_url,
               thumbnail_url,occurred_at,vod_offset_seconds
        FROM creator_media_assets WHERE user_id=:uid AND play_session_id=:sid
          AND state!='deleted'
        ORDER BY occurred_at
    """), {"uid": user_id, "sid": session["id"]}).mappings().all()
    session["media"] = [dict(item) for item in media]
    for asset in media:
        offset = asset.get("vod_offset_seconds")
        timeline.append({
            "at": int(asset.get("occurred_at") or rich["started_at"]),
            "kind": f"{str(asset.get('provider') or 'Source').title()} {str(asset.get('asset_type') or 'media').title()}",
            "title": asset.get("title") or "Captured media",
            "detail": f"Source time {int(offset) // 60}:{int(offset) % 60:02d}" if offset is not None else "Linked source media",
            "url": asset.get("public_url"),
        })
    for event in timeline:
        event["time_label"] = _time_label(event["at"])
        event["offset_seconds"] = max(0, int(event["at"]) - int(rich["started_at"]))
        event["offset_label"] = _duration_label(event["offset_seconds"])
    session["timeline"] = sorted(timeline, key=lambda item: item["at"])
    candidates = []

    def encounter_key(value):
        return str(value or "").split(" (", 1)[0].strip().casefold()

    death_rows = [dict(item) for item in deaths]
    clear_names = {encounter_key(item.get("boss_name")) for item in clears}
    for clear in clears:
        boss = clear.get("boss_name") or "this boss"
        attempts = sum(
            1 for death in death_rows
            if encounter_key(death.get("boss_name")) == encounter_key(boss)
            and int(death.get("died_at") or 0) <= int(clear["defeated_at"])
        )
        title = f"How I finally beat {boss}"
        why = f"QuestLog recorded the clear after {attempts} failed attempt{'s' if attempts != 1 else ''} in this chapter."
        candidates.append({
            "kind": "Boss clear", "score": min(99, 90 + min(attempts, 9)),
            "at": int(clear["defeated_at"]), "title": title, "why": why,
            "format": "short" if attempts < 3 else "video",
        })
    grouped_deaths = {}
    for death in death_rows:
        boss = death.get("boss_name") or death.get("area_name") or "Unknown encounter"
        key = encounter_key(boss)
        group = grouped_deaths.setdefault(key, {"label": boss, "attempts": []})
        group["attempts"].append(death)
    for boss_key, group in grouped_deaths.items():
        boss = group["label"]
        attempts = group["attempts"]
        if len(attempts) < 3 or boss_key in clear_names or boss_key == "unknown encounter":
            continue
        candidates.append({
            "kind": "Attempt streak", "score": min(89, 65 + len(attempts)),
            "at": int(attempts[-1]["died_at"]),
            "title": f"The wall: {boss}",
            "why": f"This chapter contains {len(attempts)} recorded attempts. The struggle may be the story, even without a clear.",
            "format": "video",
        })
    for marker in markers:
        candidates.append({
            "kind": "Creator marker", "score": 96,
            "at": int(marker["occurred_at_ms"] / 1000),
            "title": marker.get("note") or MARKER_TYPE_LABELS.get(marker["marker_type"], "Marked moment"),
            "why": "You marked this while the context was fresh.",
            "format": "short", "marker_id": marker["id"],
        })
    for asset in media:
        if asset.get("asset_type") not in {"clip", "short", "short_candidate"}:
            continue
        candidates.append({
            "kind": "Existing clip", "score": 88,
            "at": int(asset.get("occurred_at") or rich["started_at"]),
            "title": asset.get("title") or "Review this clip",
            "why": "A real clip already exists inside this gameplay chapter.",
            "format": "short", "media_id": asset["id"],
        })
    for candidate in candidates:
        candidate["offset_seconds"] = max(0, candidate["at"] - int(rich["started_at"]))
        candidate["offset_label"] = _duration_label(candidate["offset_seconds"])
        candidate["window_start"] = max(0, candidate["offset_seconds"] - 75)
        candidate["window_end"] = candidate["offset_seconds"] + 45
    session["moment_candidates"] = sorted(
        candidates, key=lambda item: (-item["score"], item["at"])
    )
    return session


def load_dashboard(db, user_id, *, journey_token=None, session_public_id=None,
                   media_public_id=None, capture_public_id=None,
                   stream_public_id=None, project_public_id=None, search=None,
                   calendar_mode="month", calendar_date=None):
    operating = load_operating_system(db, user_id)
    operating["clip_reel"] = (
        load_clip_reel(db, user_id)
        if clip_reel_schema_available(db) else empty_clip_reel()
    )
    operating["focus_cycles"] = load_focus_cycles(db, user_id, domain="creator")
    journeys = load_journeys(db, user_id)
    play_sessions = load_play_sessions(db, user_id)
    selected_journey = next((item for item in journeys if item["session_token"] == journey_token), None)
    visible_sessions = [
        item for item in play_sessions
        if not selected_journey or item["run_id"] == selected_journey["id"]
    ]
    selected_session = next(
        (item for item in visible_sessions if item["public_id"] == session_public_id),
        None,
    )
    if selected_session:
        selected_session = load_session_story(db, user_id, selected_session)
    selected_media = next(
        (item for item in operating["media"] if item["public_id"] == media_public_id),
        None,
    )
    selected_capture = next(
        (item for item in operating["captures"] if item["public_id"] == capture_public_id),
        None,
    )
    streams = [_decorate_labels(dict(row)) for row in db.execute(text("""
        SELECT cs.*, s.build_name AS journey_name, s.last_attempted_boss,
               EXISTS(
                 SELECT 1 FROM creator_capture_items direct_idea
                 WHERE direct_idea.user_id=cs.user_id
                   AND direct_idea.source_type='stream'
                   AND direct_idea.source_id=cs.id
                   AND direct_idea.title=cs.title
                   AND direct_idea.state!='discarded'
               ) AS has_direct_idea
        FROM creator_streams cs LEFT JOIN sl_collection_sessions s
          ON s.id=cs.run_id AND s.user_id=cs.user_id
        WHERE cs.user_id=:uid ORDER BY COALESCE(cs.scheduled_at,cs.created_at) DESC LIMIT 500
    """), {"uid": user_id}).mappings().all()]
    for stream in streams:
        stream["scheduled_label"] = _time_label(stream.get("scheduled_at"))
        stream["scheduled_input"] = _datetime_input(stream.get("scheduled_at"))
        duration_minutes = int(stream.get("duration_minutes") or 0)
        stream["duration_hours"] = duration_minutes / 60 if duration_minutes else ""
        stream["duration_label"] = (
            f"{duration_minutes / 60:g} hr" if duration_minutes else None
        )
        stream["kind_label"] = CALENDAR_KIND_LABELS.get(stream.get("kind"), "Calendar block")
        stream["recurrence_label"] = None
        if stream.get("recurrence_frequency"):
            interval = int(stream.get("recurrence_interval") or 1)
            frequency = stream["recurrence_frequency"]
            frequency_label = {
                "daily": "day", "weekly": "week", "monthly": "month",
            }.get(frequency, frequency)
            cadence = (
                f"Every {frequency_label}"
                if interval == 1 else f"Every {interval} {frequency_label}s"
            )
            stream["recurrence_label"] = (
                f"{cadence} · {int(stream.get('recurrence_position') or 1)} "
                f"of {int(stream.get('recurrence_total') or 1)}"
            )
        stream["ai_context"] = {
            "objective": stream.get("title"),
            "definition_of_done": stream.get("definition_of_done"),
            "block_type": stream["kind_label"],
            "platform": stream.get("platform"),
            "scheduled_at": stream.get("scheduled_at"),
            "planned_minutes": duration_minutes or None,
            "journey": stream.get("journey_name"),
            "preparation_notes": stream.get("notes"),
        }
    selected_plan = next(
        (item for item in streams if item["public_id"] == stream_public_id),
        None,
    )
    inbox = [_decorate_labels(dict(row)) for row in db.execute(text("""
        SELECT i.id AS inbox_id, i.state, i.suggested_format, m.*,
               m.id AS marker_id,
               cs.title AS stream_title, s.build_name AS journey_name
        FROM creator_inbox_items i JOIN creator_markers m ON m.id=i.marker_id AND m.user_id=i.user_id
        LEFT JOIN creator_streams cs ON cs.id=m.stream_id AND cs.user_id=i.user_id
        LEFT JOIN sl_collection_sessions s ON s.id=m.run_id AND s.user_id=i.user_id
        WHERE i.user_id=:uid AND i.state IN ('new','reviewed')
        ORDER BY m.occurred_at_ms DESC LIMIT 100
    """), {"uid": user_id}).mappings().all()]
    from .recording_inbox import enrich_recording_inbox
    enrich_recording_inbox(db, user_id, inbox)
    projects = [_decorate_labels(dict(row)) for row in db.execute(text("""
        SELECT p.*,ar.ladder_stage,ar.viewer_next_step,ar.destination_url,
               COUNT(ps.id) AS source_count FROM creator_projects p
        LEFT JOIN creator_project_sources ps ON ps.project_id=p.id
        LEFT JOIN creator_project_audience_routes ar
          ON ar.project_id=p.id AND ar.user_id=p.user_id
        WHERE p.user_id=:uid GROUP BY p.id ORDER BY p.updated_at DESC LIMIT 50
    """), {"uid": user_id}).mappings().all()]
    project_sources = [dict(row) for row in db.execute(text("""
        SELECT cps.*,ma.title AS media_title,ci.title AS capture_title,
               cs.title AS stream_title,cm.note AS marker_title,
               ps.started_at AS session_started_at,s.build_name AS journey_name
        FROM creator_project_sources cps
        LEFT JOIN creator_media_assets ma
          ON cps.source_type='media' AND ma.id=cps.source_id AND ma.user_id=cps.user_id
        LEFT JOIN creator_capture_items ci
          ON cps.source_type='capture' AND ci.id=cps.source_id AND ci.user_id=cps.user_id
        LEFT JOIN creator_streams cs
          ON cps.source_type='stream' AND cs.id=cps.source_id AND cs.user_id=cps.user_id
        LEFT JOIN creator_markers cm
          ON cps.source_type='marker' AND cm.id=cps.source_id AND cm.user_id=cps.user_id
        LEFT JOIN sl_run_play_sessions ps
          ON cps.source_type='play_session' AND ps.id=cps.source_id AND ps.user_id=cps.user_id
        LEFT JOIN sl_collection_sessions s
          ON s.id=ps.run_id AND s.user_id=ps.user_id
        WHERE cps.user_id=:uid ORDER BY cps.created_at DESC,cps.id DESC
    """), {"uid": user_id}).mappings().all()]
    source_labels = {
        "media": "Clip or recording", "capture": "Idea", "stream": "Calendar plan",
        "marker": "Marked moment", "play_session": "Gameplay chapter",
    }
    for source in project_sources:
        source["type_label"] = source_labels.get(source["source_type"], "Source")
        source["title"] = (
            source.get("media_title") or source.get("capture_title")
            or source.get("stream_title") or source.get("marker_title")
            or source.get("journey_name") or source["type_label"]
        )
        source["detail"] = (
            _time_label(source.get("session_started_at"))
            if source.get("session_started_at") else None
        )
    publications = [dict(row) for row in db.execute(text("""
        SELECT cp.* FROM creator_publications cp
        JOIN creator_projects p ON p.id=cp.project_id AND p.user_id=cp.user_id
        WHERE cp.user_id=:uid ORDER BY cp.published_at DESC
    """), {"uid": user_id}).mappings().all()]
    for publication in publications:
        publication["published_label"] = _time_label(publication.get("published_at"))
    by_project = {}
    for publication in publications:
        by_project.setdefault(publication["project_id"], []).append(publication)
    for project in projects:
        project["publications"] = by_project.get(project["id"], [])
        project["updated_label"] = _time_label(project.get("updated_at"))
        project["tasks"] = [task for task in operating["tasks"] if task["project_id"] == project["id"]]
        project["sources"] = [source for source in project_sources if source["project_id"] == project["id"]]
    selected_project = next(
        (item for item in projects if item["public_id"] == project_public_id),
        None,
    )
    ladder_counts = {
        stage["key"]: sum(1 for project in projects if project.get("ladder_stage") == stage["key"])
        for stage in AUDIENCE_LADDER
    }
    audience_ladder = [dict(stage, project_count=ladder_counts[stage["key"]]) for stage in AUDIENCE_LADDER]
    activity_sessions = [item for item in visible_sessions if item["has_activity"]]
    tracking_only_sessions = [item for item in visible_sessions if not item["has_activity"]]
    journey_groups = []
    for journey in journeys:
        chapters = [
            item for item in play_sessions
            if item["run_id"] == journey["id"] and item["has_activity"]
        ]
        journey_groups.append({
            **journey,
            "sessions": chapters,
            "session_count": len(chapters),
            "tracked_seconds": sum(int(item.get("tracked_seconds") or 0) for item in chapters),
            "duration_label": _duration_label(sum(int(item.get("tracked_seconds") or 0) for item in chapters)),
            "session_deaths": sum(int(item.get("deaths") or 0) for item in chapters),
            "bosses_defeated": sum(int(item.get("bosses_defeated") or 0) for item in chapters),
            "used_sessions": sum(1 for item in chapters if item.get("used_in_project")),
            "media_count": sum(1 for item in operating["media"] if item.get("run_id") == journey["id"]),
        })
    active_projects = [item for item in projects if item.get("status") not in {"published", "archived"}]
    disconnected_projects = [item for item in active_projects if not item.get("ladder_stage")]
    missing_viewer_steps = [
        item for item in active_projects
        if item.get("ladder_stage") and not item.get("viewer_next_step")
    ]
    planned_streams = [item for item in streams if item.get("status") in {"planned", "ready"}]
    pending_sessions = [
        item for item in activity_sessions
        if not item.get("used_in_project")
        and item.get("review_state") not in {"reviewed", "dismissed", "converted"}
    ]
    now = int(time.time())
    week_end = now + (7 * 86400)
    weekly_streams = [item for item in planned_streams if item.get("scheduled_at") and now <= int(item["scheduled_at"]) <= week_end]
    weekly_projects = [item for item in active_projects if item.get("due_at") and int(item["due_at"]) <= week_end]
    for project in projects:
        project["due_label"] = _time_label(project.get("due_at"))
        project["due_input"] = _datetime_input(project.get("due_at"))
    local_now = datetime.now().astimezone()
    try:
        anchor_date = datetime.strptime(str(calendar_date or ""), "%Y-%m-%d").date()
    except ValueError:
        anchor_date = local_now.date()
    calendar_mode = calendar_mode if calendar_mode in {"month", "week", "agenda"} else "month"
    anchor = datetime.combine(anchor_date, datetime.min.time()).astimezone()
    if calendar_mode == "month":
        first_of_month = anchor.replace(day=1)
        calendar_start = first_of_month - timedelta(days=first_of_month.weekday())
        calendar_day_count = 42
        previous_anchor = (first_of_month - timedelta(days=1)).replace(day=1)
        next_anchor = first_of_month + relativedelta(months=1)
        calendar_label = first_of_month.strftime("%B %Y")
    elif calendar_mode == "week":
        calendar_start = anchor - timedelta(days=anchor.weekday())
        calendar_day_count = 7
        previous_anchor = anchor - timedelta(days=7)
        next_anchor = anchor + timedelta(days=7)
        calendar_label = (
            f"{calendar_start.strftime('%b %-d')} to "
            f"{(calendar_start + timedelta(days=6)).strftime('%b %-d, %Y')}"
        )
    else:
        calendar_start = anchor
        calendar_day_count = 7
        previous_anchor = anchor - timedelta(days=7)
        next_anchor = anchor + timedelta(days=7)
        calendar_label = (
            f"{calendar_start.strftime('%b %-d')} to "
            f"{(calendar_start + timedelta(days=6)).strftime('%b %-d, %Y')}"
        )
    calendar_end = calendar_start + timedelta(days=calendar_day_count)
    learning_day_keys = set()
    learning_table_exists = db.execute(text("""
        SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=DATABASE()
          AND table_name='learning_study_plans'
    """)).scalar()
    if learning_table_exists:
        learning_epochs = db.execute(text("""
            SELECT scheduled_at FROM learning_study_plans
            WHERE user_id=:uid AND scheduled_at>=:start AND scheduled_at<:end
              AND status NOT IN ('cancelled','skipped')
        """), {"uid": user_id, "start": int(calendar_start.timestamp()),
                 "end": int(calendar_end.timestamp())}).scalars().all()
        learning_day_keys = {
            datetime.fromtimestamp(int(value)).astimezone().date().isoformat()
            for value in learning_epochs if value
        }
    calendar_days = []
    for day_index in range(calendar_day_count):
        day_start = calendar_start + timedelta(days=day_index)
        day_end = day_start + timedelta(days=1)
        start_epoch = int(day_start.timestamp())
        end_epoch = int(day_end.timestamp())
        events = []
        for stream in streams:
            scheduled = int(stream.get("scheduled_at") or 0)
            if stream.get("status") != "cancelled" and start_epoch <= scheduled < end_epoch:
                events.append({
                    "event_type": stream.get("kind") or "content_work",
                    "kind": CALENDAR_KIND_LABELS.get(stream.get("kind"), "Calendar block"),
                    "title": stream.get("title") or "Untitled plan",
                    "time": datetime.fromtimestamp(scheduled).astimezone().strftime("%-I:%M %p"),
                    "duration": stream.get("duration_label"),
                    "recurrence_label": stream.get("recurrence_label"),
                    "definition_of_done": stream.get("definition_of_done"),
                    "status": stream.get("status"),
                    "public_id": stream.get("public_id"),
                    "tone": CALENDAR_KIND_TONES.get(stream.get("kind"), "fuchsia"),
                    "sort_at": scheduled,
                })
        for project in active_projects:
            due = int(project.get("due_at") or 0)
            if start_epoch <= due < end_epoch:
                events.append({
                    "event_type": "project_due", "kind": "Project due",
                    "title": project.get("title") or "Untitled project",
                    "time": datetime.fromtimestamp(due).astimezone().strftime("%-I:%M %p"),
                    "status": project.get("status"),
                    "public_id": project.get("public_id"),
                    "tone": "red", "sort_at": due,
                })
        calendar_days.append({
            "date_key": day_start.strftime("%Y-%m-%d"),
            "weekday": day_start.strftime("%a"),
            "day_number": day_start.strftime("%-d"),
            "month": day_start.strftime("%b"),
            "is_today": day_start.date() == local_now.date(),
            "is_current_month": day_start.month == anchor.month,
            "has_learning_plan": day_start.strftime("%Y-%m-%d") in learning_day_keys,
            "events": sorted(events, key=lambda item: item["sort_at"]),
        })
    upcoming_start = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    upcoming_end = upcoming_start + timedelta(days=7)
    calendar_idea_packs = build_calendar_idea_packs(
        streams, int(upcoming_start.timestamp()), int(upcoming_end.timestamp())
    )
    calendar_idea_sources = build_calendar_idea_sources(
        streams, int(local_now.timestamp()),
    )
    segment_notes = [dict(row) for row in db.execute(text("""
        SELECT stream_id,segment_key,notes,updated_at
        FROM creator_stream_segment_notes
        WHERE user_id=:uid
    """), {"uid": user_id}).mappings().all()]
    segment_note_map = {
        (int(item["stream_id"]), item["segment_key"]): item.get("notes") or ""
        for item in segment_notes
    }
    for pack in calendar_idea_packs:
        for category in pack["categories"]:
            for idea in category["ideas"]:
                idea["creator_notes"] = segment_note_map.get(
                    (int(pack["stream_id"]), idea["segment_key"]), ""
                )
    capacity_summary = None
    if operating.get("workspace"):
        capacity_start = anchor - timedelta(days=anchor.weekday())
        week_start_epoch = int(capacity_start.timestamp())
        week_end_epoch = int((capacity_start + timedelta(days=7)).timestamp())
        week_plans = [
            item for item in streams
            if item.get("status") != "cancelled"
            and week_start_epoch <= int(item.get("scheduled_at") or 0) < week_end_epoch
        ]
        allocated_minutes = sum(int(item.get("duration_minutes") or 0) for item in week_plans)
        capacity_minutes = int(operating["workspace"].get("weekly_capacity_hours") or 0) * 60
        remaining_minutes = capacity_minutes - allocated_minutes
        planned_kinds = {kind: sum(1 for item in week_plans if item.get("kind") == kind)
                         for kind in CALENDAR_KIND_LABELS}
        suggestions = []
        if remaining_minutes < 0:
            suggestions.append(
                f"Reduce or move {abs(remaining_minutes) / 60:g} planned hours. "
                "A sustainable plan matters more than forcing every goal into the next seven days."
            )
        else:
            if int(operating["workspace"].get("weekly_stream_goal") or 0) > planned_kinds["stream"]:
                suggestions.append("Add a focused live block with a clear viewer promise.")
            if (int(operating["workspace"].get("weekly_long_goal") or 0)
                    or int(operating["workspace"].get("weekly_short_goal") or 0)) \
                    and not planned_kinds["content_work"]:
                suggestions.append(
                    "Reserve content work time to turn a strong stream segment into a complete story."
                )
            if int(operating["workspace"].get("weekly_community_goal") or 0) \
                    and not planned_kinds["community"]:
                suggestions.append(
                    "Reserve a community block for replies, follow-ups, or collaboration outreach."
                )
        capacity_summary = {
            "period_label": (
                f"{capacity_start.strftime('%b %-d')} to "
                f"{(capacity_start + timedelta(days=6)).strftime('%b %-d')}"
            ),
            "capacity_hours": capacity_minutes / 60,
            "allocated_hours": allocated_minutes / 60,
            "remaining_hours": remaining_minutes / 60,
            "overage_hours": abs(min(0, remaining_minutes)) / 60,
            "is_over": remaining_minutes < 0,
            "suggestions": suggestions[:3],
        }
    calendar_feed = db.execute(text("""
        SELECT token,created_at,updated_at FROM creator_calendar_feeds
        WHERE user_id=:uid LIMIT 1
    """), {"uid": user_id}).mappings().first()
    reminders = []
    stalled = [item for item in active_projects if int(item.get("updated_at") or now) < now - (14 * 86400)]
    if pending_sessions:
        reminders.append(f"{len(pending_sessions)} gameplay session{'s' if len(pending_sessions) != 1 else ''} still need review")
    if stalled:
        reminders.append(f"{len(stalled)} project{'s have' if len(stalled) != 1 else ' has'} not moved in two weeks")
    unscheduled = [item for item in planned_streams if not item.get("scheduled_at")]
    if unscheduled:
        reminders.append(f"{len(unscheduled)} stream or recording plan{'s need' if len(unscheduled) != 1 else ' needs'} a date")
    local_week_now = datetime.fromtimestamp(now).astimezone()
    local_week_start = (
        local_week_now - timedelta(days=local_week_now.weekday())
    ).replace(hour=0, minute=0, second=0, microsecond=0)
    week_start = int(local_week_start.timestamp())
    week_end = int((local_week_start + timedelta(days=7)).timestamp())
    week_label = (
        f"{local_week_start.strftime('%b %-d')} to "
        f"{(local_week_start + timedelta(days=6)).strftime('%b %-d')}"
    )
    workspace = operating.get("workspace") or {}
    published_rows = db.execute(text("""
        SELECT p.format,COUNT(*) AS total FROM creator_publications cp
        JOIN creator_projects p ON p.id=cp.project_id AND p.user_id=cp.user_id
        WHERE cp.user_id=:uid AND cp.published_at>=:week_start GROUP BY p.format
    """), {"uid": user_id, "week_start": week_start}).mappings().all()
    published_by_format = {row["format"]: int(row["total"]) for row in published_rows}
    completed_streams = int(db.execute(text("""
        SELECT COUNT(*) FROM creator_streams WHERE user_id=:uid AND kind='stream'
          AND status='completed'
          AND COALESCE(ended_at,updated_at)>=:week_start
    """), {"uid": user_id, "week_start": week_start}).scalar() or 0)
    planned_streams_this_week = int(db.execute(text("""
        SELECT COUNT(*) FROM creator_streams
        WHERE user_id=:uid AND kind='stream' AND status IN ('planned','ready','live')
          AND scheduled_at>=:week_start AND scheduled_at<:week_end
    """), {"uid": user_id, "week_start": week_start, "week_end": week_end}).scalar() or 0)
    planned_project_rows = db.execute(text("""
        SELECT format,COUNT(*) AS total FROM creator_projects
        WHERE user_id=:uid AND status NOT IN ('published','archived')
          AND due_at>=:week_start AND due_at<:week_end GROUP BY format
    """), {"uid": user_id, "week_start": week_start,
             "week_end": week_end}).mappings().all()
    planned_by_format = {row["format"]: int(row["total"]) for row in planned_project_rows}
    community_actions = int(db.execute(text("""
        SELECT COUNT(*) FROM creator_routine_checks c JOIN creator_routines r ON r.id=c.routine_id
        WHERE c.user_id=:uid AND c.completed_at>=:week_start AND r.title LIKE '%community%'
    """), {"uid": user_id, "week_start": week_start}).scalar() or 0)
    community_actions += int(db.execute(text("""
        SELECT COUNT(*) FROM creator_streams
        WHERE user_id=:uid AND kind='community' AND status='completed'
          AND COALESCE(ended_at,updated_at)>=:week_start
    """), {"uid": user_id, "week_start": week_start}).scalar() or 0)
    planned_community_this_week = int(db.execute(text("""
        SELECT COUNT(*) FROM creator_streams
        WHERE user_id=:uid AND kind='community' AND status IN ('planned','ready','live')
          AND scheduled_at>=:week_start AND scheduled_at<:week_end
    """), {"uid": user_id, "week_start": week_start, "week_end": week_end}).scalar() or 0)
    routine_checkins_this_week = int(db.execute(text("""
        SELECT COUNT(*) FROM creator_routine_checks
        WHERE user_id=:uid AND completed_at>=:week_start AND completed_at<:week_end
    """), {"uid": user_id, "week_start": week_start, "week_end": week_end}).scalar() or 0)
    operating["commitments"] = []
    operating["rhythm_guidance"] = None
    if operating.get("workspace"):
        operating["commitments"] = [
            {"key": "stream", "label": "Live experiences", "done": completed_streams,
             "planned": planned_streams_this_week, "done_label": "completed",
             "goal": int(workspace.get("weekly_stream_goal") or 0)},
            {"key": "long", "label": "Long-form stories",
             "done": published_by_format.get("video", 0) + published_by_format.get("guide", 0),
             "planned": planned_by_format.get("video", 0) + planned_by_format.get("guide", 0),
             "done_label": "published",
             "goal": int(workspace.get("weekly_long_goal") or 0)},
            {"key": "short", "label": "Discovery pieces",
             "done": published_by_format.get("short", 0) + published_by_format.get("clip", 0)
                     + published_by_format.get("social_post", 0),
             "planned": planned_by_format.get("short", 0) + planned_by_format.get("clip", 0)
                        + planned_by_format.get("social_post", 0),
             "done_label": "published",
             "goal": int(workspace.get("weekly_short_goal") or 0)},
            {"key": "community", "label": "Community touchpoints", "done": community_actions,
             "planned": planned_community_this_week, "done_label": "completed",
             "goal": int(workspace.get("weekly_community_goal") or 0)},
        ]
        for commitment in operating["commitments"]:
            commitment["remaining"] = max(0, commitment["goal"] - commitment["done"])
        missing = [item for item in operating["commitments"] if item["remaining"]]
        if missing:
            priority = next((item for key in ("long", "short", "stream", "community")
                             for item in missing if item["key"] == key), missing[0])
            recovery = {
                "long": ("Move one story forward", "Open your closest active project and finish its smallest next action.", "projects"),
                "short": ("Create one complete discovery story", "Review a strong source and shape one mini story that leads somewhere deeper.", "workbench"),
                "stream": ("Plan the next live experience", "Give the stream a clear promise and one segment worth preserving.", "calendar"),
                "community": ("Reconnect with people", "Schedule one reply, follow-up, Discord conversation, or aligned collaboration.", "calendar"),
            }[priority["key"]]
            if priority["key"] == "long" and not active_projects:
                recovery = (
                    "Choose one idea worth producing",
                    "Develop one real idea into a deliverable with a viewer promise and first action.",
                    "ideas",
                )
            operating["rhythm_guidance"] = {
                "title": recovery[0], "detail": recovery[1], "view": recovery[2],
                "label": f"{priority['remaining']} {priority['label'].lower()} still planned",
            }
    search_query = _clean(search, 120)
    search_results = []
    if search_query:
        needle = search_query.casefold()
        candidates = (
            [("Inbox", item, item.get("title"), item.get("body")) for item in operating["captures"]]
            + [("Project", item, item.get("title"), item.get("promise") or item.get("notes")) for item in projects]
            + [("Source", item, item.get("title"), item.get("provider_label")) for item in operating["media"]]
        )
        for kind, item, title_value, detail_value in candidates:
            haystack = f"{title_value or ''} {detail_value or ''}".casefold()
            if needle in haystack:
                search_results.append({"kind": kind, "title": title_value or "Untitled",
                                       "detail": detail_value or "", "item": item})
    next_action = None
    incomplete_routines = []
    for item in operating["routines"]:
        if item["completed"]:
            continue
        if item["title"] == "Move one project forward" and not active_projects:
            continue
        if item["title"] == "Repurpose one strong source" and not operating["media"]:
            continue
        if item["title"] == "Review captured intent" and not (operating["captures"] or inbox):
            continue
        incomplete_routines.append(item)
    if operating["tasks"]:
        next_action = {"kind": "task", "label": operating["tasks"][0]["title"],
                       "detail": f"Next action for {operating['tasks'][0]['project_title']}",
                       "task": operating["tasks"][0]}
    elif operating["captures"] or inbox:
        waiting = len(operating["captures"]) + len(inbox)
        next_action = {"kind": "inbox", "label": "Process captured material",
                       "detail": f"{waiting} item{'s' if waiting != 1 else ''} waiting for a decision"}
    elif incomplete_routines:
        next_action = {"kind": "routine", "label": incomplete_routines[0]["title"],
                       "detail": incomplete_routines[0].get("description") or "Keep your operating rhythm moving",
                       "scope_label": "Habit check-in for today",
                       "routine": incomplete_routines[0]}
    elif active_projects:
        next_action = {"kind": "project", "label": "Define the next action",
                       "detail": active_projects[0].get("title") or "Untitled project"}
    result = {
        "schema_version": SCHEMA_VERSION,
        "journeys": journeys,
        "selected_journey": selected_journey,
        "play_sessions": visible_sessions,
        "activity_sessions": activity_sessions,
        "tracking_only_sessions": tracking_only_sessions,
        "journey_groups": journey_groups,
        "selected_session": selected_session,
        "selected_media": selected_media,
        "selected_capture": selected_capture,
        "selected_plan": selected_plan,
        "selected_project": selected_project,
        "pending_sessions": pending_sessions,
        "streams": streams,
        "planned_streams": planned_streams,
        "weekly_streams": weekly_streams,
        "weekly_projects": weekly_projects,
        "calendar_days": calendar_days,
        "calendar_mode": calendar_mode,
        "calendar_date": anchor_date.isoformat(),
        "calendar_label": calendar_label,
        "calendar_previous_date": previous_anchor.date().isoformat(),
        "calendar_next_date": next_anchor.date().isoformat(),
        "calendar_feed": dict(calendar_feed) if calendar_feed else None,
        "calendar_kind_choices": list(CALENDAR_KIND_LABELS.items()),
        "learning_day_keys": sorted(learning_day_keys),
        "learning_days_count": len(learning_day_keys),
        "calendar_idea_packs": calendar_idea_packs,
        "calendar_idea_sources": calendar_idea_sources,
        "capacity_summary": capacity_summary,
        "unscheduled_streams": [item for item in planned_streams if not item.get("scheduled_at")],
        "unscheduled_projects": [item for item in active_projects if not item.get("due_at")],
        "reminders": reminders,
        "inbox": inbox,
        "projects": projects,
        "publications": publications,
        "active_projects": active_projects,
        "audience_ladder": audience_ladder,
        "disconnected_projects": disconnected_projects,
        "missing_viewer_steps": missing_viewer_steps,
        "next_action": next_action,
        "routine_checkins_this_week": routine_checkins_this_week,
        "week_label": week_label,
        "search_query": search_query,
        "search_results": search_results,
    }
    result.update(operating)
    return result


def _recurrence_request(payload):
    frequency = _clean(payload.get("recurrence_frequency"), 16).lower()
    if frequency in {"", "none"}:
        return None, 1, 0
    if frequency not in RECURRENCE_FREQUENCIES:
        raise PublicInputError("Choose daily, weekly, or monthly recurrence.")
    try:
        interval = int(payload.get("recurrence_interval") or 1)
        repeat_count = int(payload.get("repeat_count") or 0)
    except (TypeError, ValueError) as exc:
        raise PublicInputError("Use whole numbers for recurrence.") from exc
    if interval < 1 or interval > 12:
        raise PublicInputError("Repeat interval must be between 1 and 12.")
    if repeat_count < 1 or repeat_count > 52:
        raise PublicInputError("Choose between 1 and 52 additional occurrences.")
    return frequency, interval, repeat_count


def _recurrence_timestamp(start_epoch, frequency, interval, position):
    start = datetime.fromtimestamp(int(start_epoch)).astimezone()
    amount = interval * position
    if frequency == "daily":
        value = start + timedelta(days=amount)
    elif frequency == "weekly":
        value = start + timedelta(weeks=amount)
    else:
        value = start + relativedelta(months=amount)
    return int(value.timestamp())


def _repeat_stream_record(db, user_id, stream, frequency, interval, repeat_count):
    if not stream.get("scheduled_at"):
        raise PublicInputError("Choose a start date before making this plan repeat.")
    if stream.get("recurrence_group_id"):
        raise PublicInputError("This plan is already part of a recurring series.")
    now = int(time.time())
    group_id = _public_id()
    total = repeat_count + 1
    db.execute(text("""
        UPDATE creator_streams SET recurrence_group_id=:group,
          recurrence_frequency=:frequency,recurrence_interval=:interval,
          recurrence_position=1,recurrence_total=:total,updated_at=:now
        WHERE id=:id AND user_id=:uid
    """), {"group": group_id, "frequency": frequency, "interval": interval,
             "total": total, "now": now, "id": stream["id"], "uid": user_id})
    for position in range(2, total + 1):
        scheduled = _recurrence_timestamp(
            stream["scheduled_at"], frequency, interval, position - 1
        )
        db.execute(text("""
            INSERT INTO creator_streams
              (public_id,user_id,title,kind,platform,game_key,run_id,planned_build_id,
               status,scheduled_at,duration_minutes,recurrence_group_id,
               recurrence_frequency,recurrence_interval,recurrence_position,
               recurrence_total,definition_of_done,notes,created_at,updated_at)
            VALUES (:public,:uid,:title,:kind,:platform,:game,:run,:build,'planned',
                    :scheduled,:duration,:group,:frequency,:interval,:position,
                    :total,:definition,:notes,:now,:now)
        """), {
            "public": _public_id(), "uid": user_id, "title": stream["title"],
            "kind": stream["kind"], "platform": stream.get("platform"),
            "game": stream.get("game_key"), "run": stream.get("run_id"),
            "build": stream.get("planned_build_id"), "scheduled": scheduled,
            "duration": stream.get("duration_minutes"), "group": group_id,
            "frequency": frequency, "interval": interval, "position": position,
            "total": total, "definition": stream.get("definition_of_done"),
            "notes": stream.get("notes"), "now": now,
        })
    return group_id


def create_stream(db, user_id, payload):
    title = _clean(payload.get("title"), 200)
    if not title:
        raise PublicInputError("Give this stream or recording a title.")
    run_id = payload.get("run_id") or None
    journey = owned_journey(db, user_id, run_id) if run_id else None
    if run_id and not journey:
        raise PublicPermissionError("That journey is not available to this creator.")
    play_session_id = payload.get("play_session_id") or None
    if play_session_id:
        play_session = db.execute(text("""
            SELECT id,run_id FROM sl_run_play_sessions
            WHERE id=:id AND user_id=:uid LIMIT 1
        """), {"id": int(play_session_id), "uid": user_id}).mappings().first()
        if not play_session or (run_id and int(play_session["run_id"]) != int(run_id)):
            raise PublicPermissionError("That gameplay session does not belong to the selected journey.")
        run_id = play_session["run_id"]
        journey = owned_journey(db, user_id, run_id)
    now = int(time.time())
    public_id = _public_id()
    db.execute(text("""
        INSERT INTO creator_streams
          (public_id,user_id,title,kind,platform,game_key,run_id,play_session_id,status,scheduled_at,
           duration_minutes,definition_of_done,vod_url,notes,created_at,updated_at)
        VALUES (:public_id,:uid,:title,:kind,:platform,:game,:run_id,:play_session_id,:status,
                :scheduled,:duration,:definition,:vod,:notes,:now,:now)
    """), {"public_id": public_id, "uid": user_id, "title": title,
        "kind": payload.get("kind") if payload.get("kind") in CALENDAR_KIND_LABELS else "stream",
        "platform": _clean(payload.get("platform"), 24) or None,
        "game": (journey.get("game") if journey else _clean(payload.get("game_key"), 64)) or None,
        "run_id": int(run_id) if run_id else None,
        "play_session_id": int(play_session_id) if play_session_id else None,
        "status": "planned", "scheduled": _epoch(payload.get("scheduled_at")),
        "duration": _duration_minutes(payload.get("duration_hours")),
        "definition": _clean(
            payload.get("definition_of_done") or payload.get("notes"), 4000
        ) or None,
        "vod": _safe_url(payload.get("vod_url")),
        "notes": _clean(payload.get("notes"), 4000) or None, "now": now})
    frequency, interval, repeat_count = _recurrence_request(payload)
    if frequency:
        stream = db.execute(text(
            "SELECT * FROM creator_streams WHERE public_id=:public AND user_id=:uid"
        ), {"public": public_id, "uid": user_id}).mappings().first()
        _repeat_stream_record(db, user_id, stream, frequency, interval, repeat_count)
    return public_id


def repeat_stream(db, user_id, stream_id, payload):
    stream = db.execute(text(
        "SELECT * FROM creator_streams WHERE id=:id AND user_id=:uid"
    ), {"id": int(stream_id), "uid": user_id}).mappings().first()
    if not stream:
        raise PublicPermissionError("That calendar plan is not available to this creator.")
    frequency, interval, repeat_count = _recurrence_request(payload)
    if not frequency:
        raise PublicInputError("Choose how often this plan should repeat.")
    return _repeat_stream_record(
        db, user_id, stream, frequency, interval, repeat_count
    )


def create_marker(db, user_id, payload, *, source="web", external_event_id=None):
    marker_type = payload.get("marker_type") or "note"
    if marker_type not in MARKER_TYPES:
        raise PublicInputError("Choose a valid moment type.")
    stream_id = payload.get("stream_id") or None
    stream = None
    if stream_id:
        stream = db.execute(text("SELECT id,run_id,play_session_id,started_at FROM creator_streams WHERE id=:id AND user_id=:uid"), {"id": int(stream_id), "uid": user_id}).mappings().first()
        if not stream:
            raise PublicPermissionError("That stream is not available to this creator.")
    now_ms = int(time.time() * 1000)
    occurred = int(payload.get("occurred_at_ms") or now_ms)
    if occurred < now_ms - 366 * 86400000 or occurred > now_ms + 86400000:
        raise PublicInputError("The moment timestamp is outside the allowed range.")
    offset = payload.get("stream_offset_ms")
    if offset is None and stream and stream.get("started_at"):
        offset = max(0, occurred - int(stream["started_at"]) * 1000)
    public_id = _public_id()
    now = int(time.time())
    db.execute(text("""
        INSERT INTO creator_markers
          (public_id,user_id,stream_id,run_id,play_session_id,marker_type,note,source,
           external_event_id,occurred_at_ms,stream_offset_ms,received_at_ms,
           inbox_status,created_at,updated_at)
        VALUES (:public_id,:uid,:stream,:run,:play,:type,:note,:source,:external,
                :occurred,:offset,:received,'new',:now,:now)
    """), {"public_id": public_id, "uid": user_id,
        "stream": int(stream_id) if stream_id else None,
        "run": stream.get("run_id") if stream else None,
        "play": stream.get("play_session_id") if stream else None,
        "type": marker_type, "note": _clean(payload.get("note"), 1000) or None,
        "source": _clean(source, 32) or "web",
        "external": _clean(external_event_id, 160) or None,
        "occurred": occurred, "offset": int(offset) if offset is not None else None,
        "received": now_ms, "now": now})
    marker_id = db.execute(text("SELECT id FROM creator_markers WHERE public_id=:pid"), {"pid": public_id}).scalar()
    db.execute(text("INSERT INTO creator_inbox_items (user_id,marker_id,state,created_at,updated_at) VALUES (:uid,:mid,'new',:now,:now)"), {"uid": user_id, "mid": marker_id, "now": now})
    return public_id


def create_project(db, user_id, payload, marker_id=None):
    title = _clean(payload.get("title"), 200)
    if not title:
        raise PublicInputError("Give the project a working title.")
    project_format = payload.get("format") or "video"
    status = payload.get("status") or "idea"
    if project_format not in PROJECT_FORMATS or status not in PROJECT_STATUSES:
        raise PublicInputError("Choose a valid project format and status.")
    now = int(time.time())
    public_id = _public_id()
    db.execute(text("""
        INSERT INTO creator_projects
          (public_id,user_id,title,format,status,purpose,audience,promise,notes,due_at,created_at,updated_at)
        VALUES (:pid,:uid,:title,:format,:status,:purpose,:audience,:promise,:notes,:due,:now,:now)
    """), {"pid": public_id, "uid": user_id, "title": title,
        "format": project_format, "status": status,
        "purpose": _clean(payload.get("purpose"), 500) or None,
        "audience": _clean(payload.get("audience"), 500) or None,
        "promise": _clean(payload.get("promise"), 500) or None,
        "notes": _clean(payload.get("notes"), 8000) or None,
        "due": _epoch(payload.get("due_at")), "now": now})
    project_id = db.execute(text("SELECT id FROM creator_projects WHERE public_id=:pid"), {"pid": public_id}).scalar()
    if marker_id:
        marker = db.execute(text("SELECT id FROM creator_markers WHERE id=:mid AND user_id=:uid"), {"mid": int(marker_id), "uid": user_id}).scalar()
        if not marker:
            raise PublicPermissionError("That moment is not available to this creator.")
        db.execute(text("INSERT INTO creator_project_sources (user_id,project_id,source_type,source_id,created_at) VALUES (:uid,:pid,'marker',:mid,:now)"), {"uid": user_id, "pid": project_id, "mid": marker, "now": now})
        db.execute(text("UPDATE creator_inbox_items SET state='converted',reviewed_at=:now,updated_at=:now WHERE marker_id=:mid AND user_id=:uid"), {"now": now, "mid": marker, "uid": user_id})
        db.execute(text("UPDATE creator_markers SET inbox_status='converted',updated_at=:now WHERE id=:mid AND user_id=:uid"), {"now": now, "mid": marker, "uid": user_id})
    play_session_id = payload.get("play_session_id") or None
    if play_session_id:
        play_session = db.execute(text("""
            SELECT ps.id,ps.run_id,ps.started_at,ps.ended_at FROM sl_run_play_sessions ps
            JOIN sl_collection_sessions s
              ON s.id=ps.run_id AND s.user_id=ps.user_id
            WHERE ps.id=:sid AND ps.user_id=:uid
              AND COALESCE(s.is_archived,0) != 2
            LIMIT 1
        """), {"sid": int(play_session_id), "uid": user_id}).mappings().first()
        if not play_session:
            raise PublicPermissionError("That gameplay session is not available to this creator.")
        db.execute(text("""
            INSERT INTO creator_project_sources
              (user_id,project_id,source_type,source_id,created_at)
            VALUES (:uid,:pid,'play_session',:sid,:now)
        """), {"uid": user_id, "pid": project_id, "sid": play_session["id"], "now": now})
        db.execute(text("""
            INSERT INTO creator_session_reviews
              (user_id,play_session_id,state,reviewed_at,created_at,updated_at)
            VALUES (:uid,:sid,'converted',:now,:now,:now)
            ON DUPLICATE KEY UPDATE state='converted',reviewed_at=:now,updated_at=:now
        """), {"uid": user_id, "sid": play_session["id"], "now": now})
        source_marker_id = payload.get("source_marker_id") or None
        source_media_id = payload.get("source_media_id") or None
        source_moment_at = payload.get("source_moment_at") or None
        if source_marker_id:
            source_marker_id = db.execute(text("""
                SELECT id FROM creator_markers WHERE id=:id AND user_id=:uid
                  AND play_session_id=:sid
            """), {"id": int(source_marker_id), "uid": user_id,
                     "sid": play_session["id"]}).scalar()
            if not source_marker_id:
                raise PublicPermissionError("That marked moment is not available to this creator.")
        elif source_moment_at:
            moment_at = int(source_moment_at)
            session_end = int(play_session.get("ended_at") or time.time())
            if moment_at < int(play_session["started_at"]) or moment_at > session_end + 60:
                raise PublicInputError("That moment is outside the selected gameplay chapter.")
            moment_kind = _clean(payload.get("source_moment_kind"), 32) or "highlight"
            moment_title = _clean(payload.get("source_moment_title"), 1000) or title
            external_event_id = f"{play_session['id']}:{moment_kind}:{moment_at}"
            marker_public_id = _public_id()
            db.execute(text("""
                INSERT IGNORE INTO creator_markers
                  (public_id,user_id,run_id,play_session_id,marker_type,note,source,
                   external_event_id,occurred_at_ms,stream_offset_ms,received_at_ms,
                   inbox_status,created_at,updated_at)
                VALUES (:public,:uid,:run,:session,'highlight',:note,'questlog_candidate',
                        :external,:occurred,:offset,:received,'converted',:now,:now)
            """), {
                "public": marker_public_id, "uid": user_id,
                "run": play_session["run_id"], "session": play_session["id"],
                "note": moment_title, "external": external_event_id,
                "occurred": moment_at * 1000,
                "offset": max(0, moment_at - int(play_session["started_at"])) * 1000,
                "received": int(time.time() * 1000), "now": now,
            })
            source_marker_id = db.execute(text("""
                SELECT id FROM creator_markers
                WHERE user_id=:uid AND source='questlog_candidate'
                  AND external_event_id=:external
            """), {"uid": user_id, "external": external_event_id}).scalar()
        if source_marker_id:
            db.execute(text("""
                INSERT IGNORE INTO creator_project_sources
                  (user_id,project_id,source_type,source_id,created_at)
                VALUES (:uid,:project,'marker',:source,:now)
            """), {"uid": user_id, "project": project_id,
                     "source": source_marker_id, "now": now})
        if source_media_id:
            source_media_id = db.execute(text("""
                SELECT id FROM creator_media_assets
                WHERE id=:id AND user_id=:uid AND state!='deleted'
            """), {"id": int(source_media_id), "uid": user_id}).scalar()
            if not source_media_id:
                raise PublicPermissionError("That media source is not available to this creator.")
            db.execute(text("""
                INSERT IGNORE INTO creator_project_sources
                  (user_id,project_id,source_type,source_id,created_at)
                VALUES (:uid,:project,'media',:source,:now)
            """), {"uid": user_id, "project": project_id,
                     "source": source_media_id, "now": now})
    if not play_session_id and payload.get("source_media_id"):
        source_media_id = db.execute(text("""
            SELECT id FROM creator_media_assets
            WHERE id=:id AND user_id=:uid AND state!='deleted'
        """), {"id": int(payload["source_media_id"]), "uid": user_id}).scalar()
        if not source_media_id:
            raise PublicPermissionError("That media source is not available to this creator.")
        db.execute(text("""
            INSERT IGNORE INTO creator_project_sources
              (user_id,project_id,source_type,source_id,created_at)
            VALUES (:uid,:project,'media',:source,:now)
        """), {"uid": user_id, "project": project_id,
                 "source": source_media_id, "now": now})
    if payload.get("source_stream_id"):
        source_stream_id = db.execute(text("""
            SELECT id FROM creator_streams
            WHERE id=:id AND user_id=:uid
        """), {"id": int(payload["source_stream_id"]), "uid": user_id}).scalar()
        if not source_stream_id:
            raise PublicPermissionError("That calendar plan is not available to this creator.")
        db.execute(text("""
            INSERT IGNORE INTO creator_project_sources
              (user_id,project_id,source_type,source_id,created_at)
            VALUES (:uid,:project,'stream',:source,:now)
        """), {"uid": user_id, "project": project_id,
                 "source": source_stream_id, "now": now})
    next_action = _clean(payload.get("next_action"), 300)
    if not next_action and payload.get("source_moment_at"):
        next_action = "Review the suggested source window"
    if next_action:
        from .operating import create_task
        create_task(db, user_id, project_id, {"title": next_action})
    return public_id


def review_session(db, user_id, play_session_id, state):
    if state not in {"reviewed", "dismissed"}:
        raise PublicInputError("Choose a valid session review action.")
    session_id = db.execute(text("""
        SELECT ps.id FROM sl_run_play_sessions ps
        JOIN sl_collection_sessions s
          ON s.id=ps.run_id AND s.user_id=ps.user_id
        WHERE ps.id=:sid AND ps.user_id=:uid
          AND COALESCE(s.is_archived,0) != 2
        LIMIT 1
    """), {"sid": int(play_session_id), "uid": user_id}).scalar()
    if not session_id:
        raise PublicPermissionError("That gameplay session is not available to this creator.")
    now = int(time.time())
    db.execute(text("""
        INSERT INTO creator_session_reviews
          (user_id,play_session_id,state,reviewed_at,created_at,updated_at)
        VALUES (:uid,:sid,:state,:now,:now,:now)
        ON DUPLICATE KEY UPDATE state=:state,reviewed_at=:now,updated_at=:now
    """), {"uid": user_id, "sid": session_id, "state": state, "now": now})
    return str(session_id)


def review_inbox_item(db, user_id, marker_id, state):
    if state not in {"reviewed", "discarded"}:
        raise PublicInputError("Choose a valid inbox action.")
    marker = db.execute(text("""
        SELECT m.id FROM creator_markers m
        JOIN creator_inbox_items i ON i.marker_id=m.id AND i.user_id=m.user_id
        WHERE m.id=:mid AND m.user_id=:uid LIMIT 1
    """), {"mid": int(marker_id), "uid": user_id}).scalar()
    if not marker:
        raise PublicPermissionError("That inbox item is not available to this creator.")
    now = int(time.time())
    db.execute(text("""
        UPDATE creator_inbox_items
        SET state=:state,reviewed_at=:now,updated_at=:now
        WHERE marker_id=:mid AND user_id=:uid
    """), {"state": state, "now": now, "mid": marker, "uid": user_id})
    db.execute(text("""
        UPDATE creator_markers SET inbox_status=:state,updated_at=:now
        WHERE id=:mid AND user_id=:uid
    """), {"state": state, "now": now, "mid": marker, "uid": user_id})
    return str(marker)


def update_project(db, user_id, project_id, payload):
    project_format = payload.get("format") or "video"
    status = payload.get("status") or "idea"
    title = _clean(payload.get("title"), 200)
    if not title:
        raise PublicInputError("Give the project a working title.")
    if project_format not in PROJECT_FORMATS or status not in PROJECT_STATUSES:
        raise PublicInputError("Choose a valid project format and status.")
    now = int(time.time())
    result = db.execute(text("""
        UPDATE creator_projects SET title=:title,format=:format,status=:status,
          purpose=:purpose,audience=:audience,promise=:promise,notes=:notes,
          due_at=:due,updated_at=:now
        WHERE id=:id AND user_id=:uid
    """), {"id": int(project_id), "uid": user_id, "title": title,
        "format": project_format, "status": status,
        "purpose": _clean(payload.get("purpose"), 500) or None,
        "audience": _clean(payload.get("audience"), 500) or None,
        "promise": _clean(payload.get("promise"), 500) or None,
        "notes": _clean(payload.get("notes"), 8000) or None,
        "due": _epoch(payload.get("due_at")), "now": now})
    if not result.rowcount:
        raise PublicPermissionError("That project is not available to this creator.")
    if payload.get("ladder_stage"):
        from .operating import save_project_audience_route
        save_project_audience_route(db, user_id, project_id, payload)
    return str(project_id)


def delete_project(db, user_id, project_id):
    project = db.execute(text(
        "SELECT id FROM creator_projects WHERE id=:id AND user_id=:uid"
    ), {"id": int(project_id), "uid": user_id}).scalar()
    if not project:
        raise PublicPermissionError("That project is not available to this creator.")
    db.execute(text("DELETE FROM creator_project_audience_routes WHERE project_id=:id AND user_id=:uid"), {"id": project, "uid": user_id})
    db.execute(text("DELETE FROM creator_project_tasks WHERE project_id=:id AND user_id=:uid"), {"id": project, "uid": user_id})
    db.execute(text("UPDATE creator_capture_items SET project_id=NULL,state='saved',updated_at=:now WHERE project_id=:id AND user_id=:uid"), {"id": project, "uid": user_id, "now": int(time.time())})
    db.execute(text("DELETE FROM creator_publications WHERE project_id=:id AND user_id=:uid"), {"id": project, "uid": user_id})
    db.execute(text("DELETE FROM creator_project_sources WHERE project_id=:id AND user_id=:uid"), {"id": project, "uid": user_id})
    db.execute(text("DELETE FROM creator_projects WHERE id=:id AND user_id=:uid"), {"id": project, "uid": user_id})
    return str(project)


def _journey_update_target(current, stream_id, scope):
    if not current.get("recurrence_group_id") or scope == "one":
        return "id=:id", {"id": int(stream_id)}
    if scope == "all":
        return "recurrence_group_id=:group", {
            "group": current["recurrence_group_id"],
        }
    return (
        "recurrence_group_id=:group AND COALESCE(recurrence_position,1)>=:position",
        {
            "group": current["recurrence_group_id"],
            "position": int(current.get("recurrence_position") or 1),
        },
    )


def _stream_delete_target(current, stream_id, scope):
    scope = _clean(scope or "one", 16).lower()
    if scope not in {"one", "future", "all"}:
        raise PublicInputError("Choose this event, this and future events, or the entire series.")
    return _journey_update_target(current, stream_id, scope)


def update_stream(db, user_id, stream_id, payload):
    current = db.execute(text("""
        SELECT title,status,platform,scheduled_at,duration_minutes,
               definition_of_done,vod_url,notes,run_id,game_key,
               recurrence_group_id,recurrence_position
        FROM creator_streams WHERE id=:id AND user_id=:uid
    """), {"id": int(stream_id), "uid": user_id}).mappings().first()
    if not current:
        raise PublicPermissionError("That stream is not available to this creator.")
    status = payload.get("status") or current["status"]
    if status not in {"planned", "ready", "live", "completed", "cancelled"}:
        raise PublicInputError("Choose a valid stream status.")
    title = _clean(payload.get("title") or current["title"], 200)
    if not title:
        raise PublicInputError("Give this stream or recording a title.")
    now = int(time.time())
    result = db.execute(text("""
        UPDATE creator_streams SET title=:title,status=:status,platform=:platform,
          scheduled_at=:scheduled,duration_minutes=:duration,
          definition_of_done=:definition,vod_url=:vod,
          notes=:notes,updated_at=:now
        WHERE id=:id AND user_id=:uid
    """), {"id": int(stream_id), "uid": user_id, "title": title,
        "status": status, "platform": _clean(payload.get("platform") if "platform" in payload else current["platform"], 24) or None,
        "scheduled": _epoch(payload.get("scheduled_at")) if "scheduled_at" in payload else current["scheduled_at"],
        "duration": _duration_minutes(payload.get("duration_hours"), current["duration_minutes"]),
        "definition": _clean(
            payload.get("definition_of_done")
            if "definition_of_done" in payload else current["definition_of_done"], 4000
        ) or None,
        "vod": _safe_url(payload.get("vod_url") if "vod_url" in payload else current["vod_url"]),
        "notes": _clean(payload.get("notes") if "notes" in payload else current["notes"], 4000) or None, "now": now})
    if not result.rowcount:
        raise PublicPermissionError("That stream is not available to this creator.")
    if "run_id" in payload:
        journey_scope = _clean(payload.get("journey_scope") or "one", 16).lower()
        if journey_scope not in {"one", "future", "all"}:
            raise PublicInputError("Choose this event, this and future events, or all events.")
        run_id = payload.get("run_id") or None
        journey = owned_journey(db, user_id, run_id) if run_id else None
        if run_id and not journey:
            raise PublicPermissionError("That journey is not available to this creator.")
        target_where, target_params = _journey_update_target(
            current, stream_id, journey_scope
        )
        db.execute(text(f"""
            UPDATE creator_streams SET run_id=:run_id,game_key=:game_key,updated_at=:now
            WHERE user_id=:uid AND {target_where}
        """), {
            **target_params, "uid": user_id,
            "run_id": int(run_id) if run_id else None,
            "game_key": journey.get("game") if journey else current.get("game_key"),
            "now": now,
        })
    return str(stream_id)


def save_stream_segment_note(db, user_id, stream_id, payload):
    segment_key = _clean(payload.get("segment_key"), 32)
    if segment_key not in STREAM_SEGMENT_KEYS:
        raise PublicInputError("Choose a valid stream segment.")
    stream = db.execute(text(
        "SELECT id FROM creator_streams WHERE id=:id AND user_id=:uid"
    ), {"id": int(stream_id), "uid": user_id}).scalar()
    if not stream:
        raise PublicPermissionError("That calendar plan is not available to this creator.")
    now = int(time.time())
    db.execute(text("""
        INSERT INTO creator_stream_segment_notes
          (user_id,stream_id,segment_key,notes,created_at,updated_at)
        VALUES (:uid,:stream,:segment,:notes,:now,:now)
        ON DUPLICATE KEY UPDATE notes=:notes,updated_at=:now
    """), {
        "uid": user_id, "stream": stream, "segment": segment_key,
        "notes": _clean(payload.get("notes"), 8000) or None, "now": now,
    })
    return f"{stream}:{segment_key}"


def delete_stream(db, user_id, stream_id, scope="one"):
    current = db.execute(text("""
        SELECT id,recurrence_group_id,recurrence_position
        FROM creator_streams WHERE id=:id AND user_id=:uid
    """), {"id": int(stream_id), "uid": user_id}).mappings().first()
    if not current:
        raise PublicPermissionError("That stream is not available to this creator.")
    target_where, target_params = _stream_delete_target(current, stream_id, scope)
    streams = [int(row[0]) for row in db.execute(text(f"""
        SELECT id FROM creator_streams
        WHERE user_id=:uid AND {target_where}
        ORDER BY id
    """), {**target_params, "uid": user_id}).all()]
    for stream in streams:
        marker_ids = [row[0] for row in db.execute(text(
            "SELECT id FROM creator_markers WHERE stream_id=:id AND user_id=:uid"
        ), {"id": stream, "uid": user_id}).all()]
        for marker_id in marker_ids:
            delete_marker(db, user_id, marker_id)
        db.execute(text(
            "DELETE FROM creator_stream_segment_notes WHERE stream_id=:id AND user_id=:uid"
        ), {"id": stream, "uid": user_id})
        db.execute(text("""
            DELETE FROM creator_project_sources
            WHERE source_type='stream' AND source_id=:id AND user_id=:uid
        """), {"id": stream, "uid": user_id})
        db.execute(text(
            "DELETE FROM creator_streams WHERE id=:id AND user_id=:uid"
        ), {"id": stream, "uid": user_id})
    return str(stream_id)


def delete_marker(db, user_id, marker_id):
    marker = db.execute(text(
        "SELECT id FROM creator_markers WHERE id=:id AND user_id=:uid"
    ), {"id": int(marker_id), "uid": user_id}).scalar()
    if not marker:
        raise PublicPermissionError("That moment is not available to this creator.")
    from .recording_context_store import table_available
    if table_available(db):
        db.execute(text('DELETE FROM creator_recording_moment_contexts WHERE marker_id=:id AND user_id=:uid'),
                   {'id': marker, 'uid': user_id})
    db.execute(text("DELETE FROM creator_project_sources WHERE source_type='marker' AND source_id=:id AND user_id=:uid"), {"id": marker, "uid": user_id})
    db.execute(text("DELETE FROM creator_inbox_items WHERE marker_id=:id AND user_id=:uid"), {"id": marker, "uid": user_id})
    db.execute(text("DELETE FROM creator_markers WHERE id=:id AND user_id=:uid"), {"id": marker, "uid": user_id})
    return str(marker)


def create_publication(db, user_id, project_id, payload):
    project = db.execute(text(
        "SELECT id FROM creator_projects WHERE id=:id AND user_id=:uid"
    ), {"id": int(project_id), "uid": user_id}).scalar()
    if not project:
        raise PublicPermissionError("That project is not available to this creator.")
    url = _safe_url(payload.get("public_url"))
    platform = _clean(payload.get("platform"), 32)
    if not url or not platform:
        raise PublicInputError("Add the platform and published link.")
    now = int(time.time())
    db.execute(text("""
        INSERT INTO creator_publications
          (user_id,project_id,platform,public_url,platform_content_id,published_at,
           metrics_json,created_at,updated_at)
        VALUES (:uid,:project,:platform,:url,:content,:published,:metrics,:now,:now)
    """), {"uid": user_id, "project": project, "platform": platform,
        "url": url, "content": _clean(payload.get("platform_content_id"), 200) or None,
        "published": _epoch(payload.get("published_at")) or now,
        "metrics": _clean(payload.get("metrics"), 4000) or None, "now": now})
    db.execute(text("UPDATE creator_projects SET status='published',published_at=:now,updated_at=:now WHERE id=:id AND user_id=:uid"), {"now": now, "id": project, "uid": user_id})
    return str(project)


def delete_publication(db, user_id, publication_id):
    result = db.execute(text(
        "DELETE FROM creator_publications WHERE id=:id AND user_id=:uid"
    ), {"id": int(publication_id), "uid": user_id})
    if not result.rowcount:
        raise PublicPermissionError("That publication is not available to this creator.")
    return str(publication_id)


def attach_project_source(db, user_id, project_id, source_type, source_id):
    if source_type not in {"play_session", "marker", "media", "capture", "stream"}:
        raise PublicInputError("Choose a valid source.")
    project = db.execute(text(
        "SELECT id FROM creator_projects WHERE id=:id AND user_id=:uid"
    ), {"id": int(project_id), "uid": user_id}).scalar()
    if not project:
        raise PublicPermissionError("That project is not available to this creator.")
    if source_type == "play_session":
        source = db.execute(text("""
            SELECT ps.id FROM sl_run_play_sessions ps
            JOIN sl_collection_sessions s ON s.id=ps.run_id AND s.user_id=ps.user_id
            WHERE ps.id=:id AND ps.user_id=:uid AND COALESCE(s.is_archived,0) != 2
        """), {"id": int(source_id), "uid": user_id}).scalar()
    elif source_type == "marker":
        source = db.execute(text(
            "SELECT id FROM creator_markers WHERE id=:id AND user_id=:uid"
        ), {"id": int(source_id), "uid": user_id}).scalar()
    elif source_type == "media":
        source = db.execute(text(
            "SELECT id FROM creator_media_assets WHERE id=:id AND user_id=:uid AND state!='deleted'"
        ), {"id": int(source_id), "uid": user_id}).scalar()
    elif source_type == "capture":
        source = db.execute(text(
            "SELECT id FROM creator_capture_items WHERE id=:id AND user_id=:uid AND state!='discarded'"
        ), {"id": int(source_id), "uid": user_id}).scalar()
    else:
        source = db.execute(text(
            "SELECT id FROM creator_streams WHERE id=:id AND user_id=:uid"
        ), {"id": int(source_id), "uid": user_id}).scalar()
    if not source:
        raise PublicPermissionError("That source is not available to this creator.")
    now = int(time.time())
    db.execute(text("""
        INSERT IGNORE INTO creator_project_sources
          (user_id,project_id,source_type,source_id,created_at)
        VALUES (:uid,:project,:type,:source,:now)
    """), {"uid": user_id, "project": project, "type": source_type,
             "source": source, "now": now})
    if source_type == "play_session":
        db.execute(text("""
            INSERT INTO creator_session_reviews
              (user_id,play_session_id,state,reviewed_at,created_at,updated_at)
            VALUES (:uid,:source,'converted',:now,:now,:now)
            ON DUPLICATE KEY UPDATE state='converted',reviewed_at=:now,updated_at=:now
        """), {"uid": user_id, "source": source, "now": now})
    elif source_type == "capture":
        db.execute(text("""
            UPDATE creator_capture_items
            SET project_id=:project,state='converted',reviewed_at=:now,updated_at=:now
            WHERE id=:source AND user_id=:uid
        """), {"project": project, "source": source, "uid": user_id, "now": now})
    return str(project)


def export_creator_data(db, user_id):
    """Export creator-authored data and references without copying gameplay telemetry."""
    tables = (
        "creator_streams", "creator_markers", "creator_inbox_items",
        "creator_stream_segment_notes",
        "creator_projects", "creator_project_sources", "creator_publications",
        "creator_session_reviews",
        "creator_workspaces", "creator_routines", "creator_routine_checks",
        "creator_capture_items", "creator_media_assets", "creator_project_tasks",
        "creator_project_audience_routes", "creator_weekly_reviews", "creator_experiments",
    )
    if clip_reel_schema_available(db):
        tables += ("creator_clip_reel_settings", "creator_clip_reel_items")
    from .recording_context_store import table_available
    if table_available(db):
        tables += ('creator_recording_moment_contexts',)
    if cycle_schema_available(db, "creator"):
        tables += (
            "creator_focus_cycles", "creator_focus_checkins", "creator_focus_reviews",
        )
    records = {
        table_name: [dict(row) for row in db.execute(
            text(f"SELECT * FROM {table_name} WHERE user_id=:uid"),
            {"uid": user_id},
        ).mappings().all()]
        for table_name in tables
    }
    for row in records.get("creator_clip_reel_settings", []):
        if row.get("token"):
            row["token"] = "[redacted]"
    return {
        "schema_version": SCHEMA_VERSION,
        "exported_at": int(time.time()),
        "records": records,
    }


def rotate_calendar_feed(db, user_id):
    """Create a new bearer URL for the creator's private calendar feed."""
    now = int(time.time())
    token = secrets.token_urlsafe(36)
    db.execute(text("""
        INSERT INTO creator_calendar_feeds (user_id,token,created_at,updated_at)
        VALUES (:uid,:token,:now,:now)
        ON DUPLICATE KEY UPDATE token=:token,updated_at=:now
    """), {"uid": user_id, "token": token, "now": now})
    return token


def calendar_feed_owner(db, token):
    return db.execute(text("""
        SELECT user_id FROM creator_calendar_feeds WHERE token=:token LIMIT 1
    """), {"token": str(token or "")[:96]}).scalar()


def _ics_escape(value):
    return (str(value or "").replace("\\", "\\\\").replace("\r", "")
            .replace("\n", "\\n").replace(",", "\\,").replace(";", "\\;"))


def _ics_stamp(epoch):
    return datetime.fromtimestamp(int(epoch), tz=timezone.utc).strftime(
        "%Y%m%dT%H%M%SZ"
    )


def render_calendar_feed(db, user_id, *, site_url=""):
    """Return an RFC 5545 calendar containing creator plans and project dates."""
    events = []
    rows = db.execute(text("""
        SELECT public_id,title,kind,status,scheduled_at,duration_minutes,
               definition_of_done FROM creator_streams
        WHERE user_id=:uid AND scheduled_at IS NOT NULL AND status!='cancelled'
        ORDER BY scheduled_at
    """), {"uid": user_id}).mappings().all()
    for row in rows:
        start = int(row["scheduled_at"])
        end = start + max(15, int(row.get("duration_minutes") or 60)) * 60
        label = CALENDAR_KIND_LABELS.get(row.get("kind"), "Creator work")
        events.append({
            "uid": f"plan-{row['public_id']}@questlog.casual-heroes.com",
            "start": start, "end": end,
            "summary": f"{label}: {row['title']}",
            "description": row.get("definition_of_done") or "",
            "url": f"{site_url}/creatoros/?plan={row['public_id']}" if site_url else "",
        })
    projects = db.execute(text("""
        SELECT public_id,title,status,due_at FROM creator_projects
        WHERE user_id=:uid AND due_at IS NOT NULL AND status NOT IN ('published','archived')
        ORDER BY due_at
    """), {"uid": user_id}).mappings().all()
    for row in projects:
        start = int(row["due_at"])
        events.append({
            "uid": f"project-{row['public_id']}@questlog.casual-heroes.com",
            "start": start, "end": start + 1800,
            "summary": f"Project due: {row['title']}",
            "description": f"Project status: {row.get('status') or 'idea'}",
            "url": f"{site_url}/creatoros/?project={row['public_id']}" if site_url else "",
        })
    now_stamp = _ics_stamp(time.time())
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//QuestLog//CreatorOS//EN",
        "CALSCALE:GREGORIAN", "METHOD:PUBLISH", "X-WR-CALNAME:CreatorOS",
        "X-WR-CALDESC:Private creator production calendar",
    ]
    for event in events:
        lines.extend([
            "BEGIN:VEVENT", f"UID:{event['uid']}", f"DTSTAMP:{now_stamp}",
            f"DTSTART:{_ics_stamp(event['start'])}", f"DTEND:{_ics_stamp(event['end'])}",
            f"SUMMARY:{_ics_escape(event['summary'])}",
            f"DESCRIPTION:{_ics_escape(event['description'])}",
        ])
        if event["url"]:
            lines.append(f"URL:{_ics_escape(event['url'])}")
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def parse_payload(request):
    if request.content_type == "application/json":
        try:
            return json.loads(request.body.decode("utf-8") or "{}")
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise PublicInputError("Send a valid JSON request.")
    return request.POST.dict()
