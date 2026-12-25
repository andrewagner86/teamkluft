"""Erzeugt Favicon und Home-Bildschirm-Icon aus dem Vereinslogo, falls sie fehlen oder veraltet sind.

Läuft beim Start des Containers (docker/entrypoint.sh) und tut nichts, wenn alles aktuell ist.
"""

from django.core.management.base import BaseCommand

from shop.branding import refresh_icons
from shop.models import ShopSettings


class Command(BaseCommand):
    help = "Erzeugt die Icons aus dem Vereinslogo neu, wenn nötig."

    def handle(self, *args, **options):
        try:
            changed = refresh_icons(ShopSettings.load())
        except OSError as error:  # Logo fehlt oder ist kaputt: den Start des Shops nicht verhindern
            self.stderr.write(f"Icons konnten nicht erzeugt werden: {error}")
            return
        if changed:
            self.stdout.write("Icons aus dem Logo erzeugt.")
