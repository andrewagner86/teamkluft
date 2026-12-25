import uuid
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator, MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.db.models.functions import Lower

IMAGE_EXTENSIONS = ["jpg", "jpeg", "png", "webp"]


# Ordner unter MEDIA_ROOT, in denen Uploads liegen (auch für cleanup_media).
UPLOAD_FOLDERS = ["products", "size-charts", "fonts", "motifs", "design-templates"]

# Ordner unter MEDIA_ROOT, den /media/ nie ausliefert: hochgeladene Importe und Sicherungen des Katalogs.
# Heruntergeladen werden sie nur über das Backoffice.
PRIVATE_FOLDER = "private"


def _upload_path(folder, filename):
    """Zufälliger Dateiname, damit hochgeladene Namen nichts verraten und sich nicht überschneiden."""
    return f"{folder}/{uuid.uuid4().hex}{Path(filename).suffix.lower()}"


def product_image_upload_to(instance, filename):
    return _upload_path("products", filename)


def size_chart_upload_to(instance, filename):
    return _upload_path("size-charts", filename)


def font_upload_to(instance, filename):
    return _upload_path("fonts", filename)


hex_validator = RegexValidator(r"^#[0-9a-fA-F]{6}$", "Bitte als #RRGGBB angeben, z. B. #ffffff.")


def uid_field():
    """Kennung für Import und Export. Bleibt über Installationen hinweg gleich, anders als die ID."""
    return models.UUIDField("Kennung", default=uuid.uuid4, unique=True, editable=False)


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

    uid = uid_field()
    name = models.CharField("Name", max_length=200)
    contact_person = models.CharField("Ansprechpartner", max_length=200, blank=True)
    email = models.EmailField("E-Mail", blank=True)
    phone = models.CharField("Telefon", max_length=50, blank=True)
    customer_number = models.CharField("Kundennummer des Vereins", max_length=100, blank=True)
    external_item_fee = models.DecimalField(
        "Gebühr für angelieferte Artikel (€ je Stück)",
        max_digits=8,
        decimal_places=2,
        default=Decimal("0"),
        validators=price_validators,
        help_text="Berechnet der Veredler, wenn ein Artikel von einem anderen Versender kommt. "
        "Gilt für alle Artikel mit Versender, lässt sich am Artikel abweichend festlegen.",
    )

    class Meta:
        verbose_name = "Lieferant"
        verbose_name_plural = "Lieferanten"
        ordering = ["name"]
        constraints = [unique_name("supplier")]

    def __str__(self):
        return self.name


class Manufacturer(models.Model):
    """Hersteller bzw. Marke eines Artikels, z. B. James & Nicholson."""

    uid = uid_field()
    name = models.CharField("Name", max_length=200)
    website = models.URLField("Website", blank=True)

    class Meta:
        verbose_name = "Hersteller"
        verbose_name_plural = "Hersteller"
        ordering = ["name"]
        constraints = [unique_name("manufacturer")]

    def __str__(self):
        return self.name


class Finishing(models.Model):
    """Art der Textilveredelung, z. B. Siebdruck, Flex, Flock, Bestickung."""

    class Effect(models.TextChoices):
        PRINT = "print", "Druck (matt, Stoff scheint durch)"
        FLEX = "flex", "Flex (glatt, leichter Glanz)"
        FLOCK = "flock", "Flock (samtig, weiche Kanten)"
        EMBROIDERY = "embroidery", "Stick (Fadenstruktur, erhaben)"

    uid = uid_field()
    name = models.CharField("Name", max_length=100)
    effect = models.CharField(
        "Darstellung im Designer", max_length=20, choices=Effect.choices, default=Effect.PRINT,
        help_text="So sieht die Veredelung auf den erzeugten Artikelbildern aus.",
    )
    sort_order = models.PositiveIntegerField("Reihenfolge", default=0)

    class Meta:
        verbose_name = "Veredelung"
        verbose_name_plural = "Veredelungen"
        ordering = ["sort_order", "name"]
        constraints = [unique_name("finishing")]

    def __str__(self):
        return self.name


class Category(models.Model):
    uid = uid_field()
    name = models.CharField("Name", max_length=100)
    sort_order = models.PositiveIntegerField("Reihenfolge", default=0)

    class Meta:
        verbose_name = "Kategorie"
        verbose_name_plural = "Kategorien"
        ordering = ["sort_order", "name"]
        constraints = [unique_name("category")]

    def __str__(self):
        return self.name


