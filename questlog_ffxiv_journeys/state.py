"""Deterministic reducers. Source observations are not independent game attestation."""
from copy import deepcopy
from app.alfador_tracker.protocol import TrackerError

LEASE = 10
KINDS = ('context', 'heartbeat', 'unavailable', 'player_died', 'alive_again',
         'duty_started', 'duty_wiped', 'duty_recommenced', 'duty_completed')


def initial():
    return {'status': 'paused', 'generation': None, 'sequence': 0, 'source_observed_at': None,
            'lease_until': 0, 'accounted_at': 0, 'played_seconds': 0, 'session_seconds': 0,
            'total_deaths': 0, 'session_deaths': 0, 'life': 'unknown', 'context': None,
            'duty': None, 'coverage': 'partial', 'last_observed_at': 0, 'session_baseline_snapshot': None}


def account(value, now):
    """Only elapsed server time covered by an unexpired source lease is counted."""
    if value['status'] == 'tracking':
        delta = max(0, min(now, value['lease_until']) - value['accounted_at'])
        value['played_seconds'] += delta
        value['session_seconds'] += delta
        if value['duty'] is not None and value['duty']['live']:
            value['duty']['played_seconds'] += delta
    value['accounted_at'] = now


def clear(value):
    value.pop('quest_journal', None)
    value.pop('duty_context', None)
    value.pop('duty_producer', None)
    value.pop('duty_started_at', None)
    value.pop('duty_deaths', None)
    value.pop('companion_job_epoch', None)
    value.pop('companion_job_observed_at', None)
    value.update(generation=None, sequence=0, source_observed_at=None,
                 lease_until=0, life='unknown', context=None, last_observed_at=0)
    if value['duty'] is not None:
        value['duty']['live'] = False


def source_deadline(value):
    # Until the first context arrives, accounted_at is the reservation time.
    # Keep this window separate from the lease that accrues actual play time.
    return value['lease_until'] or value['accounted_at'] + LEASE


def control(value, action, now, generation=None):
    value = deepcopy(value)
    deadline = source_deadline(value)
    account(value, now)
    value.pop('tracking_auto_wait', None)
    if action in ('pause', 'end_session', 'unlink'):
        value['status'] = 'paused'
        clear(value)
        if action == 'unlink':
            value.pop('saved_collection_ai_v1', None)
    elif action in ('start', 'resume'):
        if value['status'] == 'ended':
            raise TrackerError('journey_ended', status=409)
        if value['status'] == 'tracking' and now < deadline:
            raise TrackerError('already_tracking', status=409)
        clear(value)
        if action == 'start':
            value.update(session_seconds=0, session_deaths=0, session_baseline_snapshot=None)
        value.update(status='tracking', generation=generation)
    else:
        raise TrackerError('invalid_action')
    return value


def observe(value, event, now):
    value = deepcopy(value)
    deadline = source_deadline(value)
    account(value, now)
    if value['status'] != 'tracking' or event['generation'] != value['generation']:
        raise TrackerError('fresh_tracking_context_required', status=409)
    if event['sequence'] <= value['sequence']:
        raise TrackerError('sequence_regression', status=409)
    if event['observed_at'] < value['last_observed_at']:
        raise TrackerError('observation_time_regression', status=409)
    if value['sequence'] == 0 and event['kind'] != 'context':
        raise TrackerError('context_baseline_required', status=409)
    if now >= deadline:
        raise TrackerError('source_expired_resume_required', status=409)
    value.update(sequence=event['sequence'], last_observed_at=event['observed_at'])
    kind = event['kind']
    if kind == 'unavailable':
        clear(value)
        value['status'] = 'paused'
        value['tracking_auto_wait'] = True
        return value
    if kind in ('context', 'heartbeat'):
        if kind == 'context':
            previous = value['context']
            context = event['context']
            if previous is None or previous['job_id'] != context['job_id'] or 'companion_job_epoch' not in value:
                value['companion_job_epoch'] = event['sequence']
                value['companion_job_observed_at'] = event['observed_at']
            # A context baseline is not evidence of a death/duty result.
            value.update(context=context, life=event['life'])
            if previous is None or any(previous[key] != context[key] for key in ('duty_id', 'territory_id')):
                value.pop('duty_producer', None)
                value.pop('duty_started_at', None)
                value.pop('duty_deaths', None)
                value['duty_context'] = {'epoch': event['sequence'], 'since': event['observed_at'],
                                         'initial': previous is None}
                if value['duty'] is not None:
                    value['duty']['live'] = False
            elif 'duty_context' not in value:
                value['duty_context'] = {'epoch': event['sequence'], 'since': event['observed_at']}
        elif value['context'] is None:
            raise TrackerError('context_baseline_required', status=409)
        # A delayed cached heartbeat never adds a fresh ten seconds.
        value.update(source_observed_at=event['observed_at'], lease_until=event['observed_at'] + LEASE)
    elif value['context'] is None:
        raise TrackerError('context_baseline_required', status=409)
    elif kind in ('player_died', 'alive_again'):
        apply_life_event(value, kind)
    elif kind.startswith('duty_'):
        apply_duty_event(value, kind, event['duty_id'])
    return value


def apply_life_event(value: dict, kind: str) -> None:
    """Apply a local-player life edge without modifying party wipe counts."""
    if kind == 'player_died':
        if value['life'] == 'alive':
            value['total_deaths'] += 1
            value['session_deaths'] += 1
            if value['duty'] and value['duty']['live']:
                value['duty']['personal_deaths'] += 1
        value['life'] = 'dead'
    elif kind == 'alive_again':
        value['life'] = 'alive'


def apply_duty_event(value: dict, kind: str, duty_id: int) -> None:
    """Apply a duty transition after the caller has checked its source and ordering."""
    if kind == 'duty_started':
        if duty_id != value['context']['duty_id']:
            raise TrackerError('duty_context_mismatch', status=409)
        if value['duty'] and value['duty']['live']:
            raise TrackerError('duty_already_started', status=409)
        value['duty'] = {'duty_id': duty_id, 'played_seconds': 0,
                         'personal_deaths': 0, 'reported_wipes': 0, 'completed': False, 'live': True}
    elif kind.startswith('duty_'):
        duty = value['duty']
        if not duty or not duty['live'] or duty['duty_id'] != duty_id:
            raise TrackerError('duty_context_mismatch', status=409)
        if kind == 'duty_wiped':
            duty['reported_wipes'] += 1
        elif kind == 'duty_completed':
            duty.update(completed=True, live=False)
        # Recommence is not proof of another wipe or boss death.


def projection(value, now):
    value = deepcopy(value)
    value.pop('quest_journal', None)  # Separate additive wire, preserve Journey v1.
    value.pop('tracking_auto_wait', None)
    value.pop('duty_context', None)
    value.pop('duty_producer', None)
    value.pop('duty_started_at', None)
    value.pop('duty_deaths', None)
    value.pop('duty_death_consent', None)
    value.pop('saved_collection_ai_v1', None)
    value.pop('companion_job_epoch', None)
    value.pop('companion_job_observed_at', None)
    account(value, now)
    fresh = value['status'] == 'tracking' and value['context'] is not None and now < value['lease_until']
    if not fresh:
        value.update(context=None, life='unknown')
    value['fresh'] = fresh
    value['session_deaths_per_hour'] = (round(value['session_deaths'] * 3600 / value['session_seconds'], 2)
                                       if value['session_seconds'] > 0 else None)
    value['run_deaths_per_hour'] = (round(value['total_deaths'] * 3600 / value['played_seconds'], 2)
                                   if value['played_seconds'] > 0 else None)
    return value
