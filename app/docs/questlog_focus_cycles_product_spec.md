# QuestLog Focus Cycles

Status: implemented for private CreatorOS and LearningOS incubation.

## Why this exists

The supplied streamer materials describe a useful behavioral pattern: prepare
the environment once, repeat a small daily loop, use weekly work to create
leverage, and review periodically so effort does not drift. The reference also
emphasizes low-friction capture, a realistic schedule, a stable direction, and
execution over perpetual tool setup.

QuestLog uses those general principles as research input, not as product copy.
It does not reuse the source's name, visual identity, prose, 90-day tracker,
business promises, or exact checklist. Focus Cycles are a new QuestLog model
designed for both creative work and learning.

## Product model

A Focus Cycle lasts 4, 8, or 12 weeks:

```text
outcome + proof + protective boundary
  -> three daily practices
  -> four weekly evidence practices
  -> four-week system review
  -> complete or stop with history preserved
```

The duration is selectable because a fixed long commitment is not appropriate
for every goal. A four-week cycle tests a new operating loop, eight weeks
deepens it, and twelve weeks creates a larger evidence set.

The completion percentage is explicitly a system signal. It measures available
check-ins, not personal worth, creative quality, intelligence, or guaranteed
growth. A stopped cycle remains useful evidence.

Focus Cycles read evidence already recorded in the surrounding operating
system. A completed CreatorOS project action, capture, publication, review, or
audience-path update can satisfy the matching practice. LearningOS can recognize
study sessions, notes, flashcard reviews, test attempts, written summaries, and
study-plan revisions. The interface identifies the source and does not create a
duplicate check-in. Practices without matching structured evidence remain
available as deliberate manual check-ins.

The active cycle is summarized on each existing Today view and opens as a
workspace tab inside the existing CreatorOS or LearningOS page. It is not a new
top-level application, replacement dashboard, or parallel account system.

## CreatorOS cycle

CreatorOS treats live work as one possible source rather than the entire
business. Its original practice loop is:

- daily: advance a committed deliverable, harvest a reusable source, and
  strengthen one real relationship;
- weekly: release something complete, inspect performance signals, open a
  sincere creative relationship, and maintain a path into deeper work or
  community;
- every four weeks: audit the body of work, check sustainability, test one
  mutual value exchange, and choose the next emphasis.

This connects to existing CreatorOS projects, captures, media, audience paths,
calendar capacity, and reviews without replacing them. Focus Cycles provide the
finite operating frame; existing features retain the detailed evidence.

## LearningOS cycle

LearningOS requires a different loop because posting and audience work are not
learning outcomes. Its practices are:

- daily: retrieve before reviewing, apply the knowledge, and capture one
  connection in the learner's own words;
- weekly: produce proof of learning, test and inspect errors, explain the idea,
  and replan from evidence;
- every four weeks: inventory usable knowledge, complete a proof artifact,
  audit retention, and choose the next learning edge.

This complements LearningOS subjects, goals, study sessions, notes,
flashcards, tests, reflections, and calendar blocks. It does not introduce
publishing, audiences, or creator analytics into the learning domain.

## Privacy and storage

Creator and learner records remain physically separate:

- `creator_focus_cycles`, `creator_focus_checkins`, and
  `creator_focus_reviews`;
- `learning_focus_cycles`, `learning_focus_checkins`, and
  `learning_focus_reviews`.

Every read and mutation is scoped by `user_id`. Only one active cycle is
allowed per operating system, prior cycles remain readable, and exports include
cycle records when the schema is installed. CreatorOS reset removes its own
cycle records but never touches LearningOS or gameplay evidence.

## Installation

Use the existing idempotent schema commands:

```bash
python manage.py ensure_creator_os_schema
python manage.py ensure_learning_os_schema
```

The pages remain usable before these additive tables are installed. The Focus
Cycle view shows the required command instead of failing the entire operating
system.
