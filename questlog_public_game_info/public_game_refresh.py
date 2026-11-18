"""Bounded operator-listed PUBLIC cache refresh. No accounts, models or speech."""
import json
import os
import time

os.environ.setdefault('DJANGO_SETTINGS_MODULE','casualsite.settings')


def main():
    import django;django.setup()
    from . import public_game_info as broker
    config=broker.configuration()
    if not config['enabled'] or not config.get('refresh_enabled'):
        print(json.dumps({'status':'disabled','provider_requests':0}));return
    count=0;failed=0;started=time.monotonic()
    for request in config.get('watchlist',[]):
        if time.monotonic()-started>160:break
        try:
            broker.provider_read(request['operation'],{**request['arguments'],'refresh':False},config['cache_seconds'],int(time.time()))
            count+=1
        except Exception:
            # No query, body, provider exception, key or private state is logged.
            failed+=1
        time.sleep(1.1)
    print(json.dumps({'status':'completed','public_entries_checked':count,'failures':failed,'account_reads':False}))


if __name__=='__main__':main()
