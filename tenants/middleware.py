from django.conf import settings
from django.http import Http404, HttpResponse

from .context import tenant_context
from .models import Tenant

HEALTH_PATH = "/healthz"


def split_host(host: str):
    """Gibt die Subdomain unterhalb von BASE_DOMAIN zurück, sonst None."""
    host = host.split(":", 1)[0].lower().rstrip(".")
    suffix = f".{settings.BASE_DOMAIN}"
    if not host.endswith(suffix):
        return None
    sub = host[: -len(suffix)]
    if not sub or "." in sub:
        return None
    return sub


class TenantMiddleware:
    """Ermittelt anhand der Subdomain den Mandanten der Anfrage.

    - <SYSTEM_SUBDOMAIN>.<BASE_DOMAIN>: Systemadmin, eigene URLs, kein Mandant
    - <slug>.<BASE_DOMAIN>: Shop des Mandanten
    - alles andere: 404
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # Health-Check für Docker, unabhängig vom Host.
        if request.path == HEALTH_PATH:
            return HttpResponse("ok", content_type="text/plain")

        sub = split_host(request.get_host())
        if sub is None:
            raise Http404("Kein Shop unter dieser Adresse.")

        if sub == settings.SYSTEM_SUBDOMAIN:
            request.tenant = None
            request.urlconf = "config.urls_system"
            return self.get_response(request)

        tenant = Tenant.objects.filter(slug=sub, is_active=True).first()
        if tenant is None:
            raise Http404("Kein Shop unter dieser Adresse.")

        request.tenant = tenant
        with tenant_context(tenant):
            return self.get_response(request)
