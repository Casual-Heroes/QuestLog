#!/usr/bin/env python3
"""Real Chromium interaction regression with actual partial/assets; no live writes."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE','casualsite.settings')
import django
django.setup()
from django.template.loader import render_to_string

def main():
    module=os.environ.get('PLAYWRIGHT_MODULE','/tmp/highlight-hunter-browser/node_modules/playwright')
    if not Path(module).is_dir():raise RuntimeError('PLAYWRIGHT_MODULE must name an installed local Playwright package.')
    partial=render_to_string('questlog_web/partials/handoff_reviews.html')
    source=(ROOT/'app/questlog_web/static/questlog_web/handoff-reviews.20261116-simple03.js').read_text()
    css=(ROOT/'app/questlog_web/static/questlog_web/handoff-reviews.20261116-workflow01.css').read_text()
    html='<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><style>.hidden{display:none!important}'+css+'</style><div id="panel-handoff-reviews">'+partial+'</div><script>window.csrfFetch=(url,options)=>fetch(url,options);</script>'
    with tempfile.TemporaryDirectory(prefix='ql-handoff-browser-') as folder:
        dispatcher=(ROOT/'app/questlog_web/static/questlog_web/questlog-dispatcher.20261116-receipt03.js').read_text()
        fixture=Path(folder)/'fixture.json';fixture.write_text(json.dumps({'html':html,'js':source,'dispatcher':dispatcher}))
        result=subprocess.run(['node',str(ROOT/'scripts/test_handoff_review_browser.cjs'),str(fixture)],
            env={**os.environ,'PLAYWRIGHT_MODULE':module},capture_output=True,text=True,timeout=60)
        if result.returncode:
            raise RuntimeError(result.stderr[-3000:])
        print(result.stdout.strip())

if __name__=='__main__':main()
