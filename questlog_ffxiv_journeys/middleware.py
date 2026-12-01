"""Use Tracker authorization for native FFXIV Journey requests."""
from app.questlog_web.hub_access import HubAccessMiddleware

NATIVE_TRACKER_NAMESPACE = 'ffxiv_native_tracker'


class FFXIVJourneyHubAccessMiddleware(HubAccessMiddleware):
    def process_view(self, request, view_func, view_args, view_kwargs):
        match = request.resolver_match
        if match and match.namespace == NATIVE_TRACKER_NAMESPACE:
            # Native routes enforce Tracker scopes and the owner pilot in the
            # view. Browser approval and Journey pages use the usual hub gate.
            return None
        return super().process_view(request, view_func, view_args, view_kwargs)
