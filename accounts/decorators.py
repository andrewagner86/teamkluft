from functools import wraps

from django.contrib.auth.views import redirect_to_login


def member_required(view):
    """Nur für angemeldete Konten mit aktivem Zugang zum aktuellen Mandanten.

    Die MembershipMiddleware meldet Konten ohne aktiven Zugang bereits ab,
    daher reicht hier die Prüfung auf `request.membership`.
    """

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if getattr(request, "membership", None) is None:
            return redirect_to_login(request.get_full_path())
        return view(request, *args, **kwargs)

    return wrapper
