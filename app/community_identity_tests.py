from types import SimpleNamespace

from django.test import SimpleTestCase

from app.questlog_web.community_identity import (
    dedupe_community_rows,
    group_community_rows,
    logical_community_count,
)


def community(
    row_id,
    name,
    platform,
    *,
    owner_id=1,
    group_id=None,
    primary=False,
    members=0,
):
    return SimpleNamespace(
        id=row_id,
        name=name,
        platform=platform,
        owner_id=owner_id,
        community_group_id=group_id,
        is_primary=primary,
        network_status='approved',
        is_active=True,
        is_banned=False,
        allow_discovery=True,
        member_count=members,
    )


class CommunityIdentityTests(SimpleTestCase):
    def test_multi_platform_rows_count_as_one_community(self):
        rows = [
            community(1, 'Casual Heroes', 'discord', group_id=10, primary=True),
            community(2, 'Casual Heroes', 'fluxer', group_id=10),
            community(3, 'Casual Heroes', 'root', group_id=10),
            community(4, '13th Heavy Infantry Division', 'discord', group_id=20),
            community(5, '13th Heavy Infantry Division', 'fluxer', group_id=20),
        ]

        self.assertEqual(logical_community_count(rows), 2)
        self.assertEqual([len(group) for group in group_community_rows(rows)], [3, 2])

    def test_legacy_rows_fall_back_to_owner_and_normalized_name(self):
        rows = [
            community(1, 'Helldivers Central', 'discord', owner_id=7),
            community(2, '  HELLDIVERS--CENTRAL ', 'fluxer', owner_id=7),
            community(3, 'Helldivers Central', 'discord', owner_id=8),
        ]

        self.assertEqual(logical_community_count(rows), 2)

    def test_grouped_row_absorbs_matching_legacy_platform_row(self):
        rows = [
            community(1, 'Casual Heroes', 'discord', group_id=10),
            community(2, 'Casual Heroes', 'fluxer'),
        ]

        self.assertEqual(logical_community_count(rows), 1)

    def test_primary_row_is_selected_without_summing_audiences(self):
        rows = [
            community(1, 'Casual Heroes', 'discord', group_id=10, primary=True, members=57),
            community(2, 'Casual Heroes', 'fluxer', group_id=10, members=25),
        ]

        representative = dedupe_community_rows(rows)[0]

        self.assertEqual(representative.id, 1)
        self.assertEqual(representative.member_count, 57)
