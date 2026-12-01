from pathlib import Path

from django.conf import settings
from django.http import Http404, FileResponse
from django.views.decorators.http import require_safe


@require_safe
def foreverdb_verification(request):
    if request.get_host().partition(":")[0].lower() != settings.QUESTLOG_DOMAIN.lower():
        raise Http404
    proof = Path(__file__).with_name("data") / "foreverdb.txt"
    return FileResponse(proof.open("rb"), content_type="text/plain; charset=utf-8")
