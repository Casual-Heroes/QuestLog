"""Owner-only random selection. Never accepts a Steam identity or actor override."""
import hashlib
import secrets
import time

from django.core.cache import cache
from sqlalchemy import text

from app.db import get_db_session
from . import game_services as s

TTL=60


def linked_identity(owner):
    with get_db_session() as db:
        row=db.execute(text('SELECT steam_id,is_banned,is_disabled FROM web_users WHERE id=:owner'),{'owner':owner}).mappings().first()
    if not row or row['is_banned'] or row['is_disabled']:s.fail('account_unavailable',403)
    identity=row['steam_id']
    if not identity:s.fail('steam_not_linked',409)
    if not isinstance(identity,str) or not identity.isascii() or not identity.isdecimal() or len(identity)!=17:
        s.fail('steam_link_invalid',409)
    return identity


def pick(owner,payload):
    s.exact(payload,{'unplayed_only','exclude_app_ids','min_playtime_minutes','max_playtime_minutes'})
    unplayed=payload.get('unplayed_only',False)
    if type(unplayed) is not bool:s.fail('invalid_boolean')
    excluded=payload.get('exclude_app_ids',[])
    if not isinstance(excluded,list) or len(excluded)>100:s.fail('invalid_exclusions')
    excluded={s.integer(value,1,2**32-1) for value in excluded}
    minimum=s.integer(payload.get('min_playtime_minutes',0),0,2**31-1)
    maximum=s.integer(payload.get('max_playtime_minutes',2**31-1),0,2**31-1)
    if minimum>maximum or (unplayed and minimum>0):s.fail('incompatible_filters')
    identity=linked_identity(owner)
    key='steamquest-owner:'+hashlib.sha256((str(owner)+':'+identity).encode()).hexdigest()
    cached=cache.get(key)
    now=int(time.time())
    if not isinstance(cached,dict) or now-cached.get('observed_at',0)>=TTL:
        from app.questlog_web.helpers import STEAM_API_KEY
        from app.questlog_web.steam_auth import get_steam_owned_games,SteamAPIError
        from .steam_activity import _owner_lock,ActivityUnavailable
        try:
            with _owner_lock(owner):
                # Share the activity lock to avoid simultaneous owner refreshes.
                games=get_steam_owned_games(identity,STEAM_API_KEY,include_free=True,
                    raise_on_error=True,timeout=(2,2),max_response_bytes=4*1024*1024)
        except SteamAPIError as exc:
            cache.delete(key)
            s.fail('steam_'+exc.kind,403 if exc.kind=='library_private' else 503)
        except ActivityUnavailable:s.fail('steam_busy',429)
        if not isinstance(games,list) or len(games)>50000:s.fail('steam_invalid_response',503)
        cached={'games':games,'observed_at':now}
        # Recheck the actual stored link before caching/returning its data.
        if linked_identity(owner)!=identity:s.fail('steam_link_changed',409)
        cache.set(key,cached,TTL)
    eligible={}
    for row in cached['games']:
        if not isinstance(row,dict):s.fail('steam_invalid_response',503)
        appid=row.get('app_id');minutes=row.get('playtime_minutes',0);name=row.get('name')
        if type(appid) is not int or not 1<=appid<=2**32-1 or type(minutes) is not int or minutes<0:
            s.fail('steam_invalid_response',503)
        if not isinstance(name,str) or not name.strip():continue
        if appid in excluded or not minimum<=minutes<=maximum or (unplayed and minutes):continue
        eligible[appid]={'steam_app_id':appid,'name':name[:255],'playtime_minutes':minutes,
            'store_url':f'https://store.steampowered.com/app/{appid}/',
            'steamquest_url':'https://questlog.casual-heroes.com/steamquest/'}
    if linked_identity(owner)!=identity:s.fail('steam_link_changed',409)
    if not eligible:s.fail('steam_no_matching_games',404)
    return {'schema':'questlog.steamquest-pick.v1','game':secrets.choice(list(eligible.values())),
        'eligible_count':len(eligible),'observed_at':cached['observed_at'],
        'library_age_seconds':max(0,now-cached['observed_at']),'maximum_cache_seconds':TTL,
        'selection':'uniform_random_from_owned_library','persistent':False,
        'library_contents_returned':False}
