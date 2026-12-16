"""FFXIV Tools workspace over the existing canonical QuestLog Journey flow.

No mock records or preview mode. Website planning works independently of the
optional, separately enrolled Desktop observation source.
"""
import hashlib
import json
import secrets
import time
from urllib.parse import urlencode

from django.http import Http404, HttpResponseNotFound, HttpResponseRedirect, JsonResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods
from django_ratelimit.decorators import ratelimit
from sqlalchemy import Boolean, JSON, column, inspect, insert, select, text, true, type_coerce, update
from sqlalchemy.exc import SQLAlchemyError

from app.public_errors import PublicInputError, public_validation_message
from app.db import get_db_session
from app.questlog_web.helpers import web_login_required, api_login_required
from app.questlog_web.hub_access import effective_access_mode, hub_user_allowed
from app.journeys import state as planning
from . import progress, schema as extra, service as tracker, sharing, state as tracked_state

ROOT = '/ffxiv/tools/journeys/'
API = '/api/ffxiv/journeys/'
PLAN_ACTIONS = ('save_plan','add','queue','complete_current','make_next','remove_queued')


class Conflict(ValueError):
    pass


def revision(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,default=str).encode()).hexdigest()


def allowed(user):
    return hub_user_allowed(user, effective_access_mode('ffxiv', 'journeys'))


def private(response):
    response['Cache-Control'] = 'private, no-store'
    response['Pragma'] = 'no-cache'
    response['Referrer-Policy'] = 'no-referrer'
    response['Vary'] = 'Cookie'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


def browser_private(response):
    response = private(response)
    # Same-origin forms need Origin/Referer for Django CSRF verification.
    # Never disclose the private Journey URL to another origin.
    response['Referrer-Policy'] = 'same-origin'
    return response


def validate_text(value, maximum, *, required=False):
    if value is not None and not isinstance(value, str):
        raise PublicInputError('Use text for this field.')
    result = planning.normalize_plain_text(value, maximum)
    if required and not result:
        raise PublicInputError('Give your Journey a name.')
    return result


def owned(db, owner, token, *, lock=False):
    if not isinstance(token, str) or not 16 <= len(token) <= 100:
        raise Http404
    clause = ' FOR UPDATE' if lock and db.bind.dialect.name != 'sqlite' else ''
    row = db.execute(text('SELECT id,user_id,session_token,build_name,game,game_mode,started_at,ended_at,'
        'death_count,session_death_count,listener_session_sec,lifetime_playtime_sec,session_start_ts,is_paused,is_public '
        'FROM sl_collection_sessions WHERE session_token=:token AND user_id=:owner '
        "AND game='ffxiv' AND COALESCE(is_archived,0)!=2"+clause), {'token':token,'owner':owner}).mappings().first()
    if row is None:
        raise Http404
    return dict(row)


def extension(db, row):
    """An optional addon source is joined by exact canonical source ID, not name."""
    inspector = inspect(db.connection())
    if not inspector.has_table(extra.journeys.name):
        return None
    if 'source_id' not in {column['name'] for column in inspector.get_columns(extra.journeys.name)}:
        return None
    return db.execute(select(extra.journeys).where(extra.journeys.c.owner_id == row['user_id'],
        extra.journeys.c.source_id == row['id'])).mappings().first()


