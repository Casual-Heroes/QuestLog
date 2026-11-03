from __future__ import annotations


BASE_SCORES = {
    "streamer_marker": 88,
    "boss_clear": 86,
    "achievement": 80,
    "chat_burst": 72,
    "game_event": 64,
    "transcript": 56,
    "spark": 52,
}
KEYWORDS = {
    "no way": 10, "let's go": 10, "lets go": 10, "finally": 8,
    "clutch": 8, "amazing": 6, "wow": 5, "boss": 4,
}


def score_signal(state, signal, source_scores=None, keyword_scores=None):
    kind = str(signal.get("kind") or "game_event").lower()
    strength = max(0.0, min(1.0, float(signal.get("strength", 0.5))))
    text = str(signal.get("text") or "").lower()
    configured_sources = source_scores or {}
    configured_keywords = keyword_scores or {}
    base = float(configured_sources.get(kind, BASE_SCORES.get(kind, 50)))
    strength_bonus = round(strength * 15, 2)
    rules = configured_keywords or KEYWORDS
    keyword_hits = [(key, value) for key, value in rules.items() if key in text]
    keyword_bonus = max(-15, min(15, sum(value for _, value in keyword_hits)))
    feedback = state.one(
        "SELECT SUM(CASE WHEN state='approved' THEN 1 ELSE 0 END) approved, "
        "SUM(CASE WHEN state='rejected' THEN 1 ELSE 0 END) rejected "
        "FROM candidates WHERE source_kind=? AND state IN ('approved','rejected')",
        (kind,),
    )
    approved = int((feedback and feedback["approved"]) or 0)
    rejected = int((feedback and feedback["rejected"]) or 0)
    feedback_adjustment = max(-15, min(15, (approved - rejected) * 2))
    score = max(0.0, min(100.0, base + strength_bonus + keyword_bonus + feedback_adjustment))
    parts = [f"{kind.replace('_', ' ')} base {base:g}", f"signal strength +{strength_bonus:g}"]
    if keyword_hits:
        parts.append(f"your phrase rules {keyword_bonus:+g}")
    if feedback_adjustment:
        parts.append(f"your prior decisions {feedback_adjustment:+d}")
    return score, "; ".join(parts) + "."
