import json
from pathlib import Path
from tempfile import TemporaryDirectory

from django.test import SimpleTestCase

from app.elden_ring_reforged.player_style_audit import build_player_style_audit


class ErrPlayerStyleAuditTests(SimpleTestCase):

    def test_map_npc_joins_to_chara_init_without_guessing_defenses(self):
        bosses = {
            'Test Boss (Test Arena)': {
                'name': 'Test Boss',
                'npc_param_id': 123,
                'stance': 999,
                'damage_negation': {'physical': 0, 'fire': 0},
                'status_resistance': {'bleed': {'base_threshold': 0}},
            }
        }
        map_payload = {
            'maps': {'m00': {'entries': {'characters': [{
                'character_id': 123, 'player_id': 456,
            }]}}},
        }
        chara_xml = (
            '<param><rows><row id="456" paramdexName="Test Character" '
            'soulLv="80" baseVit="40" baseWil="10" baseEnd="20" '
            'baseStr="30" baseDex="25" baseMag="9" baseFai="8" '
            'baseLuc="7" equip_Wep_Right="1" /></rows></param>'
        )
        with TemporaryDirectory() as directory:
            root = Path(directory)
            map_path = root / 'maps.json'
            chara_path = root / 'CharaInitParam.param.xml'
            map_path.write_text(json.dumps(map_payload), encoding='utf-8')
            chara_path.write_text(chara_xml, encoding='utf-8')

            result = build_player_style_audit(
                bosses, map_path, chara_path,
            )

        self.assertEqual(result['encounter_count'], 1)
        self.assertEqual(result['chara_init_resolved'], 1)
        candidate = result['encounters'][0]['candidates'][0]
        self.assertEqual(candidate['chara_init_id'], 456)
        self.assertEqual(candidate['stats']['vigor'], 40)
        self.assertNotIn('damage_negation', candidate)

    def test_partially_resolved_profile_remains_in_future_scans(self):
        bosses = {
            'Resolved Boss (Arena)': {
                'name': 'Resolved Boss',
                'npc_param_id': 123,
                'scope': 'player_style_source_profile',
                'stance': 999,
                'damage_negation': {'physical': 25},
                'status_resistance': {'bleed': {'base_threshold': 0}},
                'player_style_source': {'resolution': 'absorption_verified'},
            }
        }
        map_payload = {
            'maps': {'m00': {'entries': {'characters': [{
                'character_id': 123, 'player_id': 456,
            }]}}},
        }
        chara_xml = (
            '<param><rows><row id="456" paramdexName="Resolved Boss" '
            'soulLv="80" baseVit="40" baseWil="10" baseEnd="20" '
            'baseStr="30" baseDex="25" baseMag="9" baseFai="8" '
            'baseLuc="7" /></rows></param>'
        )
        with TemporaryDirectory() as directory:
            root = Path(directory)
            map_path = root / 'maps.json'
            chara_path = root / 'CharaInitParam.param.xml'
            map_path.write_text(json.dumps(map_payload), encoding='utf-8')
            chara_path.write_text(chara_xml, encoding='utf-8')
            result = build_player_style_audit(bosses, map_path, chara_path)

        self.assertEqual(result['encounter_count'], 1)
        self.assertEqual(
            result['encounters'][0]['profile_resolution'],
            'absorption_verified',
        )