def create_canonical(db, owner, data, *, now=None):
    now = int(time.time()) if now is None else now
    name = validate_text(data.get('build_name') or data.get('name'), 100, required=True)
    current = validate_text(data.get('current_goal'), 300)
    next_action = validate_text(data.get('next_action'), 300)
    if data.get('build_id') or data.get('is_hardcore') or data.get('is_public') or data.get('items'):
        raise PublicInputError('FFXIV Journeys start private, without Elden Ring builds, competition settings or equipment imports.')
    token = secrets.token_urlsafe(16)
    result = db.execute(text('INSERT INTO sl_collection_sessions '
        '(user_id,session_token,build_name,game,game_mode,started_at,session_type,timing_mode,'
        'is_public,is_hardcore,is_paused,session_start_ts) '
        "VALUES(:owner,:token,:name,'ffxiv','online',:now,'run','manual',0,0,1,NULL)"),
        {'owner':owner,'token':token,'name':name,'now':now})
    source_id = result.lastrowid
    if current or next_action:
        planning.save_owned_soulslike_state(db, user_id=owner, token=token, payload={
            'current_goal':current,'next_action':next_action,'current_objective_type':'goal',
            'next_objective_type':'goal','private_notes':None,'share_current_goal':False,'share_next_action':False})
    return {'ok':True,'session_id':source_id,'token':token,'game':'ffxiv','manage_url':ROOT+token+'/'}


def prepare_extension(db, owner, source, *, now=None):
    """Explicit website setup; no grant/character binding is created here."""
    if not extra.ready(db):
        return None
    current = extension(db,source)
    if current:
        return current['id']
    identity = tracker.opaque()
    db.execute(insert(extra.journeys).values(id=identity,owner_id=owner,source_id=source['id'],
        name=source['build_name'],character_label='Character not linked',character_commitment=None,
        grant_id=None,revision=1,state=tracker.encode(tracked_state.initial()),selected='[]',
        created_at=int(time.time()) if now is None else now))
    return identity


def capture_baseline(db, source):
    row = db.execute(text('SELECT death_count,lifetime_playtime_sec FROM sl_collection_sessions '
        "WHERE id=:id AND user_id=:owner AND game='ffxiv'"),{'id':source['source_id'],'owner':source['owner_id']}).mappings().first()
    if row is None:
        raise Http404
    value = json.loads(source['state'])
    return {'deaths':max(0,int(row['death_count'] or 0)-value['total_deaths']),
            'seconds':max(0,int(row['lifetime_playtime_sec'] or 0)-value['played_seconds'])}


def sync_canonical(db, source, value):
    baseline = json.loads(source['canonical_baseline'] or '{}')
    db.execute(text('UPDATE sl_collection_sessions SET death_count=:deaths,session_death_count=:session_deaths,'
        'listener_session_sec=:seconds,lifetime_playtime_sec=:lifetime,is_paused=:paused,'
        "session_start_ts=NULL,timing_mode='listener' WHERE id=:id AND user_id=:owner AND game='ffxiv'"),
        {'id':source['source_id'],'owner':source['owner_id'],
         'deaths':int(baseline.get('deaths',0))+value['total_deaths'],'session_deaths':value['session_deaths'],
         'seconds':value['session_seconds'],'lifetime':int(baseline.get('seconds',0))+value['played_seconds'],
         'paused':0 if value['status']=='tracking' else 1})


def check_creation_allowed(db, user):
    if not getattr(user, 'email_verified', False):
        count = db.execute(text('SELECT COUNT(*) FROM sl_collection_sessions WHERE user_id=:owner '
            'AND COALESCE(is_archived,0)!=2'), {'owner':user.id}).scalar()
        if count:
            raise PublicInputError('Verify your email before creating another Journey.')


def create_from_shared_flow(request, data):
    if not allowed(request.web_user):
        return private(JsonResponse({'ok':False,'error':'hub_access_required'},status=403))
    try:
        with get_db_session() as db:
            check_creation_allowed(db,request.web_user)
            result = create_canonical(db, request.web_user.id, data)
            prepare_extension(db,request.web_user.id,owned(db,request.web_user.id,result['token']))
        return private(JsonResponse(result))
    except ValueError as error:
        return private(JsonResponse({'ok':False,'error':public_validation_message(error, 'Invalid Journey request.')},status=400))
    except (SQLAlchemyError, planning.JourneyStateUnavailable):
        return private(JsonResponse({'ok':False,'error':'Journey planning is unavailable. Nothing was saved.'},status=503))


