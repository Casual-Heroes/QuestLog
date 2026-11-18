"""Offline activation probe regressions; no service or policy changes."""
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

spec=importlib.util.spec_from_file_location('activate_public_info',Path(__file__).with_name('activate_alfador_public_game_info.py'))
activation=importlib.util.module_from_spec(spec)
spec.loader.exec_module(activation)


class OriginTests(unittest.TestCase):
    def probe(self,body,status_only=False):
        connection=Mock()
        response=connection.getresponse.return_value
        response.status=200
        response.read.return_value=body
        with patch.object(activation.http.client,'HTTPSConnection',return_value=connection), \
                patch.object(activation.socket,'create_connection'), \
                patch.object(activation.ssl,'create_default_context'):
            result=activation.origin('/',status_only=status_only)
        return result,connection,response

    def test_homepage_status_does_not_download_large_body(self):
        result,connection,response=self.probe(b'x'*154910,status_only=True)
        self.assertEqual(result,(200,b''))
        response.read.assert_not_called()
        connection.close.assert_called_once()

    def test_api_body_stays_bounded(self):
        with self.assertRaisesRegex(RuntimeError,'response_bound'):
            self.probe(b'x'*131073)

    def test_api_document_is_returned(self):
        result,connection,response=self.probe(b'{}')
        self.assertEqual(result,(200,b'{}'))
        response.read.assert_called_once_with(131073)
        connection.close.assert_called_once()


if __name__=='__main__':unittest.main()
