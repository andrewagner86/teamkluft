import uuid
from decimal import Decimal
from pathlib import Path

from django.core.validators import FileExtensionValidator, MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.db.models.functions import Lower

IMAGE_EXTENSIONS = ["jpg", "jpeg", "png", "webp"]


# Ordner unter MEDIA_ROOT, in denen Uploads liegen (auch für cleanup_media).
UPLOAD_FOLDERS = ["products", "size-charts", "fonts"]


def _upload_path(folder, filename):
    """Zufälliger Dateiname, damit hochgeladene Namen nichts verraten und sich nicht überschneiden."""
    return f"{folder}/{uuid.uuid4().hex}{Path(filename).suffix.lower()}"


def product_image_upload_to(instance, filename):
    return _upload_path("products", filename)


def size_chart_upload_to(instance, filename):
    return _upload_path("size-charts", filename)


def font_upload_to(instance, filename):
    return _upload_path("fonts", filename)


def unique_name(model_name):
    """Name ohne Rücksicht auf Groß-/Kleinschreibung eindeutig."""
    return models.UniqueConstraint(Lower("name"), name=f"unique_{model_name}_name")


def validate_image_size(file):
    from django.core.exceptions import ValidationError

    if file.size > 10 * 1024 * 1024:
        raise ValidationError("Das Bild darf höchstens 10 MB groß sein.")


image_validators = [FileExtensionValidator(IMAGE_EXTENSIONS), validate_image_size]
price_validators = [MinValueValidator(Decimal("0"))]


class Supplier(models.Model):
    """Lieferant. Aktuell einer, später mehrere möglich."""

    name = models.CharField("Name", max_length=200)
    contact_person = models.CharField("Ansprechpartner", max_length=200, blank=True)
    email = models.EmailField("E-Mail", blank=True)
    phone = models.CharField("Telefon", max_length=50, blank=True)
    customer_number = models.CharField("Kundennummer des Vereins", max_length=100, blank=True)

    class Meta:
        verbose_name = "Lieferant"
        verbose_name_plural = "Lieferanten"
        ordering = ["name"]
        constraints = [unique_name("supplier")]

    def __str__(self):
        return self.name


class Category(models.Model):
    name = models.CharField("Name", max_length=100)
    sort_order = models.PositiveIntegerField("Reihenfolge", default=0)

    class Meta:
        verbose_name = "Kategorie"
        verbose_name_plural = "Kategorien"
        ordering = ["sort_order", "name"]
        constraints = [unique_name("category")]

    def __str__(self):
        return self.name


class Attribute(models.Model):
    """Frei definierbares Merkmal, z. B. Farbe, Größe, Schnitt."""

    name = models.CharField("Name", max_length=100)
    sort_order = models.PositiveIntegerField("Reihenfolge", default=0)

    class Meta:
        verbose_name = "Merkmal"
        verbose_name_plural = "Merkmale"
        ordering = ["sort_order", "name"]
        constraints = [unique_name("attribute")]

    def __str__(self):
        return self.name


class AttributeValue(models.Model):
    """Wert eines Merkmals, z. B. Farbe = Rot."""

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


class Product(models.Model):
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

    class Meta:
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
    shows_personalization = models.BooleanField(
        "Vorschaubild für Personalisierung",
        default=False,
        help_text="Auf diesem Bild wird der Name in der Vorschau eingeblendet, z. B. die Rückenansicht. "
        "Bei mehreren Farben jede passende Ansicht markieren.",
    )

    class Meta:
        verbose_name = "Artikelbild"
        verbose_name_plural = "Artikelbilder"
        ordering = ["sort_order", "id"]

    @property
    def small_url(self):
        from .images import SMALL, rendition_url

        return rendition_url(self.image, SMALL)

    @property
    def large_url(self):
        from .images import LARGE, rendition_url

        return rendition_url(self.image, LARGE)

    @property
    def srcset(self):
        from .images import LARGE, SMALL

        return f"{self.small_url} {SMALL}w, {self.large_url} {LARGE}w"

    @property
    def preview_path(self):
        """Datei für die serverseitige Personalisierungsvorschau (große Fassung, gleiche Proportionen)."""
        from .images import LARGE, rendition_path

        return rendition_path(self.image, LARGE)