def control_owned(db, owner, token, action, *, now=None):
    now = int(time.time()) if now is None else now
    row = owned(db, owner, token, lock=True)
    if action not in ('start','pause','end','reopen'):
        raise ValueError('Choose a valid Journey action.')
    source = extension(db,row)
    if source and source['grant_id'] is not None and action == 'start':
        raise ValueError('Start the enrolled Tracker in Desktop. Website timing is manual only.')
    ended, paused = row['ended_at'] is not None, bool(row['is_paused'])
    if action == 'start' and ended:
        raise ValueError('Reopen this Journey before starting a session.')
    if action == 'reopen' and not ended:
        raise ValueError('This Journey is already open.')
    if ended and action != 'reopen':
        raise ValueError('Reopen this Journey before changing session timing.')
    seconds = int(row['listener_session_sec'] or 0)
    lifetime = int(row['lifetime_playtime_sec'] or 0)
    elapsed = max(0,now-int(row['session_start_ts'])) if not ended and not paused and row['session_start_ts'] else 0
    seconds += elapsed
    lifetime += elapsed
    changes = {'owner':owner,'id':row['id'],'seconds':seconds,'lifetime':lifetime,
        'paused':0 if action == 'start' else 1, 'started':now if action == 'start' else None,
        'ended':now if action == 'end' else None}
    db.execute(text('UPDATE sl_collection_sessions SET listener_session_sec=:seconds,lifetime_playtime_sec=:lifetime,'
        "is_paused=:paused,session_start_ts=:started,ended_at=:ended,timing_mode='manual' WHERE id=:id AND user_id=:owner"),changes)
    if source:
        value = json.loads(source['state'])
        # Explicit owner pause/end invalidates the active source generation too.
        value = tracked_state.control(value,'pause',now)
        db.execute(update(extra.journeys).where(extra.journeys.c.id == source['id']).values(
            state=tracker.encode(value),revision=source['revision']+1))
        if source['grant_id'] is not None:
            sync_canonical(db,source,value)
    return {'ok':True,'play_session_id':None}


def load_plan(db, row, *, lock=False):
    return planning.load_journey_state(db, source_type=planning.SOURCE_SOULSLIKE,
        source_id=row['session_token'], owner_user_id=row['user_id'], is_owner=True, lock=lock)


def _owner_share_context(request, db, row):
    share = sharing.owner_share(db, row)
    path = ROOT + row['session_token'] + '/' if share['is_public'] else share['invite_path']
    if path:
        share['url'] = request.build_absolute_uri(path)
        if share['include_watchlist']:
            share['url'] += '#watchlist'
    return share


def apply_plan(db, row, action, values, *, browser_plan=None, existing_plan=None):
    binding = {'user_id': row['user_id'], 'token': row['session_token']}
    if action == 'save_plan':
        visibility = browser_plan
        if visibility is None:
            previous = existing_plan if existing_plan is not None else load_plan(db, row, lock=True)
            # Native clients have no visibility controls. Preserve consent only
            # while the shared text stays the same.
            visibility = {
                flag: bool(previous[flag] and previous[field] == planning.normalize_plain_text(
                    values.get(field), planning.OBJECTIVE_TITLE_MAX_LENGTH,
                ))
                for flag, field in (('share_current_goal', 'current_goal'), ('share_next_action', 'next_action'))
            }
        return planning.save_owned_soulslike_state(db, **binding, payload={
            'current_goal': values.get('current_goal'), 'next_action': values.get('next_action'),
            'private_notes': values.get('private_notes'), 'current_objective_type': 'goal',
            'next_objective_type': 'goal', **visibility,
        })
    change = {'action': action}
    if action in ('add', 'queue'):
        change.update(title=values.get('new_objective_title'), objective_type='goal',
                      is_public=browser_plan is not None and values.get('share_new_objective') == 'yes')
    if action in ('make_next', 'remove_queued'):
        change['objective_id'] = values.get('objective_id')
    if action == 'set_visibility' and browser_plan is not None:
        change.update(objective_id=values.get('objective_id'), is_public=values.get('is_public') == 'yes')
        return planning.mutate_owned_soulslike_plan(db, **binding, payload=change, allow_visibility_edit=True)
    return planning.mutate_owned_soulslike_plan(db, **binding, payload=change)