class Product(models.Model):
    """Ein Kleidungsstück, z. B. „Trainingsjacke“."""

    uid = uid_field()
    name = models.CharField("Name", max_length=200)
    description = models.TextField("Beschreibung", blank=True)
    category = models.ForeignKey(
        Category, on_delete=models.SET_NULL, null=True, blank=True, related_name="products", verbose_name="Kategorie"
    )
    manufacturer = models.ForeignKey(
        Manufacturer, on_delete=models.PROTECT, null=True, blank=True, related_name="products", verbose_name="Hersteller"
    )
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name="products", verbose_name="Lieferant")
    supplier_sku = models.CharField("Artikelnummer beim Lieferanten", max_length=100, blank=True)
    shipper = models.ForeignKey(
        Supplier,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="shipped_products",
        verbose_name="Versender des Artikels",
        help_text="Nur, wenn der Lieferant (Veredler) den Artikel nicht selbst besorgt: "
        "Der Versender liefert ihn an den Lieferanten.",
    )
    shipper_sku = models.CharField("Artikelnummer beim Versender", max_length=100, blank=True)
    external_fee = models.DecimalField(
        "Gebühr für angelieferte Artikel (€ je Stück)",
        max_digits=8,
        decimal_places=2,
        null=True,
        blank=True,
        validators=price_validators,
        help_text="Nur mit Versender. Leer: die Gebühr, die beim Lieferanten hinterlegt ist. Kommt auf den Preis im Shop.",
    )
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

    def clean(self):
        super().clean()
        if self.shipper_id and self.shipper_id == self.supplier_id:
            raise ValidationError({"shipper": "Der Versender ist der Lieferant selbst – dann bitte leer lassen."})

    @property
    def external_item_fee(self):
        """Gebühr des Veredlers je Stück für einen angelieferten Artikel; ohne Versender 0."""
        if not self.shipper_id:
            return Decimal("0")
        if self.external_fee is not None:
            return self.external_fee
        return self.supplier.external_item_fee


class Attribute(models.Model):
    """Merkmal eines Artikels, z. B. Farbe oder Größe. Jeder Artikel hat seine eigenen."""

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="attributes", verbose_name="Artikel")
    name = models.CharField("Name", max_length=100, help_text="z. B. Farbe, Größe, Schnitt")
    sort_order = models.PositiveIntegerField("Reihenfolge", default=0)

    class Meta:
        verbose_name = "Merkmal"
        verbose_name_plural = "Merkmale"
        ordering = ["sort_order", "id"]
        constraints = [models.UniqueConstraint("product", Lower("name"), name="unique_attribute_per_product")]

    def __str__(self):
        return self.name


class AttributeValue(models.Model):
    """Wert eines Merkmals, z. B. Farbe = Rot, mit Aufpreis (negativ = Abschlag).

    Jeder Wert eines Artikel-Merkmals wird angeboten; aus allen Kombinationen entstehen die Varianten.
    """

    attribute = models.ForeignKey(Attribute, on_delete=models.CASCADE, related_name="values", verbose_name="Merkmal")
    value = models.CharField("Wert", max_length=100)
    sort_order = models.PositiveIntegerField("Reihenfolge", default=0)
    surcharge = models.DecimalField("Aufpreis (€)", max_digits=8, decimal_places=2, default=Decimal("0"))

    class Meta:
        verbose_name = "Merkmalswert"
        verbose_name_plural = "Merkmalswerte"
        ordering = ["attribute__sort_order", "attribute__id", "sort_order", "id"]
        constraints = [models.UniqueConstraint(fields=["attribute", "value"], name="unique_value_per_attribute")]

    def __str__(self):
        return self.value

    @property
    def label(self):
        return f"{self.attribute.name}: {self.value}"


