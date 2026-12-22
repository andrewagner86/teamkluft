from django.contrib import messages
from django.contrib.auth import logout


class AccessMiddleware:
    """Beendet die Sitzung, wenn ein Konto nicht mehr freigeschaltet ist.

    Wird ein Konto gesperrt, während jemand angemeldet ist, ist er bei der
    nächsten Anfrage abgemeldet. Die Systemverwaltung unter /admin/ regelt
    ihren Zugang selbst über `is_staff`.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path.startswith("/admin/"):
            return self.get_response(request)
        if request.user.is_authenticated and not request.user.is_member:
            logout(request)
            messages.warning(request, "Deine Sitzung wurde beendet, weil dein Zugang nicht mehr aktiv ist.")
        return self.get_response(request)