def recent_moments(db, source_id):
    from .labels import label

    titles = {'player_died':'Personal death', 'alive_again':'Alive again', 'duty_wiped':'Duty wipe reported',
              'duty_started':'Duty started', 'duty_completed':'Duty completed', 'duty_recommenced':'Duty recommenced'}
    receipts = extra.receipts.c
    event = type_coerce(receipts.payload, JSON)['event']
    kind = event['kind'].as_string()
    duty_id = event['duty_id'].as_integer()
    moment_filter = kind.in_(tuple(titles))
    if db.get_bind().dialect.name in ('mysql', 'mariadb') and any(
        index['name'] == 'ix_ffj_recent_moment' and index['column_names'] ==
        ['journey_id', 'recent_moment', 'created_at', 'operation_id']
        for index in inspect(db.connection()).get_indexes(extra.receipts.name)
    ):
        moment_filter = column('recent_moment', Boolean) == true()
    records = db.execute(select(receipts.created_at, kind, duty_id).where(
        receipts.journey_id == source_id, moment_filter,
    ).order_by(receipts.created_at.desc(), receipts.operation_id.desc()).limit(30))
    moments = []
    for recorded_at, event_kind, recorded_duty in records:
        title = titles[event_kind]
        name = label('ContentFinderCondition', recorded_duty)
        if name:
            title = f'{title} · {name}'[:300]
        moments.append({'title': title, 'recorded_at': recorded_at})
    return moments


def _goal_revision(row, source) -> str:
    """Exclude unrelated heartbeat revisions but bind results to this session."""
    if not source:
        return revision([row['id'], None])
    state = json.loads(source['state'])
    return revision([row['user_id'], row['id'], row['ended_at'], source['id'],
                     row['is_paused'], row['session_start_ts'],
                     source['grant_id'], source['character_commitment'], source['selected'],
                     source['active_snapshot'], state.get('session_baseline_snapshot'),
                     state['generation'], state['status']])


def _goal_rows(db, source, now: int) -> list:
    goals = tracker.goal_projection(db,source,now)['results'] if source else []
    # Catalog labels are display data, never row-ID fallbacks.
    from .labels import label
    for goal in goals:
        goal['name'] = goal['name'] or label('Achievement',goal['achievement_id'])
    return goals


