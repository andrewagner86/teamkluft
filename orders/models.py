from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone

from catalog.models import PersonalizationField, Product, Variant


class OrderRound(models.Model):
    """Sammelbestellung: ein Zeitraum, in dem Bestellungen gesammelt werden.

    Es ist höchstens eine Runde gleichzeitig „offen“ (Datenbank-Constraint).
    """

    class Status(models.TextChoices):
        DRAFT = "draft", "Entwurf"
        OPEN = "open", "offen"
        CLOSED = "closed", "geschlossen"
        ORDERED = "ordered", "beim Lieferanten bestellt"
        DELIVERED = "delivered", "geliefert"
        COMPLETED = "completed", "abgeschlossen"

    # Erlaubte Statuswechsel: Aktion -> (erlaubte Ausgangsstatus, Zielstatus, Beschriftung)
    TRANSITIONS = {
        "open": ({Status.DRAFT, Status.CLOSED}, Status.OPEN, "Öffnen"),
        "close": ({Status.OPEN}, Status.CLOSED, "Schließen"),
        "mark_ordered": ({Status.CLOSED}, Status.ORDERED, "Beim Lieferanten bestellt"),
        "mark_delivered": ({Status.ORDERED}, Status.DELIVERED, "Geliefert"),
        "complete": ({Status.DELIVERED}, Status.COMPLETED, "Abschließen"),
    }

    name = models.CharField("Bezeichnung", max_length=200, help_text="z. B. „Frühjahr 2027“")
    starts_at = models.DateTimeField("Beginn")
    ends_at = models.DateTimeField("Bestellschluss")
    status = models.CharField("Status", max_length=20, choices=Status.choices, default=Status.DRAFT)
    products = models.ManyToManyField(
        Product,
        blank=True,
        related_name="order_rounds",
        verbose_name="bestellbare Artikel",
        help_text="Keine Auswahl: alle aktiven Artikel sind bestellbar.",
    )
    note = models.TextField("Hinweis für Besteller", blank=True)
    pickup_announced_at = models.DateTimeField("Abholtermine bekanntgegeben am", null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Sammelbestellung"
        verbose_name_plural = "Sammelbestellungen"
        ordering = ["-starts_at"]
        constraints = [
            models.UniqueConstraint(models.F("status"), condition=Q(status="open"), name="one_open_round"),
            models.CheckConstraint(condition=Q(ends_at__gt=models.F("starts_at")), name="round_ends_after_start"),
        ]

    def __str__(self):
        return self.name

    @property
    def accepting_orders(self):
        """Besteller können vormerken und ändern: Runde offen und innerhalb des Zeitraums."""
        now = timezone.now()
        return self.status == self.Status.OPEN and self.starts_at <= now < self.ends_at

    @property
    def deadline_passed(self):
        return timezone.now() >= self.ends_at

    def orderable_products(self):
        selected = self.products.all()
        base = Product.objects.filter(is_active=True)
        return base.filter(pk__in=selected) if selected.exists() else base

    def is_orderable(self, product):
        return product.is_active and (not self.products.exists() or self.products.filter(pk=product.pk).exists())

    def can(self, action):
        return self.status in self.TRANSITIONS[action][0]

    def available_actions(self):
        return [(action, label) for action, (sources, _, label) in self.TRANSITIONS.items() if self.status in sources]

    def submitted_orders(self):
        return self.orders.filter(status=Order.Status.SUBMITTED)


WEEKDAYS = ["Mo.", "Di.", "Mi.", "Do.", "Fr.", "Sa.", "So."]


class PickupSlot(models.Model):
    """Abholtermin einer Sammelbestellung: Datum, Uhrzeit von–bis, Ort."""

    order_round = models.ForeignKey(OrderRound, on_delete=models.CASCADE, related_name="pickup_slots")
    date = models.DateField("Datum")
    start_time = models.TimeField("von")
    end_time = models.TimeField("bis", null=True, blank=True)
    location = models.CharField("Ort", max_length=200, blank=True)
    note = models.CharField("Hinweis", max_length=300, blank=True)

    class Meta:
        verbose_name = "Abholtermin"
        verbose_name_plural = "Abholtermine"
        ordering = ["date", "start_time", "id"]

    def __str__(self):
        return ", ".join(part for part in (self.when, self.location) if part)

    @property
    def when(self):
        time = self.start_time.strftime("%H:%M")
        if self.end_time:
            time += "–" + self.end_time.strftime("%H:%M")
        return f"{WEEKDAYS[self.date.weekday()]} {self.date.strftime('%d.%m.%Y')}, {time} Uhr"


class Order(models.Model):
    """Bestellung eines Kontos in einer Sammelbestellung.

    Entwurf = Warenkorb, zählt nicht; pro Konto und Runde gibt es höchstens einen.
    Jedes Abschicken macht daraus eine eigene Bestellung, ein Konto kann also
    mehrere pro Runde haben. Abgeschickte Bestellungen können bis zum
    Bestellschluss geändert oder storniert werden. Bei der Ausgabe werden alle
    Bestellungen einer Person zusammengefasst (orders.services.Customer).
    """

    class Status(models.TextChoices):
        DRAFT = "draft", "Warenkorb"
        SUBMITTED = "submitted", "abgeschickt"
        CANCELLED = "cancelled", "storniert"

    order_round = models.ForeignKey(
        OrderRound, on_delete=models.PROTECT, related_name="orders", verbose_name="Sammelbestellung"
    )
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="orders")
    status = models.CharField("Status", max_length=20, choices=Status.choices, default=Status.DRAFT)
    comment = models.TextField("Kommentar", blank=True)
    submitted_at = models.DateTimeField("abgeschickt am", null=True, blank=True)
    # Ausgabe: bezahlt (bar bei Abholung) und abgeholt
    paid_at = models.DateTimeField("bezahlt am", null=True, blank=True)
    paid_amount = models.DecimalField("bezahlter Betrag", max_digits=10, decimal_places=2, null=True, blank=True)
    picked_up_at = models.DateTimeField("abgeholt am", null=True, blank=True)
    admin_note = models.TextField(
        "interne Notiz", blank=True, help_text="Nur für Admins sichtbar, z. B. „Rest bringt Trainer mit“."
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Bestellung"
        verbose_name_plural = "Bestellungen"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["order_round", "user"], condition=Q(status="draft"), name="one_cart_per_user_and_round"
            )
        ]

    def __str__(self):
        return f"Bestellung {self.pk} – {self.user}"

    @property
    def total(self):
        return sum((item.total for item in self.items.all()), Decimal("0"))

    @property
    def item_count(self):
        return sum(item.quantity for item in self.items.all())

    @property
    def editable(self):
        """Besteller dürfen Warenkorb und abgeschickte Bestellung bis zum Bestellschluss ändern."""
        return self.status != self.Status.CANCELLED and self.order_round.accepting_orders

    @property
    def is_paid(self):
        return self.paid_at is not None

    @property
    def is_picked_up(self):
        return self.picked_up_at is not None

    @property
    def open_amount(self):
        """Noch zu zahlender Betrag; negativ, wenn nach einer Korrektur zu viel bezahlt wurde."""
        return self.total - (self.paid_amount or Decimal("0"))

    @property
    def refund_amount(self):
        return max(-self.open_amount, Decimal("0"))

    @property
    def difference(self):
        """Nach einer Korrektur an einer bezahlten Bestellung: nachzuzahlen (+) oder zu erstatten (−)."""
        return self.open_amount if self.is_paid else Decimal("0")

    @property
    def done(self):
        return self.is_paid and self.is_picked_up and not self.difference

    @property
    def customer_name(self):
        return self.user.get_full_name() or self.user.email


