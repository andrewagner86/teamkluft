import uuid
from decimal import Decimal
from pathlib import Path

from django.core.validators import FileExtensionValidator, MinValueValidator
from django.db import models

from tenants.models import TenantAwareModel

IMAGE_EXTENSIONS = ["jpg", "jpeg", "png", "webp"]


def _tenant_path(tenant_id, folder, filename):
    """Uploads liegen unter tenants/<id>/<folder>/, damit die Auslieferung pro Mandant geprüft werden kann."""
    return f"tenants/{tenant_id}/{folder}/{uuid.uuid4().hex}{Path(filename).suffix.lower()}"


def product_image_upload_to(instance, filename):
    return _tenant_path(instance.product.tenant_id, "products", filename)


def size_chart_upload_to(instance, filename):
    return _tenant_path(instance.tenant_id, "size-charts", filename)


def validate_image_size(file):
    from django.core.exceptions import ValidationError

    if file.size > 10 * 1024 * 1024:
        raise ValidationError("Das Bild darf höchstens 10 MB groß sein.")


image_validators = [FileExtensionValidator(IMAGE_EXTENSIONS), validate_image_size]
price_validators = [MinValueValidator(Decimal("0"))]


class Supplier(TenantAwareModel):
    """Lieferant eines Mandanten. Aktuell einer pro Mandant, später mehrere möglich."""

    name = models.CharField("Name", max_length=200)
    contact_person = models.CharField("Ansprechpartner", max_length=200, blank=True)
    email = models.EmailField("E-Mail", blank=True)
    phone = models.CharField("Telefon", max_length=50, blank=True)
    customer_number = models.CharField("Kundennummer des Vereins", max_length=100, blank=True)

    class Meta(TenantAwareModel.Meta):
        verbose_name = "Lieferant"
        verbose_name_plural = "Lieferanten"
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["tenant", "name"], name="unique_supplier_name_per_tenant")]

    def __str__(self):
        return self.name


class Category(TenantAwareModel):
    name = models.CharField("Name", max_length=100)
    sort_order = models.PositiveIntegerField("Reihenfolge", default=0)

    class Meta(TenantAwareModel.Meta):
        verbose_name = "Kategorie"
        verbose_name_plural = "Kategorien"
        ordering = ["sort_order", "name"]
        constraints = [models.UniqueConstraint(fields=["tenant", "name"], name="unique_category_name_per_tenant")]

    def __str__(self):
        return self.name


class Attribute(TenantAwareModel):
    """Frei definierbares Merkmal, z. B. Farbe, Größe, Schnitt."""

    name = models.CharField("Name", max_length=100)
    sort_order = models.PositiveIntegerField("Reihenfolge", default=0)

    class Meta(TenantAwareModel.Meta):
        verbose_name = "Merkmal"
        verbose_name_plural = "Merkmale"
        ordering = ["sort_order", "name"]
        constraints = [models.UniqueConstraint(fields=["tenant", "name"], name="unique_attribute_name_per_tenant")]

    def __str__(self):
        return self.name


class AttributeValue(models.Model):
    """Wert eines Merkmals, z. B. Farbe = Rot. Gehört über das Merkmal zum Mandanten."""

    attribute = models.ForeignKey(Attribute, on_delete=models.CASCADE, related_name="values", verbose_name="Merkmal")
    value = models.CharField("Wert", max_length=100)
    sort_order = models.PositiveIntegerField("Reihenfolge", default=0)

    class Meta:
        verbose_name = "Merkmalswert"
        verbose_name_plural = "Merkmalswerte"
        ordering = ["attribute__sort_order", "attribute__name", "sort_order", "id"]
        constraints = [models.UniqueConstraint(fields=["attribute", "value"], name="unique_value_per_attribute")]

    def __str__(self):
        return self.value

    @property
    def label(self):
        return f"{self.attribute.name}: {self.value}"


