import time

from django.utils import timezone

from .models import UserProfile

LAST_SEEN_INTERVAL = 300  # seconds between last_seen writes per session


class LastSeenMiddleware:
    """Record when signed-in users were last active, at most once per interval."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        user = getattr(request, 'user', None)
        if user is not None and user.is_authenticated and not request.path.startswith(('/static/', '/media/')):
            now = time.time()
            if now - request.session.get('last_seen_ts', 0) >= LAST_SEEN_INTERVAL:
                UserProfile.objects.filter(user_id=user.pk).update(last_seen=timezone.now())
                request.session['last_seen_ts'] = now
        return response