class AttributeTemplate(models.Model):
    """Vorlage für ein Merkmal mit Werten, z. B. „Größen Erwachsene“: Größe = XS … 5XL.

    Wird beim Übernehmen in den Artikel kopiert; spätere Änderungen an der Vorlage
    verändern bestehende Artikel nicht.
    """

    uid = uid_field()
    name = models.CharField("Name der Vorlage", max_length=100, help_text="z. B. Größen Erwachsene")
    attribute_name = models.CharField("Merkmal", max_length=100, help_text="So heißt das Merkmal im Artikel, z. B. Größe")
    values = models.TextField("Werte", help_text="Ein Wert pro Zeile, in der gewünschten Reihenfolge.")
    sort_order = models.PositiveIntegerField("Reihenfolge", default=0)

    class Meta:
        verbose_name = "Merkmalsvorlage"
        verbose_name_plural = "Merkmalsvorlagen"
        ordering = ["sort_order", "name"]
        constraints = [unique_name("attribute_template")]

    def __str__(self):
        return self.name

    @property
    def value_list(self):
        return split_values(self.values)


def split_values(text):
    """Werte aus Text: einer pro Zeile (oder mit Semikolon getrennt), ohne Leerzeilen und Doppelte."""
    result = []
    for line in (text or "").replace(";", "\n").splitlines():
        value = " ".join(line.split())[:100]
        if value and value.lower() not in {v.lower() for v in result}:
            result.append(value)
    return result


class ProductFinishing(models.Model):
    """Eine Veredelung, die ein Artikel anbietet. Jede bestellte Position hat genau eine davon."""

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="finishings")
    finishing = models.ForeignKey(
        Finishing, on_delete=models.PROTECT, related_name="product_finishings", verbose_name="Veredelung"
    )
    surcharge = models.DecimalField(
        "Aufpreis Artikel (€)", max_digits=8, decimal_places=2, default=Decimal("0"),
        help_text="Kommt zum Preis des Artikels dazu (negativ = Abschlag).",
    )
    personalization_surcharge = models.DecimalField(
        "Aufpreis je Personalisierung (€)", max_digits=8, decimal_places=2, default=Decimal("0"),
        validators=price_validators,
        help_text="Kommt zum Aufpreis jedes ausgefüllten Personalisierungsfelds dazu.",
    )
    sort_order = models.PositiveIntegerField("Reihenfolge", default=0)

    class Meta:
        verbose_name = "Veredelung des Artikels"
        verbose_name_plural = "Veredelungen des Artikels"
        ordering = ["sort_order", "id"]
        constraints = [models.UniqueConstraint(fields=["product", "finishing"], name="unique_finishing_per_product")]

    def __str__(self):
        return self.finishing.name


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


class Renditions:
    """URLs der WebP-Fassungen eines Bildfelds `image`."""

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


class ProductImage(Renditions, models.Model):
    uid = uid_field()
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="images")
    image = models.ImageField("Bild", upload_to=product_image_upload_to, validators=image_validators)
    original = models.ImageField(
        "Originalbild", upload_to=product_image_upload_to, blank=True, editable=False,
        help_text="Das hochgeladene Bild vor dem Standardisieren (quadratisch, Ränder beschnitten).",
    )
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

    def for_finishing(self, finishing_id):
        """Das Bild in der Fassung für die Veredelung des Artikels (ProductFinishing-ID), sonst sich selbst."""
        for variant in self.finishing_images.all():
            if str(variant.finishing_id) == str(finishing_id):
                return variant
        return self


class FinishingImage(Renditions, models.Model):
    """Ein Artikelbild in der Fassung für eine weitere Veredelung des Artikels.

    Erzeugt der Textildesigner, wenn ein Artikel mehrere Veredelungen anbietet: Das Artikelbild
    selbst zeigt die erste, für jede weitere entsteht eine Fassung mit deren Effekt (z. B. Stick).
    """

    product_image = models.ForeignKey(ProductImage, on_delete=models.CASCADE, related_name="finishing_images")
    finishing = models.ForeignKey(ProductFinishing, on_delete=models.CASCADE, related_name="images")
    image = models.ImageField("Bild", upload_to=product_image_upload_to)

    class Meta:
        verbose_name = "Artikelbild je Veredelung"
        verbose_name_plural = "Artikelbilder je Veredelung"
        constraints = [
            models.UniqueConstraint(fields=["product_image", "finishing"], name="unique_image_per_finishing")
        ]

    def __str__(self):
        return f"{self.product_image} · {self.finishing}"



