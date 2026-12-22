import mimetypes

from django.apps import AppConfig


class ShopConfig(AppConfig):
    name = "shop"
    verbose_name = "Shop"

    def ready(self):
        # Schriften mit korrektem Content-Type ausliefern (nicht auf jedem System hinterlegt).
        mimetypes.add_type("font/ttf", ".ttf")
        mimetypes.add_type("font/otf", ".otf")
