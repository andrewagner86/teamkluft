"""Fachlogik für Sammelbestellung und Warenkorb."""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from catalog.personalization import clean_text
from catalog.services import variant_key, variant_price

from .models import Order, OrderItem, OrderItemPersonalization, OrderRound


def current_round():
    """Die offene Sammelbestellung des aktiven Mandanten oder None."""
    return OrderRound.objects.filter(status=OrderRound.Status.OPEN).first()


def get_order(order_round, user, create=False):
    if create:
        order, _ = Order.objects.get_or_create(order_round=order_round, user=user)
        return order
    return Order.objects.filter(order_round=order_round, user=user).first()


def add_to_cart(order_round, user, product, value_ids, personalization_inputs, quantity=1, recipient=""):
    """Legt eine Position an und gibt sie zurück.

    value_ids: gewählte Merkmalswert-IDs, genau einer pro Merkmal des Artikels.
    personalization_inputs: {field_id: (text, color_hex)}
    Fehler werden als ValidationError mit Feldnamen (attributes, personalization_<id>, quantity) gemeldet.
    """
    if order_round is None or not order_round.accepting_orders:
        raise ValidationError("Zurzeit läuft keine Sammelbestellung.")
    if not order_round.is_orderable(product):
        raise ValidationError("Dieser Artikel ist in der aktuellen Sammelbestellung nicht bestellbar.")

    errors = {}
    variant = product.variants.filter(key=variant_key(value_ids)).first()
    if variant is None:
        errors["attributes"] = "Bitte alle Merkmale auswählen."
    elif not variant.is_available:
        errors["attributes"] = "Diese Kombination ist leider nicht lieferbar."

    if not 1 <= quantity <= 20:
        errors["quantity"] = "Bitte eine Menge zwischen 1 und 20 angeben."

    personalizations = []
    surcharge = Decimal("0")
    for field in product.personalization_fields.select_related("font").prefetch_related("colors"):
        text, color_hex = personalization_inputs.get(field.pk, ("", ""))
        try:
            text = clean_text(field, text)
        except ValidationError as error:
            errors[f"personalization_{field.pk}"] = " ".join(error.messages)
            continue
        if not text:
            continue
        colors = list(field.colors.all())
        color = next((c for c in colors if c.hex.lower() == (color_hex or "").lower()), colors[0] if colors else None)
        personalizations.append((field, text, color))
        surcharge += field.surcharge

    if errors:
        raise ValidationError(errors)

    with transaction.atomic():
        order = get_order(order_round, user, create=True)
        if order.status == Order.Status.CANCELLED:
            order.status = Order.Status.DRAFT
            order.submitted_at = None
            order.save(update_fields=["status", "submitted_at", "updated_at"])
        item = OrderItem.objects.create(
            order=order,
            product=product,
            variant=variant,
            product_name=product.name,
            variant_label="" if not variant.key else variant.label,
            supplier_sku=variant.supplier_sku or product.supplier_sku,
            quantity=quantity,
            recipient=recipient.strip()[:100],
            unit_price=variant_price(product, variant),
            personalization_price=surcharge,
        )
        for field, text, color in personalizations:
            OrderItemPersonalization.objects.create(
                item=item,
                field=field,
                label=field.label,
                text=text,
                color_name=color.name if color else "",
                color_hex=color.hex if color else "",
            )
    return item


def submit(order):
    if not order.editable:
        raise ValidationError("Der Bestellschluss ist erreicht.")
    if not order.items.exists():
        raise ValidationError("Der Warenkorb ist leer.")
    order.status = Order.Status.SUBMITTED
    order.submitted_at = timezone.now()
    order.save(update_fields=["status", "submitted_at", "comment", "updated_at"])


def cancel(order):
    if not order.editable:
        raise ValidationError("Der Bestellschluss ist erreicht. Bitte wende dich an den Verein.")
    order.status = Order.Status.CANCELLED
    order.save(update_fields=["status", "updated_at"])


def transition_round(order_round, action):
    """Statuswechsel einer Sammelbestellung mit fachlichen Prüfungen."""
    if not order_round.can(action):
        raise ValidationError("Dieser Statuswechsel ist nicht möglich.")
    if action == "open":
        if order_round.deadline_passed:
            raise ValidationError("Der Bestellschluss liegt in der Vergangenheit. Bitte zuerst verschieben.")
        if OrderRound.objects.filter(status=OrderRound.Status.OPEN).exclude(pk=order_round.pk).exists():
            raise ValidationError("Es ist bereits eine andere Sammelbestellung offen.")
    order_round.status = OrderRound.TRANSITIONS[action][1]
    try:
        with transaction.atomic():
            order_round.save(update_fields=["status"])
    except IntegrityError:
        raise ValidationError("Es ist bereits eine andere Sammelbestellung offen.")
