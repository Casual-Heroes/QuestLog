from django.shortcuts import render

from app.views import get_fluxer_activity


def eso_page(request):
    from app.questlog_web.helpers import get_web_user
    web_user = get_web_user(request)
    eso_data = {"total": "-", "online": "-", "active": "-"}
    try:
        all_activity = get_fluxer_activity()
        raw = all_activity.get("ESO", {})
        eso_data["total"]  = int(raw["total"])  if str(raw.get("total",  "")).isdigit() else "-"
        eso_data["online"] = int(raw["online"]) if str(raw.get("online", "")).isdigit() else "-"
        eso_data["active"] = int(raw["active"]) if str(raw.get("active", "")).isdigit() else "-"
    except Exception:
        pass
    return render(request, "eso.html", {"eso_activity": eso_data, "web_user": web_user, "active_page": "eso"})
