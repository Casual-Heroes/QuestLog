"""Isolated fixed-host public provider worker; private configuration on stdin only.

Parent enforces an eight-second wall deadline including DNS and kills this child.
No actor credentials, DB, caller URL, arbitrary query or filesystem path accepted.
"""
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys
import time
from urllib.parse import urlsplit

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
import public_game_data as projection

FIELDS=('id,name,slug,summary,updated_at,game_type.type,game_status.status,version_parent,parent_game,version_title,'
    'platforms.id,platforms.name,genres.id,genres.name,external_games.uid,external_games.url,'
    'involved_companies.company.name,involved_companies.developer,involved_companies.publisher,'
    'release_dates.date,release_dates.category,release_dates.date_format.format,release_dates.y,release_dates.m,'
    'release_dates.platform.id,release_dates.release_region.region,release_dates.status.name')


class Failure(Exception):
    def __init__(self, code='provider_unavailable', retry=30, *, provider=None, reason='invalid_response', status=None):
        self.code=code;self.retry=max(1,min(3600,retry))
        self.provider=provider;self.reason=reason;self.status=status


def escaped(value):
    return ' '.join(value.split()).replace('\\','\\\\').replace('"','\\"')


def read(http,method,url,**kwargs):
    provider={'api.igdb.com':'igdb','id.twitch.tv':'igdb','store.steampowered.com':'steam_store',
        'api.steampowered.com':'steam_api','mcp.igdb.com':'igdb_mcp','mcp-auth.igdb.com':'igdb_mcp'}.get(urlsplit(url).hostname)
    try:return _read(http,method,url,provider,**kwargs)
    except Failure as exc:
        if exc.provider is None:exc.provider=provider
        raise
    except requests.Timeout:raise Failure(provider=provider,reason='upstream_timeout') from None
    except requests.RequestException:raise Failure(provider=provider,reason='upstream_connection') from None


def _read(http,method,url,provider,*,decode=None,**kwargs):
    with http.request(method,url,timeout=(1.5,2.5),allow_redirects=False,stream=True,**kwargs) as response:
        if response.status_code==429:
            delay=response.headers.get('Retry-After','30')
            raise Failure('rate_limited',int(delay) if delay.isascii() and delay.isdecimal() and len(delay)<=5 else 30,
                provider=provider,reason='upstream_rate_limit',status=429)
        if decode is not None and response.status_code in (200,202,204):return decode(response)
        if response.status_code!=200:raise Failure(provider=provider,reason='upstream_http',status=response.status_code)
        size=0;chunks=[]
        for block in response.iter_content(32768):
            size+=len(block)
            if size>2*1024*1024:raise Failure()
            chunks.append(block)
        try:return json.loads(b''.join(chunks))
        except (ValueError,UnicodeError):raise Failure() from None


MCP_URL = 'https://mcp.igdb.com/mcp'
MCP_PROTOCOL = '2025-03-26'
MCP_MAX_RESPONSE = 256 * 1024


def mcp_result(response, request_id):
    if request_id is None:
        return None
    if response.status_code != 200:
        raise Failure()
    sse = response.headers.get('Content-Type', '').split(';', 1)[0] == 'text/event-stream'
    body = b''
    total = 0

    def parse(payload):
        value = json.loads(payload)
        if not isinstance(value, dict) or value.get('jsonrpc') != '2.0':
            raise Failure()
        if sse and 'method' in value and 'id' not in value:
            return None
        if type(value.get('id')) is not int or value['id'] != request_id:
            raise Failure()
        result = value.get('result')
        if 'error' in value or not isinstance(result, dict):
            raise Failure()
        return result

    try:
        for chunk in response.iter_content(4096):
            total += len(chunk)
            if total > MCP_MAX_RESPONSE:
                raise Failure()
            body += chunk
            if not sse:
                continue
            body = body.replace(b'\r\n', b'\n')
            while b'\n\n' in body:
                event, body = body.split(b'\n\n', 1)
                payload = b'\n'.join(line[5:].lstrip(b' ') for line in event.split(b'\n')
                                     if line.startswith(b'data:'))
                if payload:
                    result = parse(payload)
                    if result is not None:
                        return result
        if not sse:
            return parse(body)
    except (ValueError, RecursionError):
        raise Failure() from None
    raise Failure()


