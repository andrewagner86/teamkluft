import mimetypes

from django.apps import AppConfig


class TenantsConfig(AppConfig):
    name = "tenants"
    verbose_name = "Mandanten"

    def ready(self):
        # Schriften mit korrektem Content-Type ausliefern (nicht auf jedem System hinterlegt).
        mimetypes.add_type("font/ttf", ".ttf")
        mimetypes.add_type("font/otf", ".otf")
