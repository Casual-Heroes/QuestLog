"""Artwork shared by FFXIV job guides and wiki search."""

_JOB_ICON_MAP = {
    'pld': '19', 'war': '21', 'drk': '32', 'gnb': '37',
    'whm': '24', 'sch': '28', 'ast': '33', 'sge': '40',
    'mnk': '20', 'drg': '22', 'nin': '30', 'sam': '34',
    'rpr': '39', 'vpr': '41',
    'brd': '23', 'mch': '31', 'dnc': '38',
    'blm': '25', 'smn': '27', 'rdm': '35', 'pct': '42',
    'blu': '36',
}

_JOB_ICON_URL_OVERRIDES = {
    # The legacy XIVAPI 062043 asset is a companion/chocobo icon. Use the
    # current official Lodestone Beastmaster job icon instead.
    'bst': 'https://lds-img.finalfantasyxiv.com/h/_/OFfyg3oiCvw6DQmECas-wZv01A.png',
}

def job_icon_id(job_key):
    return _JOB_ICON_MAP.get(job_key, '00')


def job_icon_url(job_key):
    override = _JOB_ICON_URL_OVERRIDES.get(job_key)
    if override:
        return override
    return f'https://xivapi.com/i/062000/0620{job_icon_id(job_key)}.png'


_JOB_ICON_URLS = frozenset(job_icon_url(code) for code in _JOB_ICON_MAP | _JOB_ICON_URL_OVERRIDES)


def is_job_icon_url(value: str) -> bool:
    return value in _JOB_ICON_URLS
