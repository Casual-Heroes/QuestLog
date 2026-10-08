# QuestLog LearningOS product plan

Status: private administrator incubation, initial foundation implemented.

## Product promise

LearningOS helps a person turn curiosity and intention into durable knowledge:

```text
direction -> subject -> goal -> study -> notes -> retrieval -> testing -> reflection
```

It borrows CreatorOS's operating-system structure, but it is a separate product
domain. It does not contain creator profiles, audiences, publishing, content
calendars, media libraries, or performance analytics.

## Initial experience

- **Today:** current focus, seven-day study activity, goals, due cards, test
  accuracy, and a fast study-session log.
- **Calendar:** month, week, and agenda views for study blocks linked to subjects
  and goals. Plans include duration, method, completion criteria, recurrence,
  completion-to-study-history, and a private ICS feed. LearningOS marks days
  containing CreatorOS commitments, while CreatorOS marks days containing study
  plans. These cross-workspace indicators expose days only, not titles or hours.
- **Subjects and goals:** organize areas of study and define observable outcomes.
  Every LearningOS workspace automatically includes Security, IAM, IGA, AI
  Security, Technology, and Other Skills without duplicating existing subjects.
  General Learning remains the uncategorized fallback rather than becoming a
  stored or forced subject.
- **Notes:** capture notes, questions, insights, resources, and summaries in the
  learner's own words with optional source links.
- **Flashcards:** create cards and review them with Again, Hard, Good, and Easy.
  Reviews update a simple deterministic interval and preserve review history.
- **Tests:** maintain a private question bank, answer from memory, reveal the
  reference answer, and self-grade the attempt.
- **Vision and reflection:** record intentions, manifestations, reflections,
  wins, and lessons. Manifestations are deliberately paired with evidence and a
  grounded next action.
- **Export:** download all LearningOS-authored data as JSON.

## Privacy and access

All records carry `user_id`; every relationship lookup, mutation, dashboard
query, and export is owner-scoped. Private calendar bearer tokens are never
included in exports and feeds stop resolving when LearningOS access is disabled.
LearningOS is admin-only in production during
incubation. Non-production accounts can be enabled through
`LEARNING_OS_ALLOWLIST`. LearningOS data is stored in `learning_*` tables and
does not reuse or modify CreatorOS tables.

## Installation

Run the schema command in the intended environment before opening the page:

```bash
python manage.py ensure_learning_os_schema
```

The canonical page is `/learningos/`. It appears beneath Creators for authorized
administrators.

## Next layers

The initial release intentionally uses learner-authored cards and tests. Future
layers should be validated against real use before implementation:

1. study plans and calendar blocks;
2. note linking, tags, search, and subject-level knowledge maps;
3. generated practice sets that require learner review before saving;
4. import from approved personal sources with provenance;
5. richer spaced-repetition scheduling and leech detection;
6. objective test scoring and test templates;
7. optional AI coaching that reads only explicitly selected LearningOS context,
   proposes changes, and never silently changes records.

## Success signals

- the learner returns and records study without administrative friction;
- notes become flashcards or questions instead of becoming a dead archive;
- retrieval and test history identify weak areas;
- weekly direction changes from evidence rather than guilt;
- exports remain complete and understandable without QuestLog.