def payload(db, row, now, *, lock_plan=False, live=False):
    plan = load_plan(db, row, lock=lock_plan)
    source = extension(db,row)
    observed = tracker.read_output(db,source,now) if source else None
    value = observed['state'] if observed else None
    manual_running = row['ended_at'] is None and not row['is_paused'] and bool(row['session_start_ts'])
    manual_elapsed = max(0,now-int(row['session_start_ts'])) if manual_running else 0
    from .labels import label
    goals = None if live else _goal_rows(db, source, now)
    context = value['context'] if value and value['fresh'] else None
    duty = value['duty'] if value else None
    tracking = bool(value and value['status'] == 'tracking' and value['lease_until'])
    # These owner-only hints carry no stale observations and do not change the lease.
    presentation_grace = 8
    refreshing = tracking and not value['fresh'] and now < value['lease_until'] + presentation_grace
    journal = tracker.quest_journal_projection(db, source, now, browser=True) if source else None
    journal_refreshing = False
    if tracking and journal['status'] == 'unavailable' and journal['observed_at'] is None:
        saved = json.loads(source['state']).get('quest_journal')
        journal_refreshing = bool(
            saved and saved['status'] == 'partial'
            and now < min(value['lease_until'], saved['observed_at'] + tracked_state.LEASE) + presentation_grace
            and tracker.source_authorized(db, source, now, also_required=(tracker.PLAY_PROGRESS_SCOPE,))
        )
    output = {'schema':'questlog.ffxiv-workspace.v1','name':row['build_name'],'ended':row['ended_at'] is not None,
        'started_at':row['started_at'],'planning':plan,'source_connected':bool(value and value['fresh']),
        'source_enrolled':bool(source and source['grant_id']), 'watchlist_available':bool(source and source['active_snapshot']),
        'goals':goals,'context':{'job':label('ClassJob',context['job_id']) if context else None,
            'level':context['level'] if context else None,'synced_level':context['synced_level'] if context else None,
            'area':label('TerritoryType',context['territory_id']) if context else None},
        'duty':({'name':label('ContentFinderCondition',duty['duty_id']),**{k:v for k,v in duty.items() if k != 'duty_id'}} if duty else None),
        'deaths':int(row['death_count'] or 0),
        'session_deaths':int(row['session_death_count'] or 0),
        'clock':{'mode':'tracker' if source and source['grant_id'] else 'manual',
            'seconds':value['session_seconds'] if source and source['grant_id'] else int(row['listener_session_sec'] or 0)+manual_elapsed,
            'running':bool(value['fresh']) if source and source['grant_id'] else bool(manual_running),
            'valid_until':value['lease_until'] if source and source['grant_id'] else None},
        'lifetime_seconds':(int(json.loads(source['canonical_baseline'] or '{}').get('seconds',0))+value['played_seconds']) if source and source['grant_id'] else int(row['lifetime_playtime_sec'] or 0)+manual_elapsed,
        'watchlist_count':None,'timeline':[], 'source_refreshing':refreshing,
        'journal_refreshing':journal_refreshing, 'quest_journal':journal}
    if source:
        from .companion_tracking import browser_projection
        companion = browser_projection(db, source, now, owner=row['user_id'])
        if companion is not None:
            output['companion'] = companion
        snapshot = db.execute(select(extra.snapshots).where(extra.snapshots.c.id == source['active_snapshot'])).mappings().first()
        output['watchlist_count'] = snapshot['row_count'] if snapshot else None
        output['timeline'] = recent_moments(db, source['id'])
    output['goal_revision'] = _goal_revision(row, source)
    output['goal_lease'] = tracked_state.LEASE
    if live:
        del output['goals']
    versioned = {**output,'clock':{**output['clock'],'seconds':None},'lifetime_seconds':None}
    output['revision'] = revision(versioned)
    output['planning_revision'] = revision(plan)
    output['control_revision'] = revision([row['ended_at'],row['is_paused'],row['session_start_ts'],source['grant_id'] if source else None])
    output['source_id'] = row['id']
    output['source_revision'] = source['revision'] if source else None
    output['server_now'] = now
    return output


@never_cache
@csrf_protect
@require_http_methods(['GET','POST'])
@ratelimit(key='ip', rate='120/m', method='GET', block=True)
def page(request, token=None):
    from app.questlog_web.helpers import get_web_user
    user = get_web_user(request)
    request.web_user = user
    if token is not None and request.method == 'GET':
        try:
            with get_db_session() as db:
                row = sharing.canonical_row(db, token=token) if 16 <= len(token) <= 100 else None
                if not row:
                    return private(HttpResponseNotFound('Journey unavailable.'))
                is_owner = user is not None and user.id == row['user_id']
                if not is_owner:
                    if not row['is_public'] or row['is_banned'] or row['is_disabled']:
                        return private(HttpResponseNotFound('Journey unavailable.'))
                    return sharing.render_view(request, db, row)
        except SQLAlchemyError:
            return private(JsonResponse({'error':'Journey workspace is temporarily unavailable.'}, status=503))
    if user is not None:
        return account_page(request,token)
    if not allowed(None):
        return private(JsonResponse({'error':'hub_access_required'},status=403))
    if token is not None or request.method != 'GET':
        if request.method == 'POST':
            return private(JsonResponse({'error':'Login required for account Journey changes.'},status=401))
        return browser_private(HttpResponseRedirect('/login/?'+urlencode({'next':request.path})))
    return browser_private(render(request,'questlog_web/sl_runs_guest.html',{
        'web_user':None,'active_page':'ffxiv_tools','selected_game':'ffxiv',
        'guest_journey_games':(('ffxiv','Final Fantasy XIV'),),
        'guest_journey_scope':'ffxiv','ffxiv_guest_journey':True,
    }))


