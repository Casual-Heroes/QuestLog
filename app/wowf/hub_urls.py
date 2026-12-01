from django.urls import path

from . import character_views, hub_views

urlpatterns = [
    path("", hub_views.mmo_hub, name="questlog_mmo_hub"),
    path("wow-forever/", hub_views.wow_forever, name="questlog_wow_forever"),
    path("wow-forever/alfador-wow/", hub_views.wow_alfador, name="questlog_wow_alfador"),
    path("wow-forever/quests/", hub_views.wow_quests, name="questlog_wow_quests"),
    path("wow-forever/my-character/", character_views.character, name="questlog_wow_character"),
    path("wow-forever/my-character/connect/", character_views.connect, name="questlog_wow_character_connect"),
    path("wow-forever/my-character/callback/", character_views.callback, name="questlog_wow_character_callback"),
    path("wow-forever/my-character/select/", character_views.select_character, name="questlog_wow_character_select"),
    path("wow-forever/my-character/disconnect/", character_views.disconnect, name="questlog_wow_character_disconnect"),
]
