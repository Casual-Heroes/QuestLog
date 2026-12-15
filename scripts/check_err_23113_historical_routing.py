"""Check that current goods listings and exact historical routes share one catalog."""
import json
import os
from pathlib import Path
import sys

TREE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TREE))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'casualsite.settings')
from django.conf import settings
settings.CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
settings.LOGGING_CONFIG = None
import django
django.setup()

from django.http import Http404
from django.test import RequestFactory
from django.urls import resolve
from app.questlog_web import err_23101, views_er_err_catalog as catalog, wiki_search


def main():
    goods = catalog.catalog_rows('err', 'goods')
    current = {row['route_key'] for row in goods}
    all_routes = catalog._route_index('err', 'goods')
    history = json.loads(err_23101.read('err_goods.history-index.json'))
    retired = {row['route_key'] for row in history}
    assert len(retired) == 123 and current.isdisjoint(retired)
    assert current | retired == all_routes.keys()
    assert all(all_routes[row['route_key']]['id'] == row['id'] for row in history)
    assert {row['id'] for row in goods}.isdisjoint(err_23101.historical_goods_ids())
    assert catalog.catalog_rows('er', 'goods') == catalog.catalog_rows('er', 'goods', include_historical=True)

    factory = RequestFactory()
    list_view = catalog.api_er_err_reference_catalog.__wrapped__.__wrapped__
    response = list_view(factory.get('/api/soulslike/reference/err/goods/'), 'err', 'goods')
    assert response.status_code == 200
    listed = {row['route_key'] for row in json.loads(response.content)['goods']}
    assert listed == current and listed.isdisjoint(retired)
    indexed_urls = {result['url'] for _, result in wiki_search._build_er_index('err')}
    history_urls = {catalog.catalog_detail_url('err', 'goods', key) for key in retired}
    assert history_urls.isdisjoint(indexed_urls)
    assert any(catalog.catalog_detail_url('err', 'goods', key) in indexed_urls for key in current)
    keys = ('goods-500000-merchants-ledger', 'goods-808000-binding-rune-of-fractured-power')
    for key in keys:
        assert key in retired
        target = catalog.catalog_detail_url('err', 'goods', key)
        match = resolve(target)
        request = factory.get(target)
        request.web_user = None
        response = match.func.__wrapped__(request, **match.kwargs)
        assert response.status_code == 200
        name = all_routes[key]['name'].replace("'", '&#x27;')
        assert name.encode() in response.content
    try:
        catalog.er_err_catalog_detail.__wrapped__(factory.get('/missing/'), 'elden-ring-reforged',
                                                   'goods', 'unknown-release-record')
    except Http404:
        pass
    else:
        raise AssertionError('Missing historical URLs must still return 404')
    print(f'PASS {len(current)} current goods, all {len(retired)} prior routes, wiki search, signed-out HTML and missing-route behavior',
          flush=True)


if __name__ == '__main__':
    main()
