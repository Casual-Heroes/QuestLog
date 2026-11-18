"""Operator contract checks; no privileged writes, database install or reload."""
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from unittest.mock import patch
from django.test import SimpleTestCase
from . import deployment as d,broker_wire as wire,release


class DeploymentTests(SimpleTestCase):
    def test_exact_transport_routes_and_reserved_control_listener(self):
        files=d.validate_sources()
        self.assertEqual(len(files),6)
        self.assertNotEqual(files[Path('/etc/systemd/system/questlog-ffxiv-world.service')],
                            files[Path('/etc/systemd/system/questlog-ffxiv-world-control.service')])

    def test_vhost_requires_existing_reviewed_transport(self):
        with self.assertRaises(RuntimeError):d.render_vhost('server { listen 443; }')

    def test_vhost_is_additive_and_idempotent(self):
        from scripts.security import install_alfador_ai_research as old
        original='include /etc/nginx/snippets/questlog-alfador-ai-research.conf;'
        with patch.object(old,'render',side_effect=lambda v:v):
            result=d.render_vhost(original)
            self.assertEqual(result.count(d.INCLUDE),1)
            self.assertEqual(d.render_vhost(result),result)

    def test_enable_requires_explicit_transport_receipt_before_database(self):
        with self.assertRaisesRegex(RuntimeError,'explicit_transport_verification_required'):
            d.enable(None,None,False)

    def test_untrusted_rollback_location_rejected_before_access(self):
        with self.assertRaisesRegex(RuntimeError,'invalid_rollback_path'):
            d.rollback('/tmp/receipt.json','0'*64)

    def test_bundle_requires_expected_manifest_before_install(self):
        with self.assertRaises(RuntimeError):d.stage_bundle('/tmp','0'*64)

    def test_openapi_closed_schemas_and_private_transport(self):
        document=wire.document()
        self.assertEqual(len(document['paths']),6)
        for name,schema in document['components']['schemas'].items():
            if schema.get('type')=='object':self.assertIs(schema.get('additionalProperties'),False,name)
        self.assertLess(len(release.canonical(document).encode()),65536)

    def test_all_required_code_pins_exist(self):
        for name in release.CODE:self.assertTrue((release.ROOT/name).is_file(),name)

    def test_actual_nginx_syntax_without_install_or_reload(self):
        binary=shutil.which('nginx') or '/usr/sbin/nginx'
        if not Path(binary).is_file():self.skipTest('nginx not installed in this source test environment')
        with TemporaryDirectory(prefix='qlfw-nginx-syntax-') as folder:
            root=Path(folder)
            proxy=(d.ROOT/'deploy/ffxiv-journeys/world-reference-proxy.conf').read_text()
            proxy=proxy.replace('include /etc/nginx/questlog-error-logging.conf;','error_log stderr;')
            routes=(d.ROOT/'deploy/ffxiv-journeys/world-reference.nginx.conf').read_text()
            routes=routes.replace('include /etc/nginx/snippets/questlog-ffxiv-world-proxy.conf;',proxy)
            conf=root/'nginx.conf'
            conf.write_text('pid '+str(root/'nginx.pid')+'; error_log stderr;\nevents {}\nhttp { access_log off; server { listen 127.0.0.1:19879;\n'+routes+'\n} }\n')
            result=subprocess.run([binary,'-t','-p',str(root),'-c',str(conf),'-e','stderr'],capture_output=True,timeout=10)
            self.assertEqual(result.returncode,0,result.stderr.decode())

    def test_system_python_verifier_bootstraps_fixed_virtualenv(self):
        from scripts.security import verify_ffxiv_world_reference as verifier
        class Reexecuted(Exception):pass
        with patch.object(verifier.os,'geteuid',return_value=0),patch.object(verifier.sys,'prefix','/usr'), \
                patch.object(verifier.os,'execv',side_effect=Reexecuted) as execute:
            with self.assertRaises(Reexecuted):verifier.main()
        args=execute.call_args.args
        self.assertEqual(args[0],'/srv/ch-webserver/chwebsiteprj/bin/python')
        self.assertEqual(args[1][:3],[args[0],'-I','/srv/ch-webserver/scripts/security/verify_ffxiv_world_reference.py'])

    def test_non_root_verifier_fails_before_app_import_or_exec(self):
        from scripts.security import verify_ffxiv_world_reference as verifier
        with patch.object(verifier.os,'geteuid',return_value=1000),patch.object(verifier.os,'execv') as execute:
            with self.assertRaisesRegex(RuntimeError,'root_operator_required'):verifier.main()
        execute.assert_not_called()

    def test_virtualenv_verifier_runs_checks_without_reexec(self):
        from scripts.security import verify_ffxiv_world_reference as verifier
        with patch.object(verifier.os,'geteuid',return_value=0), \
                patch.object(verifier.sys,'prefix','/srv/ch-webserver/chwebsiteprj'), \
                patch.object(verifier.os,'execv') as execute,patch.object(verifier,'verify',return_value={'checked':True}):
            self.assertEqual(verifier.main(),{'checked':True})
        execute.assert_not_called()
