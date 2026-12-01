"""Exact native online-play contract; discovery, not source, controls activation."""
from .protocol import SCOPES, PLAY_CONTROL_SCOPE, PLAY_DEATH_SCOPE, PLAY_PROGRESS_SCOPE, PLAY_ITEMS_SCOPE
from .openapi_status import obj
from .gameplay import ROOT


def document():
    identity={'type':'string','pattern':'^[A-Za-z0-9_-]{22,80}$'}
    digest={'type':'string','pattern':'^[a-f0-9]{64}$'}
    item_id={'type':'string','pattern':'^[a-f0-9]{40}$'}
    stamp={'type':'string','format':'date-time'}
    optional_stamp={'type':['string','null'],'format':'date-time'}
    count={'type':'integer','minimum':0}
    nullable_text={'type':['string','null']}
    boolean={'type':'boolean'}
    game={'enum':['elden_ring','err']}
    release=obj({'game':game,'version':{'type':'string'},'sha256':digest})
    binding={'game':game,'release':release,'binding_id':identity,'binding_revision':digest}
    context={**binding,'expected_revision':digest}
    collections=obj({'revision':digest,'total':count,'collected':count,'unknown':count,
        'flags':{'anyOf':[{'type':'null'},{'type':'object','additionalProperties':{'type':['boolean','null']}}]},
        'requires_pages':boolean})
    event_result=obj({'event_id':{'type':'string','format':'uuid'},'kind':{'enum':['death','encounter','boss','collection']},
        'applied':boolean})
    event_result['properties'].update(reason={'enum':['already_recorded','server_death_cooldown']},
        boss_key=nullable_text,defeated=boolean,item_id=item_id,name=nullable_text,category=nullable_text,
        collected=boolean,provenance={'const':'alfador_independent'},equipped_state={'const':'not_implied'})
    state=obj({'schema':{'const':'questlog.tracker-gameplay-state.v1'},'journey_id':identity,**binding,
        'progress_revision':digest,'version':count,
        'state':{'enum':['not_started','running','paused','disarmed','ended']},
        'game_running':boolean,'fresh':boolean,'observed_at':stamp,'lease_expires_at':optional_stamp,
        'timer_command':{'enum':['run','hold']},'epoch':{'anyOf':[identity,{'type':'null'}]},
        'sitting_epoch':stamp,'life_epoch':stamp,
        **{name:count for name in ('session_sec','run_duration_sec','lifetime_playtime_sec',
            'streak_sec','longest_life_sec','total_deaths','session_deaths')},
        **{name:{'type':['number','null'],'minimum':0} for name in ('session_deaths_per_hour','run_deaths_per_hour')},
        'current_boss_key':nullable_text,
        'fury':obj({'percentage':count,'hollow_streak':count,'hollow_entered_at':optional_stamp,'time_in_hollow_sec':count}),
        'bosses':{'type':'object','additionalProperties':boolean},
        'defeated_bosses':{'type':['integer','null'],'minimum':0},
        'deaths_per_boss':{'type':'object','additionalProperties':count},
        'current_boss_deaths':{'type':['integer','null'],'minimum':0},
        'boss_deaths_total':count,'non_boss_deaths_total':count,'death_breakdown_valid':boolean,
        'overall_deaths_per_boss':{'type':['number','null'],'minimum':0},'collections':collections,
        'changes':{'type':'array','maxItems':50,'items':event_result},
        'source':{'const':'client_reported_not_game_attested'},'resync_required':{'const':True},
        'items_url':{'type':'string'}})
    event_reply={**state,'properties':{**state['properties'],'event_results':{'type':'array','maxItems':50,'items':event_result}},
        'required':[*state['required'],'event_results']}
    events=[]
    for kind,fields in (
        ('death',{'boss_key':nullable_text}),('encounter',{'boss_key':nullable_text}),
        ('boss',{'boss_key':{'type':'string','minLength':1,'maxLength':200},'defeated':boolean}),
        ('collection',{'item_id':item_id,'collected':boolean})):
        events.append(obj({'event_id':{'type':'string','format':'uuid'},'kind':{'const':kind},'observed_at':stamp,**fields}))
    schemas={
        'GameplayState':state,'GameplayEventReply':event_reply,
        'GameplayControl':obj({**context,'action':{'enum':['start','resume','pause','disarm','end']}}),
        'GameplayHeartbeat':obj({**binding,'epoch':identity,'sequence':{'type':'integer','minimum':1,'maximum':2147483647},'game_running':boolean}),
        'GameplayEvents':obj({**context,'events':{'type':'array','minItems':1,'maxItems':50,'items':{'oneOf':events}}}),
        'GameplayItems':obj({'schema':{'const':'questlog.tracker-gameplay-items.v1'},'journey_id':identity,
            'progress_revision':digest,'items':{'type':'array','maxItems':50,'items':obj({'id':item_id,
                'name':nullable_text,'category':nullable_text,'collected':{'type':['boolean','null']},
                'provenance':nullable_text,'equipped_state':{'const':'not_implied'}})},
            'next_offset':{'type':['integer','null'],'minimum':0},'missing_rows':{'const':'unknown_not_false'}}),
        'GameplayOperation':obj({'schema':{'const':'questlog.tracker-gameplay-operation.v1'},
            'status':{'enum':['committed','committed_receipt_expired']},'safe_to_retry':{'const':False},
            'reply':{'anyOf':[{'$ref':'#/components/schemas/GameplayEventReply'},
                {'$ref':'#/components/schemas/GameplayState'},{'type':'null'}]}}),
        'GameplayError':obj({'error':{'type':'string'},'error_description':{'type':'string'},'request_id':identity})}
    def ref(name):
        return {'$ref':'#/components/schemas/'+name}
    paths={}
    for suffix,method,request,result,scope in (
        ('state/','get',None,'GameplayState',SCOPES[2]),('items/','get',None,'GameplayItems',SCOPES[2]),
        ('control/','post','GameplayControl','GameplayState',PLAY_CONTROL_SCOPE),
        ('heartbeat/','post','GameplayHeartbeat','GameplayState',PLAY_CONTROL_SCOPE),
        ('events/','post','GameplayEvents','GameplayEventReply',PLAY_CONTROL_SCOPE),
        ('operations/{operation_key}/','get',None,'GameplayOperation',PLAY_CONTROL_SCOPE)):
        params=[{'in':'path','name':'journey_id','required':True,'schema':identity},
            {'in':'header','name':'X-App-Version','required':True,'schema':{'type':'string','pattern':'^[0-9]+\\.[0-9]+\\.[0-9]+$'}},
            {'in':'header','name':'X-QuestLog-Protocol','required':True,'schema':{'const':'1'}}]
        if 'operation_key' in suffix:
            params.append({'in':'path','name':'operation_key','required':True,'schema':{'type':'string','format':'uuid'}})
        if suffix=='items/':
            params.extend({'in':'query','name':name,'schema':schema} for name,schema in (
                ('limit',{'type':'integer','minimum':1,'maximum':50,'default':25}),
                ('offset',{'type':'integer','minimum':0,'maximum':100000,'default':0}),('expected_revision',digest)))
        operation={'security':[{'IndependentBearer':[]}],'x-required-scopes':sorted({SCOPES[2],scope}),
            'parameters':params,'responses':{'200':{'description':'Owner-bound, private no-store authoritative receipt.',
                'content':{'application/json':{'schema':ref(result)}}},
                **{str(code):{'description':'Safe rejection; no partial batch mutation.',
                    'content':{'application/json':{'schema':ref('GameplayError')}}} for code in (400,401,403,404,409,413,415,426,429,503)}}}
        if request:
            operation['requestBody']={'required':True,'content':{'application/json':{'schema':ref(request)}}}
        if request in ('GameplayControl','GameplayEvents'):
            params.append({'in':'header','name':'Idempotency-Key','required':True,'schema':{'type':'string','format':'uuid'}})
        if suffix=='events/':
            operation['x-event-scopes']={'death':PLAY_DEATH_SCOPE,'encounter':PLAY_PROGRESS_SCOPE,
                'boss':PLAY_PROGRESS_SCOPE,'collection':PLAY_ITEMS_SCOPE}
        paths[ROOT+'journeys/{journey_id}/'+suffix]={method:operation}
    paths[ROOT+'stream/{journey_id}/']={'get':{'security':[{'IndependentBearer':[]}],
        'x-required-scopes':[SCOPES[2]],'x-activation':'Only when manifest updates.enabled=true; separate async service.',
        'parameters':[{'in':'path','name':'journey_id','required':True,'schema':identity},
            {'in':'header','name':'X-App-Version','required':True,'schema':{'type':'string'}},
            {'in':'header','name':'X-QuestLog-Protocol','required':True,'schema':{'const':'1'}},
            {'in':'header','name':'Last-Event-ID','schema':digest}],
        'responses':{'200':{'description':'SSE snapshot/resync/revision/tick. Each data frame replaces prior state; no historical replay.',
            'content':{'text/event-stream':{'schema':{'type':'string'}}}},
            **{str(code):{'description':'Close/deny, mark UI stale; bounded reconnect and fresh snapshot required.'} for code in (400,401,403,404,409,426,429,503)}}}}
    from .recovery_views import document as recovery_document
    recovery=recovery_document()
    paths.update(recovery['paths']); schemas.update(recovery['components']['schemas'])
    return {'openapi':'3.1.0','info':{'title':'Independent Tracker online gameplay','version':'1.0.0',
        'description':'Enrollment plus new explicit per-operation consent required. Server receipts own timing; '
            'heartbeat every 2 seconds, six-second lease, 300-second sitting grace. Paused/disarmed state never auto-resumes. '
            'Use timer_command, not mode alone; replace clock/rates with each server tick. Run duration is lifetime actual-play, not wall time. '
            'Rates are available after their own first played second. Native clocks reset sitting/life only after grace on explicit resume. '
            'Online observations at most 30 seconds old/5 seconds future; one death per batch and eight-second death cooldown. '
            'No automatic offline replay, blind retry or game-save writes. Reconcile lost receipts by operation UUID; retain local pending state. '
            'End additionally requires tracker:journeys:lifecycle. Exact UUID replay returns original receipt within 24 hours only while still authorized. '
            'Boss reversal covers native clears only; legacy clears require site review. Competitive/hardcore Journeys are ineligible. '
            'Collections update existing rows; unknown is not false and ownership never means equipped. '
            'Large collection sets require revision-bound pages; abandon partial pages after revision conflict. '
            'Control 20/min, heartbeat 40/min, event batches 20/min; native shared limits still apply. '
            'SSE polls authority at 0.5-second intervals; ticks target one second, not a measured end-to-end SLA. '
            'Disconnect/revocation closes updates: mark stale, stop presenting live clocks, reconnect then replace full snapshot. '
            'Pending delivery is coalesced, max frame 128KiB, max 32 streams/two per owner/four concurrent providers. '
            'Immutable death/event history is retained; corrected totals do not create history. '
            'Recovery is owner-confirmed exact-lock transfer, not verified legacy migration and never auto-activates tracking.'},
        'paths':paths,'components':{'schemas':schemas,'securitySchemes':{
            'IndependentBearer':{'type':'http','scheme':'bearer'},'TrackerBearer':{'type':'http','scheme':'bearer'}}}}
