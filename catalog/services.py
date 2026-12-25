"""Fachlogik des Katalogs: Varianten erzeugen, Preise berechnen, Bilder auswählen."""

import itertools
from collections import OrderedDict, defaultdict
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction

from .models import Attribute, AttributeValue, Variant, split_values
from .personalization import allowed_description

MAX_VARIANTS = 500


def variant_key(value_ids):
    return "-".join(str(i) for i in sorted(value_ids))


def option_groups(product):
    """Werte des Artikels gruppiert nach Merkmal, in Merkmals-Reihenfolge; Merkmale ohne Werte fehlen.

    Ergebnis: OrderedDict {Attribute: [AttributeValue, ...]}
    """
    groups = OrderedDict()
    for attribute in product.attributes.prefetch_related("values"):
        values = list(attribute.values.all())
        if values:
            groups[attribute] = values
    return groups


def value_surcharges(product):
    """{Merkmalswert-ID: Aufpreis} für alle Werte des Artikels."""
    return dict(AttributeValue.objects.filter(attribute__product=product).values_list("pk", "surcharge"))


def add_values(product, attribute_name, values, surcharges=None):
    """Hängt Werte an das gleichnamige Merkmal des Artikels an (legt es bei Bedarf an).

    Schon vorhandene Werte bleiben unverändert. Gibt (Merkmal, Anzahl neuer Werte) zurück.
    Die Varianten erzeugt der Aufrufer (sync_variants).
    """
    surcharges = surcharges or {}
    attribute = product.attributes.filter(name__iexact=attribute_name).first()
    if attribute is None:
        last = product.attributes.order_by("-sort_order").first()
        attribute = Attribute.objects.create(
            product=product, name=attribute_name, sort_order=(last.sort_order + 1) if last else 0
        )
    existing = {v.value.lower() for v in attribute.values.all()}
    last = attribute.values.order_by("-sort_order").first()
    order = (last.sort_order + 1) if last else 0
    added = 0
    for value in values:
        if value.lower() in existing:
            continue
        AttributeValue.objects.create(
            attribute=attribute, value=value, sort_order=order, surcharge=surcharges.get(value, Decimal("0"))
        )
        existing.add(value.lower())
        order += 1
        added += 1
    return attribute, added


@transaction.atomic
def apply_template(product, template):
    """Merkmalsvorlage in den Artikel übernehmen (kopieren) und Varianten erzeugen."""
    result = add_values(product, template.attribute_name, split_values(template.values))
    sync_variants(product)
    return result


@transaction.atomic
def copy_attributes(product, source):
    """Alle Merkmale samt Werten und Aufpreisen eines anderen Artikels übernehmen. Anzahl neuer Werte."""
    added = 0
    for attribute in source.attributes.prefetch_related("values"):
        values = list(attribute.values.all())
        _, count = add_values(
            product, attribute.name, [v.value for v in values], {v.value: v.surcharge for v in values}
        )
        added += count
    sync_variants(product)
    return added


@transaction.atomic
def sync_variants(product):
    """Erzeugt für jede Kombination der Optionen eine Variante.

    Bestehende Varianten (mit ihren Einstellungen) bleiben erhalten, fehlende
    werden angelegt, nicht mehr mögliche gelöscht. Ein Artikel ohne Merkmale
    hat genau eine Variante mit leerem Schlüssel.
    """
    groups = option_groups(product)
    combos = list(itertools.product(*[[v.pk for v in values] for values in groups.values()]))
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
    surcharges = {v.pk: v.surcharge for values in groups.values() for v in values}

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

    from designer.services import personalization_layers  # der Designer baut auf dem Katalog auf

    # Personalisierbare Textebenen je Bild: Dort zeigt der Shop den eingegebenen Namen live.
    personal, fonts = {}, {}
    for layer in personalization_layers(product).filter(visible=True):
        fonts[layer.font_id] = {"family": layer.font.css_family, "url": layer.font.file.url}
        personal.setdefault(layer.design.image_id, []).append(
            {
                "field": layer.personalization_id,
                "font": layer.font_id,
                "placeholder": layer.text,
                "hex": layer.palette_color.hex if layer.palette_color else layer.color,
                "corners": layer.corners,
            }
        )
    images = [
        {
            "key": image.pk,
            **_image_urls(image),
            "alt": image.alt_text or product.name,
            "restrict": [v.pk for v in image.restrict_to.all()],
            "personal": personal.get(image.pk, []),
            # Fassungen je weiterer Veredelung (ProductFinishing-ID → URLs), vom Textildesigner
            "variants": {str(v.finishing_id): _image_urls(v) for v in image.finishing_images.all()},
        }
        for image in product.images.prefetch_related("restrict_to", "finishing_images")
    ]

    attributes = [
        {"id": attribute.pk, "name": attribute.name, "values": [{"id": v.pk, "label": v.value} for v in values]}
        for attribute, values in groups.items()
    ]
    personalization = [
        {
            "id": field.pk,
            "label": field.label,
            "required": field.required,
            "maxLength": field.max_length,
            "allowed": field.allowed_chars,
            "extra": field.extra_chars,
            "allowedHint": allowed_description(field),
            "case": field.text_case,
            "surcharge": str(field.surcharge),
        }
        for field in product.personalization_fields.all()
    ]
    finishings = [
        {
            "id": f.pk,
            "finishingId": f.finishing_id,
            "name": f.finishing.name,
            "surcharge": str(f.surcharge),
            "personalizationSurcharge": str(f.personalization_surcharge),
            "effect": f.finishing.effect,
        }
        for f in product.finishings.select_related("finishing")
    ]
    return {
        "attributes": attributes,
        "variants": variants,
        "images": images,
        "personalization": personalization,
        "fonts": {str(pk): font for pk, font in fonts.items()},
        "finishings": finishings,
    }