class Product(TenantAwareModel):
    """Ein Kleidungsstück, z. B. „Trainingsjacke“."""

    name = models.CharField("Name", max_length=200)
    description = models.TextField("Beschreibung", blank=True)
    category = models.ForeignKey(
        Category, on_delete=models.SET_NULL, null=True, blank=True, related_name="products", verbose_name="Kategorie"
    )
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name="products", verbose_name="Lieferant")
    supplier_sku = models.CharField("Artikelnummer beim Lieferanten", max_length=100, blank=True)
    base_price = models.DecimalField("Grundpreis (€)", max_digits=8, decimal_places=2, validators=price_validators)
    is_active = models.BooleanField("aktiv", default=True, help_text="Inaktive Artikel sind im Shop nicht sichtbar.")
    sort_order = models.PositiveIntegerField("Reihenfolge", default=0)
    size_chart = models.ImageField(
        "Größentabelle", upload_to=size_chart_upload_to, blank=True, validators=image_validators
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta(TenantAwareModel.Meta):
        verbose_name = "Artikel"
        verbose_name_plural = "Artikel"
        ordering = ["sort_order", "name"]

    def __str__(self):
        return self.name


class ProductOption(models.Model):
    """Ein Merkmalswert, den ein Artikel anbietet, mit Aufpreis (negativ = Abschlag)."""

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="options")
    value = models.ForeignKey(AttributeValue, on_delete=models.PROTECT, related_name="product_options")
    surcharge = models.DecimalField("Aufpreis (€)", max_digits=8, decimal_places=2, default=Decimal("0"))

    class Meta:
        verbose_name = "Artikel-Option"
        verbose_name_plural = "Artikel-Optionen"
        ordering = ["value__attribute__sort_order", "value__attribute__name", "value__sort_order", "value__id"]
        constraints = [models.UniqueConstraint(fields=["product", "value"], name="unique_option_per_product")]


class Variant(models.Model):
    """Konkrete Kombination von Merkmalswerten, z. B. Rot / M.

    `key` sind die sortierten IDs der Werte („3-7“), leer bei Artikeln ohne Merkmale.
    Varianten werden aus den Optionen erzeugt (catalog.services.sync_variants).
    """

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="variants")
    key = models.CharField(max_length=200, blank=True)
    values = models.ManyToManyField(AttributeValue, related_name="variants", blank=True)
    is_available = models.BooleanField("lieferbar", default=True)
    supplier_sku = models.CharField(
        "Artikelnummer (Variante)", max_length=100, blank=True, help_text="Leer: Artikelnummer des Artikels."
    )
    price_override = models.DecimalField(
        "Fester Preis (€)",
        max_digits=8,
        decimal_places=2,
        null=True,
        blank=True,
        validators=price_validators,
        help_text="Leer: Grundpreis plus Aufpreise.",
    )

    class Meta:
        verbose_name = "Variante"
        verbose_name_plural = "Varianten"
        ordering = ["product", "id"]
        constraints = [models.UniqueConstraint(fields=["product", "key"], name="unique_variant_key_per_product")]

    @property
    def value_ids(self):
        return [int(i) for i in self.key.split("-")] if self.key else []

    @property
    def label(self):
        return " / ".join(value.value for value in self.values.all()) or "Standard"


class ProductImage(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="images")
    image = models.ImageField("Bild", upload_to=product_image_upload_to, validators=image_validators)
    alt_text = models.CharField("Bildbeschreibung", max_length=200, blank=True)
    sort_order = models.PositiveIntegerField("Reihenfolge", default=0)
    restrict_to = models.ManyToManyField(
        AttributeValue,
        blank=True,
        related_name="images",
        verbose_name="gilt nur für",
        help_text="Leer: allgemeines Bild. Sonst wird es nur bei passender Auswahl gezeigt, z. B. Farbe = Rot.",
    )

    class Meta:
        verbose_name = "Artikelbild"
        verbose_name_plural = "Artikelbilder"
        ordering = ["sort_order", "id"]
