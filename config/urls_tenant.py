"""URLs für die Shop-Seiten eines Mandanten (<slug>.<BASE_DOMAIN>)."""

from django.conf import settings
from django.conf.urls.static import static
from django.urls import include, path

from tenants import views as tenant_views

urlpatterns = [
    path("", tenant_views.home, name="home"),
    path("account/", include("accounts.urls")),
    path("manage/", include("backoffice.urls")),
    path("privacy/", tenant_views.privacy, name="privacy"),
    path("imprint/", tenant_views.imprint, name="imprint"),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
