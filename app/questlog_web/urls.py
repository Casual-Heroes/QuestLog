# QuestLog Web URLs
# These routes are for casual-heroes.com/ql/

from django.urls import include, path
from django.shortcuts import redirect
from django.views.generic import RedirectView
from app.admin_operations import views_site_icon
from app.communities_social import views_gamer_hubs, views_group_access
from app.alfador_tracker.urls import urlpatterns as alfador_tracker_urlpatterns
from app.alfador_ai.urls import urlpatterns as alfador_ai_urlpatterns
from app.elden_ring_convergence.urls import urlpatterns as convergence_urlpatterns

from app.elden_ring.urls import database_urlpatterns as elden_ring_database_urlpatterns
from app.elden_ring.urls import landing_urlpatterns as elden_ring_landing_urlpatterns
from app.elden_ring_reforged.urls import (
    api_urlpatterns as err_api_urlpatterns,
    database_urlpatterns as err_database_urlpatterns,
    landing_urlpatterns as err_landing_urlpatterns,
)
from app.dragons_dogma_2.urls import (
    api_urlpatterns as dd2_api_urlpatterns,
    database_urlpatterns as dd2_database_urlpatterns,
    landing_urlpatterns as dd2_landing_urlpatterns,
)
from app.remnant_2.urls import (
    database_urlpatterns as r2_database_urlpatterns,
    hub_urlpatterns as r2_hub_urlpatterns,
)
from app.mortal_shell_2.urls import (
    api_urlpatterns as ms2_api_urlpatterns,
    database_urlpatterns as ms2_database_urlpatterns,
    landing_urlpatterns as ms2_landing_urlpatterns,
)
from app.no_rest_for_the_wicked.urls import (
    api_urlpatterns as nrftw_api_urlpatterns,
    database_detail_urlpatterns as nrftw_database_detail_urlpatterns,
    database_root_urlpatterns as nrftw_database_root_urlpatterns,
    landing_urlpatterns as nrftw_landing_urlpatterns,
)
from app.crimson_desert.urls import (
    api_urlpatterns as crimson_desert_api_urlpatterns,
    database_urlpatterns as crimson_desert_database_urlpatterns,
    landing_urlpatterns as crimson_desert_landing_urlpatterns,
)
from app.survival_hub.urls import landing_urlpatterns as survival_landing_urlpatterns
from app.game_servers.urls import (
    api_urlpatterns as game_servers_api_urlpatterns,
    hosted_urlpatterns as game_servers_hosted_urlpatterns,
)
from app.eso.urls import questlog_urlpatterns as eso_questlog_urlpatterns
from app.fluxer_guild.urls import dashboard_urlpatterns as fluxer_dashboard_urlpatterns

from app.lfg.api_v1_lfg import (
    api_v1_lfg_collection,
    api_v1_lfg_delivery_result,
    api_v1_lfg_detail,
    api_v1_lfg_join,
    api_v1_lfg_leave,
    api_v1_lfg_member,
    api_v1_lfg_transition,
)
from .api_v1_progression import api_v1_progression_events
from .wiki_search import api_wiki_search, wiki_search_results
from app.questlink.views import (
    api_questlink_account_device_revoke,
    api_questlink_account_devices_revoke_all,
    api_questlink_auth_exchange,
    api_questlink_device_revoke,
    api_questlink_devices,
    api_questlink_receipts,
    api_questlink_ticket_next,
)
from app.creator_os.views import (
    creator_os_dashboard, api_creator_os_dashboard,
    api_creator_os_stream_create, api_creator_os_marker_create,
    api_creator_os_project_create, api_creator_os_inbox_convert,
    api_creator_os_inbox_review, api_creator_os_session_review,
    api_creator_os_project_update, api_creator_os_project_delete,
    api_creator_os_stream_update, api_creator_os_stream_delete,
    api_creator_os_stream_segment_note,
    api_creator_os_stream_repeat,
    api_creator_os_marker_delete, api_creator_os_publication_create,
    api_creator_os_publication_delete, creator_os_export,
    api_creator_os_project_source,
    api_creator_os_workspace_save, api_creator_os_workspace_delete, api_creator_os_routine_toggle,
    api_creator_os_cycle_create, api_creator_os_cycle_checkin,
    api_creator_os_cycle_review, api_creator_os_cycle_update,
    api_creator_os_routine_create, api_creator_os_routine_delete,
    api_creator_os_capture_create, api_creator_os_capture_update, api_creator_os_capture_convert,
    api_creator_os_task_create, api_creator_os_task_complete,
    api_creator_os_project_audience_route,
    api_creator_os_weekly_review, api_creator_os_experiment_create,
    api_creator_os_experiment_update,
    api_creator_os_media_import, api_creator_os_media_delete, api_creator_os_twitch_sync,
    api_creator_os_youtube_sync,
    api_creator_os_calendar_feed_rotate, creator_os_calendar_feed,
    api_creator_os_clip_reel_settings, api_creator_os_clip_reel_rotate,
    api_creator_os_clip_reel_item, api_creator_os_clip_reel_bulk, creator_os_clip_reel,
    api_creator_os_clip_reel_next,
    api_v1_creator_os_marker_create, api_v1_creator_os_media_create,
)
from app.creator_os.recording_urls import urlpatterns as creator_recording_urlpatterns
from app.highlight_hunter.views import (
    api_highlight_cleanup_authorize, api_highlight_clip_create, api_highlight_clip_transition,
    api_highlight_delivery_queue, api_highlight_delivery_update,
    api_admin_highlight_remove, api_highlight_pin, api_highlight_remove,
    api_highlight_retention_audit,
    api_highlight_session_complete, api_highlight_session_start,
    api_highlight_service_state, api_public_creator_highlights, highlight_clip_page,
    highlight_review_queue,
)
from app.learning_os.views import (
    learning_os_dashboard, api_learning_os_dashboard,
    api_learning_os_workspace_save, api_learning_os_subject_create,
    api_learning_os_cycle_create, api_learning_os_cycle_checkin,
    api_learning_os_cycle_review, api_learning_os_cycle_update,
    api_learning_os_starter_subjects,
    api_learning_os_goal_create, api_learning_os_goal_update,
    api_learning_os_note_create, api_learning_os_session_create,
    api_learning_os_flashcard_create, api_learning_os_flashcard_review,
    api_learning_os_question_create, api_learning_os_test_attempt,
    api_learning_os_reflection_create, learning_os_export,
    api_learning_os_plan_create, api_learning_os_plan_update,
    api_learning_os_plan_repeat,
    api_learning_os_plan_complete, api_learning_os_plan_delete,
    api_learning_os_calendar_feed_rotate, learning_os_calendar_feed,
)
from app.labs.views import labs_home
from .views_warden import (
    api_creator_agent_ask,
    api_creator_agent_job,
    api_game_agent_boss_ask,
    api_game_agent_job,
    api_agent_token_issue,
    api_agent_token_refresh,
)
from app.admin_operations.views_operations import operations_center, platform_monitoring
from .views_route_studio import (
    api_route_research_job_create,
    api_route_source_create,
    route_studio,
)
from .views_access_governance import api_access_requests
from .views_webauthn_approvals import (
    api_access_request_proposal_prepare,
    api_passkey_registration_begin,
    api_passkey_registration_finish,
    api_passkey_management_begin,
    api_passkey_management_finish,
    api_proposal_approval_begin,
    api_proposal_approval_finish,
)


from .views_2fa import (
    totp_verify, totp_setup, api_2fa_enable, api_2fa_disable, api_2fa_backup_codes,
)

from .views_auth import (
    ql_login, ql_register, ql_admin_login,
    verify_email, resend_verification, check_email, logout,
    password_reset_request, password_reset_confirm,
    steam_link, steam_link_callback, steam_unlink,
    discord_link, discord_link_callback, discord_unlink,
    discord_sso, discord_sso_callback,
    discord_protection,
    fluxer_link, fluxer_link_callback, fluxer_unlink,
    fluxer_sso, fluxer_sso_callback,
    fluxer_dashboard_login, fluxer_dashboard_callback,
    discord_dashboard_login, discord_dashboard_callback,
    twitch_oauth_initiate, twitch_oauth_callback, twitch_disconnect,
    youtube_oauth_initiate, youtube_oauth_callback, youtube_disconnect,
    kick_oauth_initiate, kick_oauth_callback, kick_disconnect,
    api_check_invite, api_registration_interaction, api_onboarding_interaction,
)
from .views_pages import (
    home,
    discover, my_questlog,
    lfg_browse, lfg_calendar, lfg_create, lfg_my_groups, lfg_group_detail, lfg_group_detail_token,
    lfg_join, lfg_leave, lfg_edit, lfg_update_member, lfg_delete, lfg_kick, lfg_set_co_leader,
    network, network_leaderboard, api_leaderboard_top, game_hubs, games, creators, creator_profile, articles, gamers,
    communities, community_register, community_detail, community_detail_slug, community_guidelines,
    profile, profile_edit, creator_register, settings, getting_started, hero_shop, public_legacy,
    soulslike_hub,
    soulslike_tracker, api_tracker_download, api_sl_hub_stats,
    survival_enshrouded,
    soulslike_builder, soulslike_builds_browse, sl_my_builds, sl_checklist_landing,
    api_sl_classes, api_sl_stat_caps, api_sl_weapons, api_sl_spells,
    api_sl_talismans, api_sl_err_black_cradle_items, api_sl_aow, api_sl_armor, api_sl_builds,
    api_er_err_site_media, api_er_err_map,
    api_sl_builds_browse, api_sl_build_detail, api_sl_build_history,
    api_sl_build_history_delete,
    api_sl_build_intelligence,
    api_sl_public_build_history,
    api_sl_build_delete, api_sl_build_delete_desktop,
    api_sl_build_community, api_sl_build_vote, api_sl_build_comment,
    api_sl_build_comment_delete,
    api_sl_build_detail_desktop, api_sl_build_history_desktop,
    api_sl_ar_data, api_sl_weapon_ar_variants, api_sl_derived_curves,
    api_sl_spirit_ashes, api_sl_crystal_tears, api_sl_boss_registry,
    api_sl_err_aow_skills, api_sl_err_curios, api_sl_err_runeforging, api_sl_err_fortunes,
    api_sl_err_affinities, api_sl_err_crystal_tears, api_sl_err_consumables,
    api_sl_err_enkindling, api_sl_err_enkindling_eligible,
    api_sl_err_armor_passives,
    api_active_poll, api_poll_vote,
    giveaways_page, legacy_page, legacy_hall, legacy_nominate, api_legacy_nominate,
    api_internal_close_nominations,
    steamquest, api_steamquest_interaction, api_steamquest_library, api_steamquest_game_detail, api_steamquest_tag_filter,
    api_steamquest_sync_tags, api_steamquest_who_owns, api_steamquest_community_owns,
    fluxer_member_portal,
    fluxer_guild_member_profile,
    fluxer_guild_member_raffles,
    api_fluxer_member_raffles,
    api_fluxer_member_raffle_enter,
    fluxer_guild_member_rss,
    fluxer_guild_member_games,
    fluxer_guild_member_flairs,
    api_listener_generate_key, api_listener_runs,
    listener_auth_page, api_listener_auth_exchange,
    api_sl_desktop_profile, api_sl_builds_desktop,
    api_public_testimonials,
    api_calendar_game_nights,
    api_calendar_lfg_events,
    api_fluxer_guild_flair_buy,
    api_fluxer_guild_flair_equip,
    api_fluxer_guild_flair_unequip,
    fluxer_guild_member_lfg_browse,
    fluxer_guild_member_lfg_calendar,
    api_fluxer_member_lfg_groups,
    api_fluxer_member_lfg_join,
    api_fluxer_member_lfg_leave,
    api_fluxer_member_lfg_group_delete,
    api_fluxer_member_lfg_kick,
    api_fluxer_member_lfg_ban,
    page_whats_new,
    api_admin_announcements,
    api_admin_announcement_detail,
    api_announcements_latest,
    api_submit_feedback, api_my_feedback,
    api_admin_feedback,
    api_admin_feedback_detail,
    api_admin_feedback_settings,
    page_feedback,
    api_discover_steam_widgets,
    api_member_home_interaction,
    member_people_suggestions,
)
from app.communities_social.views_pages import (
    communities,
    community_detail,
    community_detail_slug,
    community_guidelines,
    community_register,
    community_settings,
    creator_profile,
    creator_register,
    creator_studio,
    creators,
    gamers,
    network,
    network_leaderboard,
    profile,
    profile_edit,
)
from .views_er_err_catalog import api_er_err_reference_catalog
from .views_internal import api_internal_bot_config, api_internal_broadcast_lfg, api_internal_guild_names, api_internal_bridge_relay, api_internal_bridge_pending, api_internal_bridge_message_map, api_internal_bridge_thread_map, api_internal_bridge_reaction, api_internal_bridge_pending_reactions, api_internal_bridge_delete, api_internal_bridge_pending_deletions, api_internal_bridge_edit, api_internal_bridge_pending_edits, api_internal_bridge_typing, api_internal_guild_roles, api_internal_guild_sync, api_internal_guild_remove, api_internal_guild_actions_pending, api_internal_guild_action_done, api_internal_quest_control_server
from .views_billing import hero_subscribe, hero_success, hero_return, api_hero_checkout, api_stripe_webhook, hero_portal
try:
    from .views_7dtd import (
        api_7dtd_event, api_7dtd_zone_enter, api_7dtd_artifact_unlock,
        synapse_profile, api_synapse_equip_artifact,
        api_synapse_unequip_artifact,
    )
except ModuleNotFoundError as exc:
    if exc.name != f"{__package__}.views_7dtd":
        raise
    _private_synapse_patterns = []
else:
    _private_synapse_patterns = [
        path('api/7dtd/event/', api_7dtd_event, name='questlog_web_api_7dtd_event'),
        path('api/7dtd/zone_enter/', api_7dtd_zone_enter, name='questlog_web_api_7dtd_zone_enter'),
        path('api/synapse/artifact-unlock/', api_7dtd_artifact_unlock, name='questlog_web_api_7dtd_artifact_unlock'),
        path('synapse/', synapse_profile, name='questlog_web_synapse_profile'),
        path('api/synapse/equip/', api_synapse_equip_artifact, name='questlog_web_api_synapse_equip'),
        path('api/synapse/unequip/', api_synapse_unequip_artifact, name='questlog_web_api_synapse_unequip'),
    ]
