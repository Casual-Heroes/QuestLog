"""Public FFXIV catalog pages and JSON views."""

from urllib.parse import urlencode

from django.http import Http404, JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET

from app.ffxiv import collection_catalog, item_catalog
from app.ffxiv.views_relics import relic_item_reference
from app.questlog_web.helpers import add_web_user_context


def _integer(value, default=None):
    if value and value.isascii() and value.isdigit() and len(value) <= 9:
        return int(value)
    return default


def _results(request, *, include_categories=False):
    query = request.GET.get('q', '').strip()[:100]
    category = _integer(request.GET.get('category'))
    page = _integer(request.GET.get('page'), 1)
    sort = request.GET.get('sort', 'name')
    if sort not in item_catalog.SORT_OPTIONS:
        sort = 'name'
    source_type = request.GET.get('source_type', '')
    if source_type not in item_catalog.SOURCE_TYPES:
        source_type = ''
    duty_id = _integer(request.GET.get('duty_id'))
    with item_catalog.open_catalog() as db:
        source = item_catalog.catalog_source(db)
        items, total, page, pages = item_catalog.browse(
            db, query, category, page, sort=sort, source_type=source_type, duty_id=duty_id,
        )
        categories = [dict(row) for row in db.execute(
            'SELECT category_id AS id, min(category) AS name FROM items GROUP BY category_id ORDER BY name'
        )] if include_categories else []
        source_types = item_catalog.available_source_types(db) if include_categories else {}
        duties = item_catalog.available_duties(db) if include_categories else {}
    for item in items:
        item['icon_url'] = item_catalog.icon_url(item.pop('icon'), source['version'])
    return {
        'source': source, 'items': items, 'total': total, 'page': page, 'pages': pages,
        'query': query, 'category': category, 'categories': categories,
        'sort': sort, 'source_type': source_type, 'source_types': source_types,
        'duty_id': duty_id, 'duties': duties,
    }


def _item(item_id):
    if not 0 < item_id <= 999_999_999:
        return None, {}
    with item_catalog.open_catalog() as db:
        source = item_catalog.catalog_source(db)
        item = item_catalog.get_item(db, item_id)
        if item:
            item['sources'] = item_catalog.acquisitions(db, [item_id]).get(item_id, [])
            item['shop_offers'] = item_catalog.shop_offers(db, item_id)
            relic = relic_item_reference(db, item_id)
            if relic:
                item['relic'] = relic
    if item:
        item['icon_url'] = item_catalog.icon_url(item.pop('icon'), source['version'])
        item['collection_unlocks'], item['container_rewards'] = collection_catalog.item_relationships(item_id)
    return item, source


@require_GET
@add_web_user_context
def items_page(request):
    context = {'active_page': 'ffxiv_tools', 'web_user': request.web_user}
    try:
        result = _results(request, include_categories=True)
    except item_catalog.CatalogUnavailable:
        return render(request, 'questlog_web/ffxiv_items.html', {**context, 'unavailable': True}, status=503)
    context.update(sort_options=item_catalog.SORT_OPTIONS)
    filters = {'q': result['query'], 'sort': result['sort'], 'source_type': result['source_type']}
    if result['category'] is not None:
        filters['category'] = result['category']
    if result['duty_id'] is not None:
        filters['duty_id'] = result['duty_id']
    page = result['page']
    if page > 1:
        context['previous'] = urlencode({**filters, 'page': page - 1})
    if page < result['pages']:
        context['next'] = urlencode({**filters, 'page': page + 1})
    return render(request, 'questlog_web/ffxiv_items.html', {**context, **result})


@require_GET
@add_web_user_context
def item_page(request, item_id):
    context = {'active_page': 'ffxiv_tools', 'web_user': request.web_user}
    try:
        item, source = _item(item_id)
    except item_catalog.CatalogUnavailable:
        return render(request, 'questlog_web/ffxiv_items.html', {**context, 'unavailable': True}, status=503)
    if not item:
        raise Http404('Item not found')
    priced_sources = {(offer['type'], offer['shop']) for offer in item['shop_offers']}
    return render(request, 'questlog_web/ffxiv_item.html', {
        **context, 'item': item, 'source': source,
        'acquisition_sources': [
            entry for entry in item['sources'] if (entry['type'], entry['name']) not in priced_sources
        ],
    })


@require_GET
def item_list_api(request):
    try:
        result = _results(request)
    except item_catalog.CatalogUnavailable:
        return JsonResponse({'error': 'Item catalog unavailable'}, status=503)
    result.pop('categories')
    result.pop('source_types')
    result.pop('duties')
    return JsonResponse(result)


@require_GET
def item_detail_api(request, item_id):
    try:
        item, source = _item(item_id)
    except item_catalog.CatalogUnavailable:
        return JsonResponse({'error': 'Item catalog unavailable'}, status=503)
    if not item:
        return JsonResponse({'error': 'Item not found'}, status=404)
    return JsonResponse({'item': item, 'source': source})
