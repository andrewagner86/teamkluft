from decimal import Decimal

from django.db.models import F
from django.shortcuts import get_object_or_404, render

from accounts.decorators import member_required

from .models import Product
from .services import catalog_data, price_range, select_images, with_finishing


def shop_products():
    """Aktive Artikel, nach Kategorie sortiert (Artikel ohne Kategorie am Ende)."""
    return (
        Product.objects.filter(is_active=True)
        .select_related("category", "supplier")
        .prefetch_related("attributes__values", "variants", "images")
        .order_by(F("category__sort_order").asc(nulls_last=True), "category__name", "sort_order", "name")
    )


def product_cards(products):
    """Daten für die Artikelübersicht: Preisspanne und Vorschaubild."""
    cards = []
    for product in products:
        first = next(iter(product.images.all()), None)  # ohne Auswahl gelten alle Bilder, also das erste
        teaser = {"url": first.small_url, "srcset": first.srcset} if first else None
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
        field["error"] = (errors or {}).get(f"personalization_{field['id']}", [""])[0]
    for attribute in data["attributes"]:
        attribute["selected"] = selected[attribute["id"]]
    finishings = data["finishings"]
    finishing_selected = next((f["id"] for f in finishings if str(f["id"]) == str(posted.get("finishing", ""))), None)
    if finishing_selected is None and len(finishings) == 1:
        finishing_selected = finishings[0]["id"]
    # Aufpreis je Personalisierung: mit der gewählten Veredelung, sonst mit der günstigsten
    chosen = [f for f in finishings if f["id"] == finishing_selected] or finishings
    extra = min((Decimal(f["personalizationSurcharge"]) for f in chosen), default=Decimal("0"))
    for field in data["personalization"]:
        field["shownSurcharge"] = Decimal(field["surcharge"]) + extra
    errors = errors or {}
    context = {
        "product": product,
        "data": data,
        "initial_images": with_finishing(
            select_images(
                data["images"],
                [int(v) for v in selected.values() if v.isdigit()],
                {value["id"]: attribute["id"] for attribute in data["attributes"] for value in attribute["values"]},
            ),
            finishing_selected,
        ),
        "price_range": price_range(product),
        "finishing_selected": finishing_selected,
        "order_round": order_round,
        "orderable": bool(order_round and order_round.accepting_orders and order_round.is_orderable(product)),
        "errors": errors,
        "general_errors": errors.get("__all__", [])
        + errors.get("attributes", [])
        + errors.get("finishing", [])
        + errors.get("quantity", []),
        "posted": posted,
    }
    return render(request, "catalog/product_detail.html", context, status=status)


@member_required
def product_detail(request, pk):
    return render_product(request, get_object_or_404(shop_products(), pk=pk))
