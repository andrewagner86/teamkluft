"""Zeigt den Einrichtungscode, solange der Shop noch keinen Admin hat (läuft beim Start des Containers)."""

import os

from django.conf import settings
from django.core.management.base import BaseCommand

from accounts import setup


class Command(BaseCommand):
    help = "Zeigt den Einrichtungscode für das erste Admin-Konto, solange es keinen Admin gibt."

    def handle(self, *args, **options):
        if not setup.needs_setup():
            self.stdout.write("Der Shop ist eingerichtet (es gibt einen Admin). Kein Einrichtungscode nötig.")
            return
        if settings.DEBUG:  # zum Ausprobieren ohne Proxy, direkt am Port des Containers
            url = f"http://{settings.SHOP_DOMAIN}:{os.environ.get('SHOP_PORT', '8000')}/setup/"
        else:
            url = f"https://{settings.SHOP_DOMAIN}/setup/"
        line = "=" * 64
        self.stdout.write(
            f"\n{line}\n"
            "  Teamkluft ist noch nicht eingerichtet.\n"
            f"  Öffne {url} und gib diesen Code ein:\n\n"
            f"      {setup.code()}\n\n"
            "  Damit legst du das erste Admin-Konto an. Danach gilt der Code nicht mehr.\n"
            f"{line}\n"
        )
