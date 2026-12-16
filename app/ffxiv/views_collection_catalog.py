"""Public QuestLog collection reference pages."""
from urllib.parse import urlencode

from django.http import Http404
from django.shortcuts import render
from django.views.decorators.http import require_safe

from app.ffxiv import bestiary, collection_catalog, item_catalog
from app.questlog_web.helpers import add_web_user_context


PAGE_SIZE = 36


@require_safe
@add_web_user_context
def collections_page(request, category=None):
    categories = {**collection_catalog.CATEGORIES, bestiary.CATEGORY: bestiary.TITLE}
    if category is not None and category not in categories:
        raise Http404('Collection not found')
    context = {'active_page': 'ffxiv_tools', 'web_user': request.web_user, 'categories': categories, 'category': category,
               'heading': categories.get(category, 'FFXIV Collections')}
    if category is None:
        return render(request, 'questlog_web/ffxiv_collection_catalog.html', context)
    query = request.GET.get('q', '').strip()[:100]
    if category == bestiary.CATEGORY:
        context.update(entries=bestiary.cards(query), query=query)
        return render(request, 'questlog_web/ffxiv_bestiary.html', context)
    raw_page = request.GET.get('page', '')
    page = max(1, int(raw_page)) if raw_page.isascii() and raw_page.isdecimal() and len(raw_page) <= 6 else 1
    try:
        with collection_catalog.open_catalog() as db:
            params = (category, item_catalog.normalize_name(query))
            where = "WHERE category = ? AND instr(search_name, ?) > 0"
            count = db.execute(f'SELECT COUNT(*) FROM collectibles {where}', params).fetchone()[0]
            page = min(page, max(1, (count + PAGE_SIZE - 1) // PAGE_SIZE))
            entries = db.execute(
                f'SELECT id, name, payload FROM collectibles {where} ORDER BY search_name, id LIMIT ? OFFSET ?',
                (*params, PAGE_SIZE, (page - 1) * PAGE_SIZE),
            )
            collection = [collection_catalog.list_entry(row) for row in entries]
    except item_catalog.CatalogUnavailable:
        return render(request, 'questlog_web/ffxiv_collection_catalog.html', {**context, 'unavailable': True}, status=503)
    context.update(entries=collection, count=count, query=query, current_page=page)
    if page > 1:
        context['previous'] = urlencode({'q': query, 'page': page - 1})
    if page * PAGE_SIZE < count:
        context['next'] = urlencode({'q': query, 'page': page + 1})
    return render(request, 'questlog_web/ffxiv_collection_catalog.html', context)


@require_safe
@add_web_user_context
def collection_entry(request, category, entry_id):
    if category == bestiary.CATEGORY:
        row = bestiary.records().get(entry_id)
        if row is None:
            raise Http404('Creature not found')
        return render(request, 'questlog_web/ffxiv_bestiary.html', {
            'active_page': 'ffxiv_tools', 'web_user': request.web_user, 'category': category,
            'heading': bestiary.TITLE, 'entry': bestiary.detail(row),
        })
    if category not in collection_catalog.CATEGORIES or not 0 < entry_id <= 2_147_483_647:
        raise Http404('Collection entry not found')
    context = {'active_page': 'ffxiv_tools', 'web_user': request.web_user,
               'category': category, 'heading': collection_catalog.CATEGORIES[category]}
    try:
        with collection_catalog.open_catalog() as db:
            entry = collection_catalog.detail(db, category, entry_id)
            if not entry:
                raise Http404('Collection entry not found')
            collection_catalog.add_source_targets(db, entry)
    except item_catalog.CatalogUnavailable:
        return render(request, 'questlog_web/ffxiv_collection_catalog.html', {**context, 'unavailable': True}, status=503)
    try:
        with item_catalog.open_catalog() as db:
            for item in entry['items']:
                if item['relation'] == 'unlock':
                    item['shop_offers'] = item_catalog.shop_offers(db, item['item_id'])
    except item_catalog.CatalogUnavailable:
        pass
    return render(request, 'questlog_web/ffxiv_collection_entry.html', {**context, 'entry': entry})