class Font(models.Model):
    """Schrift für Personalisierungen. TTF/OTF, weil auch der Server damit Vorschaubilder zeichnet."""

    uid = uid_field()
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
    """Ein Personalisierungsfeld am Artikel, z. B. der Name auf dem Rücken: Regeln für die Eingabe und Aufpreis.

    Wie und wo der Text erscheint (Schrift, Farbe, Lage), legen Textebenen im Textildesigner fest,
    die mit dem Feld verknüpft sind (designer.Layer.personalization), je Bild – also je Artikelfarbe.
    """

    class TextCase(models.TextChoices):
        AS_TYPED = "as_typed", "wie eingegeben"
        UPPER = "upper", "NUR GROSSBUCHSTABEN"
        LOWER = "lower", "nur kleinbuchstaben"
        TITLE = "title", "Erster Buchstabe Groß"

    class AllowedChars(models.TextChoices):
        LETTERS = "letters", "Buchstaben (inkl. Umlaute) und Leerzeichen"
        LETTERS_DIGITS = "letters_digits", "Buchstaben, Ziffern und Leerzeichen"
        DIGITS = "digits", "nur Ziffern"

    uid = uid_field()
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="personalization_fields")
    label = models.CharField("Bezeichnung", max_length=100, default="Name", help_text="z. B. „Name auf dem Rücken“")
    required = models.BooleanField("Pflichtfeld", default=False)
    max_length = models.PositiveSmallIntegerField(
        "maximale Länge", default=15, validators=[MinValueValidator(1), MaxValueValidator(50)]
    )
    allowed_chars = models.CharField(
        "erlaubte Zeichen", max_length=20, choices=AllowedChars.choices, default=AllowedChars.LETTERS
    )
    extra_chars = models.CharField(
        "weitere erlaubte Zeichen",
        max_length=100,
        blank=True,
        default="-.'",
        help_text="Sonderzeichen ohne Trennzeichen hintereinander, z. B. -.'|#()&+! – die Schrift muss sie enthalten.",
    )
    text_case = models.CharField("Schreibweise", max_length=20, choices=TextCase.choices, default=TextCase.UPPER)
    surcharge = models.DecimalField(
        "Aufpreis (€)", max_digits=8, decimal_places=2, default=Decimal("0"), validators=price_validators
    )
    sort_order = models.PositiveIntegerField("Reihenfolge", default=0)

    class Meta:
        verbose_name = "Personalisierungsfeld"
        verbose_name_plural = "Personalisierungsfelder"
        ordering = ["sort_order", "id"]

    def __str__(self):
        return self.label

    @property
    def placeholder(self):
        """Beispieltext in der Schreibweise des Felds, z. B. für neue Textebenen im Designer."""
        if self.allowed_chars == self.AllowedChars.DIGITS:
            return "10"
        return {
            self.TextCase.UPPER: "MUSTERMANN",
            self.TextCase.LOWER: "mustermann",
        }.get(self.text_case, "Mustermann")


class Color(models.Model):
    """Farbe der zentralen Palette, z. B. „Vereinsrot“, mit einer Bildschirmfarbe für Shop, Vorschau und Designer.

    CMYK und Code beim Veredler stehen je Veredelung (ColorShade). Wählbar ist die Farbe genau bei
    den Veredelungen, für die sie eingetragen ist.
    """

    uid = uid_field()
    name = models.CharField("Name", max_length=50)
    hex = models.CharField(
        "Bildschirmfarbe", max_length=7, validators=[hex_validator],
        help_text="Für Shop, Vorschau und Designer, bei allen Veredelungen gleich.",
    )
    sort_order = models.PositiveIntegerField("Reihenfolge", default=0)

    class Meta:
        verbose_name = "Farbe"
        verbose_name_plural = "Farben"
        ordering = ["sort_order", "name"]
        constraints = [unique_name("color")]

    def __str__(self):
        return self.name

    def _shade(self, finishing_id):
        shades = list(self.shades.all())  # nach Reihenfolge der Veredelungen
        if finishing_id is None:
            return shades[0] if shades else None
        return next((s for s in shades if s.finishing_id == finishing_id), None)

    def allowed_for(self, finishing_id):
        """Gibt es die Farbe bei dieser Veredelung (Finishing-ID)? Ohne Veredelung: wenn es sie überhaupt gibt."""
        return self._shade(finishing_id) is not None

    def resolve(self, finishing_id):
        """Bildschirmfarbe der Farbe mit CMYK und Code bei dieser Veredelung (Finishing-ID).

        Ohne Veredelung oder ohne Eintrag für sie: CMYK und Code der ersten eingetragenen Veredelung.
        """
        shade = self._shade(finishing_id) or self._shade(None)
        return ResolvedColor(self.name, self.hex, shade.cmyk if shade else "", shade.code if shade else "")


