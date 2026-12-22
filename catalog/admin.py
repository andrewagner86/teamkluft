from django.contrib import admin

from .models import Supplier


@admin.register(Supplier)
class SupplierAdmin(admin.ModelAdmin):
    """Technische Sicht für die Systemverwaltung. Gepflegt werden Lieferanten unter /manage/."""

    list_display = ["name", "contact_person", "email"]
    search_fields = ["name"]
