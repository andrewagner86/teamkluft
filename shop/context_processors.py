from .models import ShopSettings


def shop(request):
    """Shop-Einstellungen (Name, Registrierung, Kontakt) für alle Vorlagen."""
    return {"shop": ShopSettings.load()}
