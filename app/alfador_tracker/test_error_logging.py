"""Synthetic error-stream tests. Never read real logs, tokens or player data."""
import io
import json
import logging
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import select
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.parse import quote

from app.security_logging import (redact_request_text, RequestRedactingFormatter,
    RequestFormatterWrapper, RequestStreamHandler, protect_handler)
from app.nginx_error_sanitizer import event, activation_socket

ROOT=Path(__file__).resolve().parents[2]


class ErrorRedactionTests(unittest.TestCase):
    def test_relative_nested_encoded_referrer_fragment_and_structured_credentials(self):
        values=[
            'GET /alfador-tracker/authorize/?code=SECRET_ONE&state=SECRET_TWO HTTP/1.1',
            'request: "GET /login/?next='+quote(quote('/alfador-tracker/authorize/?transaction=SECRET_ONE',safe=''),safe='')+' HTTP/1.1"',
            'Referer checking failed - https://example.invalid/?anything=SECRET_ONE does not match trusted origins',
            'https://example.invalid:bad/path?code=SECRET_ONE',
            'state=SECRET_ONE transaction=SECRET_TWO code_verifier=SECRET_THREE',
            "{'cookie': 'SECRET_ONE with spaces', 'code': 'SECRET_TWO'}",
            '/api/webhooks/123/SECRET_ONE',
            '/callback#anything=SECRET_ONE',
            'Cookie: sessionid=SECRET_ONE; other=SECRET_TWO',
            'Authorization: Bearer SECRET_ONE',
            'raw credential '+('qata_'+'x'*43),
            'raw credential '+('qatr_'+'y'*43),
            '/authorize/?code=%22SECRET_ONE',
            '/authorize/?code=%20SECRET_ONE',
            '/authorize/?code=%0ASECRET_ONE',
            'GET //authorize/?anything=SECRET_ONE HTTP/1.x',
            'GET %252Fauthorize%253Fcode%253D%2522SECRET_ONE HTTP/1.x',
            r'{\"state\":\"SECRET_ONE\"}',
            r'{\"cookie\":\"SECRET_ONE with spaces\"}',
            '%7B%22state%22%3A%20%22SECRET_ONE%22%7D',
        ]
        for value in values:
            with self.subTest(case=values.index(value)):
                result=redact_request_text(value)
                self.assertNotIn('SECRET_',result)
                self.assertNotIn('qata_',result);self.assertNotIn('qatr_',result)
                self.assertIn('REDACTED',result)

    def test_deep_and_oversized_messages_fail_closed_without_secret_prefixes(self):
        value='/callback?code=SECRET_ONE'
        for _ in range(12):value=quote(value,safe='')
        self.assertIn('excessive URL encoding',redact_request_text(value))
        self.assertIn('oversized',redact_request_text('SECRET_ONE'+'x'*131072))

    def test_traceback_chain_and_cached_exception_keep_frames_not_secrets(self):
        output=io.StringIO();handler=logging.StreamHandler(output)
        handler.setFormatter(RequestRedactingFormatter('%(levelname)s %(message)s'))
        logger=logging.Logger('isolated-error-test');logger.addHandler(handler)
        try:
            try:raise ValueError('/authorize/?state=SECRET_ONE')
            except ValueError as exc:raise RuntimeError('https://example.invalid/?x=SECRET_TWO') from exc
        except RuntimeError:
            record=logger.makeRecord(logger.name,logging.ERROR,__file__,1,
                'request failed /login/?next=SECRET_THREE',(),sys.exc_info())
            logging.Formatter().format(record)  # Populate exc_text before safe formatting.
            handler.handle(record)
        result=output.getvalue()
        self.assertNotIn('SECRET_',result)
        for useful in ('ERROR','Traceback','ValueError','RuntimeError',__file__):self.assertIn(useful,result)

    def test_formatter_error_does_not_echo_original_record_to_stderr(self):
        for formatter in (RequestRedactingFormatter('%(message)s'),RequestFormatterWrapper(logging.Formatter('%(message)s'))):
            output=io.StringIO();stderr=io.StringIO();handler=logging.StreamHandler(output);handler.setFormatter(formatter)
            with patch('sys.stderr',stderr):
                handler.handle(logging.LogRecord('test',40,__file__,1,'SECRET_ONE %d',('SECRET_TWO',),None))
            self.assertEqual(stderr.getvalue(),'')
            self.assertIn('logging_format_error',output.getvalue());self.assertNotIn('SECRET_',output.getvalue())

    def test_write_and_flush_failures_emit_only_safe_sink_metadata(self):
        class FailedStream(io.StringIO):
            def write(self,value):raise OSError('SECRET_STREAM')
        class FailedFlush(io.StringIO):
            def flush(self):raise OSError('SECRET_FLUSH')
        for stream in (FailedStream(),FailedFlush()):
            for handler in (RequestStreamHandler(stream),logging.StreamHandler(stream)):
                protect_handler(handler)
                stderr=io.StringIO()
                with patch('sys.stderr',stderr):
                    handler.handle(logging.LogRecord('test',40,__file__,1,'GET /authorize/?state=SECRET_ONE',(),None))
                self.assertIn('logging_sink_error',stderr.getvalue())
                self.assertNotIn('SECRET_',stderr.getvalue())

    def test_slash_heavy_input_has_bounded_runtime_and_diagnostics_survive(self):
        start=time.monotonic()
        result=redact_request_text('/-'*64000)
        self.assertLess(time.monotonic()-start,2)
        self.assertEqual(len(result),128000)
        self.assertEqual(redact_request_text('reason=invalid_request request_id=correlation-123'),
                         'reason=invalid_request request_id=correlation-123')

    def test_gunicorn_setup_wraps_error_access_and_syslog_handlers(self):
        from gunicorn.config import Config
        from app.gunicorn_logging import RedactingLogger
        error=logging.getLogger('gunicorn.error');access=logging.getLogger('gunicorn.access')
        old=(error.handlers[:],access.handlers[:],logging.lastResort.formatter,logging.lastResort.handleError)
        try:
            cfg=Config();cfg.set('errorlog','-');cfg.set('accesslog','-')
            logger=RedactingLogger(cfg)
            for target in (logger.error_log,logger.access_log):
                for handler in target.handlers:
                    self.assertIsInstance(handler.formatter,RequestFormatterWrapper)
                    result=handler.formatter.format(logging.LogRecord(target.name,40,__file__,1,
                        'Error handling request GET /authorize/?code=SECRET_ONE',(),None))
                    self.assertNotIn('SECRET_ONE',result);self.assertIn('Error handling request GET /authorize/',result)
        finally:
            for target,handlers in ((error,old[0]),(access,old[1])):
                for handler in target.handlers:
                    if handler not in handlers:handler.close()
                target.handlers=handlers
            logging.lastResort.setFormatter(old[2])
            logging.lastResort.handleError=old[3]

    def test_nginx_packet_invalid_utf8_truncation_and_control_characters(self):
        packet=b'<179>nginx: connect() failed request: "GET /authorize/?code=SECRET_ONE HTTP/1.1"\xff\nforged line'
        result=event(packet)
        self.assertEqual(result['syslog_priority'],179);self.assertIn('connect() failed',result['message'])
        encoded=json.dumps(result);self.assertNotIn('SECRET_ONE',encoded);self.assertNotIn('\n',encoded)
        self.assertEqual(event(packet,socket.MSG_TRUNC)['event'],'oversized_error_packet')
        self.assertNotIn('SECRET_ONE',json.dumps(event(packet,socket.MSG_TRUNC)))

    def test_missing_activation_fails_without_opening_another_socket(self):
        with patch.dict(os.environ,{},clear=True),self.assertRaises(RuntimeError):activation_socket()

    def test_collector_failure_diagnostic_never_echoes_exception_values(self):
        from app.nginx_error_sanitizer import main
        output=io.StringIO()
        with patch('app.nginx_error_sanitizer.activation_socket',side_effect=RuntimeError('SECRET_ONE')),patch('sys.stderr',output):
            self.assertEqual(main(),1)
        self.assertNotIn('SECRET_ONE',output.getvalue())
        self.assertEqual(json.loads(output.getvalue())['error_type'],'RuntimeError')

    def test_actual_gunicorn_parser_failure_uses_sanitized_error_handler(self):
        from gunicorn.workers.base import Worker
        from gunicorn.http.errors import InvalidRequestLine
        from unittest.mock import MagicMock
        output=io.StringIO();handler=logging.StreamHandler(output)
        handler.setFormatter(RequestFormatterWrapper(logging.Formatter('%(levelname)s %(message)s')))
        logger=logging.Logger('isolated-parser-test');logger.addHandler(handler)
        worker=Worker.__new__(Worker);worker.log=logger
        worker.handle_error(None,MagicMock(),('192.0.2.1',1234),InvalidRequestLine('GET /authorize/?code=SECRET_ONE HTTP/1.x'))
        self.assertNotIn('SECRET_ONE',output.getvalue())
        self.assertIn('Invalid request',output.getvalue());self.assertIn('WARNING',output.getvalue())


