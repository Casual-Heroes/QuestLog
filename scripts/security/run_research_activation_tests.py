"""Offline candidate tests with synthetic settings and an isolated memory cache.

No production settings/SQL/cache, service commands or credential reads. Individual
tests may start bounded local transport fixtures when the operator opts in.
"""
import argparse
from pathlib import Path
import secrets
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--all-ai', action='store_true')
    parser.add_argument('--module', action='append', default=[],
        help='Additional explicit offline regression module; no production settings.')
    options = parser.parse_args()
    from django.conf import settings
    settings.configure(SECRET_KEY=secrets.token_hex(32), DEBUG=True, BASE_DIR=ROOT, INSTALLED_APPS=[],
        ROOT_URLCONF='app.alfador_ai.urls', ALLOWED_HOSTS=['testserver', 'questlog.casual-heroes.com'],
        DATABASES={'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}},
        CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
            'LOCATION': 'research-activation-isolated'}},
        TEMPLATES=[{'BACKEND': 'django.template.backends.django.DjangoTemplates',
            'OPTIONS': {'loaders': [('django.template.loaders.locmem.Loader', {
                'questlog_web/base_web.html': '{% block web_content %}{% endblock %}',
                'base.html': '{% block content %}{% endblock %}'}),
                ('django.template.loaders.filesystem.Loader', [str(ROOT/'app/questlog_web/templates')])]}}])
    import django
    django.setup()
    modules = ['app.alfador_ai.test_research_activation', 'app.alfador_ai.test_research_authorization',
        'app.alfador_ai.test_research_broker']
    if options.all_ai:
        modules = ['app.alfador_ai.'+p.stem for p in sorted((ROOT/'app/alfador_ai').glob('test*.py'))]
    modules += ['scripts.security.test_verify_alfador_ai_research',
        'scripts.security.test_activate_alfador_ai_research']
    modules += options.module
    with patch('app.db.get_database_url', return_value='sqlite:///:memory:'):
        suite = unittest.defaultTestLoader.loadTestsFromNames(modules)
        result = unittest.TextTestRunner(verbosity=1).run(suite)
    return not result.wasSuccessful()


if __name__ == '__main__':
    raise SystemExit(main())
