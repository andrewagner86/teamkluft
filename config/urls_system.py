"""URLs für den Systemadmin (<SYSTEM_SUBDOMAIN>.<BASE_DOMAIN>)."""

from django.contrib import admin
from django.contrib.admin.forms import AdminAuthenticationForm
from django.urls import path

from accounts.forms import ThrottledLoginMixin


class ThrottledAdminAuthenticationForm(ThrottledLoginMixin, AdminAuthenticationForm):
    pass


admin.site.site_header = "Onlineshop – Systemverwaltung"
admin.site.site_title = "Systemverwaltung"
admin.site.index_title = "Mandanten und Konten"
admin.site.login_form = ThrottledAdminAuthenticationForm

urlpatterns = [
    path("", admin.site.urls),
]
