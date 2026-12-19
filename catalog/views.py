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
        images = [{"url": i.image.url, "restrict": [v.pk for v in i.restrict_to.all()]} for i in product.images.all()]
        teaser = (select_images(images, []) or images or [None])[0]
        cards.append({"product": product, "price_range": price_range(product), "image": teaser})
    return cards


@member_required
def product_detail(request, pk):
    product = get_object_or_404(shop_products(), pk=pk)
    data = catalog_data(product)
    return render(
        request,
        "catalog/product_detail.html",
        {
            "product": product,
            "data": data,
            "initial_images": select_images(data["images"], []),
            "price_range": price_range(product),
        },
    )
