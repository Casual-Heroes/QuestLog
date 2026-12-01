import hashlib
import unittest
from .findings import model_summary,attach
from .state import canonical,Halt

class FindingsTests(unittest.TestCase):
    def test_long_valid_findings_do_not_fail_the_execution(self):
        full='Review finding. '*140
        summary,retained=model_summary(full)
        self.assertLessEqual(len(summary),1200);self.assertEqual(retained,full.strip())
        self.assertIn('Shortened',summary)
        receipt=attach({'schema':'fixture'},retained)
        self.assertEqual(receipt['findings']['text'],retained)
        self.assertFalse(receipt['findings']['truncated'])
        self.assertEqual(receipt['findings']['sha256'],hashlib.sha256(retained.encode()).hexdigest())

    def test_unicode_and_existing_receipt_overhead_stay_in_the_signed_limit(self):
        full='⚔'*10000
        receipt=attach({'existing':'x'*7000},full)
        self.assertLessEqual(len(canonical(receipt)),12000)
        self.assertTrue(receipt['findings']['truncated'])
        self.assertEqual(receipt['findings']['original_characters'],len(full))

    def test_missing_or_unbounded_model_data_remains_invalid(self):
        for value in (None,'  ','x'*65537):
            with self.assertRaises(Halt):model_summary(value)