from app.fluxer_guild.views import (
    unified_dashboard,
    fluxer_dashboard, fluxer_guild_dashboard, api_fluxer_guild_settings,
    api_bot_dashboard_configs, api_bot_dashboard_config_detail,
    fluxer_guild_xp, fluxer_guild_welcome, fluxer_guild_moderation,
    fluxer_guild_lfg, fluxer_guild_settings_page, fluxer_guild_bridge,
    fluxer_guild_spotlight,
    fluxer_guild_verification, fluxer_guild_reaction_roles, fluxer_guild_trackers,
    fluxer_guild_live_alerts,
    fluxer_guild_audit, api_fluxer_audit_logs, fluxer_guild_roles, fluxer_guild_messages,
    fluxer_guild_templates_page, fluxer_guild_discovery, fluxer_guild_raffles,
    fluxer_guild_flair,
    fluxer_guild_lfg_attendance, fluxer_guild_lfg_calendar,
    fluxer_guild_soon,
    # Fluxer guild API endpoints
    api_fluxer_reaction_roles, api_fluxer_reaction_role_detail,
    api_fluxer_guild_raffles, api_fluxer_guild_raffle_pick, api_fluxer_guild_raffle_detail,
    api_fluxer_guild_bridges, api_fluxer_guild_bridge_detail,
    api_fluxer_guild_channels, api_fluxer_guild_roles, api_fluxer_guild_request_sync,
    api_fluxer_guild_trackers, api_fluxer_guild_tracker_detail,
    api_fluxer_discovery_rss, api_fluxer_discovery_rss_detail,
    api_fluxer_discovery_rss_force_send, api_fluxer_discovery_rss_preview,
    api_fluxer_guild_roles_list, api_fluxer_guild_roles_actions,
    api_fluxer_guild_role_action, api_fluxer_guild_role_create,
    api_fluxer_guild_role_bulk_create, api_fluxer_guild_role_import,
    api_fluxer_guild_templates_list,
    api_fluxer_guild_template_create, api_fluxer_guild_template_detail,
    api_fluxer_guild_template_apply,
    api_fluxer_guild_members,
    # New real API endpoints
    api_fluxer_guild_lfg_games, api_fluxer_guild_lfg_game_detail,
    api_fluxer_igdb_search,
    api_fluxer_guild_lfg_config, api_fluxer_guild_lfg_stats, api_fluxer_guild_network_lfg,
    api_fluxer_guild_lfg_blacklist, api_fluxer_guild_lfg_blacklist_action,
    api_fluxer_guild_warnings, api_fluxer_guild_warning_pardon,
    api_fluxer_guild_welcome_config, api_fluxer_guild_welcome_test,
    api_fluxer_guild_flairs, api_fluxer_guild_flair_create, api_fluxer_guild_flair_detail,
    # Level roles
    api_fluxer_guild_level_roles, api_fluxer_guild_level_role_detail, api_fluxer_guild_level_roles_bulk,
    api_fluxer_guild_member_xp,
    api_fluxer_guild_levelup_config,
    api_fluxer_guild_xp_boosts, api_fluxer_guild_xp_boost_detail,
    api_fluxer_guild_live_info,
    # Attendance
    api_fluxer_guild_lfg_attendance, api_fluxer_guild_attendance_export,
    # Dashboard browse + group management APIs
    fluxer_guild_lfg_browse_admin, fluxer_guild_found_games, fluxer_guild_rss_articles,
    fluxer_guild_leaderboards, fluxer_guild_member_profile_page, fluxer_guild_featured_creators,
    api_fluxer_guild_lfg_groups, api_fluxer_guild_lfg_group_detail, api_fluxer_guild_lfg_group_kick,
    api_fluxer_guild_lfg_member_update,
    # Live Alerts - streamer subscriptions (Fluxer)
    api_fluxer_guild_streamer_subs, api_fluxer_guild_streamer_sub_detail,
    # Live Alerts - Discord
    discord_guild_live_alerts,
    api_discord_guild_streamer_subs, api_discord_guild_streamer_sub_detail,
    # Game discovery (IGDB-based)
    api_fluxer_guild_game_search_configs, api_fluxer_guild_game_search_config_detail,
    api_fluxer_guild_found_games, api_fluxer_guild_igdb_keywords,
    api_fluxer_guild_game_discovery_settings,
    api_fluxer_guild_force_check_games,
    api_fluxer_messages_send_embed,
)
from .views_stream_panel import api_stream_panel_data, stream_panel_setup
from app.stream_arena.views_api import (
    api_stream_arena_command,
    api_stream_arena_events,
    api_stream_arena_session,
    api_stream_arena_scene_mode,
    api_stream_arena_twitch_eventsub,
)
from app.stream_arena.views_site import (
    api_stream_arena_control,
    api_stream_arena_feedback,
    api_stream_arena_loadout,
    api_stream_arena_play_action,
    api_stream_arena_questlink,
    api_stream_arena_purchase,
    api_stream_arena_redeem,
    stream_arena_control,
    stream_arena_loadout,
    stream_arena_play,
    stream_arena_play_legacy,
    stream_arena_scene_bridge,
)
from app.admin_operations.views_admin import (
    admin_verify_pin, admin_panel,
    api_admin_stats, api_admin_member_activity, api_admin_hub_access,
    api_admin_lfg_games, api_admin_lfg_game_detail,
    api_admin_communities, api_admin_community_action,
    api_admin_creators, api_admin_creator_action,
    api_admin_rotate_cotw, api_admin_rotate_cotm,
    api_admin_steam_searches, api_admin_steam_search_detail, api_admin_run_steam_search,
    api_admin_found_games, api_admin_found_game_action,
    api_admin_raffles, api_admin_raffle_detail, api_admin_raffle_pick_winners,
    api_admin_rss_feeds, api_admin_rss_feed_detail, api_admin_validate_rss,
    api_admin_rss_feed_fetch_now,
    api_admin_users, api_admin_user_action, api_admin_tracker_stats,
    api_admin_audit_log,
    api_admin_activity_reversal,
    api_admin_posts, api_admin_post_action, api_admin_comment_action,
    admin_games_tracker, api_admin_site_activity_games, api_admin_site_activity_roles, api_admin_site_activity_fluxer_roles,
    admin_quest_control,
    api_admin_maintenance, api_admin_maintenance_status,
    api_admin_toggle_logins, api_admin_logins_status,
    api_admin_flairs, api_admin_flair_detail,
    api_admin_rank_titles, api_admin_rank_title_detail,
    api_admin_xp_leaderboard,
    api_admin_server_polls, api_admin_server_poll_detail,
    api_admin_server_poll_option, api_admin_server_poll_option_detail,
    api_admin_server_poll_declare_winner,
    api_admin_steam_game_search,
    api_admin_giveaways, api_admin_giveaway_detail,
    api_admin_giveaway_launch, api_admin_giveaway_close, api_admin_giveaway_pick_winner,
    api_admin_fluxer_webhooks, api_admin_fluxer_webhook_detail, api_admin_fluxer_webhook_test,
    api_admin_fluxer_guilds, api_admin_signup_log_config,
    api_admin_staff_board, api_admin_staff_board_assets,
    api_admin_staff_board_publish,
    api_admin_broadcast_users, api_admin_broadcast_user_detail,
    api_admin_fluxer_subscribers, api_admin_fluxer_subscriber_detail,
    api_admin_fluxer_guild_detail, api_admin_fluxer_guild_channels, api_admin_fluxer_guild_roles,
    api_admin_discord_guild_channels,
    api_admin_invite_codes, api_admin_invite_code_detail, api_admin_invite_codes_bulk_revoke,
    api_admin_hero_subscribers,
    api_admin_bot_network,
    api_admin_bridge_configs, api_admin_bridge_config_detail,
    api_admin_emoji, api_admin_emoji_detail,
    api_admin_testimonials, api_admin_testimonial_detail,
    api_admin_bot_stats,
    api_quest_control_discord_lookup,
    api_quest_control_schedule,
    api_quest_control_channels,
    api_quest_control_backup_timing,
    api_quest_control_backup_messages,
    api_quest_control_backup_run_now,
    api_quest_control_toggles,
    api_quest_control_server_settings,
    api_quest_control_server_status,
    api_quest_control_server_action,
    api_quest_control_god_action,
    api_quest_control_send_embed,
    api_quest_control_claim,
    api_quest_control_link_guild,
    api_user_lookup,
)
from app.admin_operations.views_quest_control_mods import (
    api_quest_control_mod_action,
    api_quest_control_mod_artifact,
    api_quest_control_mod_catalog,
)
from app.admin_operations.views_quest_control_bloodyboss import (
    api_quest_control_bepinex_log,
    api_quest_control_bloodyboss,
    api_quest_control_bloodyboss_action,
)
from app.discovery_library.views_discovery import (
    api_lfg_list, api_lfg_detail, api_lfg_status, api_lfg_repost_feed,
    api_communities, api_community_detail, api_community_wall, api_community_post_action,
    api_lfg_group_wall, api_lfg_group_post_action,
    api_community_members_list, api_community_membership,
    api_creators, api_games, api_articles,
    api_igdb_search, api_steam_game_search, api_steam_app_details, api_gamers,
    api_lfg_broadcast_network,
    api_lfg_community_guilds,
    api_lfg_fluxer_edit, api_lfg_fluxer_close, api_lfg_fluxer_mark_full,
    api_mention_search,
    api_lfg_fluxer_guild_close,
    api_lfg_fluxer_guild_edit, api_lfg_fluxer_guild_update_member,
    api_lfg_fluxer_guild_reopen, api_lfg_fluxer_guild_my_closed,
    api_lfg_fluxer_guild_join, api_lfg_fluxer_guild_leave,
    api_community_leave_network, api_community_rejoin_network, api_community_set_primary,
    api_top_posts, api_post_game_tags,
    api_user_discord_guilds, api_user_fluxer_guilds,
    api_community_events, api_community_event_rsvp, api_community_integrations,
    api_community_lfg_delivery_status, api_community_lfg_schemas, api_lfg_resolved_schema,
    api_community_connections, api_community_network_feed, api_community_search,
    api_calendar_event_detail,
)
from app.communities_social.views_discovery import (
    api_communities,
    api_community_connections,
    api_community_detail,
    api_community_event_rsvp,
    api_community_events,
    api_community_integrations,
    api_community_leave_network,
    api_community_lfg_delivery_status,
    api_community_lfg_schemas,
    api_community_members_list,
    api_community_membership,
    api_community_network_feed,
    api_community_post_action,
    api_community_rejoin_network,
    api_community_search,
    api_community_set_primary,
    api_community_wall,
    api_creators,
    api_gamers,
)
from .views_indie_heroes import (
    indie_heroes, indie_game_detail,
    api_indie_games, api_indie_game_detail,
    api_indie_wall, api_indie_wall_action,
    api_indie_game_dev_edit,
    api_indie_game_admin, api_indie_game_admin_update,
    api_indie_submit, api_indie_resubmit,
    api_indie_admin_review, api_indie_admin_submissions,
    api_indie_claim, api_indie_claim_review,
    api_indie_dev_register, api_indie_game_delete,
    api_indie_suggest, api_indie_suggestions_list, api_indie_suggestion_action,
)
from .views_spotlight import (
    api_spotlight, api_spotlight_set, api_spotlight_remove,
    api_spotlight_pool_list, api_spotlight_remove_by_id, api_spotlight_reroll,
)
from .views_uploads import (
    api_upload_image, api_upload_avatar, api_upload_banner,
    api_upload_community_icon, api_upload_community_banner,
    api_gif_search, api_gif_trending,
    api_custom_emoji_list,
)
from app.communities_social.views_social import (
    api_block, api_block_list,
    api_follow, api_followers, api_following, api_follow_status,
    api_posts, _get_feed_posts, api_post_detail, api_post_pin, api_user_posts, api_global_posts,
    api_feed_preferences,
    api_recent_activity, _get_recent_activity,
    api_post_like, api_post_share,
    api_post_edit, api_post_edit_history,
    api_comments, _get_comments, api_comment_detail, api_comment_like,
    api_notifications, api_notification_count, api_notifications_mark_read, api_notification_mark_read,
    api_notifications_clear_all,
    api_giveaways, api_giveaway_enter,
    post_detail_page,
)
from app.communities_social.views_profile import (
    api_profile_update, api_validate_embed,
    public_profile, public_profile_followers, public_profile_following, social_feed,
    api_privacy_data_summary, api_privacy_export, api_privacy_delete,
    api_pull_avatar, api_save_steam_prefs, api_save_user_prefs, api_invite_link,
    api_me_now_playing, api_user_now_playing,
    api_flairs, api_flair_buy, api_flair_equip,
)
from .views_soulslike import (
    api_sl_session_create, api_sl_collect, api_sl_uncollect, api_sl_remove_item,
    api_sl_death, api_sl_session_status, api_sl_session_end, api_sl_session_reopen, api_sl_reset_deaths, api_sl_heartbeat,
    api_sl_stop_session, api_sl_pause_session, api_sl_resume_session,
    api_sl_set_deaths, api_sl_set_session_deaths, api_sl_test_hollow,
    api_sl_boss_mark, api_sl_boss_unmark, api_sl_boss_clear_deaths,
    api_sl_seed_bosses, api_sl_set_focus,
    api_sl_manual_start, sl_run_manifest, soulslike_service_worker,
    api_sl_desktop_session_create,
    api_sl_encounter_overlay_theme,
    api_sl_stream,
    api_sl_subtract_death, api_sl_active_runs, api_sl_feature_run,
    api_sl_delete_run, api_sl_rename_run, api_sl_journey_state,
    api_sl_journey_plan, api_sl_journey_link_build,
    api_sl_tournaments, api_sl_tournament_detail,
    api_sl_tournament_join,
    api_sl_tournament_finalize, api_sl_admin_tournaments,
    api_sl_hc_complete, api_sl_submit_to_leaderboard, api_sl_publish_run,
    sl_runs, sl_run_detail, sl_journey_planner, sl_run_comparison, sl_manage_overlay_access,
    sl_play_session_comparison,
    sl_boss_wall_intelligence,
    sl_intelligence,
    sl_community_runs, sl_leaderboards, api_sl_leaderboards,
    api_sl_run_comparison, api_sl_run_trends,
    api_sl_play_sessions, api_sl_play_session_comparison,
    api_sl_play_session_delete, api_sl_boss_walls,
    sl_overlay_collection, sl_overlay_deaths,
    sl_overlay_mortality, sl_overlay_hollow, sl_overlay_combined,
)
from .views_soulslike_data import (
    api_sl_data_download, api_sl_data_handoff, api_sl_data_manifest,
    api_sl_data_reference_client,
)
from .soulslike_database_release import (
    soulslike_database,
    soulslike_weapon_detail,
    soulslike_boss_detail,
    api_sl_affinities,
    api_sl_weapon_rankings,
    api_sl_boss_matchup,
    api_sl_boss_registry,
    api_sl_database_weapon_to_journey,
    api_sl_err_fortunes,
)
from .views_soulslike_guides import (
    sl_guides, sl_guide_detail, sl_guide_editor,
    api_sl_guide_create, api_sl_guide_edit, api_sl_guide_delete,
    api_sl_guide_like, api_sl_guide_comment, api_sl_guide_comment_delete,
)
from .views_blog import (
    api_blog_recent,
    blog_list, blog_detail, blog_editor,
    api_blog_create, api_blog_edit, api_blog_delete,
    api_blog_comments, api_blog_comment_delete, api_blog_comment_like,
    api_blog_preview, api_article_react,
)
from app.discovery_library.views_game_library import (
    game_library_page,
    api_user_library, api_library_add, api_library_update, api_library_remove,
    api_play_together, api_game_community_stats, api_find_players,
    api_nudge_opportunities, api_library_game_owners, api_library_game_communities,
    api_library_favorites, api_library_toggle_favorite,
    api_library_sync_steam, api_cover_fallback, api_igdb_artwork,
    api_steam_sync_achievements, api_steam_achievements_list,
    api_steam_showcase_get, api_steam_showcase_save,
)
from django.views.decorators.csrf import csrf_exempt as _csrf_exempt
from app.communities_social.views_dm import (
    api_dm_setup_keys, api_dm_get_encrypted_key, api_dm_get_pubkey,
    api_dm_send, api_dm_inbox, api_dm_messages, api_dm_unread_count,
    api_dm_poll, api_dm_delete_message, api_dm_suggestions,
    messages_inbox, messages_thread, messages_new,
    play_together_request_new, play_together_request_detail,
)

from app.lfg.views_admin import (
    api_admin_lfg_game_detail,
    api_admin_lfg_games,
)
from app.lfg.views_api import (
    api_community_lfg_delivery_status,
    api_community_lfg_schemas,
    api_lfg_broadcast_network,
    api_lfg_community_guilds,
    api_lfg_detail,
    api_lfg_fluxer_close,
    api_lfg_fluxer_edit,
    api_lfg_fluxer_guild_close,
    api_lfg_fluxer_guild_edit,
    api_lfg_fluxer_guild_join,
    api_lfg_fluxer_guild_leave,
    api_lfg_fluxer_guild_my_closed,
    api_lfg_fluxer_guild_reopen,
    api_lfg_fluxer_guild_update_member,
    api_lfg_fluxer_mark_full,
    api_lfg_group_post_action,
    api_lfg_group_wall,
    api_lfg_list,
    api_lfg_repost_feed,
    api_lfg_resolved_schema,
    api_lfg_status,
)
from app.lfg.views_internal import api_internal_broadcast_lfg
from app.lfg.views_pages import (
    api_calendar_lfg_events,
    lfg_browse,
    lfg_calendar,
    lfg_create,
    lfg_delete,
    lfg_edit,
    lfg_group_detail,
    lfg_group_detail_token,
    lfg_join,
    lfg_kick,
    lfg_leave,
    lfg_my_groups,
    lfg_set_co_leader,
    lfg_update_member,
)


from app.elden_ring_vins import views as vins_views
from app.elden_ring_vins import planner as vins_planner
from app.elden_ring_vins.catalog import catalog_api as vins_catalog_api

