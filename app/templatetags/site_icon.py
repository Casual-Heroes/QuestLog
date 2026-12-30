"""Resolve the active QuestLog icon for shared page chrome."""
from django import template

from app.questlog_web.site_icon import icon_url

register = template.Library()
register.simple_tag(icon_url, name='questlog_icon')
