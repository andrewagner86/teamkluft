from django.conf import settings
from django.http import Http404
from django.shortcuts import render
from django.views.static import serve

from catalog.views import product_cards, shop_products


def home(request):
    context = {}
    if request.membership:
        context["cards"] = product_cards(shop_products())
    return render(request, "home.html", context)


def privacy(request):
    return render(request, "legal.html", {"title": "Datenschutzerklärung", "text": request.tenant.privacy_policy})


def imprint(request):
    return render(request, "legal.html", {"title": "Impressum", "text": request.tenant.imprint})


def media(request, path):
    """Liefert Uploads aus, aber nur die des aktuellen Mandanten.

    Für die Größe eines Vereinsshops reicht die Auslieferung über Django.
    Bei viel Last kann der Reverse Proxy /media/ direkt aus dem Volume bedienen.
    """
    if not path.startswith(f"tenants/{request.tenant.pk}/") or ".." in path:
        raise Http404
    response = serve(request, path, document_root=settings.MEDIA_ROOT)
    response["Cache-Control"] = "private, max-age=86400"
    return response
