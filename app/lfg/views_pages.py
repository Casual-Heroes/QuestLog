"""App-owned delegates for Play Together pages and mutations."""

from functools import wraps

from app.questlog_web import views_pages as legacy_views


def _delegate(target):
    @wraps(target)
    def delegated(*args, **kwargs):
        return target(*args, **kwargs)

    delegated.__module__ = __name__
    return delegated


lfg_browse = _delegate(legacy_views.lfg_browse)
lfg_calendar = _delegate(legacy_views.lfg_calendar)
lfg_create = _delegate(legacy_views.lfg_create)
lfg_my_groups = _delegate(legacy_views.lfg_my_groups)
lfg_group_detail = _delegate(legacy_views.lfg_group_detail)
lfg_group_detail_token = _delegate(legacy_views.lfg_group_detail_token)
lfg_join = _delegate(legacy_views.lfg_join)
lfg_leave = _delegate(legacy_views.lfg_leave)
lfg_edit = _delegate(legacy_views.lfg_edit)
lfg_update_member = _delegate(legacy_views.lfg_update_member)
lfg_delete = _delegate(legacy_views.lfg_delete)
lfg_kick = _delegate(legacy_views.lfg_kick)
lfg_set_co_leader = _delegate(legacy_views.lfg_set_co_leader)
api_calendar_lfg_events = _delegate(legacy_views.api_calendar_lfg_events)
