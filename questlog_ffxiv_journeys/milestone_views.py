"""Private Tracker milestone routes. Browser readback uses the owner Journey."""
import time

from app.alfador_tracker.enrollment_views import body
from app.alfador_tracker.protocol import SCOPES
from app.alfador_tracker.views import endpoint
from . import milestones


@endpoint(["GET"], scope=SCOPES[2])
def discover(request, db, principal, journey_id):
    return milestones.discover(db, principal, journey_id, int(time.time()))


@endpoint(["GET", "POST"], scope=SCOPES[2], body_max=8192)
def collection(request, db, principal, journey_id):
    now = int(time.time())
    if request.method == "POST":
        return milestones.write(db, principal, journey_id, body(request), now)
    return milestones.read(db, principal, journey_id, now)
