import json,unittest
from .installation_result import parse
from .state import Halt

class PublicInstallationResultTests(unittest.TestCase):
    task={'id':'00000000-0000-4000-8000-000000000001','artifact_sha256':'a'*64}
    def test_fixed_installer_result_remains_plain_authenticated_evidence(self):
        value={'status':'installed_bytes_verified','restart_performed':False,'task_id':self.task['id'],'archive_sha256':'a'*64}
        self.assertEqual(parse(json.dumps(value),self.task),value)
    def test_logs_extra_fields_and_false_restarts_are_not_public_results(self):
        base={'status':'installed_bytes_verified','restart_performed':False}
        for update in [{'password':'synthetic fixture text'},{'stderr':'untrusted output'},{'restart_performed':True},
            {'task_id':'00000000-0000-4000-8000-000000000002'},{'archive_sha256':'b'*64},{'status':'queued'}]:
            with self.subTest(update=update),self.assertRaises(Halt):parse(json.dumps({**base,**update}),self.task)