def mcp_game_ids(http, config, query, limit):
    """The only MCP tool this worker can call is public game discovery."""
    client_id = config.get('mcp_client_id')
    secret = config.get('mcp_client_secret')
    if not client_id or not secret:
        raise Failure('provider_unconfigured', provider='igdb_mcp')
    auth = read(http, 'POST', 'https://mcp-auth.igdb.com/oauth2/token',
                auth=(client_id, secret),
                data={'grant_type': 'client_credentials', 'scope': 'igdb-mcp/read'})
    token = auth.get('access_token') if isinstance(auth, dict) else None
    if not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9._~+/=-]{1,8192}', token):
        raise Failure(provider='igdb_mcp')
    headers = {'Authorization': 'Bearer ' + token, 'Client-ID': client_id,
               'Accept': 'application/json, text/event-stream'}

    def rpc(method, request_id=None, **params):
        message = {'jsonrpc': '2.0', 'method': method}
        if request_id is not None:
            message['id'] = request_id
        if params:
            message['params'] = params

        def decode(response):
            result = mcp_result(response, request_id)
            if method == 'initialize':
                session_id = response.headers.get('Mcp-Session-Id')
                if session_id is not None:
                    if not re.fullmatch(r'[!-~]{1,256}', session_id):
                        raise Failure()
                    headers['Mcp-Session-Id'] = session_id
            return result

        return read(http, 'POST', MCP_URL, json=message, headers=headers.copy(), decode=decode)

    init = rpc('initialize', 1, protocolVersion=MCP_PROTOCOL, capabilities={},
               clientInfo={'name': 'QuestLog', 'version': '1.0'})
    if init.get('protocolVersion') != MCP_PROTOCOL:
        raise Failure(provider='igdb_mcp')
    headers['MCP-Protocol-Version'] = MCP_PROTOCOL
    rpc('notifications/initialized')
    result = rpc('tools/call', 2, name='semantic_search_games',
                 arguments={'query': query, 'limit': limit, 'fields': ['id']})
    structured = result.get('structuredContent')
    rows = structured.get('results') if isinstance(structured, dict) else None
    if result.get('isError', False) is not False or not isinstance(rows, list) or len(rows) > limit:
        raise Failure(provider='igdb_mcp')
    ids = []
    for row in rows:
        game = row.get('game') if isinstance(row, dict) else None
        game_id = projection.integer(game.get('id'), 1, 2147483647) if isinstance(game, dict) else None
        if game_id is None:
            raise Failure(provider='igdb_mcp')
        if game_id not in ids:
            ids.append(game_id)
    return ids