class Font(models.Model):
    """Schrift für Personalisierungen. TTF/OTF, weil auch der Server damit Vorschaubilder zeichnet."""

    name = models.CharField("Name", max_length=100)
    file = models.FileField(
        "Schriftdatei", upload_to=font_upload_to, validators=[FileExtensionValidator(["ttf", "otf"])]
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Schrift"
        verbose_name_plural = "Schriften"
        ordering = ["name"]
        constraints = [unique_name("font")]

    def __str__(self):
        return self.name

    @property
    def css_family(self):
        """Eindeutiger Name für @font-face, unabhängig vom angezeigten Namen."""
        return f"shopfont-{self.pk}"


class PersonalizationField(models.Model):
    """Ein Personalisierungsfeld am Artikel, aktuell der Name."""

    class TextCase(models.TextChoices):
        AS_TYPED = "as_typed", "wie eingegeben"
        UPPER = "upper", "NUR GROSSBUCHSTABEN"
        LOWER = "lower", "nur kleinbuchstaben"
        TITLE = "title", "Erster Buchstabe Groß"

    class AllowedChars(models.TextChoices):
        LETTERS = "letters", "Buchstaben (inkl. Umlaute), Leerzeichen, Bindestrich, Punkt, Apostroph"
        LETTERS_DIGITS = "letters_digits", "wie Buchstaben, zusätzlich Ziffern"
        DIGITS = "digits", "nur Ziffern"

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="personalization_fields")
    label = models.CharField("Bezeichnung", max_length=100, default="Name", help_text="z. B. „Name auf dem Rücken“")
    required = models.BooleanField("Pflichtfeld", default=False)
    max_length = models.PositiveSmallIntegerField(
        "maximale Länge", default=15, validators=[MinValueValidator(1), MaxValueValidator(50)]
    )
    allowed_chars = models.CharField(
        "erlaubte Zeichen", max_length=20, choices=AllowedChars.choices, default=AllowedChars.LETTERS
    )
    text_case = models.CharField("Schreibweise", max_length=20, choices=TextCase.choices, default=TextCase.UPPER)
    font = models.ForeignKey(Font, on_delete=models.PROTECT, related_name="fields", verbose_name="Schrift")
    surcharge = models.DecimalField(
        "Aufpreis (€)", max_digits=8, decimal_places=2, default=Decimal("0"), validators=price_validators
    )
    # Vorschau-Bereich in Prozent der Bildgröße (links, oben, Breite, Höhe)
    area_x = models.DecimalField("Bereich links (%)", max_digits=5, decimal_places=2, null=True, blank=True)
    area_y = models.DecimalField("Bereich oben (%)", max_digits=5, decimal_places=2, null=True, blank=True)
    area_width = models.DecimalField("Bereich Breite (%)", max_digits=5, decimal_places=2, null=True, blank=True)
    area_height = models.DecimalField("Bereich Höhe (%)", max_digits=5, decimal_places=2, null=True, blank=True)
    sort_order = models.PositiveIntegerField("Reihenfolge", default=0)

    class Meta:
        verbose_name = "Personalisierungsfeld"
        verbose_name_plural = "Personalisierungsfelder"
        ordering = ["sort_order", "id"]

    def __str__(self):
        return self.label

    @property
    def area(self):
        """(x, y, Breite, Höhe) in Prozent oder None, wenn kein Bereich festgelegt ist."""
        values = (self.area_x, self.area_y, self.area_width, self.area_height)
        return None if any(v is None for v in values) else tuple(float(v) for v in values)


class PersonalizationColor(models.Model):
    field = models.ForeignKey(PersonalizationField, on_delete=models.CASCADE, related_name="colors")
    name = models.CharField("Name", max_length=50)
    hex = models.CharField(
        "Farbwert",
        max_length=7,
        validators=[RegexValidator(r"^#[0-9a-fA-F]{6}$", "Bitte als #RRGGBB angeben, z. B. #ffffff.")],
    )
    sort_order = models.PositiveIntegerField("Reihenfolge", default=0)

    class Meta:
        verbose_name = "Schriftfarbe"
        verbose_name_plural = "Schriftfarben"
        ordering = ["sort_order", "id"]

    def __str__(self):
        return self.name
