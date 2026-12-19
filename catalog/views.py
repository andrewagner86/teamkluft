from django.db.models import F
from django.shortcuts import get_object_or_404, render

from accounts.decorators import member_required

from .models import Product
from .services import catalog_data, price_range, select_images


def shop_products():
    """Aktive Artikel, nach Kategorie sortiert (Artikel ohne Kategorie am Ende)."""
    return (
        Product.objects.filter(is_active=True)
        .select_related("category")
        .prefetch_related("options", "variants", "images__restrict_to")
        .order_by(F("category__sort_order").asc(nulls_last=True), "category__name", "sort_order", "name")
    )


def product_cards(products):
    """Daten für die Artikelübersicht: Preisspanne und Vorschaubild."""
    cards = []
    for product in products:
        images = [
            {"url": i.small_url, "srcset": i.srcset, "restrict": [v.pk for v in i.restrict_to.all()]}
            for i in product.images.all()
        ]
        teaser = (select_images(images, []) or images or [None])[0]
        cards.append({"product": product, "price_range": price_range(product), "image": teaser})
    return cards


def render_product(request, product, errors=None, posted=None, status=200):
    """Artikelseite, auch erneut mit Fehlern und den eingegebenen Werten nach „In den Warenkorb“."""
    from orders.services import current_round  # vermeidet einen Import-Zyklus

    data = catalog_data(product)
    order_round = current_round()
    posted = posted or {}
    selected = {a["id"]: str(posted.get(f"attr_{a['id']}", "")) for a in data["attributes"]}
    for field in data["personalization"]:
        field["posted_text"] = posted.get(f"pers_{field['id']}", "")
        field["posted_color"] = posted.get(f"pers_{field['id']}_color", "")
        field["error"] = (errors or {}).get(f"personalization_{field['id']}", [""])[0]
    for attribute in data["attributes"]:
        attribute["selected"] = selected[attribute["id"]]
    errors = errors or {}
    context = {
        "product": product,
        "data": data,
        "initial_images": select_images(data["images"], []),
        "price_range": price_range(product),
        "order_round": order_round,
        "orderable": bool(order_round and order_round.accepting_orders and order_round.is_orderable(product)),
        "errors": errors,
        "general_errors": errors.get("__all__", []) + errors.get("attributes", []) + errors.get("quantity", []),
        "posted": posted,
    }
    return render(request, "catalog/product_detail.html", context, status=status)


@member_required
def product_detail(request, pk):
    return render_product(request, get_object_or_404(shop_products(), pk=pk))
