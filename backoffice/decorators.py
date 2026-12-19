from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied


def tenant_admin_required(view):
    """Nur für angemeldete Konten mit aktivem Admin-Zugang zum aktuellen Mandanten."""

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        membership = getattr(request, "membership", None)
        if membership is None or not membership.is_tenant_admin:
            raise PermissionDenied
        return view(request, *args, **kwargs)

    return wrapper
