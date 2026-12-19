"""URLs für den Systemadmin (<SYSTEM_SUBDOMAIN>.<BASE_DOMAIN>)."""

from django.contrib import admin
from django.urls import path

admin.site.site_header = "Onlineshop – Systemverwaltung"
admin.site.site_title = "Systemverwaltung"
admin.site.index_title = "Mandanten und Konten"

urlpatterns = [
    path("", admin.site.urls),
]
