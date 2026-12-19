"""URLs für die Shop-Seiten eines Mandanten (<slug>.<BASE_DOMAIN>)."""

from django.urls import include, path

from catalog import views as catalog_views
from tenants import views as tenant_views

urlpatterns = [
    path("", tenant_views.home, name="home"),
    path("products/<int:pk>/", catalog_views.product_detail, name="product_detail"),
    path("", include("orders.urls")),
    path("account/", include("accounts.urls")),
    path("manage/", include("backoffice.urls")),
    path("privacy/", tenant_views.privacy, name="privacy"),
    path("imprint/", tenant_views.imprint, name="imprint"),
    path("media/<path:path>", tenant_views.media, name="media"),
]
