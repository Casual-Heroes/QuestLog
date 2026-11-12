"""Additive explicit discovery schemas for the two independent audiences."""
from copy import deepcopy


def paths(base,scope,security,*,steam=False,native=False):
    query={
        'q':{'type':'string','maxLength':100,'description':'Omit/empty for browsing; otherwise at least two normalized characters.'},
        'limit':{'type':'integer','minimum':1,'maximum':50,'default':25},
        'offset':{'type':'integer','minimum':0,'maximum':100000,'default':0},
        'release':{'enum':['all','upcoming','released','undated']},
        'sort':{'enum':['relevance','name','release_asc','release_desc','rating','hype']},
        'match':{'enum':['name','text']},'from':{'type':'integer','minimum':0,'maximum':4102444800},
        'to':{'type':'integer','minimum':0,'maximum':4102444800},
        **{k:{'type':'string','pattern':'^[0-9]+(,[0-9]+){0,19}$'} for k in ('platforms','genres','themes','game_modes','game_types','companies')},
    }
    result={}
    for suffix,keys in [('manifest/',()),('games/',query),('upcoming/',query),
                        ('games/{identity}/',()),('references/{reference}/',('q','limit','offset'))]:
        params=[{'in':'query','name':key,'schema':deepcopy(query[key])} for key in keys]
        if '{identity}' in suffix:params.append({'in':'path','name':'identity','required':True,'schema':{'type':'integer','minimum':1,'maximum':2147483647}})
        if '{reference}' in suffix:params.append({'in':'path','name':'reference','required':True,'schema':{'enum':['genres','platforms','themes','game-modes','game-types','game-statuses','companies']}})
        result[base+'discovery/'+suffix]={'get':{'security':[{security:[]}],'x-required-scope':scope,
            'parameters':params,'responses':{'200':{'description':'Versioned IGDB data or discovery manifest; no local-catalog fallback.'},
                '400':{'description':'Invalid filters/selector or attempted raw query.'},'401':{'description':'Unauthenticated, expired or revoked.'},
                '403':{'description':'Missing authority.'},'404':{'description':'No game or unknown reference.'},
                '429':{'description':'Owner/global lane budget; back off.'},'503':{'description':'IGDB unavailable/not configured; not an empty catalog.'}}}}
    if steam:
        result[base+'me/steamquest/pick/']={'post':{'security':[{security:[]}],'x-required-scope':scope,
            'x-maximum-request-bytes':8192,
            'requestBody':{'required':True,'content':{'application/json':{'schema':{'type':'object','additionalProperties':False,'properties':{
                'unplayed_only':{'type':'boolean','default':False},'exclude_app_ids':{'type':'array','maxItems':100,'items':{'type':'integer','minimum':1,'maximum':4294967295}},
                'min_playtime_minutes':{'type':'integer','minimum':0,'maximum':2147483647},
                'max_playtime_minutes':{'type':'integer','minimum':0,'maximum':2147483647}}}}}},
            'responses':{'200':{'description':'One uniformly random eligible owned game, observation time and links; no Steam identity or library dump.'},
                '400':{'description':'Invalid filters or owner override.'},'401':{'description':'Authentication required.'},
                '403':{'description':'Steam privacy restriction or forbidden authority.'},'404':{'description':'No eligible games.'},
                '409':{'description':'Steam unlinked, invalid or changed during selection.'},
                '413':{'description':'Request too large.'},'415':{'description':'application/json required.'},
                '429':{'description':'Owner/refresh budget.'},'503':{'description':'Steam unavailable; no stale fallback.'}}}}
    if native:
        for methods in result.values():
            for op in methods.values():op.setdefault('parameters',[]).extend([
                {'in':'header','name':'X-App-Version','required':True,'schema':{'type':'string'}},
                {'in':'header','name':'X-QuestLog-Protocol','required':True,'schema':{'const':'1'}}])
    return result