urlpatterns = alfador_ai_urlpatterns + alfador_tracker_urlpatterns + [
    path('api/soulslike/vins/build-analysis/', vins_planner.build_analysis, name='questlog_web_erv_public_build_analysis'),
    path('api/soulslike/vins/catalog/<slug:category>/', vins_catalog_api, name='questlog_web_erv_catalog_api'),
    path('soulslike/elden-ring-vins/builder/', vins_planner.builder, name='questlog_web_erv_builder'),
    path('soulslike/elden-ring-vins/', vins_views.hub, name='questlog_web_soulslike_erv'),
    path('soulslike/database/elden-ring-vins/', vins_views.hub, name='questlog_web_database_erv'),
    path('soulslike/database/elden-ring-vins/<slug:category>/', vins_views.hub, name='questlog_web_erv_category'),
    path('soulslike/database/elden-ring-vins/<slug:category>/<slug:route_id>/', vins_views.hub, name='questlog_web_erv_record'),
    path('api/soulslike/vins/icons/<int:icon_id>/', vins_views.icon, name='questlog_web_erv_icon'),
    path('admin/platform-monitoring/', platform_monitoring, name='questlog_web_platform_monitoring'),
    path('admin/operations/', operations_center, name='questlog_web_operations_center'),
    path('admin/route-studio/', route_studio, name='questlog_web_route_studio'),
    path('api/admin/route-studio/sources/', api_route_source_create, name='questlog_web_api_route_source_create'),
    path('api/admin/route-studio/research-jobs/', api_route_research_job_create, name='questlog_web_api_route_research_job_create'),
    path('api/access-requests/', api_access_requests, name='questlog_web_api_access_requests'),
    path('api/admin/operations/access-requests/proposal/', api_access_request_proposal_prepare, name='questlog_web_api_access_request_proposal'),
    path('api/admin/operations/passkeys/registration/begin/', api_passkey_registration_begin, name='questlog_web_api_passkey_registration_begin'),
    path('api/admin/operations/passkeys/registration/finish/', api_passkey_registration_finish, name='questlog_web_api_passkey_registration_finish'),
    path('api/admin/operations/passkeys/management/begin/', api_passkey_management_begin, name='questlog_web_api_passkey_management_begin'),
    path('api/admin/operations/passkeys/management/finish/', api_passkey_management_finish, name='questlog_web_api_passkey_management_finish'),
    path('api/admin/operations/proposals/approval/begin/', api_proposal_approval_begin, name='questlog_web_api_proposal_approval_begin'),
    path('api/admin/operations/proposals/approval/finish/', api_proposal_approval_finish, name='questlog_web_api_proposal_approval_finish'),
    # Private CreatorOS workspace. Each page/API enforces the server-side
    # production admin gate; /creatoros/ is the canonical route.
    *creator_recording_urlpatterns,
    path('creatoros/', creator_os_dashboard, name='questlog_web_creator_os'),
    path('api/creatoros/dashboard/', api_creator_os_dashboard, name='questlog_web_api_creator_os_dashboard'),
    path('api/creatoros/agent/ask/', api_creator_agent_ask, name='questlog_web_api_creator_agent_ask'),
    path('api/creatoros/agent/jobs/<str:job_id>/', api_creator_agent_job, name='questlog_web_api_creator_agent_job'),
    path('api/agents/game/boss-matchup/ask/', api_game_agent_boss_ask, name='questlog_web_api_game_agent_boss_ask'),
    path('api/agents/game/jobs/<str:job_id>/', api_game_agent_job, name='questlog_web_api_game_agent_job'),
    path('api/agents/token/', api_agent_token_issue, name='questlog_web_api_agent_token_issue'),
    path('api/agents/token/refresh/', api_agent_token_refresh, name='questlog_web_api_agent_token_refresh'),
    path('api/creatoros/streams/', api_creator_os_stream_create, name='questlog_web_api_creator_os_stream_create'),
    path('api/creatoros/markers/', api_creator_os_marker_create, name='questlog_web_api_creator_os_marker_create'),
    path('api/creatoros/projects/', api_creator_os_project_create, name='questlog_web_api_creator_os_project_create'),
    path('api/creatoros/inbox/<int:marker_id>/convert/', api_creator_os_inbox_convert, name='questlog_web_api_creator_os_inbox_convert'),
    path('api/creatoros/inbox/<int:marker_id>/review/', api_creator_os_inbox_review, name='questlog_web_api_creator_os_inbox_review'),
    path('api/creatoros/sessions/<int:session_id>/review/', api_creator_os_session_review, name='questlog_web_api_creator_os_session_review'),
    path('api/creatoros/projects/<int:project_id>/update/', api_creator_os_project_update, name='questlog_web_api_creator_os_project_update'),
    path('api/creatoros/projects/<int:project_id>/delete/', api_creator_os_project_delete, name='questlog_web_api_creator_os_project_delete'),
    path('api/creatoros/streams/<int:stream_id>/update/', api_creator_os_stream_update, name='questlog_web_api_creator_os_stream_update'),
    path('api/creatoros/streams/<int:stream_id>/segments/notes/', api_creator_os_stream_segment_note, name='questlog_web_api_creator_os_stream_segment_note'),
    path('api/creatoros/streams/<int:stream_id>/repeat/', api_creator_os_stream_repeat, name='questlog_web_api_creator_os_stream_repeat'),
    path('api/creatoros/streams/<int:stream_id>/delete/', api_creator_os_stream_delete, name='questlog_web_api_creator_os_stream_delete'),
    path('api/creatoros/markers/<int:marker_id>/delete/', api_creator_os_marker_delete, name='questlog_web_api_creator_os_marker_delete'),
    path('api/creatoros/projects/<int:project_id>/publications/', api_creator_os_publication_create, name='questlog_web_api_creator_os_publication_create'),
    path('api/creatoros/publications/<int:publication_id>/delete/', api_creator_os_publication_delete, name='questlog_web_api_creator_os_publication_delete'),
    path('api/creatoros/projects/<int:project_id>/sources/', api_creator_os_project_source, name='questlog_web_api_creator_os_project_source'),
    path('api/creatoros/workspace/', api_creator_os_workspace_save, name='questlog_web_api_creator_os_workspace_save'),
    path('api/creatoros/cycles/', api_creator_os_cycle_create, name='questlog_web_api_creator_os_cycle_create'),
    path('api/creatoros/cycles/<int:cycle_id>/check-in/', api_creator_os_cycle_checkin, name='questlog_web_api_creator_os_cycle_checkin'),
    path('api/creatoros/cycles/<int:cycle_id>/review/', api_creator_os_cycle_review, name='questlog_web_api_creator_os_cycle_review'),
    path('api/creatoros/cycles/<int:cycle_id>/update/', api_creator_os_cycle_update, name='questlog_web_api_creator_os_cycle_update'),
    path('api/creatoros/workspace/delete/', api_creator_os_workspace_delete, name='questlog_web_api_creator_os_workspace_delete'),
    path('api/creatoros/routines/<int:routine_id>/toggle/', api_creator_os_routine_toggle, name='questlog_web_api_creator_os_routine_toggle'),
    path('api/creatoros/routines/', api_creator_os_routine_create, name='questlog_web_api_creator_os_routine_create'),
    path('api/creatoros/routines/<int:routine_id>/delete/', api_creator_os_routine_delete, name='questlog_web_api_creator_os_routine_delete'),
    path('api/creatoros/captures/', api_creator_os_capture_create, name='questlog_web_api_creator_os_capture_create'),
    path('api/creatoros/captures/<int:capture_id>/update/', api_creator_os_capture_update, name='questlog_web_api_creator_os_capture_update'),
    path('api/creatoros/captures/<int:capture_id>/convert/', api_creator_os_capture_convert, name='questlog_web_api_creator_os_capture_convert'),
    path('api/creatoros/projects/<int:project_id>/tasks/', api_creator_os_task_create, name='questlog_web_api_creator_os_task_create'),
    path('api/creatoros/tasks/<int:task_id>/complete/', api_creator_os_task_complete, name='questlog_web_api_creator_os_task_complete'),
    path('api/creatoros/projects/<int:project_id>/audience-route/', api_creator_os_project_audience_route, name='questlog_web_api_creator_os_project_audience_route'),
    path('api/creatoros/weekly-review/', api_creator_os_weekly_review, name='questlog_web_api_creator_os_weekly_review'),
    path('api/creatoros/experiments/', api_creator_os_experiment_create, name='questlog_web_api_creator_os_experiment_create'),
    path('api/creatoros/experiments/<int:experiment_id>/update/', api_creator_os_experiment_update, name='questlog_web_api_creator_os_experiment_update'),
    path('api/creatoros/media/', api_creator_os_media_import, name='questlog_web_api_creator_os_media_import'),
    path('api/creatoros/media/<int:media_id>/delete/', api_creator_os_media_delete, name='questlog_web_api_creator_os_media_delete'),
    path('api/creatoros/media/twitch/sync/', api_creator_os_twitch_sync, name='questlog_web_api_creator_os_twitch_sync'),
    path('api/creatoros/media/youtube/sync/', api_creator_os_youtube_sync, name='questlog_web_api_creator_os_youtube_sync'),
    path('creatoros/export/', creator_os_export, name='questlog_web_creator_os_export'),
    path('api/creatoros/calendar-feed/rotate/', api_creator_os_calendar_feed_rotate, name='questlog_web_api_creator_os_calendar_feed_rotate'),
    path('creatoros/calendar/<str:token>.ics', creator_os_calendar_feed, name='questlog_web_creator_os_calendar_feed'),
    path('api/creatoros/clip-reel/settings/', api_creator_os_clip_reel_settings, name='questlog_web_api_creator_os_clip_reel_settings'),
    path('api/creatoros/clip-reel/rotate/', api_creator_os_clip_reel_rotate, name='questlog_web_api_creator_os_clip_reel_rotate'),
    path('api/creatoros/clip-reel/items/<int:media_id>/', api_creator_os_clip_reel_item, name='questlog_web_api_creator_os_clip_reel_item'),
    path('api/creatoros/clip-reel/items/', api_creator_os_clip_reel_bulk, name='questlog_web_api_creator_os_clip_reel_bulk'),
    path('creatoros/clip-reel/<str:token>/', creator_os_clip_reel, name='questlog_web_creator_os_clip_reel'),
    path('api/creatoros/clip-reel/<str:token>/next/', api_creator_os_clip_reel_next, name='questlog_web_api_creator_os_clip_reel_next'),
    path('api/v1/creatoros/markers/', api_v1_creator_os_marker_create, name='questlog_web_api_v1_creator_os_marker_create'),
    path('api/v1/creatoros/media/', api_v1_creator_os_media_create, name='questlog_web_api_v1_creator_os_media_create'),

    # Highlight Hunter keeps unapproved video local and accepts only scoped,
    # idempotent lifecycle metadata from the creator-owned service.
    path('creator/highlights/', highlight_review_queue, name='questlog_web_highlight_review'),
    path('clips/<str:clip_id>/', highlight_clip_page, name='questlog_web_highlight_clip'),
    path('api/creators/<str:username>/highlights/', api_public_creator_highlights, name='questlog_web_api_public_creator_highlights'),
    path('api/creator/highlights/<str:clip_id>/pin/', api_highlight_pin, name='questlog_web_api_highlight_pin'),
    path('api/creator/highlights/<str:clip_id>/remove/', api_highlight_remove, name='questlog_web_api_highlight_remove'),
    path('api/admin/highlights/<str:clip_id>/remove/', api_admin_highlight_remove, name='questlog_web_api_admin_highlight_remove'),
    path('api/v1/highlights/sessions/', api_highlight_session_start, name='questlog_web_api_highlight_session_start'),
    path('api/v1/highlights/sessions/<str:session_id>/complete/', api_highlight_session_complete, name='questlog_web_api_highlight_session_complete'),
    path('api/v1/highlights/clips/', api_highlight_clip_create, name='questlog_web_api_highlight_clip_create'),
    path('api/v1/highlights/clips/<str:clip_id>/', api_highlight_clip_transition, name='questlog_web_api_highlight_clip_transition'),
    path('api/v1/highlights/deliveries/', api_highlight_delivery_queue, name='questlog_web_api_highlight_delivery_queue'),
    path('api/v1/highlights/state/', api_highlight_service_state, name='questlog_web_api_highlight_service_state'),
    path('api/v1/highlights/deliveries/<int:delivery_id>/', api_highlight_delivery_update, name='questlog_web_api_highlight_delivery_update'),
    path('api/v1/highlights/retention-audit/', api_highlight_retention_audit, name='questlog_web_api_highlight_retention_audit'),
    path('api/v1/highlights/cleanup-authorize/', api_highlight_cleanup_authorize, name='questlog_web_api_highlight_cleanup_authorize'),

    # LearningOS private incubation
    path('learningos/', learning_os_dashboard, name='questlog_web_learning_os'),
    path('api/learningos/dashboard/', api_learning_os_dashboard, name='questlog_web_api_learning_os_dashboard'),
    path('api/learningos/workspace/', api_learning_os_workspace_save, name='questlog_web_api_learning_os_workspace_save'),
    path('api/learningos/cycles/', api_learning_os_cycle_create, name='questlog_web_api_learning_os_cycle_create'),
    path('api/learningos/cycles/<int:cycle_id>/check-in/', api_learning_os_cycle_checkin, name='questlog_web_api_learning_os_cycle_checkin'),
    path('api/learningos/cycles/<int:cycle_id>/review/', api_learning_os_cycle_review, name='questlog_web_api_learning_os_cycle_review'),
    path('api/learningos/cycles/<int:cycle_id>/update/', api_learning_os_cycle_update, name='questlog_web_api_learning_os_cycle_update'),
    path('api/learningos/subjects/', api_learning_os_subject_create, name='questlog_web_api_learning_os_subject_create'),
    path('api/learningos/subjects/starter-set/', api_learning_os_starter_subjects, name='questlog_web_api_learning_os_starter_subjects'),
    path('api/learningos/goals/', api_learning_os_goal_create, name='questlog_web_api_learning_os_goal_create'),
    path('api/learningos/goals/<int:goal_id>/update/', api_learning_os_goal_update, name='questlog_web_api_learning_os_goal_update'),
    path('api/learningos/notes/', api_learning_os_note_create, name='questlog_web_api_learning_os_note_create'),
    path('api/learningos/sessions/', api_learning_os_session_create, name='questlog_web_api_learning_os_session_create'),
    path('api/learningos/flashcards/', api_learning_os_flashcard_create, name='questlog_web_api_learning_os_flashcard_create'),
    path('api/learningos/flashcards/<int:flashcard_id>/review/', api_learning_os_flashcard_review, name='questlog_web_api_learning_os_flashcard_review'),
    path('api/learningos/questions/', api_learning_os_question_create, name='questlog_web_api_learning_os_question_create'),
    path('api/learningos/questions/<int:question_id>/attempt/', api_learning_os_test_attempt, name='questlog_web_api_learning_os_test_attempt'),
    path('api/learningos/reflections/', api_learning_os_reflection_create, name='questlog_web_api_learning_os_reflection_create'),
    path('api/learningos/plans/', api_learning_os_plan_create, name='questlog_web_api_learning_os_plan_create'),
    path('api/learningos/plans/<int:plan_id>/update/', api_learning_os_plan_update, name='questlog_web_api_learning_os_plan_update'),
    path('api/learningos/plans/<int:plan_id>/repeat/', api_learning_os_plan_repeat, name='questlog_web_api_learning_os_plan_repeat'),
    path('api/learningos/plans/<int:plan_id>/complete/', api_learning_os_plan_complete, name='questlog_web_api_learning_os_plan_complete'),
    path('api/learningos/plans/<int:plan_id>/delete/', api_learning_os_plan_delete, name='questlog_web_api_learning_os_plan_delete'),
    path('api/learningos/calendar-feed/rotate/', api_learning_os_calendar_feed_rotate, name='questlog_web_api_learning_os_calendar_feed_rotate'),
    path('learningos/calendar/<str:token>.ics', learning_os_calendar_feed, name='questlog_web_learning_os_calendar_feed'),
    path('learningos/export/', learning_os_export, name='questlog_web_learning_os_export'),

    # Home
    path('', home, name='questlog_web_home'),
    path('my-questlog/', my_questlog, name='questlog_web_my_questlog'),

    # Auth
    # /ql/login/ is blocked by MaintenanceMiddleware during closed-access mode.
    # Admins use /ql/admin-login/ instead. Route kept active so URL name resolves.
    path('login/', ql_login, name='questlog_web_login'),
    path('earlyaccess/login/', ql_login, {'early_access_bypass': True}, name='questlog_web_earlyaccess_login'),
    path('admin-login/', ql_admin_login, name='questlog_web_admin_login'),
    path('2fa/verify/', totp_verify, name='questlog_web_2fa_verify'),
    path('2fa/setup/',  totp_setup,  name='questlog_web_2fa_setup'),
    path('api/2fa/enable/',                    api_2fa_enable,       name='api_2fa_enable'),
    path('api/2fa/disable/',                   api_2fa_disable,      name='api_2fa_disable'),
    path('api/2fa/regenerate-backup-codes/',   api_2fa_backup_codes, name='api_2fa_backup_codes'),
    path('register/', ql_register, name='questlog_web_register'),
    path('api/register/check-invite/', api_check_invite, name='questlog_web_api_check_invite'),
    path('api/register/interaction/', api_registration_interaction, name='questlog_web_api_registration_interaction'),
    path('api/onboarding/interaction/', api_onboarding_interaction, name='questlog_web_api_onboarding_interaction'),
    path('verify-email/<str:token>/', verify_email, name='questlog_web_verify_email'),
    path('resend-verification/',      resend_verification, name='questlog_web_resend_verification'),
    path('logout/',   logout,      name='questlog_web_logout'),
    path('password-reset/',                          password_reset_request, name='questlog_web_password_reset'),
    path('password-reset/confirm/<str:token>/',      password_reset_confirm, name='questlog_web_password_reset_confirm'),

    # Steam - optional connection (unlocks game-tracking features)
    path('auth/steam/link/',     steam_link,          name='questlog_web_steam_link'),
    path('auth/steam/callback/', steam_link_callback, name='questlog_web_steam_callback'),
    path('auth/steam/unlink/',   steam_unlink,        name='questlog_web_steam_unlink'),

    # Discord - optional account linking
    path('auth/discord/link/',          discord_link,          name='questlog_web_discord_link'),
    path('auth/discord/link/callback/', discord_link_callback, name='questlog_web_discord_link_callback'),
    path('auth/discord/sso/',           discord_sso,           name='questlog_web_discord_sso'),
    path('auth/discord/sso/callback/',  discord_sso_callback,  name='questlog_web_discord_sso_callback'),
    path('auth/discord/unlink/',        discord_unlink,        name='questlog_web_discord_unlink'),
    path('account-protection/',         discord_protection,    name='questlog_web_discord_protection'),

    # Fluxer - optional account linking
    path('auth/fluxer/link/',           fluxer_link,           name='questlog_web_fluxer_link'),
    path('auth/fluxer/link/callback/', fluxer_link_callback,  name='questlog_web_fluxer_link_callback'),
    path('auth/fluxer/sso/',           fluxer_sso,            name='questlog_web_fluxer_sso'),
    path('auth/fluxer/sso/callback/',  fluxer_sso_callback,   name='questlog_web_fluxer_sso_callback'),
    path('auth/fluxer/unlink/',        fluxer_unlink,        name='questlog_web_fluxer_unlink'),

    # Fluxer / Discord - standalone dashboard OAuth (no QL account required)
    path('auth/fluxer/dashboard/login/',    fluxer_dashboard_login,    name='questlog_web_fluxer_dashboard_login'),
    path('auth/fluxer/dashboard/callback/', fluxer_dashboard_callback, name='questlog_web_fluxer_dashboard_callback'),
    path('auth/discord/dashboard/login/',    discord_dashboard_login,    name='questlog_web_discord_dashboard_login'),
    path('auth/discord/dashboard/callback/', discord_dashboard_callback, name='questlog_web_discord_dashboard_callback'),

    # Twitch OAuth - creator profile integration
    path('auth/twitch/link/',     twitch_oauth_initiate, name='questlog_web_twitch_link'),
    path('auth/twitch/callback/', twitch_oauth_callback, name='questlog_web_twitch_callback'),
    path('auth/twitch/unlink/',   twitch_disconnect,     name='questlog_web_twitch_unlink'),
    path('stream-tools/twitch-panel/', stream_panel_setup, name='questlog_web_stream_panel'),
    path('stream-tools/arena/', stream_arena_control, name='questlog_web_stream_arena_control'),
    path('stream-arena/loadout/', stream_arena_loadout, name='questlog_web_stream_arena_loadout'),
    path('stream-arena/play/<str:public_id>/', stream_arena_play_legacy, name='questlog_web_stream_arena_play_legacy'),
    path('stream-arena/<str:public_id>/', stream_arena_play, name='questlog_web_stream_arena_play'),
    path('stream-arena/scene-bridge/<str:public_id>/<str:mode>/', stream_arena_scene_bridge, name='questlog_web_stream_arena_scene_bridge'),
    path('api/stream-panel/data/', api_stream_panel_data, name='questlog_web_api_stream_panel_data'),
    path('api/stream-arena/control/', api_stream_arena_control, name='questlog_web_api_stream_arena_control'),
    path('api/stream-arena/play/<str:public_id>/action/', api_stream_arena_play_action, name='questlog_web_api_stream_arena_play_action'),
    path('api/stream-arena/play/<str:public_id>/questlink/', api_stream_arena_questlink, name='questlog_web_api_stream_arena_questlink'),
    path('api/stream-arena/play/<str:public_id>/redeem/', api_stream_arena_redeem, name='questlog_web_api_stream_arena_redeem'),
    path('api/stream-arena/play/<str:public_id>/feedback/', api_stream_arena_feedback, name='questlog_web_api_stream_arena_feedback'),
    path('api/stream-arena/loadout/', api_stream_arena_loadout, name='questlog_web_api_stream_arena_loadout'),
    path('api/stream-arena/shop/purchase/', api_stream_arena_purchase, name='questlog_web_api_stream_arena_purchase'),
    path('api/stream/v1/sessions/<str:public_id>/', api_stream_arena_session, name='questlog_web_api_stream_arena_session'),
    path('api/stream/v1/sessions/<str:public_id>/events/', api_stream_arena_events, name='questlog_web_api_stream_arena_events'),
    path('api/stream/v1/sessions/<str:public_id>/scene-mode/', api_stream_arena_scene_mode, name='questlog_web_api_stream_arena_scene_mode'),
    path('api/stream/v1/sessions/<str:public_id>/commands/', api_stream_arena_command, name='questlog_web_api_stream_arena_command'),
    path('api/stream/v1/twitch/eventsub/', api_stream_arena_twitch_eventsub, name='questlog_web_api_stream_arena_twitch_eventsub'),

    # YouTube OAuth - creator profile integration
    path('auth/youtube/link/',     youtube_oauth_initiate, name='questlog_web_youtube_link'),
    path('auth/youtube/callback/', youtube_oauth_callback, name='questlog_web_youtube_callback'),
    path('auth/youtube/unlink/',   youtube_disconnect,     name='questlog_web_youtube_unlink'),

    # Kick OAuth - creator profile integration
    path('auth/kick/link/',     kick_oauth_initiate, name='questlog_web_kick_link'),
    path('auth/kick/callback/', kick_oauth_callback, name='questlog_web_kick_callback'),
    path('auth/kick/unlink/',   kick_disconnect,     name='questlog_web_kick_unlink'),

    # Fluxer member-facing pages
    path('fluxer/<str:guild_id>/',          fluxer_member_portal,          name='questlog_web_fluxer_member_portal'),
    path('fluxer/<str:guild_id>/profile/',  fluxer_guild_member_profile,   name='questlog_web_fluxer_member_profile'),
    path('fluxer/<str:guild_id>/raffles/',  fluxer_guild_member_raffles,   name='questlog_web_fluxer_member_raffles'),
    path('fluxer/<str:guild_id>/rss/',      fluxer_guild_member_rss,       name='questlog_web_fluxer_member_rss'),
    path('fluxer/<str:guild_id>/games/',    fluxer_guild_member_games,     name='questlog_web_fluxer_member_games'),
    path('fluxer/<str:guild_id>/flairs/',        fluxer_guild_member_flairs,       name='questlog_web_fluxer_member_flairs'),
    # Fluxer guild flair store APIs
    path('api/fluxer/<str:guild_id>/flairs/<int:flair_id>/buy/',     api_fluxer_guild_flair_buy,     name='questlog_web_api_fluxer_guild_flair_buy'),
    path('api/fluxer/<str:guild_id>/flairs/<int:flair_id>/equip/',   api_fluxer_guild_flair_equip,   name='questlog_web_api_fluxer_guild_flair_equip'),
    path('api/fluxer/<str:guild_id>/flairs/<int:flair_id>/unequip/', api_fluxer_guild_flair_unequip, name='questlog_web_api_fluxer_guild_flair_unequip'),
    # Fluxer member APIs
    path('api/fluxer/<str:guild_id>/raffles/',                       api_fluxer_member_raffles,      name='questlog_web_api_fluxer_member_raffles'),
    path('api/fluxer/<str:guild_id>/raffles/<int:raffle_id>/enter/', api_fluxer_member_raffle_enter, name='questlog_web_api_fluxer_member_raffle_enter'),
    # Fluxer member LFG
    path('fluxer/<str:guild_id>/lfg/',           lambda request, guild_id: redirect('questlog_web_fluxer_member_lfg_browse', guild_id=guild_id)),
    path('fluxer/<str:guild_id>/lfg/browse/',    fluxer_guild_member_lfg_browse,    name='questlog_web_fluxer_member_lfg_browse'),
    path('fluxer/<str:guild_id>/lfg/calendar/',  fluxer_guild_member_lfg_calendar,  name='questlog_web_fluxer_member_lfg_calendar'),
    # Fluxer member aliases for dashboard pages accessible to all members
    path('fluxer/<str:guild_id>/featured-creators/', fluxer_guild_featured_creators, name='questlog_web_fluxer_member_featured_creators'),
    path('fluxer/<str:guild_id>/leaderboards/',      fluxer_guild_leaderboards,      name='questlog_web_fluxer_member_leaderboards'),
    path('fluxer/<str:guild_id>/found-games/',       fluxer_guild_found_games,       name='questlog_web_fluxer_member_found_games'),
    path('api/fluxer/<str:guild_id>/lfg/groups/',                                          api_fluxer_member_lfg_groups,        name='questlog_web_api_fluxer_member_lfg_groups'),
    path('api/fluxer/<str:guild_id>/lfg/<int:group_id>/join/',                             api_fluxer_member_lfg_join,          name='questlog_web_api_fluxer_member_lfg_join'),
    path('api/fluxer/<str:guild_id>/lfg/<int:group_id>/leave/',                            api_fluxer_member_lfg_leave,         name='questlog_web_api_fluxer_member_lfg_leave'),
    path('api/fluxer/<str:guild_id>/lfg/<int:group_id>/',                                  api_fluxer_member_lfg_group_delete,  name='questlog_web_api_fluxer_member_lfg_group_delete'),
    path('api/fluxer/<str:guild_id>/lfg/<int:group_id>/members/<int:member_id>/kick/',     api_fluxer_member_lfg_kick,          name='questlog_web_api_fluxer_member_lfg_kick'),
    path('api/fluxer/<str:guild_id>/lfg/<int:group_id>/members/<int:member_id>/ban/',      api_fluxer_member_lfg_ban,           name='questlog_web_api_fluxer_member_lfg_ban'),

    # LFG
    path('lfg/', lfg_browse, name='questlog_web_lfg_browse'),
    path('lfg/calendar/', lfg_calendar, name='questlog_web_lfg_calendar'),
    path('lfg/create/', lfg_create, name='questlog_web_lfg_create'),
    path('lfg/my-groups/', lfg_my_groups, name='questlog_web_lfg_my_groups'),
    path('lfg/<int:group_id>/', lfg_group_detail, name='questlog_web_lfg_detail'),          # legacy integer ID (redirect)
    path('lfg/<slug:share_token>/', lfg_group_detail_token, name='questlog_web_lfg_detail_token'),
    path('lfg/<int:group_id>/join/',                          lfg_join,          name='questlog_web_lfg_join'),
    path('lfg/<int:group_id>/leave/',                         lfg_leave,         name='questlog_web_lfg_leave'),
    path('lfg/<int:group_id>/edit/',                          lfg_edit,          name='questlog_web_lfg_edit'),
    path('lfg/<int:group_id>/update-member/',                 lfg_update_member, name='questlog_web_lfg_update_member'),
    path('lfg/<int:group_id>/delete/',                        lfg_delete,        name='questlog_web_lfg_delete'),
    path('lfg/<int:group_id>/kick/<int:user_id>/',            lfg_kick,          name='questlog_web_lfg_kick'),
    path('lfg/<int:group_id>/set-co-leaders/',                lfg_set_co_leader, name='questlog_web_lfg_set_co_leader'),

    # Discovery
    path('labs/', labs_home, name='questlog_web_labs'),
    path('discover/', discover, name='questlog_web_discover'),
    path('api/discover/interaction/', api_member_home_interaction, name='questlog_web_api_member_home_interaction'),
    path('discover/people-suggestions/', member_people_suggestions, name='questlog_web_member_people_suggestions'),
    path('network/', network, name='questlog_web_network'),
    path('leaderboard/', network_leaderboard, name='questlog_web_leaderboard'),
    path('api/leaderboard/top/', api_leaderboard_top, name='questlog_web_api_leaderboard_top'),
    path('game-hubs/', game_hubs, name='questlog_web_game_hubs'),
    path('helldivers-2/', include('app.helldivers_2.urls')),
    path('discover/games/', games, name='questlog_web_games'),
    # Preserve old shared links without retaining the internal feature name in
    # the member-facing URL. Query strings are part of saved discovery views.
    path('gameswefound/', RedirectView.as_view(
        pattern_name='questlog_web_games', permanent=True, query_string=True,
    )),
    path('games/', RedirectView.as_view(
        pattern_name='questlog_web_games', permanent=True, query_string=True,
    )),
    path('creators/', creators, name='questlog_web_creators'),
    path('creators/<str:username>/', creator_profile, name='questlog_web_creator_profile'),
    path('articles/', articles, name='questlog_web_articles'),
    path('gamers/', gamers, name='questlog_web_gamers'),

    # Blog / Articles (public + contributor)
    path('blog/',                                blog_list,    name='questlog_web_blog'),
    path('blog/new/',                            blog_editor,  name='questlog_web_blog_new'),
    path('blog/<slug:slug>/',                    blog_detail,  name='questlog_web_blog_detail'),
    path('blog/<slug:slug>/edit/',               blog_editor,  name='questlog_web_blog_edit'),

    # Blog API
    path('api/blog/',                            api_blog_create,         name='questlog_web_api_blog_create'),
    path('api/blog/recent/',                     api_blog_recent,         name='questlog_web_api_blog_recent'),
    path('api/blog/preview/',                    api_blog_preview,        name='questlog_web_api_blog_preview'),
    path('api/blog/<int:article_id>/react/',     api_article_react,       name='questlog_web_api_article_react'),
    path('api/blog/<int:article_id>/',           api_blog_edit,           name='questlog_web_api_blog_edit'),
    path('api/blog/<int:article_id>/delete/',    api_blog_delete,         name='questlog_web_api_blog_delete'),
    path('api/blog/<int:article_id>/comments/',  api_blog_comments,       name='questlog_web_api_blog_comments'),
    path('api/blog/comment/<int:comment_id>/',   api_blog_comment_delete, name='questlog_web_api_blog_comment_delete'),
    path('api/blog/comment/<int:comment_id>/like/', api_blog_comment_like, name='questlog_web_api_blog_comment_like'),

    # Indie Heroes
    path('indie-heroes/',                                        indie_heroes,                 name='questlog_web_indie_heroes'),
    path('indie-heroes/<slug:slug>/',                            indie_game_detail,            name='questlog_web_indie_game_detail'),
    path('api/indie-heroes/',                                    api_indie_games,              name='questlog_web_api_indie_games'),
    path('api/indie-heroes/add/',                                api_indie_game_admin,         name='questlog_web_api_indie_game_admin'),
    path('api/indie-heroes/dev-register/',                       api_indie_dev_register,       name='questlog_web_api_indie_dev_register'),
    path('api/indie-heroes/suggest/',                            api_indie_suggest,            name='questlog_web_api_indie_suggest'),
    path('api/indie-heroes/suggestions/',                        api_indie_suggestions_list,   name='questlog_web_api_indie_suggestions_list'),
    path('api/indie-heroes/suggestions/<int:suggestion_id>/action/', api_indie_suggestion_action, name='questlog_web_api_indie_suggestion_action'),
    path('api/indie-heroes/submit/',                             api_indie_submit,             name='questlog_web_api_indie_submit'),
    path('api/indie-heroes/admin-submissions/',                  api_indie_admin_submissions,  name='questlog_web_api_indie_admin_submissions'),
    path('api/indie-heroes/<slug:slug>/',                        api_indie_game_detail,        name='questlog_web_api_indie_game_detail'),
    path('api/indie-heroes/<slug:slug>/update/',                 api_indie_game_admin_update,  name='questlog_web_api_indie_game_admin_update'),
    path('api/indie-heroes/<slug:slug>/dev-edit/',               api_indie_game_dev_edit,      name='questlog_web_api_indie_game_dev_edit'),
    path('api/indie-heroes/<slug:slug>/wall/',                   api_indie_wall,               name='questlog_web_api_indie_wall'),
    path('api/indie-heroes/<slug:slug>/wall/<int:post_id>/action/', api_indie_wall_action,     name='questlog_web_api_indie_wall_action'),
    path('api/indie-heroes/<slug:slug>/resubmit/',               api_indie_resubmit,           name='questlog_web_api_indie_resubmit'),
    path('api/indie-heroes/<slug:slug>/delete/',                  api_indie_game_delete,        name='questlog_web_api_indie_game_delete'),
    path('api/indie-heroes/<slug:slug>/admin-review/',           api_indie_admin_review,       name='questlog_web_api_indie_admin_review'),
    path('api/indie-heroes/<slug:slug>/claim/',                  api_indie_claim,              name='questlog_web_api_indie_claim'),
    path('api/indie-heroes/<slug:slug>/claim-review/',           api_indie_claim_review,       name='questlog_web_api_indie_claim_review'),

    # Spotlight slots
    path('api/spotlight/',              api_spotlight,               name='questlog_web_api_spotlight'),
    path('api/spotlight/set/',          api_spotlight_set,           name='questlog_web_api_spotlight_set'),
    path('api/spotlight/remove/',       api_spotlight_remove,        name='questlog_web_api_spotlight_remove'),
    path('api/spotlight/remove-by-id/', api_spotlight_remove_by_id,  name='questlog_web_api_spotlight_remove_by_id'),
    path('api/spotlight/reroll/',       api_spotlight_reroll,         name='questlog_web_api_spotlight_reroll'),
    path('api/spotlight/pool/',         api_spotlight_pool_list,     name='questlog_web_api_spotlight_pool'),

    # Communities
    path('gamer-hubs/', views_gamer_hubs.directory, name='gamer_hubs'),
    path('gamer-hubs/create/', views_gamer_hubs.create, name='gamer_hub_create'),
    path('gamer-hubs/<int:hub_id>/', views_gamer_hubs.detail, name='gamer_hub_detail'),
    path('gamer-hubs/<int:hub_id>/submit-discovery/', views_gamer_hubs.submit_discovery, name='gamer_hub_submit_discovery'),
    path('gamer-hubs/<slug:slug>/', views_gamer_hubs.detail, name='gamer_hub_named_detail'),
    path('communities/', communities, name='questlog_web_communities'),
    path('communities/invite/', views_group_access.redeem, name='group_invite_redeem'),
    path('communities/<int:community_id>/access/', views_group_access.group_access, name='group_access'),
    path('admin/communities/<int:community_id>/access/', views_group_access.admin_group_access, name='admin_group_access'),
    path('communities/register/', community_register, name='questlog_web_community_register'),
    path('communities/<int:community_id>/settings/', community_settings, name='questlog_web_community_settings'),
    path('communities/<int:community_id>/', community_detail, name='questlog_web_community_detail'),
    path('communities/<slug:slug>/', community_detail_slug, name='questlog_web_community_detail_slug'),
    path('community-guidelines/', community_guidelines, name='questlog_web_community_guidelines'),

    # Profile
    path('profile/', profile, name='questlog_web_profile'),
    path('profile/edit/', lambda request: redirect('/ql/profile/#edit'), name='questlog_web_profile_edit'),
    path('shop/', hero_shop, name='questlog_web_shop'),
    path('creator/studio/', creator_studio, name='questlog_web_creator_studio'),
    path('creator/register/', creator_register, name='questlog_web_creator_register'),
    path('settings/', settings, name='questlog_web_settings'),
    path('getting-started/', getting_started, name='questlog_web_getting_started'),
    *game_servers_hosted_urlpatterns,
    *survival_landing_urlpatterns,
    path('survival/enshrouded/',           survival_enshrouded,    name='survival_enshrouded'),
    path('', include('app.enshrouded.urls')),
    path(
        'survival/enshourded/',
        lambda request: redirect('/survival/enshrouded/', permanent=True),
        name='survival_enshourded_legacy_redirect',
    ),
    path('soulslike/',                    soulslike_hub,          name='questlog_web_soulslike'),
    *crimson_desert_landing_urlpatterns,
    *elden_ring_landing_urlpatterns,
    *err_landing_urlpatterns,
    *convergence_urlpatterns,
    *dd2_landing_urlpatterns,
    *ms2_landing_urlpatterns,
    *ms2_api_urlpatterns,
    *nrftw_landing_urlpatterns,
    path('soulslike/sw.js',               soulslike_service_worker, name='soulslike_service_worker'),
    path('soulslike/checklist/',          sl_checklist_landing,   name='sl_checklist_landing'),
    path('api/soulslike/hub-stats/',      api_sl_hub_stats,       name='api_sl_hub_stats'),
    path('api/soulslike/data/manifest/', api_sl_data_manifest, name='api_sl_data_manifest'),
    path('api/soulslike/data/handoff/', api_sl_data_handoff, name='api_sl_data_handoff'),
    path('api/soulslike/data/reference-client/', api_sl_data_reference_client, name='api_sl_data_reference_client'),
    *nrftw_api_urlpatterns,
    path('api/soulslike/data/<str:dataset>/<str:revision>/', api_sl_data_download, name='api_sl_data_download'),
    path('soulslike/tracker/',  soulslike_tracker,  name='questlog_web_soulslike_tracker'),
    path(
        'soulslike/listener/',
        lambda request: redirect('/soulslike/tracker/', permanent=True),
        name='questlog_web_soulslike_listener',
    ),
    path('soulslike/builder/',  soulslike_builder,  name='questlog_web_soulslike_builder'),
    path('soulslike/database/', soulslike_database, name='questlog_web_soulslike_database'),
    *nrftw_database_detail_urlpatterns,
    path('soulslike/database/weapons/<path:weapon_name>/', soulslike_weapon_detail, name='questlog_web_soulslike_weapon_detail'),
    path('soulslike/database/bosses/<path:boss_key>/', soulslike_boss_detail, name='questlog_web_soulslike_boss_detail'),
    *elden_ring_database_urlpatterns[:1],
    *err_database_urlpatterns[:1],
    *elden_ring_database_urlpatterns[1:3],
    *err_database_urlpatterns[1:3],
    *elden_ring_database_urlpatterns[3:],
    *err_database_urlpatterns[3:],
    *nrftw_database_root_urlpatterns,
    *ms2_database_urlpatterns,
    path('soulslike/database/remnant-2/', soulslike_database, {'game_slug': 'remnant-2'}, name='questlog_web_database_remnant_2'),
    *r2_database_urlpatterns,
    *crimson_desert_database_urlpatterns,
    *dd2_database_urlpatterns,
    path('api/soulslike/site-media/<str:game>/<path:asset_key>/', api_er_err_site_media, name='api_er_err_site_media'),
    path('api/soulslike/site-map/<str:game>/', api_er_err_map, name='api_er_err_map'),
    path('api/soulslike/reference/<str:game>/<slug:entity_type>/', api_er_err_reference_catalog, name='api_er_err_reference_catalog'),
    *dd2_api_urlpatterns,
    *crimson_desert_api_urlpatterns,
    path('api/soulslike/database/builds/<str:share_token>/weapons/to-journey/', api_sl_database_weapon_to_journey, name='api_sl_database_weapon_to_journey'),
    path('api/soulslike/classes/',   api_sl_classes,    name='api_sl_classes'),
    path('api/soulslike/stat-caps/', api_sl_stat_caps,  name='api_sl_stat_caps'),
    path('api/soulslike/derived-curves/', api_sl_derived_curves, name='api_sl_derived_curves'),
    path('api/soulslike/weapons/',   api_sl_weapons,    name='api_sl_weapons'),
    path('api/soulslike/affinities/', api_sl_affinities, name='api_sl_affinities'),
    path('api/soulslike/weapons/rankings/', api_sl_weapon_rankings, name='api_sl_weapon_rankings'),
    path('api/soulslike/boss-matchup/', api_sl_boss_matchup, name='api_sl_boss_matchup'),
    path('api/soulslike/spells/',    api_sl_spells,     name='api_sl_spells'),
    path('api/soulslike/talismans/', api_sl_talismans,  name='api_sl_talismans'),
    path('api/soulslike/err/items/', api_sl_err_black_cradle_items, name='api_sl_err_black_cradle_items'),
    path('api/soulslike/aow/',       api_sl_aow,        name='api_sl_aow'),
    path('api/soulslike/armor/',                        api_sl_armor,           name='api_sl_armor'),
    path('api/soulslike/spirit-ashes/',                 api_sl_spirit_ashes,    name='api_sl_spirit_ashes'),
    path('api/soulslike/crystal-tears/',                api_sl_crystal_tears,   name='api_sl_crystal_tears'),
    path('api/soulslike/bosses/',                       api_sl_boss_registry,   name='api_sl_boss_registry'),
    path('api/soulslike/ar-data/',                       api_sl_ar_data,         name='api_sl_ar_data'),
    path('api/soulslike/weapons/<str:weapon_name>/ar-variants/', api_sl_weapon_ar_variants, name='api_sl_weapon_ar_variants'),
    path('api/soulslike/err/aow-skills/',     api_sl_err_aow_skills,     name='api_sl_err_aow_skills'),
    path('api/soulslike/err/curios/',         api_sl_err_curios,         name='api_sl_err_curios'),
    path('api/soulslike/err/fortunes/',       api_sl_err_fortunes,       name='api_sl_err_fortunes'),
    path('api/soulslike/err/runeforging/',    api_sl_err_runeforging,    name='api_sl_err_runeforging'),
    path('api/soulslike/err/affinities/',     api_sl_err_affinities,     name='api_sl_err_affinities'),
    path('api/soulslike/err/crystal-tears/',  api_sl_err_crystal_tears,  name='api_sl_err_crystal_tears'),
    path('api/soulslike/err/consumables/',    api_sl_err_consumables,    name='api_sl_err_consumables'),
    path('api/soulslike/err/armor-passives/', api_sl_err_armor_passives, name='api_sl_err_armor_passives'),
    path('api/soulslike/err/enkindling/', api_sl_err_enkindling, name='api_sl_err_enkindling'),
    path('api/soulslike/err/enkindling/eligible/', api_sl_err_enkindling_eligible, name='api_sl_err_enkindling_eligible'),
    *err_api_urlpatterns,
    path('api/soulslike/session/create/',               api_sl_session_create,  name='api_sl_session_create'),
    path('api/soulslike/session/<str:token>/build/',     api_sl_journey_link_build, name='api_sl_journey_link_build'),
    path('api/soulslike/session/<str:token>/collect/',  api_sl_collect,         name='api_sl_collect'),
    path('api/soulslike/session/<str:token>/uncollect/',api_sl_uncollect,       name='api_sl_uncollect'),
    path('api/soulslike/session/<str:token>/items/remove/', api_sl_remove_item, name='api_sl_remove_item'),
    path('api/soulslike/session/<str:token>/death/',    api_sl_death,           name='api_sl_death'),
    path('api/soulslike/session/<str:token>/status/',   api_sl_session_status,  name='api_sl_session_status'),
    path('api/soulslike/session/<str:token>/end/',          api_sl_session_end,    name='api_sl_session_end'),
    path('api/soulslike/session/<str:token>/reopen/', api_sl_session_reopen, name='api_sl_session_reopen'),
    path('api/soulslike/session/<str:token>/reset-deaths/', api_sl_reset_deaths,   name='api_sl_reset_deaths'),
    path('api/soulslike/session/<str:token>/stop-session/', api_sl_stop_session,   name='api_sl_stop_session'),
    path('api/soulslike/session/<str:token>/pause/',        api_sl_pause_session,  name='api_sl_pause_session'),
    path('api/soulslike/session/<str:token>/resume/',       api_sl_resume_session, name='api_sl_resume_session'),
    path('api/soulslike/session/<str:token>/set-total-deaths/', api_sl_set_deaths, name='api_sl_set_total_deaths'),
    path('api/soulslike/session/<str:token>/set-session-deaths/', api_sl_set_session_deaths, name='api_sl_set_session_deaths'),
    path('api/soulslike/session/<str:token>/set-deaths/',   api_sl_set_deaths,     name='api_sl_set_deaths'),
    path('api/soulslike/session/<str:token>/heartbeat/',   api_sl_heartbeat,      name='api_sl_heartbeat'),
    path('api/soulslike/session/<str:token>/boss/mark/',     api_sl_boss_mark,      name='api_sl_boss_mark'),
    path('api/soulslike/session/<str:token>/boss/unmark/',   api_sl_boss_unmark,    name='api_sl_boss_unmark'),
    path('api/soulslike/session/<str:token>/boss/clear-deaths/', api_sl_boss_clear_deaths, name='api_sl_boss_clear_deaths'),
    path('api/soulslike/session/<str:token>/seed-bosses/',   api_sl_seed_bosses,    name='api_sl_seed_bosses'),
    path('api/soulslike/session/<str:token>/set-focus/',     api_sl_set_focus,      name='api_sl_set_focus'),
    path('api/soulslike/session/<str:token>/stream/',        api_sl_stream,         name='api_sl_stream'),
    path('api/soulslike/session/<str:token>/manual-start/',    api_sl_manual_start,    name='api_sl_manual_start'),
    path('api/soulslike/session/<str:token>/subtract-death/', api_sl_subtract_death, name='api_sl_subtract_death'),
    path('api/soulslike/session/<str:token>/hc-complete/',    api_sl_hc_complete,     name='api_sl_hc_complete'),
    path('api/soulslike/session/<str:token>/submit-to-leaderboard/', api_sl_submit_to_leaderboard, name='api_sl_submit_to_leaderboard'),
    path('api/soulslike/session/<str:token>/publish/',       api_sl_publish_run,     name='api_sl_publish_run'),
    path('api/soulslike/session/<str:token>/rename/',        api_sl_rename_run,      name='api_sl_rename_run'),
    path('api/soulslike/session/<str:token>/journey-state/', api_sl_journey_state,   name='api_sl_journey_state'),
    path('api/soulslike/session/<str:token>/journey-plan/',  api_sl_journey_plan,    name='api_sl_journey_plan'),
    path('api/soulslike/session/<str:token>/test-hollow/',    api_sl_test_hollow,     name='api_sl_test_hollow'),
    path('api/soulslike/runs/active/',                        api_sl_active_runs,     name='api_sl_active_runs'),
    path('api/soulslike/runs/featured/',                      api_sl_feature_run,     name='api_sl_feature_run'),
    path('api/v1/intelligence/soulslike/runs/compare/',       api_sl_run_comparison,  name='api_sl_run_comparison'),
    path('api/v1/intelligence/soulslike/runs/trends/',        api_sl_run_trends,      name='api_sl_run_trends'),
    path('api/v1/intelligence/soulslike/play-sessions/',      api_sl_play_sessions,   name='api_sl_play_sessions'),
    path('api/v1/intelligence/soulslike/play-sessions/compare/', api_sl_play_session_comparison, name='api_sl_play_session_comparison'),
    path('api/v1/intelligence/soulslike/play-sessions/<str:session_id>/delete/', api_sl_play_session_delete, name='api_sl_play_session_delete'),
    path('api/v1/intelligence/soulslike/boss-walls/',         api_sl_boss_walls,      name='api_sl_boss_walls'),
    path('api/soulslike/session/<str:token>/delete/',          api_sl_delete_run,      name='api_sl_delete_run'),
    path('soulslike/runs/<str:token>/manifest.json',        sl_run_manifest,       name='sl_run_manifest'),
    path('soulslike/runs/',                             sl_runs,                name='questlog_web_sl_runs'),
    path('soulslike/community-runs/',                   sl_community_runs,      name='questlog_web_sl_community_runs'),
    path('soulslike/intelligence/',                     sl_intelligence,        name='questlog_web_sl_intelligence'),
    path('soulslike/intelligence/compare/<str:token>/', sl_run_comparison,      name='questlog_web_sl_run_comparison'),
    path('soulslike/intelligence/sessions/<str:token>/', sl_play_session_comparison, name='questlog_web_sl_play_session_comparison'),
    path('soulslike/intelligence/boss-walls/<str:token>/', sl_boss_wall_intelligence, name='questlog_web_sl_boss_wall_intelligence'),
    path('soulslike/runs/<str:token>/overlay-access/', sl_manage_overlay_access, name='questlog_web_sl_overlay_access'),
    path('soulslike/runs/<str:token>/planner/',         sl_journey_planner,     name='questlog_web_sl_journey_planner'),
    path('soulslike/runs/<str:token>/',                 sl_run_detail,          name='questlog_web_sl_run_detail'),
    path('soulslike/overlay/<str:token>/collection/',   sl_overlay_collection,  name='questlog_web_sl_overlay_collection'),
    path('soulslike/overlay/<str:token>/deaths/',       sl_overlay_deaths,      name='questlog_web_sl_overlay_deaths'),
    path('soulslike/overlay/<str:token>/mortality/',    sl_overlay_mortality,   name='questlog_web_sl_overlay_mortality'),
    path('soulslike/overlay/<str:token>/hollow/',       sl_overlay_hollow,      name='questlog_web_sl_overlay_hollow'),
    path('soulslike/overlay/<str:token>/combined/',     sl_overlay_combined,    name='questlog_web_sl_overlay_combined'),
    path('soulslike/leaderboards/',                     sl_leaderboards,        name='questlog_web_sl_leaderboards'),
    path('soulslike/guides/',                           sl_guides,              name='questlog_web_sl_guides'),
    path('soulslike/guides/new/',                       sl_guide_editor,        name='questlog_web_sl_guide_new'),
    path('soulslike/guides/<slug:slug>/',               sl_guide_detail,        name='questlog_web_sl_guide_detail'),
    path('soulslike/guides/<slug:slug>/edit/',          sl_guide_editor,        name='questlog_web_sl_guide_edit'),
    path('api/soulslike/guides/create/',                api_sl_guide_create,    name='api_sl_guide_create'),
    path('api/soulslike/guides/<int:guide_id>/edit/',   api_sl_guide_edit,      name='api_sl_guide_edit'),
    path('api/soulslike/guides/<int:guide_id>/delete/', api_sl_guide_delete,    name='api_sl_guide_delete'),
    path('api/soulslike/guides/<int:guide_id>/like/',   api_sl_guide_like,      name='api_sl_guide_like'),
    path('api/soulslike/guides/<int:guide_id>/comments/', api_sl_guide_comment, name='api_sl_guide_comment'),
    path('api/soulslike/guides/comments/<int:comment_id>/delete/', api_sl_guide_comment_delete, name='api_sl_guide_comment_delete'),
    path('api/soulslike/leaderboards/',                 api_sl_leaderboards,    name='api_sl_leaderboards'),

    # Tournaments
    path('api/soulslike/tournaments/',                           api_sl_tournaments,          name='api_sl_tournaments'),
    path('api/soulslike/tournaments/<int:tournament_id>/',       api_sl_tournament_detail,    name='api_sl_tournament_detail'),
    path('api/soulslike/tournaments/<int:tournament_id>/join/',  api_sl_tournament_join,      name='api_sl_tournament_join'),
    path('api/soulslike/tournaments/<int:tournament_id>/leave/', api_sl_tournament_join,      name='api_sl_tournament_leave'),
    path('api/soulslike/tournaments/<int:tournament_id>/finalize/', api_sl_tournament_finalize, name='api_sl_tournament_finalize'),
    path('api/soulslike/admin/tournaments/',                       api_sl_admin_tournaments,       name='api_sl_admin_tournaments'),
    path('api/soulslike/admin/tournaments/<int:tournament_id>/',   api_sl_admin_tournaments,       name='api_sl_admin_tournament_detail'),
    path('api/soulslike/builds/',                 api_sl_builds,         name='api_sl_builds'),
    path('api/soulslike/builds/browse/',          api_sl_builds_browse,  name='api_sl_builds_browse'),
    path('api/soulslike/builds/<int:build_id>/history/', api_sl_build_history, name='api_sl_build_history'),
    path('api/soulslike/builds/<int:build_id>/history/<int:version>/', api_sl_build_history_delete, name='api_sl_build_history_delete'),
    path('api/v1/intelligence/soulslike/builds/<int:build_id>/compare/', api_sl_build_intelligence, name='api_sl_build_intelligence'),
    path('api/soulslike/builds/<str:share_token>/history/', api_sl_public_build_history, name='api_sl_public_build_history'),
    path('api/soulslike/builds/<int:build_id>/delete/', api_sl_build_delete, name='api_sl_build_delete'),
    path('api/soulslike/builds/<str:share_token>/community/', api_sl_build_community, name='api_sl_build_community'),
    path('api/soulslike/builds/<str:share_token>/vote/', api_sl_build_vote, name='api_sl_build_vote'),
    path('api/soulslike/builds/<str:share_token>/comment/', api_sl_build_comment, name='api_sl_build_comment'),
    path('api/soulslike/build-comments/<int:comment_id>/', api_sl_build_comment_delete, name='api_sl_build_comment_delete'),
    path('api/soulslike/builds/<str:share_token>/', api_sl_build_detail, name='api_sl_build_detail'),
    path('soulslike/builds/',                     soulslike_builds_browse, name='questlog_web_sl_builds_browse'),
    path('soulslike/my-builds/',                  sl_my_builds,            name='questlog_web_sl_my_builds'),

    *r2_hub_urlpatterns,

    path('api/tracker/download/', api_tracker_download, name='questlog_web_api_tracker_download'),
    *game_servers_api_urlpatterns,
    path('api/discover/steam-widgets/',    api_discover_steam_widgets,     name='api_discover_steam_widgets'),

    # Game Library
    path('library/',                              game_library_page,          name='questlog_web_library'),
    path('api/library/',                          api_user_library,           name='api_library_list'),
    path('api/library/add/',                      api_library_add,            name='api_library_add'),
    path('api/library/<int:game_id>/update/',     api_library_update,         name='api_library_update'),
    path('api/library/<int:game_id>/remove/',     api_library_remove,         name='api_library_remove'),
    path('api/library/<int:game_id>/favorite/',   api_library_toggle_favorite, name='api_library_toggle_favorite'),
    path('api/library/favorites/',               api_library_favorites,       name='api_library_favorites_own'),
    path('api/library/favorites/<str:username>/', api_library_favorites,       name='api_library_favorites_user'),
    path('api/library/play-together/',            api_play_together,          name='api_library_play_together'),
    path('api/library/community-stats/',          api_game_community_stats,   name='api_library_community_stats'),
    path('api/library/find-players/',             api_find_players,           name='api_library_find_players'),
    path('api/library/nudge-opportunities/',      api_nudge_opportunities,    name='api_library_nudge_opportunities'),
    path('api/library/game-owners/',              api_library_game_owners,         name='api_library_game_owners'),
    path('api/library/game-communities/',         api_library_game_communities,    name='api_library_game_communities'),
    path('api/library/u/<str:username>/',         api_user_library,           name='api_library_user'),
    path('api/library/sync-steam/',              api_library_sync_steam,     name='api_library_sync_steam'),
    path('api/library/cover-fallback/',          api_cover_fallback,         name='api_library_cover_fallback'),
    path(
        'api/game-artwork/igdb/<str:variant>/<str:image_id>.<str:extension>',
        api_igdb_artwork,
        name='api_igdb_artwork',
    ),

    # Steam achievements / showcase (csrf_exempt applied here so the flag survives decorator wrapping)
    path('api/steam/sync-achievements/',         _csrf_exempt(api_steam_sync_achievements),  name='api_steam_sync_achievements'),
    path('api/steam/achievements/',              _csrf_exempt(api_steam_achievements_list),  name='api_steam_achievements_list'),
    path('api/steam/showcase/save/',             _csrf_exempt(api_steam_showcase_save),      name='api_steam_showcase_save'),
    path('api/steam/showcase/',                  api_steam_showcase_get,       name='api_steam_showcase_get_own'),
    path('api/steam/showcase/<str:username>/',   api_steam_showcase_get,       name='api_steam_showcase_get_user'),

    # SteamQuest
    path('steamquest/', steamquest, name='questlog_web_steamquest'),
    path('api/steamquest/interaction/', api_steamquest_interaction, name='api_steamquest_interaction'),
    path('api/steamquest/library/', api_steamquest_library, name='api_steamquest_library'),
    path('api/steamquest/game/<int:app_id>/', api_steamquest_game_detail, name='api_steamquest_game_detail'),
    path('api/steamquest/tag/', api_steamquest_tag_filter, name='api_steamquest_tag_filter'),
    path('api/steamquest/sync-tags/', api_steamquest_sync_tags, name='api_steamquest_sync_tags'),
    path('api/steamquest/who-owns/', api_steamquest_who_owns, name='api_steamquest_who_owns'),
    path('api/steamquest/community-owns/', api_steamquest_community_owns, name='api_steamquest_community_owns'),

    # Admin (site admin only - multi-layer security)
    path('branding/questlog-icon/<str:revision>.png', views_site_icon.public_icon, name='questlog_web_site_icon'),
    path('admin/', admin_panel, name='questlog_web_admin'),
    path('admin/site-icon/', views_site_icon.manage, name='questlog_web_admin_site_icon'),
    path('admin/verify/', admin_verify_pin, name='questlog_web_admin_verify'),
    path('api/admin/quest-control/discord/', api_quest_control_discord_lookup, name='questlog_web_api_qc_discord'),
    path('api/admin/quest-control/schedule/', api_quest_control_schedule, name='questlog_web_api_qc_schedule'),
    path('api/admin/quest-control/channels/', api_quest_control_channels, name='questlog_web_api_qc_channels'),
    path('api/admin/quest-control/backup-timing/', api_quest_control_backup_timing, name='questlog_web_api_qc_backup_timing'),
    path('api/admin/quest-control/backup-messages/', api_quest_control_backup_messages, name='questlog_web_api_qc_backup_messages'),
    path('api/admin/quest-control/backup-run-now/', api_quest_control_backup_run_now, name='questlog_web_api_qc_backup_run_now'),
    path('api/admin/quest-control/toggles/', api_quest_control_toggles, name='questlog_web_api_qc_toggles'),
    path('api/admin/quest-control/server/settings/', api_quest_control_server_settings, name='questlog_web_api_qc_server_settings'),
    path('api/admin/quest-control/server/status/', api_quest_control_server_status, name='questlog_web_api_qc_server_status'),
    path('api/admin/quest-control/server/action/', api_quest_control_server_action, name='questlog_web_api_qc_server_action'),
    path('api/admin/quest-control/mods/', api_quest_control_mod_catalog, name='questlog_web_api_qc_mod_catalog'),
    path('api/admin/quest-control/mods/action/', api_quest_control_mod_action, name='questlog_web_api_qc_mod_action'),
    path('api/admin/quest-control/bloodyboss/', api_quest_control_bloodyboss, name='questlog_web_api_qc_bloodyboss'),
    path('api/admin/quest-control/bloodyboss/log/', api_quest_control_bepinex_log, name='questlog_web_api_qc_bepinex_log'),
    path('api/admin/quest-control/bloodyboss/action/', api_quest_control_bloodyboss_action, name='questlog_web_api_qc_bloodyboss_action'),
    path(
        'api/admin/quest-control/mods/artifact/<str:artifact_id>/<str:filename>',
        api_quest_control_mod_artifact,
        name='questlog_web_api_qc_mod_artifact',
    ),
    path('api/admin/quest-control/god-action/', api_quest_control_god_action, name='questlog_web_api_qc_god_action'),
    path('api/admin/quest-control/send-embed/', api_quest_control_send_embed, name='questlog_web_api_qc_send_embed'),
    path('api/admin/quest-control/claim/', api_quest_control_claim, name='questlog_web_api_qc_claim'),
    path('api/admin/quest-control/link-guild/', api_quest_control_link_guild, name='questlog_web_api_qc_link_guild'),

    # API endpoints for AJAX
    path('api/lfg/', api_lfg_list, name='questlog_web_api_lfg'),
    path('api/lfg/<int:group_id>/', api_lfg_detail, name='questlog_web_api_lfg_detail'),
    path('api/lfg/<int:group_id>/status/', api_lfg_status, name='questlog_web_api_lfg_status'),
    path('api/lfg/<int:group_id>/repost-feed/', api_lfg_repost_feed, name='questlog_web_api_lfg_repost_feed'),
    path('api/lfg/<int:group_id>/broadcast-network/', api_lfg_broadcast_network, name='questlog_web_api_lfg_broadcast'),
    path('api/lfg/community-guilds/', api_lfg_community_guilds, name='questlog_web_api_lfg_community_guilds'),

    # Fluxer LFG management (requires linked Fluxer account)
    path('api/lfg/fluxer/<int:post_id>/edit/',            api_lfg_fluxer_edit,        name='questlog_web_api_lfg_fluxer_edit'),
    path('api/lfg/fluxer/<int:post_id>/close/',           api_lfg_fluxer_close,       name='questlog_web_api_lfg_fluxer_close'),
    path('api/lfg/fluxer/<int:post_id>/mark-full/',       api_lfg_fluxer_mark_full,   name='questlog_web_api_lfg_fluxer_mark_full'),
    path('api/lfg/fluxer-guild/<int:group_id>/close/',         api_lfg_fluxer_guild_close,         name='questlog_web_api_lfg_fluxer_guild_close'),
    path('api/lfg/fluxer-guild/<int:group_id>/edit/',          api_lfg_fluxer_guild_edit,          name='questlog_web_api_lfg_fluxer_guild_edit'),
    path('api/lfg/fluxer-guild/<int:group_id>/update-member/', api_lfg_fluxer_guild_update_member, name='questlog_web_api_lfg_fluxer_guild_update_member'),
    path('api/lfg/fluxer-guild/<int:group_id>/reopen/',        api_lfg_fluxer_guild_reopen,        name='questlog_web_api_lfg_fluxer_guild_reopen'),
    path('api/lfg/fluxer-guild/<int:group_id>/join/',         api_lfg_fluxer_guild_join,          name='questlog_web_api_lfg_fluxer_guild_join'),
    path('api/lfg/fluxer-guild/<int:group_id>/leave/',        api_lfg_fluxer_guild_leave,         name='questlog_web_api_lfg_fluxer_guild_leave'),
    path('api/lfg/fluxer-guild/my-closed/',                    api_lfg_fluxer_guild_my_closed,     name='questlog_web_api_lfg_fluxer_guild_my_closed'),
    path('api/user/discord-guilds/', api_user_discord_guilds, name='questlog_web_api_user_discord_guilds'),
    path('api/user/fluxer-guilds/',  api_user_fluxer_guilds,  name='questlog_web_api_user_fluxer_guilds'),
    path('api/communities/', api_communities, name='questlog_web_api_communities'),
    path('api/communities/<int:community_id>/', api_community_detail, name='questlog_web_api_community_detail'),
    path('api/communities/<int:community_id>/wall/', api_community_wall, name='questlog_web_api_community_wall'),
    path('api/communities/<int:community_id>/wall/<int:post_id>/action/', api_community_post_action, name='questlog_web_api_community_post_action'),
    path('api/lfg/<int:group_id>/wall/', api_lfg_group_wall, name='questlog_web_api_lfg_group_wall'),
    path('api/lfg/<int:group_id>/wall/<int:post_id>/action/', api_lfg_group_post_action, name='questlog_web_api_lfg_group_post_action'),

    # Stable first-party LFG API. Writes require scoped bearer tokens and
    # Idempotency-Key headers; the website keeps using its CSRF-protected routes.
    path('api/v1/lfg/', api_v1_lfg_collection, name='questlog_web_api_v1_lfg'),
    path('api/v1/lfg/<slug:identifier>/', api_v1_lfg_detail, name='questlog_web_api_v1_lfg_detail'),
    path('api/v1/lfg/<slug:identifier>/join/', api_v1_lfg_join, name='questlog_web_api_v1_lfg_join'),
    path('api/v1/lfg/<slug:identifier>/leave/', api_v1_lfg_leave, name='questlog_web_api_v1_lfg_leave'),
    path('api/v1/lfg/<slug:identifier>/member/', api_v1_lfg_member, name='questlog_web_api_v1_lfg_member'),
    path('api/v1/lfg/<slug:identifier>/status/', api_v1_lfg_transition, name='questlog_web_api_v1_lfg_status'),
    path('api/v1/lfg/deliveries/<int:job_id>/', api_v1_lfg_delivery_result, name='questlog_web_api_v1_lfg_delivery_result'),
    path('api/v1/progression/events/', api_v1_progression_events, name='questlog_web_api_v1_progression_events'),
    path('api/mention-search/', api_mention_search, name='questlog_web_api_mention_search'),
    path('api/communities/<int:community_id>/members/', api_community_members_list, name='questlog_web_api_community_members'),
    path('api/communities/<int:community_id>/membership/', api_community_membership, name='questlog_web_api_community_membership'),
    path('api/communities/<int:community_id>/events/', api_community_events, name='questlog_web_api_community_events'),
    path('api/communities/<int:community_id>/events/<int:event_id>/', api_community_events, name='questlog_web_api_community_event_detail'),
    path('api/communities/<int:community_id>/events/<int:event_id>/rsvp/', api_community_event_rsvp, name='questlog_web_api_community_event_rsvp'),
    path('api/communities/<int:community_id>/integrations/', api_community_integrations, name='questlog_web_api_community_integrations'),
    path('api/communities/<int:community_id>/lfg-delivery-status/', api_community_lfg_delivery_status, name='questlog_web_api_community_lfg_delivery_status'),
    path('api/communities/<int:community_id>/lfg-schemas/', api_community_lfg_schemas, name='questlog_web_api_community_lfg_schemas'),
    path('api/lfg/schema/', api_lfg_resolved_schema, name='questlog_web_api_lfg_schema'),
    path('api/communities/<int:community_id>/connections/', api_community_connections, name='questlog_web_api_community_connections'),
    path('api/communities/<int:community_id>/network/', api_community_network_feed, name='questlog_web_api_community_network'),
    path('api/communities/search/', api_community_search, name='questlog_web_api_community_search'),
    path('api/calendar/event/', api_calendar_event_detail, name='questlog_web_api_calendar_event'),
    path('api/calendar/event/rsvp/', api_calendar_event_detail, name='questlog_web_api_calendar_event_rsvp'),
    path('api/calendar/event/edit/', api_calendar_event_detail, name='questlog_web_api_calendar_event_edit'),
    path('api/calendar/event/cancel/', api_calendar_event_detail, name='questlog_web_api_calendar_event_cancel'),
    path('api/communities/<int:community_id>/leave-network/', api_community_leave_network, name='questlog_web_api_community_leave_network'),
    path('api/communities/<int:community_id>/rejoin-network/', api_community_rejoin_network, name='questlog_web_api_community_rejoin_network'),
    path('api/communities/<int:community_id>/set-primary/', api_community_set_primary, name='questlog_web_api_community_set_primary'),
    path('api/creators/', api_creators, name='questlog_web_api_creators'),
    path('api/games/', api_games, name='questlog_web_api_games'),
    path('api/igdb/search/', api_igdb_search, name='questlog_web_api_igdb_search'),
    path('api/wiki/search/', api_wiki_search, name='questlog_web_api_wiki_search'),
    path('wiki/search/', wiki_search_results, name='questlog_web_wiki_search_results'),
    path('api/steam/game-search/', api_steam_game_search, name='questlog_web_api_steam_game_search'),
    path('api/steam/app-details/', api_steam_app_details, name='questlog_web_api_steam_app_details'),
    path('api/articles/', api_articles, name='questlog_web_api_articles'),
    path('api/gamers/', api_gamers, name='questlog_web_api_gamers'),

    # Admin API endpoints
    path('api/admin/stats/', api_admin_stats, name='questlog_web_api_admin_stats'),
    path('api/admin/member-activity/', api_admin_member_activity, name='questlog_web_api_admin_member_activity'),
    path('api/admin/hub-access/', api_admin_hub_access, name='questlog_web_api_admin_hub_access'),
    path('api/admin/bot-stats/', api_admin_bot_stats, name='questlog_web_api_admin_bot_stats'),

    # Admin: LFG Game Configs
    path('api/admin/lfg-games/', api_admin_lfg_games, name='questlog_web_api_admin_lfg_games'),
    path('api/admin/lfg-games/<int:game_id>/', api_admin_lfg_game_detail, name='questlog_web_api_admin_lfg_game_detail'),

    # Admin: Communities
    path('api/admin/communities/', api_admin_communities, name='questlog_web_api_admin_communities'),
    path('api/admin/communities/<int:community_id>/action/', api_admin_community_action, name='questlog_web_api_admin_community_action'),

    # Admin: Creators + COTW/COTM
    path('api/admin/creators/', api_admin_creators, name='questlog_web_api_admin_creators'),
    path('api/admin/creators/<int:creator_id>/action/', api_admin_creator_action, name='questlog_web_api_admin_creator_action'),
    path('api/admin/creators/rotate-cotw/', api_admin_rotate_cotw, name='questlog_web_api_admin_rotate_cotw'),
    path('api/admin/creators/rotate-cotm/', api_admin_rotate_cotm, name='questlog_web_api_admin_rotate_cotm'),

    # Admin: Steam Search Configs
    path('api/admin/steam-searches/', api_admin_steam_searches, name='questlog_web_api_admin_steam_searches'),
    path('api/admin/steam-searches/<int:search_id>/', api_admin_steam_search_detail, name='questlog_web_api_admin_steam_search_detail'),
    path('api/admin/steam-searches/<int:search_id>/run/', api_admin_run_steam_search, name='questlog_web_api_admin_run_steam_search'),

    # Admin: Found Games
    path('api/admin/found-games/', api_admin_found_games, name='questlog_web_api_admin_found_games'),
    path('api/admin/found-games/<int:game_id>/action/', api_admin_found_game_action, name='questlog_web_api_admin_found_game_action'),

    # Admin: Raffles
    path('api/admin/raffles/', api_admin_raffles, name='questlog_web_api_admin_raffles'),
    path('api/admin/raffles/<int:raffle_id>/', api_admin_raffle_detail, name='questlog_web_api_admin_raffle_detail'),
    path('api/admin/raffles/<int:raffle_id>/pick-winners/', api_admin_raffle_pick_winners, name='questlog_web_api_admin_raffle_pick'),

    # Admin: RSS Feeds
    path('api/admin/rss-feeds/', api_admin_rss_feeds, name='questlog_web_api_admin_rss_feeds'),
    path('api/admin/rss-feeds/validate/', api_admin_validate_rss, name='questlog_web_api_admin_rss_validate'),
    path('api/admin/rss-feeds/<int:feed_id>/', api_admin_rss_feed_detail, name='questlog_web_api_admin_rss_feed_detail'),
    path('api/admin/rss-feeds/<int:feed_id>/fetch-now/', api_admin_rss_feed_fetch_now, name='questlog_web_api_admin_rss_fetch_now'),

    # Admin: Users
    path('api/user-lookup/', api_user_lookup, name='questlog_web_api_user_lookup'),
    path('api/admin/users/', api_admin_users, name='questlog_web_api_admin_users'),
    path('api/admin/tracker-stats/', api_admin_tracker_stats, name='questlog_web_api_admin_tracker_stats'),
    path('api/admin/users/<int:user_id>/action/', api_admin_user_action, name='questlog_web_api_admin_user_action'),

    # Admin: Audit Log
    path('api/admin/audit-log/', api_admin_audit_log, name='questlog_web_api_admin_audit_log'),
    path('api/admin/activity/reverse/', api_admin_activity_reversal, name='questlog_web_api_admin_activity_reversal'),

    # =========================================================================
    # SOCIAL LAYER (QuestLog Network)
    # =========================================================================

    # Public Profiles
    path('u/<str:username>/', public_profile, name='questlog_web_public_profile'),
    path('u/<str:username>/legacy/', public_legacy, name='questlog_web_public_legacy'),
    path('u/<str:username>/followers/', public_profile_followers, name='questlog_web_public_profile_followers'),
    path('u/<str:username>/following/', public_profile_following, name='questlog_web_public_profile_following'),

    # Social Feed
    path('feed/', social_feed, name='questlog_web_feed'),
    path('post/<str:public_id>/', post_detail_page, name='questlog_web_post_detail'),

    # Follow API
    path('api/follow/<int:user_id>/', api_follow, name='questlog_web_api_follow'),
    path('api/followers/<int:user_id>/', api_followers, name='questlog_web_api_followers'),
    path('api/following/<int:user_id>/', api_following, name='questlog_web_api_following'),
    path('api/follow-status/<int:user_id>/', api_follow_status, name='questlog_web_api_follow_status'),

    # Post API
    path('api/posts/', api_posts, name='questlog_web_api_posts'),
    path('api/posts/global/', api_global_posts, name='questlog_web_api_global_posts'),
    path('api/feed/preferences/', api_feed_preferences, name='questlog_web_api_feed_preferences'),
    path('api/posts/<int:post_id>/', api_post_detail, name='questlog_web_api_post_detail'),
    path('api/posts/user/<int:user_id>/', api_user_posts, name='questlog_web_api_user_posts'),

    # Home Activity API
    path('api/activity/', api_recent_activity, name='questlog_web_api_activity'),
    path('api/posts/top/', api_top_posts, name='questlog_web_api_top_posts'),
    path('api/posts/game-tags/', api_post_game_tags, name='questlog_web_api_post_game_tags'),

    # Like API
    path('api/posts/<int:post_id>/pin/', api_post_pin, name='questlog_web_api_post_pin'),
    path('api/posts/<int:post_id>/like/', api_post_like, name='questlog_web_api_post_like'),
    path('api/posts/<int:post_id>/edit/', api_post_edit, name='questlog_web_api_post_edit'),
    path('api/posts/<int:post_id>/edit-history/', api_post_edit_history, name='questlog_web_api_post_edit_history'),

    # Share API (HP tracking)
    path('api/posts/<int:post_id>/share/', api_post_share, name='questlog_web_api_post_share'),

    # Comment API
    path('api/posts/<int:post_id>/comments/', api_comments, name='questlog_web_api_comments'),
    path('api/comments/<int:comment_id>/', api_comment_detail, name='questlog_web_api_comment_detail'),
    path('api/comments/<int:comment_id>/like/', api_comment_like, name='questlog_web_api_comment_like'),

    # Image Upload API
    path('api/upload/image/', api_upload_image, name='questlog_web_api_upload_image'),
    path('api/upload/avatar/', api_upload_avatar, name='questlog_web_api_upload_avatar'),
    path('api/upload/banner/', api_upload_banner, name='questlog_web_api_upload_banner'),
    path('api/upload/community/<int:community_id>/icon/', api_upload_community_icon, name='questlog_web_api_upload_community_icon'),
    path('api/upload/community/<int:community_id>/banner/', api_upload_community_banner, name='questlog_web_api_upload_community_banner'),

    # GIF Search API (Tenor proxy)
    path('api/gifs/search/', api_gif_search, name='questlog_web_api_gif_search'),
    path('api/gifs/trending/', api_gif_trending, name='questlog_web_api_gif_trending'),
    path('api/emoji/', api_custom_emoji_list, name='questlog_web_api_custom_emoji'),

    # Notification API
    path('api/notifications/', api_notifications, name='questlog_web_api_notifications'),
    path('api/notifications/count/', api_notification_count, name='questlog_web_api_notification_count'),
    path('api/notifications/read/', api_notifications_mark_read, name='questlog_web_api_notifications_read'),
    path('api/notifications/clear/', api_notifications_clear_all, name='questlog_web_api_notifications_clear'),
    path('api/notifications/<int:notification_id>/read/', api_notification_mark_read, name='questlog_web_api_notification_read'),

    # Block API
    path('api/block/<int:user_id>/', api_block, name='questlog_web_api_block'),
    path('api/blocks/', api_block_list, name='questlog_web_api_block_list'),

    # Profile Update API
    path('api/profile/update/', api_profile_update, name='questlog_web_api_profile_update'),
    path('api/profile/pull-avatar/', api_pull_avatar, name='questlog_web_api_pull_avatar'),
    path('api/profile/steam-prefs/', api_save_steam_prefs, name='questlog_web_api_steam_prefs'),
    path('api/me/now-playing/', api_me_now_playing, name='questlog_web_api_now_playing'),
    path('api/u/<str:username>/now-playing/', api_user_now_playing, name='questlog_web_api_user_now_playing'),
    path('api/profile/user-prefs/', api_save_user_prefs, name='questlog_web_api_user_prefs'),
    path('api/invite/',             api_invite_link,    name='questlog_web_api_invite'),

    # Listener SSO + API
    path('listener/auth/',                   listener_auth_page,          name='listener_auth_page'),
    path('api/listener/auth/exchange/',      api_listener_auth_exchange,  name='api_listener_auth_exchange'),
    path('api/listener/generate-key/',       api_listener_generate_key,   name='api_listener_generate_key'),
    path('api/listener/runs/',               api_listener_runs,           name='api_listener_runs'),

    # QuestLink PKCE device authentication and signed simulator transport
    path('api/questlink/auth/exchange/', api_questlink_auth_exchange, name='api_questlink_auth_exchange'),
    path('api/questlink/devices/', api_questlink_devices, name='api_questlink_devices'),
    path('api/questlink/devices/revoke-all/', api_questlink_account_devices_revoke_all, name='api_questlink_devices_revoke_all'),
    path('api/questlink/devices/<str:device_id>/revoke/', api_questlink_account_device_revoke, name='api_questlink_account_device_revoke'),
    path('v1/questlink/tickets/next', api_questlink_ticket_next, name='api_questlink_ticket_next'),
    path('v1/questlink/receipts', api_questlink_receipts, name='api_questlink_receipts'),
    path('v1/questlink/devices/revoke', api_questlink_device_revoke, name='api_questlink_device_revoke'),

    # Desktop app profile + builds (API key auth)
    path('api/soulslike/desktop/profile/',          api_sl_desktop_profile,         name='api_sl_desktop_profile'),
    path('api/soulslike/desktop/builds/',                        api_sl_builds_desktop,          name='api_sl_builds_desktop'),
    path('api/soulslike/desktop/builds/<int:build_id>/delete/', api_sl_build_delete_desktop,    name='api_sl_build_delete_desktop'),
    path('api/soulslike/desktop/builds/<str:build_ref>/history/', api_sl_build_history_desktop, name='api_sl_build_history_desktop'),
    path('api/soulslike/desktop/builds/<str:build_ref>/', api_sl_build_detail_desktop, name='api_sl_build_detail_desktop'),
    path('api/soulslike/desktop/session/create/',   api_sl_desktop_session_create,  name='api_sl_desktop_session_create'),
    path('api/soulslike/session/<str:token>/overlay-theme/', api_sl_encounter_overlay_theme, name='api_sl_encounter_overlay_theme'),

    # Embed Validation API
    path('api/embed/validate/', api_validate_embed, name='questlog_web_api_validate_embed'),

    # Admin Social Moderation
    path('api/admin/social-posts/', api_admin_posts, name='questlog_web_api_admin_posts'),
    path('api/admin/social-posts/<int:post_id>/action/', api_admin_post_action, name='questlog_web_api_admin_post_action'),
    path('api/admin/social-comments/<int:comment_id>/action/', api_admin_comment_action, name='questlog_web_api_admin_comment_action'),

    # Admin Games We Play Tracker
    path('admin/games-tracker/', admin_games_tracker, name='questlog_web_admin_games_tracker'),
    path('admin/quest-control/', admin_quest_control, name='questlog_web_admin_quest_control'),
    path('api/admin/site-activity/games/', api_admin_site_activity_games, name='questlog_web_api_admin_site_activity_games'),
    path('api/admin/site-activity/games/<int:game_id>/', api_admin_site_activity_games, name='questlog_web_api_admin_site_activity_game_detail'),
    path('api/admin/site-activity/roles/', api_admin_site_activity_roles, name='questlog_web_api_admin_site_activity_roles'),
    path('api/admin/site-activity/roles/<int:role_id>/', api_admin_site_activity_roles, name='questlog_web_api_admin_site_activity_role_detail'),
    path('api/admin/site-activity/fluxer-roles/', api_admin_site_activity_fluxer_roles, name='questlog_web_api_admin_site_activity_fluxer_roles'),
    path('api/admin/site-activity/fluxer-roles/<int:role_id>/', api_admin_site_activity_fluxer_roles, name='questlog_web_api_admin_site_activity_fluxer_role_detail'),

    # Admin: Emergency Maintenance Mode
    path('api/admin/maintenance/toggle/', api_admin_maintenance, name='questlog_web_api_admin_maintenance'),
    path('api/admin/maintenance/status/', api_admin_maintenance_status, name='questlog_web_api_admin_maintenance_status'),
    path('api/admin/logins/toggle/', api_admin_toggle_logins, name='questlog_web_api_admin_toggle_logins'),
    path('api/admin/logins/status/', api_admin_logins_status, name='questlog_web_api_admin_logins_status'),

    # Admin: Flairs
    path('api/admin/flairs/', api_admin_flairs, name='questlog_web_api_admin_flairs'),
    path('api/admin/flairs/<int:flair_id>/', api_admin_flair_detail, name='questlog_web_api_admin_flair_detail'),

    # Admin: Rank Titles
    path('api/admin/rank-titles/', api_admin_rank_titles, name='questlog_web_api_admin_rank_titles'),
    path('api/admin/rank-titles/<int:title_id>/', api_admin_rank_title_detail, name='questlog_web_api_admin_rank_title_detail'),

    # Admin: XP Leaderboard
    path('api/admin/xp-leaderboard/', api_admin_xp_leaderboard, name='questlog_web_api_admin_xp_leaderboard'),

    # Admin: Server Rotation Polls
    path('api/admin/server-polls/', api_admin_server_polls, name='questlog_web_api_admin_server_polls'),
    path('api/admin/server-polls/<int:poll_id>/', api_admin_server_poll_detail, name='questlog_web_api_admin_server_poll_detail'),
    path('api/admin/server-polls/<int:poll_id>/options/', api_admin_server_poll_option, name='questlog_web_api_admin_server_poll_option'),
    path('api/admin/server-polls/<int:poll_id>/options/<int:option_id>/', api_admin_server_poll_option_detail, name='questlog_web_api_admin_server_poll_option_detail'),
    path('api/admin/server-polls/<int:poll_id>/declare-winner/', api_admin_server_poll_declare_winner, name='questlog_web_api_admin_server_poll_winner'),
    path('api/admin/steam-game-search/', api_admin_steam_game_search, name='questlog_web_api_admin_steam_game_search'),

    # Server Rotation Poll (public)
    path('api/polls/active/', api_active_poll, name='questlog_web_api_active_poll'),
    path('api/polls/<int:poll_id>/vote/', api_poll_vote, name='questlog_web_api_poll_vote'),

    # Flair (user-facing)
    path('api/flairs/', api_flairs, name='questlog_web_api_flairs'),
    path('api/flairs/<int:flair_id>/buy/', api_flair_buy, name='questlog_web_api_flair_buy'),
    path('api/flairs/<int:flair_id>/equip/', api_flair_equip, name='questlog_web_api_flair_equip'),
    path('api/flairs/unequip/', api_flair_equip, {'flair_id': 0}, name='questlog_web_api_flair_unequip'),

    # =========================================================================
    # PRIVACY / GDPR
    # =========================================================================
    path('api/privacy/data-summary/', api_privacy_data_summary, name='questlog_web_api_privacy_summary'),
    path('api/privacy/export/', api_privacy_export, name='questlog_web_api_privacy_export'),
    path('api/privacy/delete/', api_privacy_delete, name='questlog_web_api_privacy_delete'),

    # =========================================================================
    # LEGACY
    # =========================================================================
    path('legacy/', legacy_page, name='questlog_web_legacy'),
    path('legacy/hall/', legacy_hall, name='questlog_web_legacy_hall'),
    path('legacy/nominate/', legacy_nominate, name='questlog_web_legacy_nominate'),
    path('api/legacy/nominate/', api_legacy_nominate, name='questlog_web_api_legacy_nominate'),
    path('api/internal/close-nominations/', api_internal_close_nominations, name='questlog_web_api_close_nominations'),

    # GIVEAWAYS
    # =========================================================================
    path('giveaways/', giveaways_page, name='questlog_web_giveaways'),
    path('api/giveaways/', api_giveaways, name='questlog_web_api_giveaways'),
    path('api/giveaways/<int:giveaway_id>/enter/', api_giveaway_enter, name='questlog_web_api_giveaway_enter'),

    # Admin: Giveaways
    path('api/admin/giveaways/', api_admin_giveaways, name='questlog_web_api_admin_giveaways'),
    path('api/admin/giveaways/<int:giveaway_id>/', api_admin_giveaway_detail, name='questlog_web_api_admin_giveaway_detail'),
    path('api/admin/giveaways/<int:giveaway_id>/launch/', api_admin_giveaway_launch, name='questlog_web_api_admin_giveaway_launch'),
    path('api/admin/giveaways/<int:giveaway_id>/close/', api_admin_giveaway_close, name='questlog_web_api_admin_giveaway_close'),
    path('api/admin/giveaways/<int:giveaway_id>/pick-winner/', api_admin_giveaway_pick_winner, name='questlog_web_api_admin_giveaway_winner'),

    # =========================================================================
    # FLUXER WEBHOOKS (Admin global config)
    # =========================================================================
    path('api/admin/fluxer-webhooks/', api_admin_fluxer_webhooks, name='questlog_web_api_admin_fluxer_webhooks'),
    path('api/admin/fluxer-webhooks/<int:config_id>/', api_admin_fluxer_webhook_detail, name='questlog_web_api_admin_fluxer_webhook_detail'),
    path('api/admin/fluxer-webhooks/<int:config_id>/test/', api_admin_fluxer_webhook_test, name='questlog_web_api_admin_fluxer_webhook_test'),
    path('api/admin/fluxer-guilds/', api_admin_fluxer_guilds, name='questlog_web_api_admin_fluxer_guilds'),
    path('api/admin/signup-log-config/', api_admin_signup_log_config, name='questlog_web_api_admin_signup_log_config'),
    path('api/admin/staff-board/', api_admin_staff_board, name='questlog_web_api_admin_staff_board'),
    path('api/admin/staff-board/publish/', api_admin_staff_board_publish, name='questlog_web_api_admin_staff_board_publish'),
    path('api/admin/staff-board/<str:platform>/<str:guild_id>/assets/', api_admin_staff_board_assets, name='questlog_web_api_admin_staff_board_assets'),
    path('api/admin/broadcast-users/', api_admin_broadcast_users, name='questlog_web_api_admin_broadcast_users'),
    path('api/admin/broadcast-users/<int:user_id>/', api_admin_broadcast_user_detail, name='questlog_web_api_admin_broadcast_user_detail'),

    # Admin: Fluxer Network Subscribers (all communities subscribed via bot)
    path('api/admin/fluxer-subscribers/', api_admin_fluxer_subscribers, name='questlog_web_api_admin_fluxer_subscribers'),
    path('api/admin/fluxer-subscribers/<int:config_id>/', api_admin_fluxer_subscriber_detail, name='questlog_web_api_admin_fluxer_subscriber_detail'),
    path('api/admin/fluxer-subscribers/<int:config_id>/detail/', api_admin_fluxer_guild_detail, name='questlog_web_api_admin_fluxer_guild_detail'),
    path('api/admin/fluxer-guild/<str:guild_id>/channels/', api_admin_fluxer_guild_channels, name='questlog_web_api_admin_fluxer_guild_channels'),
    path('api/admin/fluxer-guild/<str:guild_id>/roles/', api_admin_fluxer_guild_roles, name='questlog_web_api_admin_fluxer_guild_roles'),
    path('api/admin/discord-guild/<str:guild_id>/channels/', api_admin_discord_guild_channels, name='questlog_web_api_admin_discord_guild_channels'),

    # =========================================================================
    # EARLY ACCESS INVITE CODES
    # =========================================================================
    path('api/admin/invite-codes/', api_admin_invite_codes, name='questlog_web_api_admin_invite_codes'),
    path('api/admin/invite-codes/bulk-revoke/', api_admin_invite_codes_bulk_revoke, name='questlog_web_api_admin_invite_codes_bulk_revoke'),
    path('api/admin/invite-codes/<int:code_id>/', api_admin_invite_code_detail, name='questlog_web_api_admin_invite_code_detail'),

    # =========================================================================
    # UNIFIED SERVER DASHBOARD (Discord and Fluxer)
    # Discord aliases live in app/urls.py as ql/dashboard/discord/<guild_id>/
    path('dashboard/', unified_dashboard, name='questlog_web_dashboard'),

    # Fluxer Guild owns its per-guild dashboard pages and APIs.
    *fluxer_dashboard_urlpatterns,

    # Shared community network bot configurations remain platform-owned.
    path('api/dashboard/bot-configs/', api_bot_dashboard_configs, name='questlog_web_api_bot_configs'),
    path('api/dashboard/bot-configs/<int:config_id>/', api_bot_dashboard_config_detail, name='questlog_web_api_bot_config_detail'),

    # =========================================================================
    # INTERNAL BOT API (called by bots, not browsers)
    # =========================================================================
    path('api/internal/bot-config/', api_internal_bot_config, name='questlog_web_api_internal_bot_config'),
    path('api/internal/lfg/<int:lfg_id>/broadcast/', api_internal_broadcast_lfg, name='questlog_web_api_internal_broadcast_lfg'),
    path('api/internal/guild-names/', api_internal_guild_names, name='questlog_web_api_internal_guild_names'),
    path('api/internal/guild-roles/', api_internal_guild_roles, name='questlog_web_api_internal_guild_roles'),
    path('api/internal/guild-sync/', api_internal_guild_sync, name='questlog_web_api_internal_guild_sync'),
    path('api/internal/guild-remove/', api_internal_guild_remove, name='questlog_web_api_internal_guild_remove'),
    path('api/internal/guild-actions/', api_internal_guild_actions_pending, name='questlog_web_api_internal_guild_actions_pending'),
    path('api/internal/guild-actions/<int:action_id>/done/', api_internal_guild_action_done, name='questlog_web_api_internal_guild_action_done'),
    path('api/internal/quest-control/server/', api_internal_quest_control_server, name='questlog_web_api_internal_quest_control_server'),
    path('api/internal/bridge/relay/', api_internal_bridge_relay, name='questlog_web_api_internal_bridge_relay'),
    path('api/internal/bridge/pending/<str:platform>/', api_internal_bridge_pending, name='questlog_web_api_internal_bridge_pending'),
    path('api/internal/bridge/message-map/', api_internal_bridge_message_map, name='questlog_web_api_internal_bridge_message_map'),
    path('api/internal/bridge/thread-map/', api_internal_bridge_thread_map, name='questlog_web_api_internal_bridge_thread_map'),
    path('api/internal/bridge/reaction/', api_internal_bridge_reaction, name='questlog_web_api_internal_bridge_reaction'),
    path('api/internal/bridge/pending-reactions/<str:platform>/', api_internal_bridge_pending_reactions, name='questlog_web_api_internal_bridge_pending_reactions'),
    path('api/internal/bridge/delete/', api_internal_bridge_delete, name='questlog_web_api_internal_bridge_delete'),
    path('api/internal/bridge/pending-deletions/<str:platform>/', api_internal_bridge_pending_deletions, name='questlog_web_api_internal_bridge_pending_deletions'),
    path('api/internal/bridge/edit/', api_internal_bridge_edit, name='questlog_web_api_internal_bridge_edit'),
    path('api/internal/bridge/pending-edits/<str:platform>/', api_internal_bridge_pending_edits, name='questlog_web_api_internal_bridge_pending_edits'),
    path('api/internal/bridge/typing/', api_internal_bridge_typing, name='questlog_web_api_internal_bridge_typing'),

    # Private SYNAPSE routes are added only when that separately deployed
    # module is present. Its absence must not prevent the public site booting.
    *_private_synapse_patterns,

    # =========================================================================
    # HERO SUBSCRIPTION (Stripe)
    # =========================================================================
    path('hero/', hero_subscribe, name='questlog_web_hero_subscribe'),
    path('hero/return/', hero_return, name='questlog_web_hero_return'),
    path('hero/success/', hero_success, name='questlog_web_hero_success'),
    path('credits/', lambda req: redirect('/hero/#credits'), name='questlog_web_credits'),
    path('api/billing/checkout/', api_hero_checkout, name='questlog_web_api_hero_checkout'),
    path('api/billing/webhook/', api_stripe_webhook, name='questlog_web_api_stripe_webhook'),
    path('api/billing/portal/', hero_portal, name='questlog_web_hero_portal'),

    # =========================================================================
    # ADMIN: HERO SUBSCRIBERS + BOT NETWORK + BRIDGE
    # =========================================================================
    path('api/admin/hero-subscribers/', api_admin_hero_subscribers, name='questlog_web_api_admin_hero_subscribers'),
    path('api/admin/bot-network/', api_admin_bot_network, name='questlog_web_api_admin_bot_network'),
    path('api/admin/bridge-configs/', api_admin_bridge_configs, name='questlog_web_api_admin_bridge_configs'),
    path('api/admin/bridge-configs/<int:config_id>/', api_admin_bridge_config_detail, name='questlog_web_api_admin_bridge_config_detail'),
    path('api/admin/emoji/', api_admin_emoji, name='questlog_web_api_admin_emoji'),
    path('api/admin/emoji/<int:emoji_id>/', api_admin_emoji_detail, name='questlog_web_api_admin_emoji_detail'),
    path('api/admin/testimonials/', api_admin_testimonials, name='questlog_web_api_admin_testimonials'),
    path('api/admin/testimonials/<int:testimonial_id>/', api_admin_testimonial_detail, name='questlog_web_api_admin_testimonial_detail'),
    path('api/testimonials/', api_public_testimonials, name='questlog_web_api_testimonials'),
    path('whats-new/', page_whats_new, name='questlog_web_whats_new'),
    path('api/announcements/', api_announcements_latest, name='questlog_web_api_announcements_latest'),
    path('api/admin/announcements/', api_admin_announcements, name='questlog_web_api_admin_announcements'),
    path('api/admin/announcements/<int:ann_id>/', api_admin_announcement_detail, name='questlog_web_api_admin_announcement_detail'),
    path('feedback/', page_feedback, name='questlog_web_feedback'),
    path('api/feedback/', api_submit_feedback, name='questlog_web_api_feedback'),
    path('api/my-feedback/', api_my_feedback, name='questlog_web_api_my_feedback'),
    path('api/admin/feedback/', api_admin_feedback, name='questlog_web_api_admin_feedback'),
    path('api/admin/feedback/<int:feedback_id>/', api_admin_feedback_detail, name='questlog_web_api_admin_feedback_detail'),
    path('api/admin/feedback-settings/', api_admin_feedback_settings, name='questlog_web_api_admin_feedback_settings'),
    path('api/calendar/game-nights/', api_calendar_game_nights, name='questlog_web_api_calendar_game_nights'),
    path('api/calendar/lfg-events/', api_calendar_lfg_events, name='questlog_web_api_calendar_lfg_events'),

    # =========================================================================
    # ESO Build System
    *eso_questlog_urlpatterns,

    # Friend-only Direct Messages (optional E2EE)
    path('messages/',                                    messages_inbox,           name='questlog_web_messages'),
    path('messages/<int:conversation_id>/',              messages_thread,          name='questlog_web_messages_thread'),
    path('messages/new/<int:to_user_id>/',               messages_new,             name='questlog_web_messages_new'),
    path('play-together/request/<int:to_user_id>/',      play_together_request_new, name='questlog_web_play_together_request_new'),
    path('play-together/requests/<slug:token>/',          play_together_request_detail, name='questlog_web_play_together_request'),
    path('api/dm/keys/setup/',                           api_dm_setup_keys,        name='questlog_web_api_dm_setup_keys'),
    path('api/dm/keys/recovery/',                        api_dm_get_encrypted_key, name='questlog_web_api_dm_get_encrypted_key'),
    path('api/dm/pubkey/<int:user_id>/',                 api_dm_get_pubkey,        name='questlog_web_api_dm_get_pubkey'),
    path('api/dm/send/',                                 api_dm_send,              name='questlog_web_api_dm_send'),
    path('api/dm/inbox/',                                api_dm_inbox,             name='questlog_web_api_dm_inbox'),
    path('api/dm/unread/',                               api_dm_unread_count,      name='questlog_web_api_dm_unread'),
    path('api/dm/suggestions/',                          api_dm_suggestions,       name='questlog_web_api_dm_suggestions'),
    path('api/dm/<int:conversation_id>/messages/',       api_dm_messages,          name='questlog_web_api_dm_messages'),
    path('api/dm/<int:conversation_id>/poll/',           api_dm_poll,              name='questlog_web_api_dm_poll'),
    path('api/dm/message/<int:message_id>/delete/',      api_dm_delete_message,    name='questlog_web_api_dm_delete'),
]
