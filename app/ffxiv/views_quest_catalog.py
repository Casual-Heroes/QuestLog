"""Public FFXIV quest directory and walkthrough pages."""
from urllib.parse import urlencode

from django.http import Http404
from django.shortcuts import render
from django.views.decorators.http import require_safe

from app.ffxiv import item_catalog, quest_catalog, quest_directory
from app.questlog_web.helpers import add_web_user_context


@require_safe
@add_web_user_context
def quests_page(request):
    context = {'active_page': 'ffxiv_tools', 'web_user': request.web_user}
    filters = {name: request.GET.get(name, '').strip()[:length]
               for name, length in (('q', 100), ('zone', 120), ('category', 20),
                                    ('job', 3), ('genre', 120))}
    if filters['category'] not in quest_directory.CATEGORIES:
        filters['category'] = ''
    duty_id = request.GET.get('duty_id', '')
    if duty_id.isascii() and duty_id.isdigit() and len(duty_id) <= 10 and 0 < int(duty_id) <= 2_147_483_647:
        filters['duty_id'] = int(duty_id)
    page = request.GET.get('page', '')
    page = int(page) if page.isascii() and page.isdigit() and len(page) <= 5 else 1
    try:
        result = quest_directory.browse(**filters, page=page)
    except item_catalog.CatalogUnavailable:
        return render(request, 'questlog_web/ffxiv_quests.html',
                      {**context, 'unavailable': True}, status=503)
    query = {key: value for key, value in filters.items() if value}
    actual = result['page']
    if actual > 1:
        context['previous'] = urlencode({**query, 'page': actual - 1})
    if actual < result['pages']:
        context['next'] = urlencode({**query, 'page': actual + 1})
    choices = [
        ('zone', 'Zone', 'All zones', [(zone, zone) for zone in result['zones']]),
        ('category', 'Quest type', 'All quest types', list(quest_directory.CATEGORIES.items())),
        ('job', 'Class or job', 'All classes and jobs', sorted(result['jobs'].items(), key=lambda item: item[1])),
        ('genre', 'Quest series', 'All series', [(genre, genre) for genre in result['genres']]),
        ('duty_id', 'Specific duty', 'All duties', sorted(result['duties'].items(), key=lambda item: item[1].casefold())),
    ]
    fields = [{'key': name, 'label': label, 'empty': empty, 'options': options,
               'selected': filters.get(name)} for name, label, empty, options in choices]
    return render(request, 'questlog_web/ffxiv_quests.html', {
        **context, **result, 'query': filters['q'], 'filters_applied': bool(query), 'fields': fields,
    })


@require_safe
@add_web_user_context
def quest_page(request, quest_id):
    if not 0 < quest_id <= 2_147_483_647:
        raise Http404('Quest not found')
    context = {'active_page': 'ffxiv_tools', 'web_user': request.web_user}
    try:
        quest = quest_catalog.get_quest(quest_id)
    except item_catalog.CatalogUnavailable:
        return render(request, 'questlog_web/ffxiv_quest.html', {**context, 'unavailable': True}, status=503)
    if not quest:
        raise Http404('Quest not found')
    unlock = quest_directory.verified_job_unlock(quest_id, quest['name'])
    return render(request, 'questlog_web/ffxiv_quest.html', {
        **context, 'quest': quest, 'verified_job_unlock': unlock,
        'start': unlock['location'] if unlock else quest.get('location'),
        'issuer': unlock['issuer'] if unlock else quest.get('issuer'),
    })