class OrderLog(models.Model):
    """Protokoll von Korrekturen und Ausgabe-Aktionen durch Admins."""

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="log_entries")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    message = models.CharField("Eintrag", max_length=500)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Protokolleintrag"
        verbose_name_plural = "Protokoll"
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return self.message


class OrderItem(models.Model):
    """Eine Position. Name, Variante und Preise werden beim Vormerken festgehalten."""

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="items")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="order_items")
    variant = models.ForeignKey(Variant, on_delete=models.PROTECT, related_name="order_items")
    product_name = models.CharField("Artikel", max_length=200)
    variant_label = models.CharField("Variante", max_length=300, blank=True)
    finishing = models.CharField("Veredelung", max_length=100, blank=True)
    supplier_sku = models.CharField("Artikelnummer", max_length=100, blank=True)
    shipper = models.CharField("Versender", max_length=200, blank=True)
    shipper_sku = models.CharField("Artikelnummer beim Versender", max_length=100, blank=True)
    external_fee = models.DecimalField(
        "Gebühr für angelieferte Artikel", max_digits=8, decimal_places=2, default=Decimal("0"),
        help_text="Im Einzelpreis enthalten.",
    )
    quantity = models.PositiveSmallIntegerField(
        "Menge", default=1, validators=[MinValueValidator(1), MaxValueValidator(20)]
    )
    unit_price = models.DecimalField("Einzelpreis", max_digits=8, decimal_places=2)
    personalization_price = models.DecimalField(
        "Aufpreis Personalisierung", max_digits=8, decimal_places=2, default=Decimal("0")
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Position"
        verbose_name_plural = "Positionen"
        ordering = ["created_at", "id"]

    def __str__(self):
        return f"{self.quantity} × {self.product_name} {self.variant_label}".strip()

    @property
    def price_each(self):
        return self.unit_price + self.personalization_price

    @property
    def total(self):
        return self.price_each * self.quantity


class OrderItemPersonalization(models.Model):
    """Personalisierter Text einer Position, mit festgehaltener Bezeichnung, Schrift und Farbe.

    Schrift und Farbe stammen aus der Textebene im Design des Bilds, das zur bestellten Variante passt.
    """

    item = models.ForeignKey(OrderItem, on_delete=models.CASCADE, related_name="personalizations")
    field = models.ForeignKey(PersonalizationField, on_delete=models.SET_NULL, null=True, related_name="+")
    label = models.CharField("Bezeichnung", max_length=100)
    text = models.CharField("Text", max_length=100)
    color_name = models.CharField("Farbe", max_length=50, blank=True)
    color_hex = models.CharField("Farbwert", max_length=7, blank=True)
    color_cmyk = models.CharField("CMYK", max_length=20, blank=True)
    color_code = models.CharField("Code beim Veredler", max_length=50, blank=True)
    font_name = models.CharField("Schrift", max_length=100, blank=True)

    @property
    def color_cmyk_label(self):
        from catalog.colors import cmyk_label

        return cmyk_label(self.color_cmyk)

    class Meta:
        verbose_name = "Personalisierung"
        verbose_name_plural = "Personalisierungen"
        ordering = ["id"]
