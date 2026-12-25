"""Fachlogik für Sammelbestellung und Warenkorb."""

from dataclasses import dataclass, field
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from catalog.personalization import clean_text
from catalog.services import choose_finishing, variant_key, variant_price
from catalog.templatetags.catalog_tags import euro
from designer import services as design_services

from .models import Order, OrderItem, OrderItemPersonalization, OrderLog, OrderRound


def current_round():
    """Die offene Sammelbestellung oder None."""
    return OrderRound.objects.filter(status=OrderRound.Status.OPEN).first()


def get_cart(order_round, user, create=False):
    """Der Warenkorb (Bestellung im Entwurf) eines Kontos in der Runde."""
    if create:
        order, _ = Order.objects.get_or_create(order_round=order_round, user=user, status=Order.Status.DRAFT)
        return order
    return Order.objects.filter(order_round=order_round, user=user, status=Order.Status.DRAFT).first()


def add_to_cart(order_round, user, product, value_ids, personalization_inputs, quantity=1, finishing_id=None):
    """Legt eine Position an und gibt sie zurück.

    value_ids: gewählte Merkmalswert-IDs, genau einer pro Merkmal des Artikels.
    personalization_inputs: {field_id: text}. Schrift und Farbe kommen aus der Textebene im Design
    des Bilds, das zur Variante passt (designer.services.layer_for), die Farbe in der Ausprägung der Veredelung.
    finishing_id: gewählte ProductFinishing-ID; bei nur einer Veredelung des Artikels nicht nötig.
    Fehler werden als ValidationError mit Feldnamen (attributes, finishing, personalization_<id>, quantity) gemeldet.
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

    try:
        finishing = choose_finishing(product, finishing_id)
    except ValidationError as error:
        errors["finishing"] = " ".join(error.messages)
        finishing = None

    personalizations = []
    surcharge = Decimal("0")
    for field in product.personalization_fields.all():
        try:
            text = clean_text(field, personalization_inputs.get(field.pk, ""))
        except ValidationError as error:
            errors[f"personalization_{field.pk}"] = " ".join(error.messages)
            continue
        if not text:
            continue
        layer = design_services.layer_for(product, field.pk, value_ids)
        look = design_services.ordered_look(layer, finishing.finishing_id if finishing else None)
        personalizations.append((field, text, look))
        surcharge += field.surcharge + (finishing.personalization_surcharge if finishing else Decimal("0"))

    if errors:
        raise ValidationError(errors)

    with transaction.atomic():
        order = get_cart(order_round, user, create=True)
        item = OrderItem.objects.create(
            order=order,
            product=product,
            variant=variant,
            product_name=product.name,
            variant_label=" · ".join(filter(None, ["" if not variant.key else variant.label, finishing and str(finishing)])),
            finishing=str(finishing) if finishing else "",
            supplier_sku=variant.supplier_sku or product.supplier_sku,
            shipper=product.shipper.name if product.shipper else "",
            shipper_sku=product.shipper_sku if product.shipper else "",
            external_fee=product.external_item_fee,
            quantity=quantity,
            unit_price=variant_price(product, variant) + (finishing.surcharge if finishing else Decimal("0")),
            personalization_price=surcharge,
        )
        for field, text, look in personalizations:
            OrderItemPersonalization.objects.create(item=item, field=field, label=field.label, text=text, **look)
    return item


def submit(order):
    if order.status != Order.Status.DRAFT:
        raise ValidationError("Diese Bestellung ist bereits abgeschickt.")
    if not order.editable:
        raise ValidationError("Der Bestellschluss ist erreicht.")
    if not order.items.exists():
        raise ValidationError("Der Warenkorb ist leer.")
    order.status = Order.Status.SUBMITTED
    order.submitted_at = timezone.now()
    order.save(update_fields=["status", "submitted_at", "comment", "updated_at"])


def cancel(order):
    if order.status != Order.Status.SUBMITTED:
        raise ValidationError("Nur abgeschickte Bestellungen können storniert werden.")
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


def personalization_image(personalization):
    """Vorschaubild (JPEG-Bytes) einer bestellten Personalisierung: der Artikel mit allen Namen der Position.

    Gezeichnet wird das Design des Bilds, auf dem das Feld für die bestellte Variante steht, mit dem Effekt
    der bestellten Veredelung (als Name gespeichert, falls der Artikel sie noch anbietet). None, wenn das
    Feld gelöscht wurde oder in keinem Design vorkommt.
    """
    if personalization.field is None:
        return None
    item = personalization.item
    choice = item.product.finishings.select_related("finishing").filter(finishing__name=item.finishing).first()
    texts = {p.field_id: p.text for p in item.personalizations.all() if p.field_id}
    return design_services.personalized_image(
        item.product, item.variant.value_ids, texts, choice.pk if choice else None, field=personalization.field,
        max_size=800,
    )


# --- Ausgabe ---------------------------------------------------------------


def log(order, user, message):
    OrderLog.objects.create(order=order, user=user, message=message[:500])


def _require_submitted(order):
    if order.status != Order.Status.SUBMITTED:
        raise ValidationError("Nur abgeschickte Bestellungen können ausgegeben werden.")


def set_paid(order, user, paid=True):
    """Bar bezahlt: der aktuelle Gesamtbetrag wird als bezahlt festgehalten."""
    _require_submitted(order)
    if paid == order.is_paid:
        return
    if paid:
        order.paid_at, order.paid_amount = timezone.now(), order.total
        log(order, user, f"Bezahlt: {euro(order.paid_amount)}")
    else:
        log(order, user, f"Zahlung über {euro(order.paid_amount)} zurückgenommen")
        order.paid_at = order.paid_amount = None
    order.save(update_fields=["paid_at", "paid_amount", "updated_at"])


def settle_difference(order, user):
    """Nach einer Korrektur: Differenz kassiert bzw. erstattet, bezahlter Betrag = aktuelle Summe."""
    _require_submitted(order)
    if not order.is_paid or not order.open_amount:
        return
    difference = order.open_amount
    order.paid_amount = order.total
    order.save(update_fields=["paid_amount", "updated_at"])
    if difference > 0:
        log(order, user, f"Differenz {euro(difference)} kassiert")
    else:
        log(order, user, f"{euro(-difference)} erstattet")


def set_picked_up(order, user, picked_up=True):
    _require_submitted(order)
    if picked_up == order.is_picked_up:
        return
    order.picked_up_at = timezone.now() if picked_up else None
    order.save(update_fields=["picked_up_at", "updated_at"])
    log(order, user, "Abgeholt" if picked_up else "Abholung zurückgenommen")


def hand_out(order, user):
    """Ein Tipp an der Ausgabe: bezahlt und abgeholt."""
    with transaction.atomic():
        set_paid(order, user)
        set_picked_up(order, user)


@dataclass
class Customer:
    """Alle abgeschickten Bestellungen einer Person in einer Runde: eine Tüte, ein Betrag an der Ausgabe."""

    user: object
    orders: list = field(default_factory=list)

    @property
    def customer_name(self):
        return self.orders[0].customer_name

    @property
    def total(self):
        return sum((o.total for o in self.orders), Decimal("0"))

    @property
    def paid_amount(self):
        return sum((o.paid_amount or Decimal("0") for o in self.orders), Decimal("0"))

    @property
    def open_amount(self):
        return self.total - self.paid_amount

    @property
    def is_paid(self):
        return all(o.is_paid for o in self.orders)

    @property
    def partly_paid(self):
        return not self.is_paid and any(o.is_paid for o in self.orders)

    @property
    def is_picked_up(self):
        return all(o.is_picked_up for o in self.orders)

    @property
    def picked_up_at(self):
        return max((o.picked_up_at for o in self.orders if o.picked_up_at), default=None)

    @property
    def difference(self):
        return sum((o.difference for o in self.orders), Decimal("0"))

    @property
    def refund_amount(self):
        return max(-self.difference, Decimal("0"))

    @property
    def done(self):
        return all(o.done for o in self.orders)

    def matches(self, query):
        needle = query.casefold()
        return (
            needle in self.customer_name.casefold()
            or needle in self.user.email.casefold()
            or any(str(o.pk) == query.lstrip("#") for o in self.orders)
        )


def customers(orders):
    """Fasst Bestellungen pro Person zusammen, in der Reihenfolge des ersten Auftretens."""
    grouped = {}
    for order in orders:
        grouped.setdefault(order.user_id, Customer(order.user)).orders.append(order)
    return list(grouped.values())


def customer_orders(order_round, user):
    return list(
        order_round.submitted_orders()
        .filter(user=user)
        .select_related("user", "order_round")
        .prefetch_related("items__personalizations")
        .order_by("submitted_at", "pk")
    )


HANDOUT_ACTIONS = {
    # Aktion: (Funktion pro Bestellung, Meldung)
    "hand_out": (hand_out, "Bezahlt und abgeholt: {name}."),
    "paid": (lambda order, user: set_paid(order, user, True), "Bezahlt: {name}."),
    "unpaid": (lambda order, user: set_paid(order, user, False), "Zahlung zurückgenommen: {name}."),
    "picked_up": (lambda order, user: set_picked_up(order, user, True), "Abgeholt: {name}."),
    "not_picked_up": (lambda order, user: set_picked_up(order, user, False), "Abholung zurückgenommen: {name}."),
    "settle": (settle_difference, "Differenz verbucht: {name}."),
}


def apply_handout_action(orders, user, action):
    """Führt eine Ausgabe-Aktion für eine Bestellung oder alle Bestellungen einer Person aus."""
    func = HANDOUT_ACTIONS[action][0]
    with transaction.atomic():
        for order in orders:
            func(order, user)


def cash_summary(orders):
    """Kassenübersicht über abgeschickte Bestellungen einer Runde; gezählt wird pro Person."""
    people = customers(orders)
    expected = sum((c.total for c in people), Decimal("0"))
    paid = sum((c.paid_amount for c in people), Decimal("0"))
    done = sum(1 for c in people if c.is_paid and c.is_picked_up)
    return {"expected": expected, "paid": paid, "open": expected - paid, "count": len(people), "done": done}


# --- Korrekturen durch Admins ----------------------------------------------


def corrections_allowed(order):
    return order.order_round.status != OrderRound.Status.COMPLETED


def _require_corrections_allowed(order):
    if not corrections_allowed(order):
        raise ValidationError("Die Sammelbestellung ist abgeschlossen, Korrekturen sind nicht mehr möglich.")


def delete_item(item, user):
    """Entfernt eine Position. Die letzte Position einer abgeschickten Bestellung storniert sie."""
    order = item.order
    _require_corrections_allowed(order)
    with transaction.atomic():
        item.delete()
        log(order, user, f"Position entfernt: {item}")
        if order.status == Order.Status.SUBMITTED and not order.items.exists():
            order.status = Order.Status.CANCELLED
            order.save(update_fields=["status", "updated_at"])
            log(order, user, "Bestellung storniert (keine Positionen mehr)")


ORDER_ACTIONS = {
    # Aktion: (erlaubte Ausgangsstatus, Zielstatus, Beschriftung)
    "admin_cancel": ({Order.Status.SUBMITTED, Order.Status.DRAFT}, Order.Status.CANCELLED, "Stornieren"),
    "admin_submit": ({Order.Status.DRAFT, Order.Status.CANCELLED}, Order.Status.SUBMITTED, "Als abgeschickt übernehmen"),
}


def order_actions(order):
    if not corrections_allowed(order):
        return []
    return [(action, label) for action, (sources, _, label) in ORDER_ACTIONS.items() if order.status in sources]


def change_order_status(order, user, action):
    _require_corrections_allowed(order)
    sources, target, label = ORDER_ACTIONS[action]
    if order.status not in sources:
        raise ValidationError("Dieser Statuswechsel ist nicht möglich.")
    if target == Order.Status.SUBMITTED and not order.items.exists():
        raise ValidationError("Die Bestellung hat keine Positionen.")
    if target == Order.Status.CANCELLED and order.is_paid:
        raise ValidationError("Die Bestellung ist bereits bezahlt. Bitte zuerst die Zahlung zurücknehmen.")
    order.status = target
    fields = ["status", "updated_at"]
    if target == Order.Status.SUBMITTED and not order.submitted_at:
        order.submitted_at = timezone.now()
        fields.append("submitted_at")
    order.save(update_fields=fields)
    log(order, user, f"Status durch Admin: {order.get_status_display()}")
