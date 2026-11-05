"""Only the site's allowlisted, same-origin staged assets; no remote fetching."""
from urllib.parse import urlsplit


def item_icon(game, category, name, reference=None):
    from app.questlog_web.er_err_site_release import item_icon_url,release_manifest
    kind={'weapons':'weapon','armor':'armor','talismans':'talisman','spells':'spell',
          'ashes':'ash_of_war'}.get(category,'item')
    value=item_icon_url(game,kind,name)
    if not value and category=='ashes':
        value=item_icon_url(game,kind,'Ash of War: '+str(name))
    if not value and isinstance(reference,str):
        candidate=urlsplit(reference)
        prefix='/api/soulslike/site-media/'+game+'/'
        if not candidate.scheme and not candidate.netloc and candidate.path.startswith(prefix) and not candidate.query and not candidate.fragment:
            key=candidate.path[len(prefix):].rstrip('/')
            if key in release_manifest().get('assets',{}).get(game,{}):value=candidate.path
    parsed=urlsplit(value or '')
    if (parsed.scheme or parsed.netloc or parsed.query or parsed.fragment
            or not parsed.path.startswith('/api/soulslike/site-media/'+game+'/')
            or '..' in parsed.path.split('/') or '\\' in parsed.path):
        return None
    return parsed.path
