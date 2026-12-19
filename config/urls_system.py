"""URLs für den Systemadmin (<SYSTEM_SUBDOMAIN>.<BASE_DOMAIN>)."""

from django.contrib import admin
from django.contrib.admin.forms import AdminAuthenticationForm
from django.urls import path
from django.views.generic import RedirectView

from accounts.forms import ThrottledLoginMixin


class ThrottledAdminAuthenticationForm(ThrottledLoginMixin, AdminAuthenticationForm):
    pass


admin.site.site_header = "Onlineshop – Systemverwaltung"
admin.site.site_title = "Systemverwaltung"
admin.site.index_title = "Mandanten und Konten"
admin.site.login_form = ThrottledAdminAuthenticationForm

urlpatterns = [
    # LOGIN_REDIRECT_URL/LOGOUT_REDIRECT_URL zeigen auf "home"; hier ist das
    # die Startseite der Systemverwaltung (nach dem Abmelden also deren Login).
    path("home/", RedirectView.as_view(pattern_name="admin:index"), name="home"),
    path("", admin.site.urls),
]
