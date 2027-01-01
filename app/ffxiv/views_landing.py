"""FFXIV landing page and read-only Lodestone feeds."""

import logging
import re
from datetime import datetime, timedelta, timezone

import feedparser
import requests
from bs4 import BeautifulSoup
from django.http import JsonResponse
from django.shortcuts import render

from app.ffxiv.community_preview import build_community_preview
from app.discord_cache import get_cache
from app.questlog_web.helpers import get_web_user

logger = logging.getLogger(__name__)

_FFXIV_STATUS_CACHE_KEY = "ffxiv_world_status"
_FFXIV_NEWS_CACHE_KEY = "ffxiv_news"
_FFXIV_STATUS_TTL = 300
_FFXIV_NEWS_TTL = 3600

_LODESTONE_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36',
    'Accept-Language': 'en-US,en;q=0.9',
}


_DC_REGIONS = {
    'Aether': 'North America', 'Crystal': 'North America',
    'Dynamis': 'North America', 'Primal': 'North America',
    'Chaos': 'Europe', 'Light': 'Europe',
    'Materia': 'Oceania',
    'Elemental': 'Japan', 'Gaia': 'Japan', 'Mana': 'Japan', 'Meteor': 'Japan',
}

# Canonical DC -> world mapping. Lodestone now serves all worlds in one block per region,
# so we use this to assign each world to its correct DC regardless of what Lodestone groups them under.
_WORLD_TO_DC = {
    # NA - Aether
    'Adamantoise': 'Aether', 'Cactuar': 'Aether', 'Faerie': 'Aether', 'Gilgamesh': 'Aether',
    'Jenova': 'Aether', 'Midgardsormr': 'Aether', 'Sargatanas': 'Aether', 'Siren': 'Aether',
    # NA - Crystal
    'Balmung': 'Crystal', 'Brynhildr': 'Crystal', 'Coeurl': 'Crystal', 'Diabolos': 'Crystal',
    'Goblin': 'Crystal', 'Malboro': 'Crystal', 'Mateus': 'Crystal', 'Zalera': 'Crystal',
    # NA - Dynamis
    'Cuchulainn': 'Dynamis', 'Golem': 'Dynamis', 'Halicarnassus': 'Dynamis', 'Kraken': 'Dynamis',
    'Maduin': 'Dynamis', 'Marilith': 'Dynamis', 'Phantom': 'Dynamis', 'Rafflesia': 'Dynamis', 'Seraph': 'Dynamis',
    # NA - Primal
    'Behemoth': 'Primal', 'Excalibur': 'Primal', 'Exodus': 'Primal', 'Famfrit': 'Primal',
    'Hyperion': 'Primal', 'Lamia': 'Primal', 'Leviathan': 'Primal', 'Ultros': 'Primal',
    # EU - Chaos
    'Cerberus': 'Chaos', 'Louisoix': 'Chaos', 'Moogle': 'Chaos', 'Omega': 'Chaos',
    'Ragnarok': 'Chaos', 'Sagittarius': 'Chaos', 'Spriggan': 'Chaos',
    # EU - Light
    'Alpha': 'Light', 'Lich': 'Light', 'Odin': 'Light', 'Phoenix': 'Light',
    'Raiden': 'Light', 'Shiva': 'Light', 'Twintania': 'Light', 'Zodiark': 'Light',
    # OC - Materia
    'Bismarck': 'Materia', 'Ravana': 'Materia', 'Sephirot': 'Materia', 'Sophia': 'Materia', 'Zurvan': 'Materia',
    # JP - Elemental
    'Aegis': 'Elemental', 'Atomos': 'Elemental', 'Carbuncle': 'Elemental', 'Garuda': 'Elemental',
    'Gungnir': 'Elemental', 'Kujata': 'Elemental', 'Tonberry': 'Elemental', 'Typhon': 'Elemental',
    # JP - Gaia
    'Alexander': 'Gaia', 'Bahamut': 'Gaia', 'Durandal': 'Gaia', 'Fenrir': 'Gaia',
    'Ifrit': 'Gaia', 'Ridill': 'Gaia', 'Tiamat': 'Gaia', 'Ultima': 'Gaia',
    # JP - Mana
    'Anima': 'Mana', 'Asura': 'Mana', 'Chocobo': 'Mana', 'Hades': 'Mana',
    'Ixion': 'Mana', 'Masamune': 'Mana', 'Pandaemonium': 'Mana', 'Titan': 'Mana',
    # JP - Meteor
    'Belias': 'Meteor', 'Mandragora': 'Meteor', 'Ramuh': 'Meteor', 'Shinryu': 'Meteor',
    'Unicorn': 'Meteor', 'Valefor': 'Meteor', 'Yojimbo': 'Meteor', 'Zeromus': 'Meteor',
}


_MAINTENANCE_DAY = re.compile(r'\(([A-Z][a-z]{2})[a-z]*\.? (\d{1,2})(?:\s*-\s*(?:([A-Z][a-z]{2})[a-z]*\.? )?(\d{1,2}))?\)')


def maintenance_is_current(title, published, now):
    """Whether a Lodestone maintenance post is still worth announcing.

    Titles name the day, such as "(Dec. 24)" or "(Dec. 24-25)". Keep the post up
    until that day is over everywhere, or for two days when no day is named.
    """
    try:
        posted = datetime.fromisoformat(published.replace('Z', '+00:00'))
    except (AttributeError, ValueError):
        return False
    if posted.tzinfo is None:
        posted = posted.replace(tzinfo=timezone.utc)
    ends = posted + timedelta(days=2)
    named = _MAINTENANCE_DAY.search(title)
    if named:
        month, day, end_month, end_day = named.groups()
        try:
            last = datetime.strptime(
                f'{posted.year} {end_month or month} {end_day or day}', '%Y %b %d',
            ).replace(tzinfo=timezone.utc)
            if last < posted - timedelta(days=180):
                last = last.replace(year=posted.year + 1)
            elif last > posted + timedelta(days=180):
                last = last.replace(year=posted.year - 1)
            ends = last + timedelta(days=1, hours=12)
        except ValueError:
            pass
    return now < ends


