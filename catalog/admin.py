from django.contrib import admin

from .models import Finishing, Manufacturer, Supplier


@admin.register(Supplier)
class SupplierAdmin(admin.ModelAdmin):
    """Technische Sicht für die Systemverwaltung. Gepflegt werden Lieferanten unter /manage/."""

    list_display = ["name", "contact_person", "email"]
    search_fields = ["name"]


@admin.register(Manufacturer)
class ManufacturerAdmin(admin.ModelAdmin):
    """Technische Sicht für die Systemverwaltung. Gepflegt werden Hersteller unter /manage/."""

    list_display = ["name", "website"]
    search_fields = ["name"]


@admin.register(Finishing)
class FinishingAdmin(admin.ModelAdmin):
    """Technische Sicht für die Systemverwaltung. Gepflegt werden Veredelungen unter /manage/."""

    list_display = ["name", "sort_order"]
    search_fields = ["name"]
