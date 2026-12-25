from django.contrib import admin
from django.contrib.admin.forms import AdminAuthenticationForm
from django.urls import include, path

from accounts import views as account_views
from accounts.forms import ThrottledLoginMixin
from catalog import views as catalog_views
from shop import views as shop_views


class ThrottledAdminAuthenticationForm(ThrottledLoginMixin, AdminAuthenticationForm):
    pass


# Technische Systemverwaltung für Superuser. Der Shop selbst wird unter /manage/ verwaltet.
admin.site.site_header = "Teamkluft – Systemverwaltung"
admin.site.site_title = "Systemverwaltung"
admin.site.index_title = "Konten und Daten"
admin.site.site_url = "/"
admin.site.login_form = ThrottledAdminAuthenticationForm

urlpatterns = [
    path("", shop_views.home, name="home"),
    path("products/<int:pk>/", catalog_views.product_detail, name="product_detail"),
    path("", include("orders.urls")),
    path("account/", include("accounts.urls")),
    path("setup/", account_views.setup_view, name="setup"),
    path("manage/", include("backoffice.urls")),
    path("admin/", admin.site.urls),
    path("privacy/", shop_views.privacy, name="privacy"),
    path("imprint/", shop_views.imprint, name="imprint"),
    path("media/<path:path>", shop_views.media, name="media"),
    path("favicon.ico", shop_views.favicon, name="favicon"),
]
