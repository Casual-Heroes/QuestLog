import json
from pathlib import Path

from django.template.loader import get_template
from django.test import SimpleTestCase

from scripts.build_route_contract import route_rows
from scripts.build_template_contract import (
    duplicate_template_names,
    template_names,
)


CONTRACT_ROOT = Path(__file__).with_name("refactor_contracts")


class RepositoryStructureContractTests(SimpleTestCase):
    def test_every_public_route_and_name_is_preserved(self):
        expected = json.loads(
            (CONTRACT_ROOT / "route_contract.json").read_text(encoding="utf-8")
        )
        self.assertEqual(route_rows(), expected)

    def test_every_template_loader_name_is_preserved_and_loadable(self):
        expected = json.loads(
            (CONTRACT_ROOT / "template_contract.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(template_names(), expected)
        self.assertEqual(duplicate_template_names(), {})
        for template_name in expected:
            with self.subTest(template=template_name):
                get_template(template_name)
