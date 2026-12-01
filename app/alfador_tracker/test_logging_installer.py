"""Rootless installer-plan tests. Never write /etc, start units or use sudo."""
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch,MagicMock

ROOT=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('tracker_logging_installer',ROOT/'scripts/security/install_tracker_logging.py')
installer=importlib.util.module_from_spec(spec);spec.loader.exec_module(installer)


class LoggingInstallerTests(unittest.TestCase):
    def test_root_guard_precedes_any_configuration_access(self):
        with patch.object(installer.os,'geteuid',return_value=1000),patch.object(installer,'run') as run:
            with self.assertRaisesRegex(RuntimeError,'root_required'):installer.install()
            run.assert_not_called()

    def test_nginx_main_replaces_one_logger_and_preserves_other_configuration(self):
        before='user www-data;\nerror_log /var/log/nginx/error.log;\nevents {}\nhttp { access_log /var/log/nginx/access.log; }\n'
        result=installer.render_main(before)
        self.assertEqual(result,before.replace('error_log /var/log/nginx/error.log;','include /etc/nginx/questlog-error-logging.conf;'))
        self.assertEqual(installer.render_main(result),result)
        with self.assertRaises(RuntimeError):installer.render_main('error_log /different/file;\nhttp {}')

    def test_both_vhost_blocks_gain_only_access_format_selection(self):
        before='server {\n server_name questlog.casual-heroes.com;\n location / { proxy_pass http://example; }\n}\nserver {\n server_name questlog.casual-heroes.com;\n return 404;\n}\n'
        result=installer.render_vhost(before)
        added='\n    access_log /var/log/nginx/access.log questlog_no_query;'
        self.assertEqual(result.replace(added,''),before)
        self.assertEqual(result.count(added),2)
        self.assertEqual(installer.render_vhost(result),result)
        with self.assertRaises(RuntimeError):installer.render_vhost(before.replace(' location /',' access_log /other/log;\n location /'))

    def test_effective_service_command_is_parsed_without_changing_arguments(self):
        actual='{ path=/bin/gunicorn ; argv[]=/bin/gunicorn --workers 4 --preload app.wsgi ; ignore_errors=no ; }'
        self.assertEqual(installer.effective_command(actual),['/bin/gunicorn','--workers','4','--preload','app.wsgi'])
        with self.assertRaises(RuntimeError):installer.effective_command('unknown service metadata')
        baseline=installer.command((ROOT/'deploy/systemd/casualheroes.service').read_text())
        candidate=installer.command((ROOT/'deploy/systemd/casualheroes-access-logging.conf').read_text())
        i=candidate.index('--config')
        self.assertEqual(candidate[:i]+candidate[i+2:],baseline)
        installer.validate_commands(baseline,baseline,candidate)
        changed=[item if item!='4' else '8' for item in baseline]
        with self.assertRaisesRegex(RuntimeError,'non_logging_service_arguments'):
            installer.validate_commands(changed,changed,candidate)

    def test_destination_symlink_parent_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'real').mkdir();(root/'link').symlink_to(root/'real',target_is_directory=True)
            with self.assertRaises(RuntimeError):installer.check_parent_links(root/'link/new-file')

    def test_atomic_write_preserves_existing_mode_and_content_without_broad_writes(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);original=root/'backup';target=root/'target'
            original.write_bytes(b'original');original.chmod(0o640)
            installer.atomic_write(target,b'candidate',original)
            self.assertEqual(target.read_bytes(),b'candidate')
            self.assertEqual(target.stat().st_mode & 0o777,0o640)
            self.assertEqual(original.read_bytes(),b'original')
            self.assertEqual({p.name for p in root.iterdir()},{'backup','target'})

    def test_receiver_probe_requires_sanitized_positive_receipt(self):
        marker='ql_install_probe_example'
        valid={'source':'nginx','event':'error','syslog_priority':179,'message':marker+' GET /probe/[REDACTED] HTTP/1.1'}
        for payload,success in ((valid,True),
                                ({'message':marker+' SYNTHETIC_QUERY_example'},False)):
            with patch.object(installer.secrets,'token_hex',return_value='example'),patch.object(installer.socket,'socket',return_value=MagicMock()),patch.object(installer,'run',return_value=json.dumps(payload)):
                if success:installer.receiver_probe()
                else:
                    with self.assertRaisesRegex(RuntimeError,'redaction_failed'):installer.receiver_probe()

    def test_probe_rejects_marker_only_and_checks_all_matching_records(self):
        valid={'source':'nginx','event':'error','syslog_priority':179,
               'message':'ql_install_probe_example GET /probe/[REDACTED] HTTP/1.1'}
        bad={'message':'ql_install_probe_example'}
        for output,reason in ((json.dumps(bad),'invalid_receipt'),
                (json.dumps(valid)+'\n'+json.dumps({'message':'SYNTHETIC_QUERY_example'}),'redaction_failed')):
            with patch.object(installer.secrets,'token_hex',return_value='example'),patch.object(installer.socket,'socket',return_value=MagicMock()),patch.object(installer,'run',return_value=output):
                with self.assertRaisesRegex(RuntimeError,reason):installer.receiver_probe()

    def test_probe_uses_server_compatible_epoch_timestamp(self):
        event={'source':'nginx','event':'error','syslog_priority':179,
               'message':'ql_install_probe_example GET /probe/[REDACTED] HTTP/1.1'}
        def journal(argv):
            self.assertEqual(argv[argv.index('--since')+1],'@1699999999')
            return json.dumps(event)
        with patch.object(installer.time,'time',return_value=1700000000),patch.object(installer.secrets,'token_hex',return_value='example'),patch.object(installer.socket,'socket',return_value=MagicMock()),patch.object(installer,'run',side_effect=journal):
            installer.receiver_probe()

    def test_failure_metadata_retains_stage_and_safe_reason_without_raw_exception_values(self):
        failure=installer.InstallationFailure('receiver_probe',RuntimeError('command_failed_journalctl'),Path('/var/backups/example'))
        self.assertEqual(failure.details,{'failure_stage':'receiver_probe','reason':'command_failed_journalctl','backup_directory':'/var/backups/example'})
        self.assertEqual(installer.safe_reason(RuntimeError('SECRET_ONE\nraw log payload')),'RuntimeError')
        self.assertEqual(installer.safe_reason(OSError('SECRET_TWO')),'OSError')

    def test_atomic_write_rejects_concurrent_edits_and_new_destinations(self):
        with tempfile.TemporaryDirectory() as folder:
            target=Path(folder)/'config';target.write_bytes(b'concurrent-user-edit')
            for expected in (None,b'old-config'):
                with self.assertRaisesRegex(RuntimeError,'concurrent_configuration_edit'):
                    installer.atomic_write(target,b'candidate',expected=expected)
                self.assertEqual(target.read_bytes(),b'concurrent-user-edit')

    def test_atomic_replace_rechecks_after_metadata_copy(self):
        with tempfile.TemporaryDirectory() as folder:
            target=Path(folder)/'config';target.write_bytes(b'original')
            metadata=Path(folder)/'backup';metadata.write_bytes(b'original')
            copy=installer.shutil.copystat
            def concurrent_edit(*args,**kwargs):
                copy(*args,**kwargs);target.write_bytes(b'user-edit-during-install')
            with patch.object(installer.shutil,'copystat',side_effect=concurrent_edit):
                with self.assertRaisesRegex(RuntimeError,'concurrent_configuration_edit'):
                    installer.atomic_write(target,b'candidate',metadata,expected=b'original')
            self.assertEqual(target.read_bytes(),b'user-edit-during-install')

    def test_rollback_continues_after_one_error_and_refreshes_systemd(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);a=root/'a';b=root/'b';backup=root/'backup';backup.mkdir()
            originals={a:backup/'original-a',b:backup/'original-b'}
            for path in (a,b):path.write_bytes(b'candidate');originals[path].write_bytes(b'original')
            write=installer.atomic_write
            def fail_one(path,*args,**kwargs):
                if path==b:raise OSError('fixture restoration failure')
                return write(path,*args,**kwargs)
            with patch.object(installer,'atomic_write',side_effect=fail_one),patch.object(installer,'run') as run:
                issues=installer.rollback([a,b],originals,{a:b'candidate',b:b'candidate'},backup)
            self.assertEqual(a.read_bytes(),b'original');self.assertEqual(b.read_bytes(),b'candidate')
            self.assertEqual(issues,[{'path':str(b),'reason':'OSError'}])
            run.assert_called_once_with(['/usr/bin/systemctl','daemon-reload'])

    def test_no_existing_production_service_reload_or_tracker_configuration_command(self):
        source=(ROOT/'scripts/security/install_tracker_logging.py').read_text()
        # These appear as PRINTED next steps only, never run([...]) calls.
        self.assertNotIn("run(['/usr/bin/systemctl','reload'",source)
        self.assertNotIn("run(['/usr/bin/systemctl','restart'",source)
        self.assertNotIn('manage_alfador_tracker',source)
        self.assertNotIn('password',source.split('import argparse',1)[1])
