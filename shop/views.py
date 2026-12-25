import posixpath

from django.conf import settings
from django.http import Http404
from django.shortcuts import redirect
from django.shortcuts import render
from django.views.static import serve

from catalog.models import PRIVATE_FOLDER
from catalog.views import product_cards, shop_products

from accounts.setup import redirect_to_setup

from .models import ShopSettings


@redirect_to_setup
def home(request):
    context = {}
    if request.user.is_authenticated and request.user.is_member:
        context["cards"] = product_cards(shop_products())
    return render(request, "home.html", context)


def privacy(request):
    return render(request, "legal.html", {"title": "Datenschutzerklärung", "text": ShopSettings.load().privacy_policy})


def imprint(request):
    return render(request, "legal.html", {"title": "Impressum", "text": ShopSettings.load().imprint})


def favicon(request):
    """Für Browser, die ohne <link rel="icon"> nach /favicon.ico fragen."""
    shop = ShopSettings.load()
    if not shop.favicon:
        raise Http404
    return redirect(shop.favicon.url)


def media(request, path):
    """Liefert Uploads aus.

    Für die Größe eines Vereinsshops reicht die Auslieferung über Django.
    Bei viel Last kann der Reverse Proxy /media/ direkt aus dem Volume bedienen.
    Der Ordner `private/` bleibt gesperrt (catalog.models.PRIVATE_FOLDER), auch für den Proxy.
    """
    path = path.replace("\\", "/")
    # wie serve() normalisieren, damit z. B. „./private/…“ oder „//private/…“ nicht vorbeikommt
    first = posixpath.normpath(path).lstrip("/").split("/")[0]
    if ".." in path.split("/") or first.lower() == PRIVATE_FOLDER:
        raise Http404
    response = serve(request, path, document_root=settings.MEDIA_ROOT)
    response["Cache-Control"] = "private, max-age=86400"
    return response
