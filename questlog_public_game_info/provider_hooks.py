"""Explicit Gunicorn startup integration for existing provider entrypoints.

No global aiohttp monkeypatch: only app.utils.igdb's module-local factory is
wrapped. Original public website helpers and Corvus schemas stay unchanged.
"""
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from .provider_budget import async_admission


class Session:
    def __init__(self,original,*args,**kwargs):
        kwargs.setdefault('timeout',original.ClientTimeout(total=8))
        kwargs['trust_env']=False
        self.raw=original.ClientSession(*args,**kwargs)
    async def __aenter__(self):
        await self.raw.__aenter__();return self
    async def __aexit__(self,*args):return await self.raw.__aexit__(*args)
    @asynccontextmanager
    async def post(self,url,*args,**kwargs):
        if urlsplit(str(url)).hostname=='api.igdb.com':
            kwargs['allow_redirects']=False
            async with async_admission(1):
                async with self.raw.post(url,*args,**kwargs) as response:yield response
        else:
            async with self.raw.post(url,*args,**kwargs) as response:yield response


class ModuleProxy:
    def __init__(self,original):self.original=original
    def __getattr__(self,name):return getattr(self.original,name)
    def ClientSession(self,*args,**kwargs):return Session(self.original,*args,**kwargs)


def install():
    from app.utils import igdb
    from app.corvus_gateway import igdb_discovery
    if not isinstance(igdb.aiohttp,ModuleProxy):igdb.aiohttp=ModuleProxy(igdb.aiohttp)
    if not getattr(igdb_discovery._fetch,'questlog_shared_budget',False):
        original=igdb_discovery._fetch
        async def shared(endpoint,body):
            async with async_admission(1):return await original(endpoint,body)
        shared.questlog_shared_budget=True
        igdb_discovery._fetch=shared


def post_fork(server,worker):
    install()
    # Non-secret marker proves the effective web workers loaded this hook.
    server.log.warning('questlog_shared_provider_budget_ready worker=%s',worker.pid)
