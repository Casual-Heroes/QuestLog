"""Cross-process provider admission for website, Corvus and AI.

One network operation at a time, two request reservations per rolling second.
The same locked inode is retained through I/O; process exit releases capacity.
No account, query, credential or provider response is written to budget state.
"""
from contextlib import contextmanager,asynccontextmanager
import asyncio
import fcntl
import json
import math
import os
from pathlib import Path
import stat
import time

from .public_game_cache import checked_directory


class Busy(RuntimeError):pass


def boot_id():return Path('/proc/sys/kernel/random/boot_id').read_text().strip()


class Lease:
    def __init__(self,fd):self.fd=fd
    def close(self):
        if self.fd is not None:
            fd,self.fd=self.fd,None
            try:fcntl.flock(fd,fcntl.LOCK_UN)
            finally:os.close(fd)


def acquire(cost=1,wait_seconds=1.5):
    if type(cost) is not int or cost not in (1,2):raise ValueError('invalid_provider_cost')
    directory=checked_directory();parent=os.open(directory,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:fd=os.open('provider-budget.json',os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600,dir_fd=parent)
    finally:os.close(parent)
    info=os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid() or stat.S_IMODE(info.st_mode)!=0o600 or info.st_nlink!=1:
        os.close(fd);raise Busy('provider_budget_file_unsafe')
    deadline=time.monotonic()+wait_seconds
    try:
        while True:
            try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:
                if time.monotonic()>=deadline:raise Busy('provider_capacity_busy')
                time.sleep(0.01);continue
            now=time.monotonic();boot=boot_id();os.lseek(fd,0,os.SEEK_SET);raw=os.read(fd,4097)
            if len(raw)>4096:raise Busy('provider_budget_invalid')
            if raw:
                try:state=json.loads(raw)
                except (ValueError,UnicodeError):raise Busy('provider_budget_invalid') from None
                if (not isinstance(state,dict) or set(state)!={'boot','starts'} or not isinstance(state['boot'],str)
                    or not isinstance(state['starts'],list) or len(state['starts'])>2
                    or any(type(x) not in (int,float) or not math.isfinite(x) for x in state['starts'])):raise Busy('provider_budget_invalid')
                starts=[x for x in state['starts'] if 0<=now-x<1] if state['boot']==boot else []
                if state['boot']==boot and any(x>now+1 for x in state['starts']):raise Busy('provider_clock_changed')
            else:starts=[]
            if len(starts)+cost<=2:
                value=json.dumps({'boot':boot,'starts':starts+[now]*cost},allow_nan=False).encode()
                os.lseek(fd,0,os.SEEK_SET)
                if os.write(fd,value)!=len(value):raise Busy('provider_budget_write_failed')
                os.ftruncate(fd,len(value));os.fsync(fd)
                return Lease(fd)
            fcntl.flock(fd,fcntl.LOCK_UN)
            if now>=deadline:raise Busy('provider_rate_limited')
            time.sleep(min(0.02,max(0,deadline-now)))
    except BaseException:
        os.close(fd);raise


@contextmanager
def admission(cost=1):
    lease=acquire(cost)
    try:yield
    finally:lease.close()


@asynccontextmanager
async def async_admission(cost=1):
    # Shield the bounded acquisition so cancellation cannot orphan a returned FD.
    task=asyncio.create_task(asyncio.to_thread(acquire,cost))
    try:lease=await asyncio.shield(task)
    except asyncio.CancelledError:
        def reclaim(done):
            try:done.result().close()
            except BaseException:pass
        task.add_done_callback(reclaim)
        raise
    try:yield
    finally:lease.close()
