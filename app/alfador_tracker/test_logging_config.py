"""Synthetic access-format tests; not proof of production error-log redaction."""
from datetime import timedelta
from pathlib import Path
import re
import runpy
import shlex
from types import SimpleNamespace
from unittest import TestCase

from gunicorn.glogging import Logger, SafeAtoms

ROOT=Path(__file__).resolve().parents[2]


def command(path):
    content=path.read_text().replace('\\\n',' ')
    lines=[line.split('=',1)[1] for line in content.splitlines()
           if line.startswith('ExecStart=') and line!='ExecStart=']
    if len(lines)!=1:raise AssertionError('Expected exactly one command')
    return shlex.split(lines[0])


class LoggingConfigurationTests(TestCase):
    def test_gunicorn_renders_operational_fields_without_query_referrer_or_headers(self):
        fmt=runpy.run_path(str(ROOT/'deploy/gunicorn_security.conf.py'))['access_log_format']
        logger=Logger.__new__(Logger)
        env={'REQUEST_METHOD':'GET','RAW_URI':'/alfador-tracker/authorize/?code=SYNTHETIC_QUERY',
             'PATH_INFO':'/alfador-tracker/authorize/','QUERY_STRING':'code=SYNTHETIC_QUERY',
             'SERVER_PROTOCOL':'HTTP/1.1','REMOTE_ADDR':'192.0.2.1',
             'HTTP_REFERER':'https://example.invalid/?state=SYNTHETIC_REFERRER'}
        req=SimpleNamespace(headers=[('authorization','Bearer SYNTHETIC_HEADER'),('cookie','SYNTHETIC_COOKIE')])
        resp=SimpleNamespace(status='400 Bad Request',sent=123,headers=[('Location','http://127.0.0.1/?code=SYNTHETIC_LOCATION')])
        atoms=logger.atoms(resp,req,env,timedelta(milliseconds=10))
        for uri in ('/alfador-tracker/authorize/?code=SYNTHETIC_QUERY',
                    '/login/?next=%2Falfador-tracker%2Fauthorize%2F%3Ftransaction%3DSYNTHETIC_NESTED'):
            atoms['r']='GET '+uri+' HTTP/1.1';atoms['q']=uri.split('?',1)[1]
            rendered=fmt % SafeAtoms(atoms)
            self.assertNotIn('SYNTHETIC_',rendered)
            for field in ('GET','/alfador-tracker/authorize/','400','123','192.0.2.1'):
                self.assertIn(field,rendered)

    def test_nginx_format_selects_path_not_request_or_header_fields(self):
        source=(ROOT/'deploy/alfador-tracker/nginx-log-format.conf').read_text()
        source='\n'.join(line for line in source.splitlines() if not line.lstrip().startswith('#'))
        self.assertIn('log_format questlog_no_query escape=json',source)
        self.assertEqual(set(re.findall(r'\$[A-Za-z_]+',source)),
                         {'$remote_addr','$time_local','$request_method','$uri','$server_protocol','$status','$body_bytes_sent'})
        wrapper=(ROOT/'deploy/alfador-tracker/nginx-http-logging.conf').read_text()
        directives=[line for line in wrapper.splitlines() if line and not line.startswith('#')]
        self.assertEqual(directives,['include /srv/ch-webserver/deploy/alfador-tracker/nginx-log-format.conf;'])

    def test_systemd_dropin_preserves_every_existing_command_argument(self):
        before=command(ROOT/'deploy/systemd/casualheroes.service')
        after=command(ROOT/'deploy/systemd/casualheroes-access-logging.conf')
        position=after.index('--config')
        self.assertEqual(after[position+1],'/srv/ch-webserver/deploy/gunicorn_security.conf.py')
        self.assertEqual(after[:position]+after[position+2:],before)
        source=(ROOT/'deploy/systemd/casualheroes-access-logging.conf').read_text()
        self.assertIn('ExecStart=\n',source)
        self.assertNotIn('Environment=',source)
        self.assertNotIn('ExecReload=',source)

    def test_operator_handoff_preserves_error_logging_and_marks_activation_blocked(self):
        source=(ROOT/'deploy/alfador-tracker/logging-redaction-operator.md').read_text()
        self.assertIn('Combined logging candidate',source)
        self.assertIn('Do not discard error logs',source)
        self.assertIn('Do not execute these',source)
        self.assertNotIn('error_log /dev/null',source)
        self.assertIn('cp -pL -- "$logging_vhost"',source)
        self.assertIn('"$probe_http_path" /var/log/nginx/access.log',source)
        self.assertIn('"$probe_https_path" /var/log/nginx/access.log',source)
        self.assertNotIn('configure --owner-user-id 1',source)
