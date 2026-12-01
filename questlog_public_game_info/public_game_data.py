"""Pure public-provider projection. No accounts, prompts, credentials or writes."""
from datetime import datetime, timezone
from html.parser import HTMLParser
import re
from urllib.parse import urlsplit


class InvalidProvider(ValueError):
    pass


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []; self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'): self.hidden += 1
        elif not self.hidden: self.parts.append(' ')

    def handle_endtag(self, tag):
        if tag in ('script', 'style'): self.hidden = max(0, self.hidden-1)
        elif not self.hidden: self.parts.append(' ')

    def handle_data(self, data):
        if not self.hidden: self.parts.append(data)


def text(value, maximum):
    if not isinstance(value, str): return '', False
    parser = _Text(); parser.feed(value[:200000])
    clean = re.sub(r'\[[^\]\r\n]{1,500}\]', ' ', ''.join(parser.parts))
    clean = re.sub(r'[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]', ' ', clean)
    clean = ' '.join(clean.split())
    return clean[:maximum], len(clean) > maximum or len(value) > 200000


def integer(value, low=0, high=4102444800):
    return value if type(value) is int and low <= value <= high else None


def safe_link(value, hosts):
    if not isinstance(value, str) or len(value) > 2000 or re.search(r'[\s\\\x00-\x1f]', value): return None
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError: return None
    return value if (parsed.scheme == 'https' and parsed.hostname in hosts and not parsed.username
        and not parsed.password and port in (None, 443) and not parsed.fragment and not parsed.query) else None


def labels(rows):
    if not isinstance(rows, list): return []
    result = []
    for row in rows[:100]:
        if isinstance(row, dict) and integer(row.get('id'), 1, 2147483647):
            name, _ = text(row.get('name'), 200)
            if name: result.append({'id':row['id'], 'name':name})
    return result


def steam_ids(row):
    ids = set()
    for value in row.get('external_games', []) or []:
        if not isinstance(value, dict): continue
        url = safe_link(value.get('url'), {'store.steampowered.com'})
        if not url: continue
        found = re.fullmatch(r'/app/([1-9][0-9]{0,9})(?:/[^/]*)?/?', urlsplit(url).path)
        if found and str(value.get('uid')) == found[1] and int(found[1]) <= 4294967295: ids.add(int(found[1]))
    return sorted(ids)


def release_date(row):
    """Precision comes from provider format, never from an invented midnight date."""
    fmt = row.get('date_format') or {}
    fmt = fmt.get('format', '') if isinstance(fmt, dict) else ''
    names = {'YYYYMMDD':'day','YYYYMM':'month','YYYYMMMMDD':'day','YYYYMMMM':'month','YYYY':'year',
        'YYYYQ1':'quarter','YYYYQ2':'quarter','YYYYQ3':'quarter','YYYYQ4':'quarter','TBD':'tbd'}
    precision = names.get(fmt)
    if precision is None:
        precision = {0:'day',1:'month',2:'year',3:'quarter',4:'quarter',5:'quarter',6:'quarter',7:'tbd'}.get(row.get('category'), 'tbd')
    year = integer(row.get('y'),1900,2100); month = integer(row.get('m'),1,12)
    exact = None; quarter = None
    if precision == 'day' and type(row.get('date')) is int:
        try:
            stamp = datetime.fromtimestamp(row['date'], timezone.utc).date()
            if 1900 <= stamp.year <= 2100: exact,year,month = stamp.isoformat(),stamp.year,stamp.month
        except (ValueError, OverflowError, OSError): pass
    if precision == 'quarter':
        quarter = int(fmt[-1]) if fmt in ('YYYYQ1','YYYYQ2','YYYYQ3','YYYYQ4') else row.get('category',0)-2
        if quarter not in (1,2,3,4): precision,quarter = 'tbd',None
        month = None
    if precision == 'day' and exact is None or precision != 'tbd' and year is None: precision='tbd'
    if precision == 'year': month=None
    region=row.get('release_region') or {}; platform=row.get('platform') or {}; status=row.get('status') or {}
    return {'date':exact if precision=='day' else None,'precision':precision,'year':year,'month':month,
        'quarter':quarter,'platform_id':integer(platform.get('id'),1,2147483647) if isinstance(platform,dict) else None,
        'region':text(region.get('region'),100)[0] or None if isinstance(region,dict) else None,
        'status':text(status.get('name'),100)[0] or None if isinstance(status,dict) else None}