@never_cache
@web_login_required
@csrf_protect
@require_http_methods(['GET','POST'])
@ratelimit(key=lambda group, request: str(request.web_user.id),rate='60/m',block=True)
def account_page(request, token=None):
    if not allowed(request.web_user):
        return private(JsonResponse({'error':'hub_access_required'},status=403))
    error = ''
    settings_tab = request.GET.get('tab') == 'settings'
    try:
        with get_db_session() as db:
            if request.method == 'POST':
                if int(request.META.get('CONTENT_LENGTH') or 0) > 16384:
                    raise ValueError('Keep this request under 16 KB.')
                if token is None:
                    check_creation_allowed(db,request.web_user)
                    result = create_canonical(db,request.web_user.id,request.POST)
                    prepare_extension(db,request.web_user.id,owned(db,request.web_user.id,result['token']))
                    return browser_private(HttpResponseRedirect(result['manage_url']))
                row = owned(db,request.web_user.id,token,lock=True)
                action = request.POST.get('action')
                if action == 'set_automatic_collections':
                    from .companion_tracking import set_preference
                    choice = request.POST.get('automatic')
                    if choice not in ('yes', 'no'):
                        raise ValueError('Choose whether to track collections automatically.')
                    set_preference(db, row, choice == 'yes', int(time.time()))
                    return browser_private(HttpResponseRedirect(ROOT + token + '/?tab=settings#xiv-companion-collections'))
                if action == 'set_duty_death_consent':
                    from . import death_consent
                    fields = ('action', 'decision', 'consent_revision')
                    if any(len(request.POST.getlist(field)) != 1 for field in fields):
                        raise ValueError('Choose a single Journey consent decision.')
                    death_consent.save(db, row, extension(db, row), request.POST['decision'],
                                       request.POST['consent_revision'], int(time.time()))
                    return browser_private(HttpResponseRedirect(ROOT + token + '/?tab=settings#xiv-duty-death-consent'))
                if action == 'set_saved_collection_ai':
                    from . import saved_collection_access
                    saved_collection_access.save(db, row, extension(db, row), request.POST, int(time.time()))
                    return browser_private(HttpResponseRedirect(ROOT + token + '/?tab=settings#xiv-saved-collections-ai'))
                if action == 'set_collection_ai':
                    from .collections_views import update_owner_choice
                    update_owner_choice(db, row, request.POST, int(time.time()))
                    return browser_private(HttpResponseRedirect(ROOT + token + '/?tab=settings#xiv-native-collections'))
                if action == 'save_progress_settings':
                    progress.save(db, row, request.POST)
                    return browser_private(HttpResponseRedirect(ROOT + token + '/?tab=settings#share'))
                if action in ('publish_journey', 'make_private', 'create_invite', 'revoke_invite', 'save_watchlist_visibility'):
                    if action in ('create_invite', 'revoke_invite'):
                        sharing.save_private_invite(db, row, create=action == 'create_invite')
                    else:
                        public = bool(row['is_public']) if action == 'save_watchlist_visibility' else action == 'publish_journey'
                        include = None if action == 'make_private' else request.POST.get('include_watchlist') == 'yes'
                        sharing.save_visibility(db, row, public=public, include_watchlist=include)
                    return browser_private(HttpResponseRedirect(ROOT + token + '/?tab=settings#share'))
                publish_plan = action == 'save_and_publish'
                if publish_plan:
                    action = 'save_plan'
                plan_action = action in PLAN_ACTIONS or action == 'set_visibility'
                live = payload(db,row,int(time.time()),lock_plan=plan_action)
                if plan_action:
                    if request.POST.get('planning_revision') != live['planning_revision']:
                        raise Conflict('Your plan changed in another window. Your draft is kept below; reload before saving it.')
                if action in ('start','pause','end','reopen'):
                    if request.POST.get('control_revision') != live['control_revision']:
                        raise Conflict('Session controls changed. Reload before trying again.')
                if action in ('start','pause','end','reopen'):
                    control_owned(db,request.web_user.id,token,action)
                elif plan_action:
                    apply_plan(db, row, action, request.POST, browser_plan={
                        flag: request.POST.get(flag) == 'yes'
                        for flag in ('share_current_goal', 'share_next_action')
                    })
                    if publish_plan:
                        sharing.save_visibility(db, row, public=True)
                elif action in ('add_goal','remove_goal'):
                    source = extension(db,row)
                    if not source:
                        raise ValueError('Connect Desktop and import your watchlist first.')
                    tracker.browser_selection(db,request.web_user.id,source['id'],int(request.POST.get('expected_revision','')),
                        int(request.POST.get('achievement_id','')),action=='add_goal',int(time.time()))
                elif action == 'unlink':
                    source = extension(db,row)
                    if source:
                        tracker.unlink(db,request.web_user.id,source['id'],int(request.POST.get('expected_revision','')))
                else:
                    raise ValueError('Choose a valid Journey action.')
                suffix = '/?tab=settings#journey-settings' if settings_tab else '/'
                return browser_private(HttpResponseRedirect(ROOT+token+suffix))
            if token:
                row = owned(db,request.web_user.id,token)
                if request.GET.get('collection_fragment') == '1':
                    return progress.render_collection_fragment(request, db, row, owner=True)
                if request.GET.get('companion_presentation') == '1':
                    from .presentation import owner
                    return owner(request, db, row, int(time.time()))
                state = payload(db,row,int(time.time()))
                watch_rows = []
                page_number = min(1000000,max(0,int(request.GET.get('page','0'))))
                source = extension(db,row)
                if source and source['active_snapshot']:
                    query = request.GET.get('q','').casefold()
                    if len(query)>80:
                        raise ValueError('Keep your search under 80 characters.')
                    page_number = min(1000000,max(0,int(request.GET.get('page','0'))))
                    from .labels import label
                    selected = select(extra.watch).where(extra.watch.c.snapshot_id == source['active_snapshot'])
                    if query:
                        from .labels import tables
                        matches = [int(key) for key,name in tables().get('Achievement',{}).items() if query in name.casefold()]
                        selected = selected.where(extra.watch.c.achievement_id.in_(matches))
                    from .watchlist_progress import display_rows

                    entries = db.execute(selected.order_by(extra.watch.c.achievement_id)
                                         .offset(page_number * 50).limit(51)).mappings().all()
                    for item in display_rows(db, source['id'], source['active_snapshot'], entries):
                        name = label('Achievement',item['achievement_id'])
                        watch_rows.append({**dict(item),'name':name})
                context = {'journey':state,'token':token,'snapshot_url':API+token+'/state/',
                    'companion_character_label':source['character_label'] if source and state.get('companion') else None,
                    'share':_owner_share_context(request, db, row),
                    'journey_progress': progress.context(db, row, owner=True, params=request.GET),
                    'duty_groups': sharing.duty_groups(db, source, int(time.time())),
                    'watch_rows':watch_rows[:50],'watch_has_next':len(watch_rows)>50,
                    'source_revision':source['revision'] if source else None,
                    'selected_ids':json.loads(source['selected']) if source else [],
                    'page_number':page_number,'search_query':request.GET.get('q',''),
                    'watch_next_url':'?'+urlencode({'page':page_number+1,'q':request.GET.get('q','')}),
                    'watch_previous_url':'?'+urlencode({'page':max(0,page_number-1),'q':request.GET.get('q','')})}
            else:
                rows = db.execute(text("SELECT session_token,build_name,started_at,ended_at,death_count,is_public FROM sl_collection_sessions "
                    "WHERE user_id=:owner AND game='ffxiv' AND COALESCE(is_archived,0)!=2 ORDER BY started_at DESC LIMIT 100"),
                    {'owner':request.web_user.id}).mappings()
                context = {'journeys':list(rows)}
    except (ValueError, planning.JourneyStateUnavailable, tracker.TrackerError) as exc:
        conflict = isinstance(exc, (Conflict, progress.StaleProgress)) or isinstance(exc,tracker.TrackerError) and exc.status == 409
        error = str(exc) if isinstance(exc,ValueError) else ('Tracker progress changed. Reload before trying again.' if conflict else 'Journey planning is temporarily unavailable.')
        draft = request.POST if not token or request.POST.get('action') in ('save_plan', 'save_and_publish') else None
        context = {'form_error':error,'token':token,'draft':draft,'conflict':conflict}
        if token:
            settings_tab = settings_tab or request.POST.get('action') in (
                'set_automatic_collections','set_collection_ai','set_saved_collection_ai','set_duty_death_consent','save_progress_settings',
                'make_private','publish_journey','create_invite','revoke_invite','save_watchlist_visibility')
            try:
                with get_db_session() as db:
                    row = owned(db, request.web_user.id, token)
                    state = payload(db, row, int(time.time()))
                    context.update(journey=state,snapshot_url=API+token+'/state/',
                        source_revision=state['source_revision'], share=_owner_share_context(request, db, row),
                        journey_progress=progress.context(db, row, owner=True))
            except SQLAlchemyError:
                return private(JsonResponse({'error':'Journey workspace is temporarily unavailable.'},status=503))
    except SQLAlchemyError:
        return private(JsonResponse({'error':'Journey workspace is temporarily unavailable.'},status=503))
    if settings_tab and token and context.get('journey'):
        from . import death_consent, saved_collection_access
        from .collections_views import owner_access
        try:
            with get_db_session() as db:
                canonical = owned(db, request.web_user.id, token)
                source = extension(db, canonical)
                now = int(time.time())
                context['collection_access'] = owner_access(db, source, now)
                context['saved_collection_access'] = saved_collection_access.preference(db, source, now)
                context['duty_death_consent'] = death_consent.preference(db, source, now)
        except SQLAlchemyError:
            context['collection_access'] = None
            context['duty_death_consent'] = None
    context['settings_tab'] = settings_tab
    context.update(web_user=request.web_user,active_page='ffxiv_tools',root=ROOT)
    return browser_private(render(request,'questlog_web/ffxiv_journeys.html',context,status=(409 if context.get('conflict') else 400) if error else 200))


@never_cache
@api_login_required
@require_http_methods(['GET'])
@ratelimit(key=lambda group, request: str(request.web_user.id),rate='60/m',block=True)
def snapshot(request, token):
    if not allowed(request.web_user):
        return private(JsonResponse({'error':'hub_access_required'},status=403))
    try:
        with get_db_session() as db:
            row = owned(db, request.web_user.id, token)
            now = int(time.time())
            view = request.GET.get('view')
            if view == 'goals':
                source = extension(db, row)
                result = {'schema': 'questlog.ffxiv-workspace-goals.v1',
                          'source_id': row['id'], 'goal_revision': _goal_revision(row, source),
                          'goals': _goal_rows(db, source, now)}
            else:
                result = payload(db, row, now, live=view == 'live')
    except SQLAlchemyError:
        return private(JsonResponse({'error':'Journey workspace is temporarily unavailable.'},status=503))
    return private(JsonResponse(result))
