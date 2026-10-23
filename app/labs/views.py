"""QuestLog Labs catalogue and access boundary."""

from django.shortcuts import render

from app.questlog_web.helpers import add_web_user_context, web_login_required
from .policy import labs_catalog_for, labs_required


@web_login_required
@add_web_user_context
@labs_required
def labs_home(request):
    return render(request, "questlog_web/labs.html", {
        "web_user": request.web_user,
        "active_page": "labs",
        "labs_catalog": labs_catalog_for(request.web_user),
    })