def ffxiv_page(request):
    from app.views import get_fluxer_activity
    from app.communities_social.views_gamer_hubs import read_hubs
    from app.ffxiv.views_ffxiv import linked_character_summary
    from app.questlog_web.game_hub_sections import hub_journey_context

    web_user = get_web_user(request)
    ffxiv_data = {"total": "-", "online": "-", "active": "-"}
    try:
        all_activity = get_fluxer_activity()
        raw = all_activity.get("FFXIV", {})
        ffxiv_data["total"]  = int(raw["total"])  if str(raw.get("total",  "")).isdigit() else "-"
        ffxiv_data["online"] = int(raw["online"]) if str(raw.get("online", "")).isdigit() else "-"
        ffxiv_data["active"] = int(raw["active"]) if str(raw.get("active", "")).isdigit() else "-"
    except Exception:
        pass
    return render(request, "ffxiv.html", {
        "ffxiv_activity": ffxiv_data,
        "web_user": web_user,
        "active_page": "ffxiv",
        "linked_character": linked_character_summary(web_user),
        "community_preview": build_community_preview(web_user, limit=3),
        "ffxiv_gamer_hubs": read_hubs(game="ffxiv", limit=6),
        **hub_journey_context(web_user, "Final Fantasy XIV"),
    })

def api_ffxiv_world_status(request):
    """GET /api/ffxiv/world-status/ - cached Lodestone world status."""
    cache = get_cache()
    cached = cache.get(_FFXIV_STATUS_CACHE_KEY)
    if cached is not None:
        return JsonResponse(cached)

    try:
        resp = requests.get(
            'https://na.finalfantasyxiv.com/lodestone/worldstatus/',
            headers=_LODESTONE_HEADERS, timeout=8
        )
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, 'html.parser')

        # Lodestone serves all worlds in one block per region - use _WORLD_TO_DC to split correctly
        dc_worlds_map = {}  # dc_name -> [world_dict]
        for item in soup.select('.world-list__item'):
            w_name = item.select_one('.world-list__world_name p')
            w_cat  = item.select_one('.world-list__world_category p')
            icon   = item.select_one('.world-list__status_icon i')
            if not w_name:
                continue
            world_name = w_name.get_text(strip=True)
            category   = w_cat.get_text(strip=True) if w_cat else 'Standard'
            online_tip = (icon.get('data-tooltip', '') if icon else '').strip()
            is_online  = 'online' in online_tip.lower()
            status = 'congested' if 'Congested' in category else \
                     'preferred' if 'Preferred' in category else 'standard'
            dc_name = _WORLD_TO_DC.get(world_name, 'Other')
            dc_worlds_map.setdefault(dc_name, []).append({
                'name':   world_name,
                'status': status,
                'label':  category or 'Standard',
                'online': is_online,
            })

        regions_map = {}
        for dc_name, worlds in dc_worlds_map.items():
            region = _DC_REGIONS.get(dc_name, 'Other')
            regions_map.setdefault(region, []).append({'name': dc_name, 'worlds': worlds})

        region_order = ['North America', 'Europe', 'Oceania', 'Japan', 'Other']
        regions = [{'name': r, 'dcs': regions_map[r]} for r in region_order if r in regions_map]

        result = {'ok': True, 'regions': regions}
        cache.set(_FFXIV_STATUS_CACHE_KEY, result, ttl=_FFXIV_STATUS_TTL)
        return JsonResponse(result)

    except Exception as e:
        logger.error(f'FFXIV world status fetch failed: {e}')
        return JsonResponse({'ok': False, 'regions': []})

def api_ffxiv_news(request):
    """GET /api/ffxiv/news/ - cached Lodestone news + maintenance detection."""
    cache = get_cache()
    cached = cache.get(_FFXIV_NEWS_CACHE_KEY)
    if cached is not None:
        return JsonResponse(cached)

    news_items = []
    maintenance = None

    feeds = [
        'https://na.finalfantasyxiv.com/lodestone/news/news.xml',
        'https://na.finalfantasyxiv.com/lodestone/topics/feed/',
    ]
    for feed_url in feeds:
        try:
            feed = feedparser.parse(feed_url)
            for entry in feed.entries[:6]:
                title = entry.get('title', '')
                link  = entry.get('link', '')
                date  = entry.get('published', entry.get('updated', ''))
                is_maintenance = bool(re.search(r'maintenance|update|patch|hotfix', title, re.I))
                if (not maintenance and re.search(r'maintenance', title, re.I)
                        and maintenance_is_current(title, date, datetime.now(timezone.utc))):
                    maintenance = {'title': title, 'url': link, 'date': date}
                news_items.append({'title': title, 'url': link, 'date': date, 'is_maintenance': is_maintenance})
            if news_items:
                break
        except Exception as e:
            logger.warning(f'FFXIV news feed {feed_url} failed: {e}')

    result = {'ok': True, 'news': news_items[:5], 'maintenance': maintenance}
    cache.set(_FFXIV_NEWS_CACHE_KEY, result, ttl=_FFXIV_NEWS_TTL)
    return JsonResponse(result)
