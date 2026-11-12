"""Readable browser consent; scope enforcement stays server-side and exact."""
from .protocol import (SCOPES,BUILD_WRITE_SCOPE,JOURNEY_LIFECYCLE_SCOPE,ENROLLMENT_SCOPE,
    GAMEPLAY_SCOPES,RECOVERY_SCOPE,GAME_READ_SCOPE,GAME_ANALYZE_SCOPE,TrackerError)

VERSION='tracker-connect-v3'
STANDARD_SCOPES=frozenset((*SCOPES,JOURNEY_LIFECYCLE_SCOPE,ENROLLMENT_SCOPE,
    *GAMEPLAY_SCOPES,RECOVERY_SCOPE,GAME_READ_SCOPE,GAME_ANALYZE_SCOPE))


def notices(requested):
    selected=set(requested);result=[]
    if SCOPES[0] in selected:result.append('Show your QuestLog name in Desktop.')
    if SCOPES[1] in selected:result.append('Read your saved builds.')
    if SCOPES[2] in selected:result.append('Read your Journeys, boss progress and collected items.')
    if GAME_READ_SCOPE in selected:result.append('Search supported game databases and read your own supported game records.')
    if GAME_ANALYZE_SCOPE in selected:result.append('Run supported game calculations and analyze your recorded Journeys without saving changes.')
    return result


def recovery_request(requested,purpose='connect'):
    selected=set(requested)
    return purpose=='recover_tracking' or RECOVERY_SCOPE in selected and selected<=set((*SCOPES,RECOVERY_SCOPE))


def choices(requested,purpose='connect'):
    selected=set(requested);result=[]
    if purpose=='recover_tracking':
        result.append({'field':'approve_recovery','title':'Reconnect my existing Journey link',
            'description':'Recover this device connection and continue tracking with the same approved sign-in. The exact Journey still needs separate browser confirmation. Tracking remains disarmed until you resume.',
            'scopes':[RECOVERY_SCOPE]})
    elif recovery_request(requested):
        return [{'field':'approve_recovery','title':'Reconnect my Tracker',
            'description':'Request recovery of an existing Journey link. You will review the exact Journey separately; save and character locks stay in place.',
            'scopes':[RECOVERY_SCOPE]}]
    tracking=[scope for scope in (*GAMEPLAY_SCOPES,ENROLLMENT_SCOPE) if scope in selected]
    if tracking:
        descriptions=[label for scope,label in zip(GAMEPLAY_SCOPES,('timers','deaths','boss progress','collected items')) if scope in selected]
        description=('Sync '+', '.join(descriptions)+' while tracking is running. ' if descriptions else '')
        if ENROLLMENT_SCOPE in selected:description+='Request new character links, with separate confirmation for each Journey. '
        result.append({'field':'approve_journey_tracking','title':'Track my Journeys',
            'description':description.strip(),'scopes':tracking})
    if BUILD_WRITE_SCOPE in selected:
        result.append({'field':'approve_build_write','title':'Edit my saved builds',
            'description':'Save edits to existing ER/ERR builds when you press Save in Desktop. No publishing or deleting.',
            'scopes':[BUILD_WRITE_SCOPE]})
    if JOURNEY_LIFECYCLE_SCOPE in selected:
        result.append({'field':'approve_journey_lifecycle','title':'Manage my Journeys',
            'description':'End or reopen an existing Journey when you confirm the action in Desktop.',
            'scopes':[JOURNEY_LIFECYCLE_SCOPE]})
    return result


def grouped_selection(data,*,purpose='connect'):
    """Connect covers base reads; each optional group requires an explicit choice.

    Old forms keep separate checkbox behavior. service.consent still verifies
    the transaction, requested subset, policy, CSRF and scope dependencies.
    """
    if data.get('consent_version')!=VERSION:raise TrackerError('invalid_request')
    requested=data['scope'].split()
    if any(scope not in STANDARD_SCOPES|{BUILD_WRITE_SCOPE} for scope in requested):
        raise TrackerError('invalid_scope')
    fields=('approve_journey_tracking','approve_build_write','approve_journey_lifecycle','approve_recovery')
    if any(data.get(field) not in (None,'yes') for field in fields):raise TrackerError('invalid_request')
    selected=set(requested)&set((*SCOPES,GAME_READ_SCOPE,GAME_ANALYZE_SCOPE))
    if purpose not in ('connect','recover_tracking'):raise TrackerError('invalid_request')
    for choice in choices(requested,purpose):
        if data.get(choice['field'])=='yes':selected.update(choice['scopes'])
    # Declining/missing a dependency never turns another checkbox into consent.
    if SCOPES[1] not in selected:selected.discard(BUILD_WRITE_SCOPE)
    if SCOPES[2] not in selected:
        selected.difference_update((*GAMEPLAY_SCOPES,ENROLLMENT_SCOPE,JOURNEY_LIFECYCLE_SCOPE,RECOVERY_SCOPE))
    if GAMEPLAY_SCOPES[0] not in selected:selected.difference_update(GAMEPLAY_SCOPES[1:])
    if purpose=='recover_tracking' and GAMEPLAY_SCOPES[0] not in selected:selected.discard(RECOVERY_SCOPE)
    return ' '.join(scope for scope in requested if scope in selected)
