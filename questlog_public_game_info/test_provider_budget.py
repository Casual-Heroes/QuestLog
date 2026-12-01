"""Isolated real-process budget fixtures; no provider, account or service I/O."""
import asyncio
from contextlib import asynccontextmanager
import json
import multiprocessing
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,'/srv/ch-webserver')
from questlog_public_game_info import provider_budget as budget,provider_hooks as hooks


def hold(directory,pipe):
    budget.checked_directory=lambda:Path(directory)
    lease=budget.acquire(1)
    pipe.send(True)
    pipe.recv();lease.close()


class BudgetTests(unittest.TestCase):
    def test_single_process_reservations_and_release(self):
        with TemporaryDirectory() as directory,patch.object(budget,'checked_directory',return_value=Path(directory)):
            one=budget.acquire(1,0)
            with self.assertRaises(budget.Busy):budget.acquire(1,0)
            one.close();two=budget.acquire(1,0);two.close()
            with self.assertRaises(budget.Busy):budget.acquire(1,0)
    def test_calendar_reserves_two_not_one(self):
        with TemporaryDirectory() as directory,patch.object(budget,'checked_directory',return_value=Path(directory)):
            lease=budget.acquire(2,0);lease.close()
            with self.assertRaises(budget.Busy):budget.acquire(1,0)
    def test_real_process_contention(self):
        with TemporaryDirectory() as directory,patch.object(budget,'checked_directory',return_value=Path(directory)):
            parent,child=multiprocessing.Pipe();process=multiprocessing.get_context('fork').Process(target=hold,args=(directory,child));process.start()
            try:
                self.assertTrue(parent.poll(2));self.assertTrue(parent.recv())
                with self.assertRaises(budget.Busy):budget.acquire(1,0.05)
                parent.send(True);process.join(2);self.assertEqual(process.exitcode,0)
                lease=budget.acquire(1,0);lease.close()
            finally:
                if process.is_alive():process.terminate();process.join(2)
                parent.close();child.close()
    def test_crash_releases_kernel_lock(self):
        with TemporaryDirectory() as directory,patch.object(budget,'checked_directory',return_value=Path(directory)):
            parent,child=multiprocessing.Pipe();process=multiprocessing.get_context('fork').Process(target=hold,args=(directory,child));process.start()
            try:
                self.assertTrue(parent.poll(2));parent.recv();process.terminate();process.join(2)
                lease=budget.acquire(1,0);lease.close()
            finally:
                if process.is_alive():process.terminate();process.join(2)
                parent.close();child.close()
    def test_corrupt_or_nonfinite_state_fail_closed(self):
        for raw in (b'{broken',b'{"boot":"x","starts":[NaN]}',b'[]'):
            with TemporaryDirectory() as directory,patch.object(budget,'checked_directory',return_value=Path(directory)):
                p=Path(directory)/'provider-budget.json';p.write_bytes(raw);p.chmod(0o600)
                with self.assertRaises(budget.Busy):budget.acquire(1,0)
    def test_symlink_and_permissions_fail_without_repair(self):
        with TemporaryDirectory() as directory,patch.object(budget,'checked_directory',return_value=Path(directory)):
            p=Path(directory)/'provider-budget.json';p.write_text('{}');p.chmod(0o644)
            with self.assertRaises(budget.Busy):budget.acquire(1,0)
            self.assertEqual(p.stat().st_mode&0o777,0o644)
    def test_new_boot_resets_old_monotonic_state(self):
        with TemporaryDirectory() as directory,patch.object(budget,'checked_directory',return_value=Path(directory)):
            p=Path(directory)/'provider-budget.json';p.write_text(json.dumps({'boot':'previous-boot','starts':[99999999,99999999]}));p.chmod(0o600)
            lease=budget.acquire(1,0);lease.close()
    def test_async_cancellation_cannot_orphan_lease(self):
        class Lease:
            closed=False
            def close(self):self.closed=True
        lease=Lease()
        def delayed(_):time.sleep(0.05);return lease
        async def run():
            async def operation():
                async with budget.async_admission():pass
            with patch.object(budget,'acquire',side_effect=delayed):
                task=asyncio.create_task(operation());await asyncio.sleep(0.01);task.cancel()
                with self.assertRaises(asyncio.CancelledError):await task
                await asyncio.sleep(0.1)
                self.assertTrue(lease.closed)
        asyncio.run(run())


class HookTests(unittest.TestCase):
    def test_only_legacy_module_factory_wrapped(self):
        class Original:
            ClientTimeout=object
        original=Original();proxy=hooks.ModuleProxy(original)
        self.assertIs(proxy.ClientTimeout,object);self.assertIs(proxy.original,original)
    def test_legacy_igdb_request_is_admitted_and_redirects_disabled(self):
        entered=[];calls=[]
        @asynccontextmanager
        async def admission(cost):entered.append(cost);yield
        class Raw:
            async def __aenter__(self):return self
            async def __aexit__(self,*args):pass
            @asynccontextmanager
            async def post(self,url,**kwargs):calls.append((url,kwargs));yield 'response'
        class Original:
            def ClientTimeout(self,**kwargs):return kwargs
            def ClientSession(self,**kwargs):return Raw()
        async def run():
            with patch.object(hooks,'async_admission',admission):
                async with hooks.Session(Original()) as session:
                    async with session.post('https://api.igdb.com/v4/games'):pass
                    async with session.post('https://id.twitch.tv/oauth2/token'):pass
        asyncio.run(run());self.assertEqual(entered,[1]);self.assertFalse(calls[0][1]['allow_redirects'])


if __name__=='__main__':unittest.main()