@unittest.skipUnless(os.environ.get('QUESTLOG_TEST_NGINX_LOGGING')=='1','Explicit isolated local nginx integration gate')
class NginxIntegrationTests(unittest.TestCase):
    def test_socket_activated_receiver_restart_preserves_queued_sanitized_events(self):
        with tempfile.TemporaryDirectory(prefix='qlrecv_') as directory:
            incoming=socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM);incoming.bind(directory+'/events.sock')
            sender=socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM)
            code="import os,sys; os.dup2(int(sys.argv[1]),3); os.environ['LISTEN_PID']=str(os.getpid()); os.environ['LISTEN_FDS']='1'; from app.nginx_error_sanitizer import main; sys.exit(main())"
            def start():
                return subprocess.Popen([sys.executable,'-c',code,str(incoming.fileno())],cwd=ROOT,
                    pass_fds=(incoming.fileno(),),stdout=subprocess.PIPE,stderr=subprocess.PIPE)
            def line(process):
                if not select.select([process.stdout],[],[],3)[0]:self.fail('Receiver event timeout')
                return json.loads(process.stdout.readline())
            process=start()
            try:
                self.assertEqual(line(process)['event'],'sanitizer_ready')
                sender.sendto(b'<179>nginx: failed request GET /authorize/?code=SECRET_ONE',directory+'/events.sock')
                self.assertNotIn('SECRET_ONE',json.dumps(line(process)))
                process.terminate();_,err=process.communicate(timeout=3);self.assertNotIn(b'SECRET_',err)
                sender.sendto(b'<179>nginx: queued request GET /authorize/?state=SECRET_TWO',directory+'/events.sock')
                process=start();self.assertEqual(line(process)['event'],'sanitizer_ready')
                self.assertNotIn('SECRET_TWO',json.dumps(line(process)))
            finally:
                process.terminate();process.communicate(timeout=3);incoming.close();sender.close()

    def test_actual_nginx_upstream_error_is_sanitized_and_no_raw_duplicate(self):
        binary=shutil.which('nginx') or '/usr/sbin/nginx'
        with tempfile.TemporaryDirectory(prefix='qlerr_') as directory:
            root=Path(directory);sock=socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM)
            sock.bind(str(root/'errors.sock'));sock.settimeout(3)
            with socket.socket() as reservation:
                reservation.bind(('127.0.0.1',0));port=reservation.getsockname()[1]
            config=root/'nginx.conf'
            config.write_text(f'''pid {root}/nginx.pid;
daemon off;
master_process off;
error_log /dev/null error;
error_log syslog:server=unix:{root}/errors.sock,facility=local6,tag=questlog_nginx error;
events {{ worker_connections 32; }}
http {{ access_log off; server {{ listen 127.0.0.1:{port}; location / {{ proxy_pass http://127.0.0.1:1; }} }} }}
''')
            process=subprocess.Popen([binary,'-p',str(root)+'/', '-c',str(config),'-e',str(root/'bootstrap.log')],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
            try:
                for _ in range(100):
                    if process.poll() is not None:self.fail('Isolated nginx did not start')
                    try:client=socket.create_connection(('127.0.0.1',port),timeout=.2);break
                    except OSError:time.sleep(.02)
                else:self.fail('Isolated nginx listener unavailable')
                with client:
                    client.sendall(b'GET /authorize/?state=SECRET_ONE HTTP/1.1\r\nHost: example.invalid\r\nReferer: https://example.invalid/?private=SECRET_TWO\r\nConnection: close\r\n\r\n')
                    response=client.recv(4096)
                self.assertIn(b'502',response)
                packet=sock.recv(65536)
                self.assertIn(b'SECRET_ONE',packet)  # Reproduce original nginx source-to-sink.
                safe=json.dumps(event(packet));self.assertNotIn('SECRET_',safe);self.assertIn('connect() failed',safe)
                # Receiver outage must not block HTTP or create a raw file fallback.
                sock.close();(root/'errors.sock').unlink()
                with socket.create_connection(('127.0.0.1',port),timeout=1) as client:
                    client.sendall(b'GET /authorize/?state=SECRET_OUTAGE HTTP/1.1\r\nHost: example.invalid\r\nConnection: close\r\n\r\n')
                    self.assertIn(b'502',client.recv(4096))
            finally:
                process.terminate()
                try:out,err=process.communicate(timeout=5)
                except subprocess.TimeoutExpired:process.kill();out,err=process.communicate(timeout=5)
                sock.close()
            self.assertNotIn(b'SECRET_',out+err+(root/'bootstrap.log').read_bytes())
            self.assertFalse((root/'logs/error.log').exists())
