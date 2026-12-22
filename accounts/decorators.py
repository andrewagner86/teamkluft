from functools import wraps

from django.contrib.auth.views import redirect_to_login


def member_required(view):
    """Nur für angemeldete, freigeschaltete Konten.

    Die AccessMiddleware meldet nicht freigeschaltete Konten bereits ab,
    daher reicht hier die Prüfung auf die Anmeldung.
    """

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not (request.user.is_authenticated and request.user.is_member):
            return redirect_to_login(request.get_full_path())
        return view(request, *args, **kwargs)

    return wrapper
