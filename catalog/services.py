"""Fachlogik des Katalogs: Varianten erzeugen, Preise berechnen, Bilder auswählen."""

import itertools
from collections import OrderedDict
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction

from .models import Variant

MAX_VARIANTS = 500


def variant_key(value_ids):
    return "-".join(str(i) for i in sorted(value_ids))


def option_groups(product):
    """Optionen des Artikels gruppiert nach Merkmal, in Merkmals-Reihenfolge.

    Ergebnis: OrderedDict {Attribute: [ProductOption, ...]}
    """
    groups = OrderedDict()
    for option in product.options.select_related("value__attribute"):
        groups.setdefault(option.value.attribute, []).append(option)
    return groups


@transaction.atomic
def sync_variants(product):
    """Erzeugt für jede Kombination der Optionen eine Variante.

    Bestehende Varianten (mit ihren Einstellungen) bleiben erhalten, fehlende
    werden angelegt, nicht mehr mögliche gelöscht. Ein Artikel ohne Merkmale
    hat genau eine Variante mit leerem Schlüssel.
    """
    groups = option_groups(product)
    combos = list(itertools.product(*[[o.value_id for o in options] for options in groups.values()]))
    if len(combos) > MAX_VARIANTS:
        raise ValidationError(f"Diese Auswahl ergäbe {len(combos)} Varianten (höchstens {MAX_VARIANTS}).")

    wanted = {variant_key(combo): combo for combo in combos}
    existing = {v.key: v for v in product.variants.all()}

    # Nicht mehr mögliche Varianten löschen; bereits bestellte bleiben als „nicht lieferbar“ erhalten.
    obsolete = product.variants.exclude(key__in=wanted.keys())
    obsolete.filter(order_items__isnull=False).update(is_available=False)
    obsolete.filter(order_items__isnull=True).delete()

    for key, combo in wanted.items():
        if key not in existing:
            variant = Variant.objects.create(product=product, key=key)
            variant.values.set(combo)


def catalog_data(product):
    """Alles, was die Artikelseite für Auswahl, Preis und Bilder braucht (als JSON-fähige Struktur)."""
    groups = option_groups(product)
    surcharges = {o.value_id: o.surcharge for options in groups.values() for o in options}

    variants = []
    for variant in product.variants.all():
        variants.append(
            {
                "key": variant.key,
                "values": variant.value_ids,
                "price": str(variant_price(product, variant, surcharges)),
                "available": variant.is_available,
            }
        )

    images = [
        {
            "url": image.large_url,
            "srcset": image.srcset,
            "alt": image.alt_text or product.name,
            "restrict": [v.pk for v in image.restrict_to.all()],
            "preview": image.shows_personalization,
        }
        for image in product.images.prefetch_related("restrict_to")
    ]

    attributes = [
        {"id": attribute.pk, "name": attribute.name, "values": [{"id": o.value_id, "label": o.value.value} for o in options]}
        for attribute, options in groups.items()
    ]
    personalization = [
        {
            "id": field.pk,
            "label": field.label,
            "required": field.required,
            "maxLength": field.max_length,
            "allowed": field.allowed_chars,
            "case": field.text_case,
            "surcharge": str(field.surcharge),
            "fontUrl": field.font.file.url,
            "fontFamily": field.font.css_family,
            "colors": [{"name": c.name, "hex": c.hex} for c in field.colors.all()],
            "area": field.area,
        }
        for field in product.personalization_fields.select_related("font").prefetch_related("colors")
    ]
    return {"attributes": attributes, "variants": variants, "images": images, "personalization": personalization}


def preview_image_for(product, selected_value_ids):
    """Das Vorschaubild für die Personalisierung passend zur Auswahl, oder None."""
    candidates = [
        {"image": image, "restrict": [v.pk for v in image.restrict_to.all()]}
        for image in product.images.filter(shows_personalization=True).prefetch_related("restrict_to")
    ]
    # Passt keins zur (Teil-)Auswahl, lieber irgendeine Ansicht als gar keine zeigen.
    matching = select_images(candidates, selected_value_ids) or candidates
    return matching[0]["image"] if matching else None


def variant_price(product, variant, surcharges=None):
    """Grundpreis + Aufpreise der Werte, oder der feste Preis der Variante."""
    if variant.price_override is not None:
        return variant.price_override
    if surcharges is None:
        surcharges = {o.value_id: o.surcharge for o in product.options.all()}
    return product.base_price + sum((surcharges.get(i, Decimal("0")) for i in variant.value_ids), Decimal("0"))


def price_range(product):
    """(niedrigster, höchster) Preis der lieferbaren Varianten oder None."""
    surcharges = {o.value_id: o.surcharge for o in product.options.all()}
    prices = [variant_price(product, v, surcharges) for v in product.variants.all() if v.is_available]
    return (min(prices), max(prices)) if prices else None


def select_images(images, selected_value_ids):
    """Bilder zur aktuellen Auswahl.

    Ein eingeschränktes Bild passt, wenn alle seine Werte ausgewählt sind.
    Passen eingeschränkte Bilder, werden nur diese gezeigt, sonst die allgemeinen.
    Gleiche Logik wie im Browser (static/js/product.js).
    """
    selected = set(selected_value_ids)
    specific = [img for img in images if img["restrict"] and set(img["restrict"]) <= selected]
    return specific or [img for img in images if not img["restrict"]]