def _image_urls(image):
    """URLs eines Bilds für die Artikelseite; zoom: die volle Auflösung (1600–2000 px) für die Lupe."""
    return {"url": image.large_url, "thumb": image.small_url, "srcset": image.srcset, "zoom": image.image.url}


def with_finishing(images, finishing_id):
    """Bilder (aus catalog_data) in der Fassung für die gewählte Veredelung; ohne Fassung unverändert.

    Gleiche Regel wie im Browser (static/js/product.js, variantOf).
    """
    return [{**image, **image["variants"].get(str(finishing_id), {})} for image in images]


def variant_price(product, variant, surcharges=None):
    """Grundpreis + Aufpreise der Werte, oder der feste Preis der Variante.

    Dazu kommt die Gebühr des Veredlers, wenn der Artikel von einem anderen Versender kommt.
    """
    if variant.price_override is not None:
        price = variant.price_override
    else:
        if surcharges is None:
            surcharges = value_surcharges(product)
        price = product.base_price + sum((surcharges.get(i, Decimal("0")) for i in variant.value_ids), Decimal("0"))
    return price + product.external_item_fee


def price_range(product):
    """(niedrigster, höchster) Preis der lieferbaren Varianten inkl. Veredelung oder None."""
    surcharges = value_surcharges(product)
    prices = [variant_price(product, v, surcharges) for v in product.variants.all() if v.is_available]
    if not prices:
        return None
    finishing = [f.surcharge for f in product.finishings.all()] or [Decimal("0")]
    return (min(prices) + min(finishing), max(prices) + max(finishing))


def choose_finishing(product, finishing_id):
    """Die gewählte Veredelung des Artikels, bei nur einer diese; None, wenn er keine anbietet.

    ValidationError, wenn eine Wahl nötig, aber nicht (gültig) getroffen ist.
    """
    finishings = list(product.finishings.select_related("finishing"))
    if not finishings:
        return None
    if len(finishings) == 1 and not finishing_id:
        return finishings[0]
    chosen = next((f for f in finishings if str(f.pk) == str(finishing_id)), None)
    if chosen is None:
        raise ValidationError("Bitte eine Veredelung auswählen.")
    return chosen


def value_attributes(product):
    """{Merkmalswert-ID: Merkmal-ID} für die Optionen des Artikels."""
    return dict(AttributeValue.objects.filter(attribute__product=product).values_list("pk", "attribute_id"))


def select_images(images, selected_value_ids, value_attributes):
    """Bilder zur aktuellen Auswahl, in ihrer Reihenfolge.

    Ein Bild wird gezeigt, solange die Auswahl ihm nicht widerspricht: Für jedes
    Merkmal, auf das es eingeschränkt ist (z. B. Farbe = Rot oder Blau), ist
    entweder noch nichts gewählt oder einer seiner Werte. Ohne Auswahl sind also
    alle Bilder zu sehen, nach Wahl einer Farbe die dieser Farbe und die
    allgemeinen. Passt gar keins, werden alle gezeigt statt keins.
    Gleiche Logik wie im Browser (static/js/product.js).
    value_attributes: {Merkmalswert-ID: Merkmal-ID}
    """
    chosen = {value_attributes[v]: v for v in selected_value_ids if v in value_attributes}

    def fits(image):
        allowed = defaultdict(set)
        for value in image["restrict"]:
            allowed[value_attributes.get(value)].add(value)
        return all(attribute not in chosen or chosen[attribute] in values for attribute, values in allowed.items())

    return [image for image in images if fits(image)] or list(images)
