from django.contrib import messages
from django.contrib.auth import logout

from .models import Membership


class MembershipMiddleware:
    """Hängt den Zugang des angemeldeten Kontos zum aktuellen Mandanten an die Anfrage.

    Wird ein Zugang gesperrt oder entzogen, während jemand angemeldet ist,
    wird die Sitzung bei der nächsten Anfrage beendet.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.membership = None
        tenant = getattr(request, "tenant", None)
        if tenant is not None and request.user.is_authenticated:
            membership = Membership.objects.filter(user=request.user, tenant=tenant).first()
            if membership is None or not membership.is_active:
                logout(request)
                messages.warning(request, "Deine Sitzung wurde beendet, weil dein Zugang nicht mehr aktiv ist.")
            else:
                request.membership = membership
        return self.get_response(request)
