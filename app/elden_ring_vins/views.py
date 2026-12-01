"""Public, escaped Vins reference views; no account or build mutations."""
import re
from collections import Counter
from django.http import Http404,FileResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET
from app.questlog_web.helpers import add_web_user_context
from .release import CATEGORIES,release,records


@require_GET
@add_web_user_context
def hub(request,category=None,route_id=None):
    if not route_id and (category is not None or request.path_info.startswith('/soulslike/database/')):
        from .catalog import database
        return database(request,category)
    try:
        path,index=release()
    except (OSError,ValueError):
        raise Http404('The validated Vins release is not installed') from None
    if category is not None and category not in CATEGORIES:raise Http404('Unknown Vins category')
    counts=Counter(r['type'] for r in index['records'])
    context={'web_user':request.web_user,'active_page':'soulslike','game_name':'Elden Ring Vins','version':index['version'],
        'categories':[{'key':k,'name':v,'count':counts[k]} for k,v in CATEGORIES.items()],
        'category':category,'category_label':CATEGORIES.get(category,''),'is_hub':category is None,
        'query':str(request.GET.get('q') or '')[:100]}
    if route_id:
        if not re.fullmatch('[a-f0-9]{24}',route_id):raise Http404('Invalid Vins record')
        row=next((r for r in records(category) if r['route_id']==route_id),None)
        if row is None:raise Http404('Vins record not found')
        from .catalog import detail
        return detail(request,category,row)
    is_home = category is None and not request.path_info.startswith('/soulslike/database/')
    if is_home:
        from app.questlog_web.soulslike_games import get_soulslike_game
        context.update(game_profile=get_soulslike_game('erv'),game_home_builder_url='/soulslike/elden-ring-vins/builder/',
            game_home_database_url='/soulslike/database/elden-ring-vins/',game_page={
                'mode':'erv','theme':'vins','eyebrow':'Elden Ring Vins · 1.9.1',
                'headline':'A different Elden Ring. Your Vins build.',
                'intro':'Build your loadout, compare weapon scaling, explore boss phases and find the equipment that belongs in your next playthrough.',
                'dashboard_title':'Your Vins workspace','hero_icon':'fa-dragon',
                'dashboard_items':(('Character','Build Planner','Equipment, attributes and weapon comparisons'),
                    ('Combat',str(counts['bosses'])+' Bosses','Phase evidence and encounter preparation'),
                    ('Equipment',str(counts['weapons'])+' Weapons','Vins reinforcement and casting scaling'),
                    ('Explore',str(counts['npcs'])+' NPC records','Dialogue and acquisition references')),
                'features':(
                    ('Build Planner','Equip weapons, armor and talismans; compare your weapons at your attributes.','fa-shield-halved','builder'),
                    ('Boss Matchups','Choose a boss and inspect the exact encounter phases alongside your planned weapons.','fa-skull','database','/soulslike/elden-ring-vins/builder/#boss-matchup'),
                    ('Game Database','Browse Vins equipment, item effects, requirements and acquisition evidence.','fa-table-list','database'),
                    ('NPCs & Dialogue','Find NPC placements and supplied dialogue references.','fa-comments','database','/soulslike/database/elden-ring-vins/npcs/'))})
    response=render(request,'questlog_web/vins_game_home.html' if is_home else 'questlog_web/vins_database.html',context)
    response['Cache-Control']='private, no-store'
    return response


@require_GET
def icon(request,icon_id):
    try: path,index=release()
    except (OSError,ValueError):raise Http404('Vins release unavailable') from None
    if not any(r.get('icon_url')==f'/api/soulslike/vins/icons/{icon_id}/' for r in index['records']):raise Http404('No supplied Vins icon')
    asset=path/'icons'/f'item_{icon_id:05d}.webp'
    if not asset.is_file():raise Http404('No supplied Vins icon')
    response=FileResponse(asset.open('rb'),content_type='image/webp');response['X-Content-Type-Options']='nosniff'
    response['Cache-Control']='public, max-age=3600'
    return response
