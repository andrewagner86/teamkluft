from django.conf import settings

from .models import ShopSettings


def shop(request):
    """Shop-Einstellungen (Name, Registrierung, Kontakt) und die Teamkluft-Version für alle Vorlagen."""
    return {"shop": ShopSettings.load(), "teamkluft_version": settings.TEAMKLUFT_VERSION}
