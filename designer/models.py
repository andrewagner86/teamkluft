"""Textildesigner: Motive (Logos) und Designs, die Motive und Texte auf Artikelbilder setzen.

Ein Design hängt an genau einem Artikelbild. Dessen ursprüngliches Foto wird zur
Vorlage (template); das Artikelbild selbst zeigt das daraus erzeugte Ergebnis.
Im Shop erscheinen so immer die fertigen Bilder, ohne Design das Foto unverändert.
"""

import uuid
from pathlib import Path

from django.core.validators import RegexValidator
from django.db import models

from catalog.models import Color, Font, PersonalizationField, ProductImage, uid_field, unique_name

hex_validator = RegexValidator(r"^#[0-9a-fA-F]{6}$", "Bitte als #RRGGBB angeben, z. B. #ffffff.")


def _upload(folder, filename):
    return f"{folder}/{uuid.uuid4().hex}{Path(filename).suffix.lower()}"


def motif_source_upload_to(instance, filename):
    return _upload("motifs/sources", filename)


def motif_image_upload_to(instance, filename):
    return _upload("motifs", filename)


def template_upload_to(instance, filename):
    return _upload("design-templates", filename)


class Motif(models.Model):
    """Logo oder Grafik. Die Originaldatei (EPS, PDF, SVG, DXF, PNG, …) wird als PNG mit Transparenz aufbereitet."""

    uid = uid_field()
    name = models.CharField("Name", max_length=100)
    source = models.FileField("Originaldatei", upload_to=motif_source_upload_to)
    image = models.ImageField("aufbereitetes Bild", upload_to=motif_image_upload_to, editable=False)
    remove_background = models.BooleanField(
        "Hintergrund entfernen", default=False,
        help_text="Macht einen einfarbigen Hintergrund (z. B. Weiß) transparent. Für JPG-Dateien nötig.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Motiv"
        verbose_name_plural = "Motive"
        ordering = ["name"]
        constraints = [unique_name("motif")]

    def __str__(self):
        return self.name


class Design(models.Model):
    """Gestaltung eines Artikelbilds aus Vorlage und Ebenen."""

    image = models.OneToOneField(ProductImage, on_delete=models.CASCADE, related_name="design")
    template = models.ImageField("Vorlage", upload_to=template_upload_to)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Design"
        verbose_name_plural = "Designs"

    def __str__(self):
        return f"Design für {self.image.product}"


class Layer(models.Model):
    """Ein Motiv oder Text auf der Vorlage.

    corners: vier Eckpunkte (oben links, oben rechts, unten rechts, unten links) als
    [x, y] in Bruchteilen der Vorlagengröße. Verschieben, Drehen, Skalieren und
    perspektivisches Verkippen ändern nur diese Punkte.

    Ein Text mit `personalization` ist personalisierbar: Sein Text ist nur ein Platzhalter, der
    Besteller gibt ihn ein. Schrift, Farbe und Lage legt die Ebene fest; die Ecken umfassen die
    Zeile des Platzhalters, ein anderer Name wird gleich hoch und um die Mitte breiter oder schmaler.
    Die fertigen Artikelbilder zeigen personalisierbare Texte nicht.
    """

    class Kind(models.TextChoices):
        MOTIF = "motif", "Motiv"
        TEXT = "text", "Text"

    design = models.ForeignKey(Design, on_delete=models.CASCADE, related_name="layers")
    kind = models.CharField("Art", max_length=10, choices=Kind.choices)
    motif = models.ForeignKey(Motif, on_delete=models.PROTECT, null=True, blank=True, related_name="layers")
    text = models.CharField("Text", max_length=200, blank=True)
    font = models.ForeignKey(Font, on_delete=models.PROTECT, null=True, blank=True, related_name="design_layers")
    color = models.CharField("Farbe", max_length=7, blank=True, validators=[hex_validator],
                             help_text="Leer: Motiv in Originalfarben.")
    cmyk = models.CharField("CMYK", max_length=20, blank=True)
    palette_color = models.ForeignKey(
        Color,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="design_layers",
        verbose_name="Farbe aus der Palette",
        help_text="Bildschirmfarbe folgt der Palette; cmyk hält den der ersten Veredelung. Leer: freie Farbe.",
    )
    # RESTRICT: Eine verwendete Personalisierung lässt sich nicht löschen, ein ganzer Artikel samt Designs schon
    personalization = models.ForeignKey(
        PersonalizationField,
        on_delete=models.RESTRICT,
        null=True,
        blank=True,
        related_name="layers",
        verbose_name="Personalisierung",
        help_text="Leer: fester Text. Sonst gibt der Besteller den Text ein, dieser ist nur Platzhalter.",
    )
    corners = models.JSONField("Eckpunkte")
    visible = models.BooleanField("sichtbar", default=True)
    sort_order = models.PositiveIntegerField("Reihenfolge", default=0)

    class Meta:
        verbose_name = "Ebene"
        verbose_name_plural = "Ebenen"
        ordering = ["sort_order", "id"]

    def __str__(self):
        return self.text if self.kind == self.Kind.TEXT else str(self.motif)