def game(row, now, store=None):
    if not isinstance(row,dict) or integer(row.get('id'),1,2147483647) is None: raise InvalidProvider()
    name,_=text(row.get('name'),300);slug=row.get('slug')
    if not name or not isinstance(slug,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,200}',slug): raise InvalidProvider()
    url='https://www.igdb.com/games/'+slug
    summary,truncated=text(row.get('summary'),4000)
    kind=(row.get('game_type') or {}).get('type','').lower()
    kinds={'main game':'game','game':'game','remake':'remake','remaster':'remaster','port':'port','version':'edition','dlc addon':'dlc',
        'dlc':'dlc','expansion':'expansion','standalone expansion':'expansion','bundle':'bundle'}
    state=(row.get('game_status') or {}).get('status','').lower()
    states={'released':'released','early access':'early_access','cancelled':'cancelled','canceled':'cancelled'}
    state=states.get(state,'unknown'); evidence=[]
    if state!='unknown': evidence.append({'status':state,'source':'igdb','basis':'provider_explicit',
        'source_url':url,'checked_at':now,'platform_id':None,'region':None})
    ids=steam_ids(row); appid=ids[0] if len(ids)==1 else None
    # A past announcement date is never proof of release. Steam's explicit
    # coming_soon boolean is PC-store evidence, not a console/mod/DLC release.
    if store is not None and appid is not None and type(store.get('coming_soon')) is bool:
        steam_state='upcoming' if store['coming_soon'] else 'early_access' if store.get('early_access') is True else 'released'
        evidence.append({'status':steam_state,'source':'steam','basis':'provider_explicit',
            'source_url':f'https://store.steampowered.com/app/{appid}/','checked_at':now,'platform_id':6,'region':None})
        state='unknown' if state=='cancelled' and steam_state in ('released','early_access') else steam_state
        if state=='unknown': evidence[-1]['basis']='conflicting'
    developers=[];publishers=[]
    for item in (row.get('involved_companies') or [])[:100]:
        if not isinstance(item,dict):continue
        company=(item.get('company') or {}).get('name'); company=text(company,200)[0]
        if company and item.get('developer') is True:developers.append(company)
        if company and item.get('publisher') is True:publishers.append(company)
    return {'igdb_id':row['id'],'name':name,'summary':summary or None,'summary_truncated':truncated,
        'game_type':kinds.get(kind,'other' if kind else 'unknown'),
        'parent_igdb_id':integer(row.get('version_parent') or row.get('parent_game'),1,2147483647),
        'version_title':text(row.get('version_title'),300)[0] or None,
        'release_state':state,'release_evidence':evidence,
        'platforms':labels(row.get('platforms')),'genres':labels(row.get('genres')),
        'developers':sorted(set(developers)),'publishers':sorted(set(publishers)),
        'releases':[release_date(r) for r in (row.get('release_dates') or [])[:100] if isinstance(r,dict)],
        'steam_app_id':appid,'igdb_url':url,'provider_updated_at':integer(row.get('updated_at'))}


def news(payload, appid, args):
    envelope=payload.get('appnews')
    if not isinstance(envelope,dict) or envelope.get('appid')!=appid or not isinstance(envelope.get('newsitems'),list):raise InvalidProvider()
    items=[];raw=envelope['newsitems']
    for row in raw[:40]:
        if not isinstance(row,dict):raise InvalidProvider()
        # Steam's is_external_url describes URL delivery (often its own CDN),
        # not whether the feed was authored by the game's publisher.
        official=row.get('feedname')=='steam_community_announcements'
        kind='official' if official else 'external' if row.get('is_external_url') is True else 'unknown'
        if args.get('official_only',True) and kind!='official':continue
        title,_=text(row.get('title'),500);excerpt,truncated=text(row.get('contents'),2000)
        stamp=integer(row.get('date'));identity=str(row.get('gid',''))
        if not title or stamp is None or not re.fullmatch('[0-9]{1,30}',identity):continue
        items.append({'news_id':identity,'title':title,'excerpt':excerpt,'excerpt_truncated':truncated,
            'url':safe_link(row.get('url'),{'store.steampowered.com','steamcommunity.com'}),
            'published_at':stamp,'feed_name':text(row.get('feedname'),100)[0],'source_kind':kind})
    limit=args.get('limit',10)
    before=min((integer(r.get('date')) for r in raw if isinstance(r,dict) and integer(r.get('date')) is not None),default=None)
    return {'steam_app_id':appid,'items':items[:limit],'next_before':max(0,before-1) if len(raw)>=40 and before else None}


def reviews(payload, appid, args, now):
    if not isinstance(payload,dict) or not isinstance(payload.get('reviews'),list):raise InvalidProvider()
    summary=payload.get('query_summary');summary=summary if isinstance(summary,dict) else {}
    language=args.get('language','all');window=args.get('window','recent');samples=[]
    for row in payload['reviews'][:10]:
        if not isinstance(row,dict):raise InvalidProvider()
        created=integer(row.get('timestamp_created'));updated=integer(row.get('timestamp_updated'))
        if created is None or updated is None or type(row.get('voted_up')) is not bool:continue
        if window=='recent' and not now-30*86400 <= created <= now:continue
        if language=='english' and row.get('language')!='english':continue
        excerpt,truncated=text(row.get('review'),1000)
        # No author/account/SteamID or review-identity fields survive projection.
        samples.append({'excerpt':excerpt,'excerpt_truncated':truncated,'recommended':row['voted_up'],
            'created_at':created,'updated_at':updated})
    samples=samples[:args.get('sample_limit',5)]
    total=integer(summary.get('total_reviews'));positive=integer(summary.get('total_positive'));negative=integer(summary.get('total_negative'))
    if None not in (total,positive,negative) and positive+negative!=total:raise InvalidProvider()
    return {'steam_app_id':appid,'language':language,'window':window,
        'summary_basis':'Provider query_summary for the requested language, all purchase types, off-topic filtering enabled; '+('last 30 days' if window=='recent' else 'all time')+'; not a sample-derived score.',
        'total_reviews':total,'positive':positive,'negative':negative,'score_description':text(summary.get('review_score_desc'),100)[0] or None,
        'sample_count':len(samples),'sample_method':'First bounded page sorted by creation time; anonymous, non-representative excerpts; no pagination or demographic inference.',
        'samples':samples}
