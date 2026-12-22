from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied


def admin_required(view):
    """Nur für angemeldete, freigeschaltete Konten mit der Rolle Admin."""

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not request.user.is_shop_admin:
            raise PermissionDenied
        return view(request, *args, **kwargs)

    return wrapper
