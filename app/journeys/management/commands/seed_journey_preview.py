import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from sqlalchemy import text

from app.db import get_db_session


class Command(BaseCommand):
    help = "Seed fabricated Journey UI data in an isolated environment."

    def handle(self, *args, **options):
        if not settings.IS_NON_PRODUCTION:
            raise CommandError("Journey preview data is forbidden in production.")

        now = int(time.time())
        with get_db_session() as db:
            user_id = db.execute(text(
                "SELECT id FROM web_users ORDER BY id LIMIT 1"
            )).scalar()
            if not user_id:
                raise CommandError("Create a staging account before seeding.")

            build_token = "testbuild0000001"
            build_id = db.execute(text("""
                SELECT id FROM sl_err_builds WHERE share_token=:token
            """), {"token": build_token}).scalar()
            if not build_id:
                result = db.execute(text("""
                    INSERT INTO sl_err_builds
                        (user_id, name, description, class_id, vigor, mind,
                         endurance, strength, dexterity, intelligence, faith,
                         arcane, total_level, playstyle_tag, is_public,
                         share_token, created_at, updated_at)
                    VALUES
                        (:user_id, :name, :description, 1, 44, 20, 30, 34,
                         14, 20, 21, 27, 131, 'status', 0, :token, :now, :now)
                """), {
                    "user_id": user_id,
                    "name": "Flamelost Radahn  -  Madness",
                    "description": "Fabricated TEST journey for design review.",
                    "token": build_token,
                    "now": now,
                })
                build_id = result.lastrowid

            run_token = "testjourneyerr001"
            run_id = db.execute(text("""
                SELECT id FROM sl_collection_sessions
                WHERE session_token=:token
            """), {"token": run_token}).scalar()
            if not run_id:
                result = db.execute(text("""
                    INSERT INTO sl_collection_sessions
                        (build_id, game, user_id, spoiler_mode, started_at,
                         session_token, build_name, death_count,
                         last_death_boss, total_survival_sec, longest_life_sec,
                         session_type, game_mode, listener_session_sec,
                         last_attempted_boss, last_attempted_boss_key,
                         listener_game_running, timing_mode, is_public,
                         session_death_count, lifetime_playtime_sec)
                    VALUES
                        (:build_id, 'elden_ring', :user_id, 'region', :started,
                         :token, :name, 11, 'Morgott, the Omen King', 24600,
                         2300, 'collection', 'err', 8040,
                         'Morgott, the Omen King', 'morgott-the-omen-king',
                         0, 'listener', 0, 4, 28440)
                """), {
                    "build_id": build_id,
                    "user_id": user_id,
                    "started": now - 604800,
                    "token": run_token,
                    "name": "Flamelost Radahn  -  Madness",
                })
                run_id = result.lastrowid

            if not db.execute(text("""
                SELECT 1 FROM sl_session_bosses
                WHERE session_id=:run_id LIMIT 1
            """), {"run_id": run_id}).scalar():
                bosses = [
                    ("flamelost-knight", "Flamelost Knight",
                     "Legacy Dungeon", "Boss", 1, now - 480000),
                    ("kindred-of-rot-duo", "Kindred of Rot (Duo)",
                     "Lake of Rot", "Boss", 1, now - 330000),
                    ("mimic-tear", "Mimic Tear",
                     "Nokron", "Boss", 1, now - 172800),
                    ("morgott-the-omen-king", "Morgott, the Omen King",
                     "Leyndell", "Legend", 0, None),
                ]
                for order, row in enumerate(bosses, 1):
                    key, name, region, tier, defeated, defeated_at = row
                    db.execute(text("""
                        INSERT INTO sl_session_bosses
                            (session_id, boss_key, boss_name, location, region,
                             tier, game, game_mode, is_defeated, defeated_at,
                             display_order)
                        VALUES
                            (:run_id, :key, :name, :region, :region, :tier,
                             'elden_ring', 'err', :defeated, :defeated_at,
                             :display_order)
                    """), {
                        "run_id": run_id,
                        "key": key,
                        "name": name,
                        "region": region,
                        "tier": tier,
                        "defeated": defeated,
                        "defeated_at": defeated_at,
                        "display_order": order,
                    })

            if not db.execute(text("""
                SELECT 1 FROM sl_death_events
                WHERE session_id=:run_id LIMIT 1
            """), {"run_id": run_id}).scalar():
                death_times = [
                    now - 7000, now - 6200, now - 5300, now - 3400,
                    now - 2500, now - 1600, now - 700,
                ]
                lives = [410, 525, 610, 730, 880, 1020, 1180]
                for died_at, life in zip(death_times, lives):
                    db.execute(text("""
                        INSERT INTO sl_death_events
                            (session_id, boss_name, area_name, died_at,
                             life_duration_sec, boss_key)
                        VALUES
                            (:run_id, 'Morgott, the Omen King', 'Leyndell',
                             :died_at, :life, 'morgott-the-omen-king')
                    """), {
                        "run_id": run_id,
                        "died_at": died_at,
                        "life": life,
                    })

            if not db.execute(text("""
                SELECT 1 FROM sl_collection_item_status
                WHERE session_id=:run_id LIMIT 1
            """), {"run_id": run_id}).scalar():
                for item_id in range(1, 86):
                    collected = item_id <= 58
                    db.execute(text("""
                        INSERT INTO sl_collection_item_status
                            (session_id, item_type, item_id, is_collected,
                             collected_at, collection_method, item_name)
                        VALUES
                            (:run_id, 'item', :item_id, :collected,
                             :collected_at, 'tracker', :name)
                    """), {
                        "run_id": run_id,
                        "item_id": item_id,
                        "collected": int(collected),
                        "collected_at": (
                            now - item_id * 1000 if collected else None
                        ),
                        "name": f"Preview item {item_id}",
                    })

            if not db.execute(text("""
                SELECT 1 FROM sl_run_play_sessions
                WHERE run_id=:run_id LIMIT 1
            """), {"run_id": run_id}).scalar():
                sessions = [
                    ("testplaysession01", now - 7600, now - 4300,
                     0, 3, 0, 3300, 0, 0, 480, 610),
                    ("testplaysession02", now - 3700, now - 300,
                     3, 7, 3300, 6700, 0, 0, 950, 1180),
                ]
                for row in sessions:
                    (
                        public_id, started, ended, dstart, dend, tstart, tend,
                        bstart, bend, survival, longest,
                    ) = row
                    db.execute(text("""
                        INSERT INTO sl_run_play_sessions
                            (public_id, run_id, user_id, game_mode, source,
                             status, started_at, ended_at, death_count_start,
                             death_count_end, tracked_seconds_start,
                             tracked_seconds_end, bosses_defeated_start,
                             bosses_defeated_end, session_survival_seconds,
                             session_longest_life_seconds, tracking_health,
                             created_at, updated_at)
                        VALUES
                            (:public_id, :run_id, :user_id, 'err', 'listener',
                             'completed', :started, :ended, :dstart, :dend,
                             :tstart, :tend, :bstart, :bend, :survival,
                             :longest, 'complete', :started, :ended)
                    """), {
                        "public_id": public_id,
                        "run_id": run_id,
                        "user_id": user_id,
                        "started": started,
                        "ended": ended,
                        "dstart": dstart,
                        "dend": dend,
                        "tstart": tstart,
                        "tend": tend,
                        "bstart": bstart,
                        "bend": bend,
                        "survival": survival,
                        "longest": longest,
                    })

            draft_token = "testdraft0000001"
            if not db.execute(text("""
                SELECT 1 FROM sl_err_builds WHERE share_token=:token
            """), {"token": draft_token}).scalar():
                db.execute(text("""
                    INSERT INTO sl_err_builds
                        (user_id, name, description, class_id, vigor, mind,
                         endurance, strength, dexterity, intelligence, faith,
                         arcane, total_level, playstyle_tag, is_public,
                         share_token, created_at, updated_at)
                    VALUES
                        (:user_id, 'Frenzied Apostle  -  Preview Draft',
                         'Fabricated TEST draft.', 1, 38, 24, 25, 16, 18, 12,
                         35, 30, 110, 'challenge', 1, :token, :created, :now)
                """), {
                    "user_id": user_id,
                    "token": draft_token,
                    "created": now - 172800,
                    "now": now,
                })

            completed_build_token = "testdone00000001"
            completed_build_id = db.execute(text("""
                SELECT id FROM sl_er_builds WHERE share_token=:token
            """), {"token": completed_build_token}).scalar()
            if not completed_build_id:
                result = db.execute(text("""
                    INSERT INTO sl_er_builds
                        (user_id, name, description, class_id, vigor, mind,
                         endurance, strength, dexterity, intelligence, faith,
                         arcane, total_level, playstyle_tag, is_public,
                         share_token, created_at, updated_at)
                    VALUES
                        (:user_id, 'Stormveil Vanguard  -  Completed Preview',
                         'Fabricated TEST completed build.', 1, 40, 15, 32,
                         45, 20, 10, 15, 9, 125, 'pve', 0, :token,
                         :created, :updated)
                """), {
                    "user_id": user_id,
                    "token": completed_build_token,
                    "created": now - 2592000,
                    "updated": now - 864000,
                })
                completed_build_id = result.lastrowid

            completed_run_token = "testjourneydone01"
            if not db.execute(text("""
                SELECT 1 FROM sl_collection_sessions
                WHERE session_token=:token
            """), {"token": completed_run_token}).scalar():
                completed = db.execute(text("""
                    INSERT INTO sl_collection_sessions
                        (build_id, game, user_id, spoiler_mode, started_at,
                         ended_at, session_token, build_name, death_count,
                         total_survival_sec, longest_life_sec, session_type,
                         game_mode, listener_session_sec, timing_mode,
                         is_public, lifetime_playtime_sec)
                    VALUES
                        (:build_id, 'elden_ring', :user_id, 'full', :started,
                         :ended, :token,
                         'Stormveil Vanguard  -  Completed Preview', 19, 38800,
                         4100, 'collection', 'vanilla', 43200, 'listener', 0,
                         43200)
                """), {
                    "build_id": completed_build_id,
                    "user_id": user_id,
                    "started": now - 2592000,
                    "ended": now - 864000,
                    "token": completed_run_token,
                })
                completed_run_id = completed.lastrowid
                for order, (key, name) in enumerate((
                    ("margit", "Margit, the Fell Omen"),
                    ("godrick", "Godrick the Grafted"),
                ), 1):
                    db.execute(text("""
                        INSERT INTO sl_session_bosses
                            (session_id, boss_key, boss_name, location, region,
                             tier, game, game_mode, is_defeated, defeated_at,
                             display_order)
                        VALUES
                            (:run_id, :key, :name, 'Stormveil Castle',
                             'Limgrave', 'Boss', 'elden_ring', 'vanilla', 1,
                             :defeated_at, :display_order)
                    """), {
                        "run_id": completed_run_id,
                        "key": key,
                        "name": name,
                        "defeated_at": now - 900000 + order * 1000,
                        "display_order": order,
                    })

            db.execute(text("""
                INSERT INTO sl_user_preferences
                    (user_id, featured_run_token, updated_at)
                VALUES (:user_id, :token, :now)
                ON DUPLICATE KEY UPDATE
                    featured_run_token=VALUES(featured_run_token),
                    updated_at=VALUES(updated_at)
            """), {
                "user_id": user_id,
                "token": run_token,
                "now": now,
            })

        self.stdout.write(self.style.SUCCESS(
            "Fabricated Journey preview is ready; no production data was used."
        ))
