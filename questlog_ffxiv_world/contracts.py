"""Typed projection of the delivered WorldReferenceReader, not inferred game rules."""

KINDS = ('quest', 'area', 'event_npc', 'gathering')
PREFIX = 'alfador.ffxiv.'


def closed(properties):
    return {'type': 'object', 'additionalProperties': False, 'properties': properties,
            'required': list(properties)}


def record_schema(kind):
    if kind not in KINDS:
        raise ValueError('unsupported_reference_kind')
    u32 = {'type': 'integer', 'minimum': 0, 'maximum': 4294967295}
    positive = {**u32, 'minimum': 1}
    text = {'type': ['string', 'null'], 'maxLength': 512, 'pattern': r'^[^\x00-\x08\x0b\x0c\x0e-\x1f\x7f]*$'}
    ids = {'type': 'array', 'maxItems': 64, 'items': u32}
    null = {'type': 'null'}
    schema_name = {'quest': 'quest-reference', 'area': 'area-reference',
                   'event_npc': 'event-npc-reference', 'gathering': 'gathering-reference'}[kind]
    props = {'schema': {'const': PREFIX+schema_name+'.candidate.v1'},
             'source': {'const': 'installed_client_sheet'},
             'language': {'type': 'string', 'minLength': 1, 'maxLength': 24, 'pattern': r'^[A-Za-z_-]+$'},
             'row_id': positive}
    if kind == 'quest':
        props.update({key: text for key in ('title','journal_genre_name','journal_category_name','text_resource_id')})
        props.update({key: u32 for key in ('journal_genre_id','journal_category_id','journal_section_id',
            'expansion_id','prerequisite_join_raw','issuer_row_id','issuer_location_id','end_target_row_id',
            'place_name_id','required_job_id')})
        props.update(prerequisite_quest_ids=ids, required_levels=ids,
            hidden_in_scenario_guide={'type':'boolean'}, repeatable={'type':'boolean'},
            quest_accepted=null, quest_completed=null,
            spoiler_policy={'const':'reference_only_not_permission_to_reveal_future_steps'})
    elif kind == 'area':
        props.update({key:text for key in ('name','region_name','zone_name')})
        props.update({key:u32 for key in ('map_id','weather_rate_id','expansion_id','aether_current_set_id')})
        props.update(narrative_lore=null, secrets_discovered=null)
    elif kind == 'event_npc':
        props.update(name=text, title=text, biography=null, dialogue_seen=null, target_mapping_verified={'const':False})
    else:
        props.update({key:u32 for key in ('base_id','territory_id','place_name_id','gathering_type_id','level','rare_time_table_id')})
        props.update(item_reference_ids=ids, rare_start_hhmm_raw=ids, rare_duration_raw=ids,
            ephemeral_start_hhmm_raw=u32, ephemeral_end_hhmm_raw=u32,
            schedule_semantics={'const':'reference_only_65535_is_unknown_not_midnight'},
            rare_duration_units_verified={'const':False}, currently_spawned=null, personal_access=null, exact_location=null)
    return closed(props)


def contract():
    u32 = {'type':'integer','minimum':1,'maximum':4294967295}
    request_schemas = {
        'record': closed({'operation':{'const':'record'},'kind':{'enum':list(KINDS)},'row_id':u32}),
        'search': closed({'operation':{'const':'search'},'kind':{'enum':list(KINDS)},
            'query':{'type':'string','maxLength':80},'limit':{'type':'integer','minimum':1,'maximum':100},
            'offset':{'type':'integer','minimum':0,'maximum':1000000}}),
        'quest-work-reference': closed({'operation':{'const':'quest-work-reference'},
            'work_id':{'type':'integer','minimum':1,'maximum':65535}}),
        'target-reference': closed({'operation':{'const':'target-reference'},
            'kind':{'enum':['event_npc','battle_npc','gathering_point']},'base_id':u32}),
        'next-start': closed({'operation':{'const':'next-start'},
            'utc_milliseconds':{'type':'integer','minimum':0,'maximum':4102444800000},
            'hhmm':{'type':'integer','minimum':0,'maximum':65535}})}
    from .quest_starts import OPERATION, request_schema
    request_schemas[OPERATION] = request_schema()
    return {'schema':'questlog.ffxiv-world-reference-contract.v1', 'version':'1.0.0',
        'record_schemas':{kind:record_schema(kind) for kind in KINDS},
        'request_schemas':request_schemas, 'entrypoint':'questlog_ffxiv_world.service.execute',
        'implemented_transport':None, 'grant_validation':'required_in_broker_before_library_call',
        'maximum_request_bytes':4096, 'maximum_result_bytes':65536,
        'private_journal_ingestion':False, 'game_commands':False, 'network_fetches':False,
        'mapping_defaults':{'quest_work_id':'unverified', 'event_npc_base_id':'unverified',
            'battle_npc_base_id':'unsupported', 'gathering_base_id':'unverified'},
        'unimplemented':['reached_journal_text','dialogue','quest_completion_history','msq_frontier',
            'weather_forecasts','rare_duration_interpretation','folklore_access','item_reference_polymorphism']}