class Provider:
    def __init__(self, http, config, now):
        self.http=http;self.config=config;self.now=now;self.token=None;self.warnings=[]

    def igdb(self, endpoint, query):
        if endpoint not in ('games','release_dates','platforms','genres','release_date_regions'):raise Failure()
        if not self.token:
            if not self.config.get('client_id') or not self.config.get('client_secret'):raise Failure('provider_unconfigured')
            self.token=read(self.http,'POST','https://id.twitch.tv/oauth2/token',data={
                'client_id':self.config['client_id'],'client_secret':self.config['client_secret'],
                'grant_type':'client_credentials'}).get('access_token')
            if not isinstance(self.token,str) or not self.token:raise Failure()
        rows=read(self.http,'POST','https://api.igdb.com/v4/'+endpoint,
            data=query.encode(),headers={'Client-ID':self.config['client_id'],
            'Authorization':'Bearer '+self.token,'Content-Type':'text/plain','Accept':'application/json'})
        if not isinstance(rows,list) or len(rows)>51 or any(not isinstance(r,dict) for r in rows):raise Failure()
        return rows

    def store(self, appid):
        data=read(self.http,'GET','https://store.steampowered.com/api/appdetails',
            params={'appids':appid,'l':'english','cc':'us'})
        row=data.get(str(appid),{})
        if row.get('success') is not True or not isinstance(row.get('data'),dict):raise Failure()
        item=row['data']
        if item.get('steam_appid')!=appid:raise Failure()
        coming=(item.get('release_date') or {}).get('coming_soon')
        if type(coming) is not bool:raise Failure()
        return {'coming_soon':coming,'early_access':any(str(g.get('id'))=='70'
            for g in item.get('genres',[]) if isinstance(g,dict))}

    def mapped(self, appid):
        # Verify Steam URL+UID, not display-name similarity or lowest app ID.
        rows=self.igdb('games','fields '+FIELDS+';where external_games.uid="'+str(appid)+'";limit 25;')
        matching=[r for r in rows if appid in projection.steam_ids(r)]
        if len(matching)!=1:raise Failure('mapping_unavailable',provider='igdb',reason='mapping_unavailable')

    def execute(self,operation,args):
        limit=args.get('limit',25);offset=args.get('offset',0)
        if operation=='catalog_semantic_search':
            ids=mcp_game_ids(self.http,self.config,args['query'].strip(),args.get('limit',5))
            if not ids:return {'matches':[]},False
            rows=self.igdb('games','fields '+FIELDS+';where id = ('+','.join(map(str,ids))+');limit '+str(len(ids))+';')
            required=set(ids)
            if any(not projection.integer(row.get('id'),1,2147483647) or row['id'] not in required for row in rows):
                raise Failure(provider='igdb')
            matches={row['id']:projection.game(row,self.now) for row in rows}
            if len(matches)!=len(rows):raise Failure(provider='igdb')
            return {'matches':[matches[i] for i in ids if i in matches]},len(matches)!=len(ids)
        if operation=='catalog_references':
            endpoint='release_date_regions' if args['kind']=='regions' else args['kind']
            field='region' if args['kind']=='regions' else 'name'
            rows=self.igdb(endpoint,'fields id,'+field+';where '+field+' ~ *"'+escaped(args['query'])+'"*;sort '+field+' asc;limit '+str(limit+1)+';offset '+str(offset)+';')
            if args['kind']=='regions':rows=[{**r,'name':r.get('region')} for r in rows]
            return {'kind':args['kind'],'matches':projection.labels(rows[:limit]),'next_offset':offset+limit if len(rows)>limit else None},False
        if operation=='catalog_details':
            rows=self.igdb('games','fields '+FIELDS+';where id='+str(args['igdb_id'])+';limit 1;')
            if not rows:raise Failure('mapping_unavailable')
            if rows[0].get('id')!=args['igdb_id']:raise Failure()
            ids=projection.steam_ids(rows[0]);store=None;partial=False
            if len(ids)==1:
                try:store=self.store(ids[0])
                except Failure as exc:
                    partial=True
                    self.warnings.append({'provider':exc.provider or 'steam_store','reason':exc.reason,'upstream_status':exc.status})
            return {'game':projection.game(rows[0],self.now,store)},partial
        if operation in ('catalog_search','release_calendar'):
            filters=[];release_rows=None
            if operation=='release_calendar':
                filters=['date >= '+str(args['release_from']),'date <= '+str(args['release_to'])]
                for key,column in (('platform_ids','platform'),('region_ids','release_region')):
                    if args.get(key):filters.append(column+' = ('+','.join(map(str,args[key]))+')')
                if args.get('genre_ids'):filters.append('game.genres = ('+','.join(map(str,args['genre_ids']))+')')
                release_rows=self.igdb('release_dates','fields game.id,date,category,date_format.format,y,m,platform.id,release_region.region,status.name;where '
                    +' & '.join(filters)+';sort date asc;limit '+str(limit+1)+';offset '+str(offset)+';')
                ids=sorted({r['game']['id'] for r in release_rows[:limit] if isinstance(r.get('game'),dict)
                    and projection.integer(r['game'].get('id'),1,2147483647)})
                rows=self.igdb('games','fields '+FIELDS+';where id = ('+','.join(map(str,ids))+');limit 25;') if ids else []
                more=len(release_rows)>limit
            else:
                for key,column in (('platform_ids','platforms'),('genre_ids','genres')):
                    if args.get(key):filters.append(column+' = ('+','.join(map(str,args[key]))+')')
                if 'release_from' in args:filters.append('release_dates.date >= '+str(args['release_from']))
                if 'release_to' in args:filters.append('release_dates.date <= '+str(args['release_to']))
                rows=self.igdb('games','search "'+escaped(args['query'])+'";fields '+FIELDS+';'
                    +('where '+' & '.join(filters)+';' if filters else '')+'limit '+str(limit+1)+';offset '+str(offset)+';')
                more=len(rows)>limit
            games=[]
            for row in rows[:limit]:
                if release_rows is not None:
                    row={**row,'release_dates':[r for r in release_rows[:limit] if (r.get('game') or {}).get('id')==row['id']]}
                games.append(projection.game(row,self.now))
            return {('matches' if operation=='catalog_search' else 'games'):games,'next_offset':offset+limit if more else None},False
        appid=args['steam_app_id'];self.mapped(appid)
        if operation=='steam_news':
            params={'appid':appid,'count':40,'maxlength':2500}
            if 'before' in args:params['enddate']=args['before']
            if args.get('official_only',True):params['feeds']='steam_community_announcements'
            raw=read(self.http,'GET','https://api.steampowered.com/ISteamNews/GetNewsForApp/v2/',params=params)
            return projection.news(raw,appid,args),False
        if operation=='steam_reviews':
            query={'appid':appid,'filter':1,'languages':['all' if args.get('language','all')=='all' else 'english'],
                'purchase_type':1,'review_type':0,'num_per_page':max(1,args.get('sample_limit',5)),
                'filter_offtopic_activity':True,'display_language':'english','cursor':'*'}
            if args.get('window','recent')=='recent':query.update(date_range_start=max(0,self.now-30*86400),date_range_end=self.now)
            raw=read(self.http,'GET','https://api.steampowered.com/IUserReviewsService/GetAppReviews/v1/',params={'input_json':json.dumps(query,separators=(',',':'))})
            raw=raw.get('response',raw) if isinstance(raw,dict) else raw
            return projection.reviews(raw,appid,args,self.now),False
        raise Failure('unsupported_operation')


def main():
    try:
        raw=sys.stdin.buffer.read(16385)
        if len(raw)>16384:raise Failure()
        spec=json.loads(raw);started=int(time.time())
        with requests.Session() as http:
            http.trust_env=False
            provider=Provider(http,spec['config'],started)
            data,partial=provider.execute(spec['operation'],spec['arguments'])
        result={'data':data,'fetched_at':started,'partial':partial}
        if provider.warnings:result['warnings']=provider.warnings[:1]
    except Failure as exc:result={'error':exc.code,'retry_after':exc.retry,
        'provider':exc.provider,'reason':exc.reason,'upstream_status':exc.status}
    except Exception:result={'error':'provider_unavailable','retry_after':30,'reason':'worker_failure'}
    sys.stdout.write(json.dumps(result,allow_nan=False,separators=(',',':')))


if __name__=='__main__':main()
