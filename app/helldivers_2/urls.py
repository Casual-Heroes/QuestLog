"""Public routes owned by the Helldivers 2 application."""

from django.urls import path

from .views import (
    helldivers_2_armory,
    helldivers_2_builder,
    helldivers_2_command_center,
    helldivers_2_destroyer,
    helldivers_2_embed,
    helldivers_2_hub,
    helldivers_2_planetary_database,
    helldivers_2_war_records,
)


urlpatterns = [
    path("", helldivers_2_hub, name="questlog_web_helldivers_2"),
    path("command/", helldivers_2_command_center, name="questlog_web_helldivers_2_command"),
    path("planets/", helldivers_2_planetary_database, name="questlog_web_helldivers_2_planets"),
    path("builder/", helldivers_2_builder, name="questlog_web_helldivers_2_builder"),
    path("armory/", helldivers_2_armory, name="questlog_web_helldivers_2_armory"),
    path("destroyer/", helldivers_2_destroyer, name="questlog_web_helldivers_2_destroyer"),
    path("war-records/", helldivers_2_war_records, name="questlog_web_helldivers_2_war_records"),
    path("embed/", helldivers_2_embed, name="questlog_web_helldivers_2_embed"),
]
