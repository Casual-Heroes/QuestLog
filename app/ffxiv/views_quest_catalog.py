"""Public FFXIV quest walkthrough pages."""
from django.http import Http404
from django.shortcuts import render
from django.views.decorators.http import require_safe

from app.ffxiv import item_catalog, quest_catalog
from app.questlog_web.helpers import add_web_user_context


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
    return render(request, 'questlog_web/ffxiv_quest.html', {**context, 'quest': quest})
