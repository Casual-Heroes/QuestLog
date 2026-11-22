"""Exercise helper startup before any device preparation is attempted."""
import contextlib
import hashlib
import io
import json
import sys
import tempfile
import types
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import prepare_product_installer_helpers as helper


class HelperStartupTests(unittest.TestCase):
    def invoke(self, root, *, platform='win32', user='Tom', elevated=False,
               expected=None):
        archive=root/'questlog-product-installer-helper01.zip'
        archive.write_bytes(b'public fixture; startup tests never extract it')
        pin=hashlib.sha256(archive.read_bytes()).hexdigest()
        base=root/'QuestLogNativePreparation/20261121-product-install03'
        base.mkdir(parents=True)
        shell=types.SimpleNamespace(shell32=types.SimpleNamespace(
            IsUserAnAdmin=lambda: elevated))
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(helper,'__file__',str(root/'prepare.py')))
            stack.enter_context(patch.object(sys,'platform',platform))
            stack.enter_context(patch.object(sys,'argv',[
                'prepare.py','--helper-sha256',expected or pin]))
            stack.enter_context(patch.object(helper.ctypes,'windll',shell,create=True))
            stack.enter_context(patch.dict(helper.os.environ,{
                'USERNAME':user,'LOCALAPPDATA':str(root),'USERPROFILE':str(root)}))
            commands=stack.enter_context(patch.object(helper,'powershell',
                side_effect=RuntimeError('test_stop_before_device_access')))
            deliveries=stack.enter_context(patch.object(helper,'send',return_value={
                'delivered':True}))
            out=stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            helper.main()
            return json.loads(out.getvalue()),commands,deliveries,base

    def test_normal_windows_startup_reaches_all_roles_and_returns_report(self):
        with tempfile.TemporaryDirectory() as d:
            report,commands,deliveries,base=self.invoke(Path(d))
            self.assertEqual(commands.call_count,3)
            self.assertEqual(deliveries.call_count,2)
            self.assertEqual(set(report['roles']),{'desktop','ffxiv','wow'})
            for role in report['roles'].values():
                self.assertEqual(role['reason'],'test_stop_before_device_access')
                self.assertEqual(role['failed_step'],'verify_existing_profile')
            for key in ('product_files_changed','registrations_changed','tasks_changed'):
                self.assertIs(report[key],False)
            bundles=list(base.glob('*.zip'))
            self.assertEqual(len(bundles),1)
            with zipfile.ZipFile(bundles[0]) as z:
                self.assertEqual(z.namelist(),['report.json'])
                self.assertEqual(json.loads(z.read('report.json'))['roles'],report['roles'])

    def test_platform_user_and_elevation_guards_stop_before_device_access(self):
        for options in ({'platform':'linux'},{'user':'Other'},{'elevated':True}):
            with self.subTest(options=options),tempfile.TemporaryDirectory() as d:
                with self.assertRaisesRegex(RuntimeError,'normal_tom_windows_terminal_required'):
                    self.invoke(Path(d),**options)
                self.assertFalse(list(Path(d).rglob('WINDOWS-*.zip')))

    def test_wrong_package_hash_stops_before_device_access(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaisesRegex(RuntimeError,'exact_public_helper_bundle_required'):
                self.invoke(Path(d),expected='0'*64)
            self.assertFalse(list(Path(d).rglob('WINDOWS-*.zip')))
