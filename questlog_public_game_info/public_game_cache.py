"""Private bounded PUBLIC-data cache; cannot evict the website's normal cache."""
import os
from pathlib import Path
import stat

from django.core.cache.backends.filebased import FileBasedCache

DIRECTORY=Path('/srv/ch-webserver/cache/questlog-public-game-info')


def checked_directory():
    for path in (DIRECTORY,*DIRECTORY.parents):
        if path.is_symlink():raise RuntimeError('public_cache_directory_requires_review')
    info=DIRECTORY.stat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.geteuid() or stat.S_IMODE(info.st_mode)!=0o700:
        raise RuntimeError('public_cache_directory_requires_review')
    return DIRECTORY


class PublicCache:
    def backend(self):
        return FileBasedCache(str(checked_directory()),{'TIMEOUT':86400,'OPTIONS':{'MAX_ENTRIES':512,'CULL_FREQUENCY':3}})

    def get(self,*args,**kwargs):return self.backend().get(*args,**kwargs)
    def set(self,*args,**kwargs):return self.backend().set(*args,**kwargs)


cache=PublicCache()
