from django.conf import settings
from django.http import Http404
from django.shortcuts import render
from django.views.static import serve

from catalog.views import product_cards, shop_products

from .models import ShopSettings


def home(request):
    context = {}
    if request.user.is_authenticated and request.user.is_member:
        context["cards"] = product_cards(shop_products())
    return render(request, "home.html", context)


def privacy(request):
    return render(request, "legal.html", {"title": "Datenschutzerklärung", "text": ShopSettings.load().privacy_policy})


def imprint(request):
    return render(request, "legal.html", {"title": "Impressum", "text": ShopSettings.load().imprint})


def media(request, path):
    """Liefert Uploads aus.

    Für die Größe eines Vereinsshops reicht die Auslieferung über Django.
    Bei viel Last kann der Reverse Proxy /media/ direkt aus dem Volume bedienen.
    """
    if ".." in path.split("/"):
        raise Http404
    response = serve(request, path, document_root=settings.MEDIA_ROOT)
    response["Cache-Control"] = "private, max-age=86400"
    return response