@dataclass(frozen=True)
class ResolvedColor:
    """Name, Bildschirmfarbe, CMYK und Code einer Palettenfarbe für eine bestimmte Veredelung."""

    name: str
    hex: str
    cmyk: str
    code: str


class ColorShade(models.Model):
    """Eine Palettenfarbe bei einer Veredelung, z. B. „Vereinsrot“ gestickt als Madeira 1147."""

    color = models.ForeignKey(Color, on_delete=models.CASCADE, related_name="shades", verbose_name="Farbe")
    finishing = models.ForeignKey(
        Finishing, on_delete=models.CASCADE, related_name="color_shades", verbose_name="Veredelung"
    )
    cmyk = models.CharField(
        "CMYK", max_length=20, blank=True, help_text="Farbwert der Druckerei in Prozent, z. B. 0/0/0/100."
    )
    code = models.CharField(
        "Code beim Veredler", max_length=50, blank=True,
        help_text="z. B. Garnnummer (Madeira 1147), Folie oder Pantone. Steht in Bestellung und Personalisierungsliste.",
    )

    @property
    def cmyk_label(self):
        from .colors import cmyk_label

        return cmyk_label(self.cmyk)

    class Meta:
        verbose_name = "Ausprägung je Veredelung"
        verbose_name_plural = "Ausprägungen je Veredelung"
        ordering = ["finishing__sort_order", "finishing__name"]
        constraints = [models.UniqueConstraint("color", "finishing", name="unique_shade_per_finishing")]

    def __str__(self):
        return f"{self.color} – {self.finishing}"


def import_upload_to(instance, filename):
    suffix = ".xlsx" if filename.lower().endswith(".xlsx") else ".zip"  # Katalog-Archiv oder Preisliste
    return f"{PRIVATE_FOLDER}/catalog-imports/{uuid.uuid4().hex}{suffix}"


def backup_upload_to(instance, filename):
    from django.utils import timezone

    return f"{PRIVATE_FOLDER}/catalog-backups/{timezone.localtime():%Y-%m-%d-%H%M%S}-{uuid.uuid4().hex[:8]}.zip"


class CatalogImport(models.Model):
    """Ein hochgeladener Katalog-Import: erst geprüft (Vorschau), dann übernommen.

    Datei und Sicherung liegen unter private/ und werden nur über das Backoffice ausgeliefert.
    """

    class Mode(models.TextChoices):
        ADD = "add", "Ergänzen"
        MERGE = "merge", "Zusammenführen"
        SYNC = "sync", "Abgleichen"

    class Kind(models.TextChoices):
        CATALOG = "catalog", "Katalog"
        PRICES = "prices", "Preisliste"
        SUPPLIER_LIST = "supplier_list", "Lieferantenliste"

    class Status(models.TextChoices):
        PENDING = "pending", "geprüft, noch nicht übernommen"
        DONE = "done", "übernommen"

    created_at = models.DateTimeField("hochgeladen am", auto_now_add=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+", verbose_name="von"
    )
    filename = models.CharField("Dateiname", max_length=255)
    kind = models.CharField("Format", max_length=20, choices=Kind.choices, default=Kind.CATALOG)
    file = models.FileField("Datei", upload_to=import_upload_to, blank=True)
    mode = models.CharField("Betriebsart", max_length=10, choices=Mode.choices, default=Mode.MERGE)
    sections = models.JSONField("Bereiche", default=list)
    apply_contacts = models.BooleanField("Kontaktdaten der Lieferanten übernehmen", default=True)
    make_backup = models.BooleanField("vorher den aktuellen Katalog sichern", default=True)
    status = models.CharField("Status", max_length=10, choices=Status.choices, default=Status.PENDING)
    backup = models.FileField("Sicherung", upload_to=backup_upload_to, blank=True)
    result = models.JSONField("Ergebnis", default=dict, blank=True)
    finished_at = models.DateTimeField("übernommen am", null=True, blank=True)

    class Meta:
        verbose_name = "Katalog-Import"
        verbose_name_plural = "Katalog-Importe"
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.filename} ({self.get_status_display()})"
