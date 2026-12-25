"""Vorhandene Artikelbilder standardisieren (quadratisch, gleichfarbige Ränder beschnitten).

Neue Uploads standardisiert bereits catalog.signals. Dieser Befehl holt das für Bilder nach,
die noch kein Originalbild haben, und läuft beim Start des Containers mit; ohne solche
Bilder tut er nichts.

Je Bild:
- ohne Design: Datei als Original aufheben, Bild durch die standardisierte Fassung ersetzen;
- mit Design: die Vorlage (das Foto) als Original aufheben und standardisieren, die Eckpunkte
  der Ebenen umrechnen und das gestaltete Bild neu erzeugen (ohne sichtbare Ebene: die Vorlage).
Personalisierbare Textebenen sind Ebenen wie alle anderen und werden mit umgerechnet.

Außerdem werden standardisierte Bilder (bei Designs die Vorlage) unter der Mindestgröße
(images.MIN_SIZE) aus ihrem Original neu erzeugt. Positionen bleiben dabei gültig: Sie sind
Bruchteile des Bilds, der Ausschnitt ist derselbe.
"""

import io
from pathlib import PurePosixPath

from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand
from django.db import transaction
from PIL import Image

from catalog import images
from catalog.models import Product, ProductImage


def _read(field_file):
    with field_file.storage.open(field_file.name, "rb") as handle:
        data = handle.read()
    with Image.open(io.BytesIO(data)) as source:
        source.load()
        return data, source.copy()


def _name(field_file, suffix):
    return PurePosixPath(field_file.name).with_suffix(suffix).name


def standardize_image(product_image):
    """Standardisiert ein Bild; gibt den Frame zurück, mit dem Positionen umgerechnet werden."""
    from designer.models import Design  # der Designer baut auf dem Katalog auf
    from designer.services import _generate, saved_values

    design = Design.objects.filter(image=product_image).first()
    photo = design.template if design else product_image.image
    data, image = _read(photo)
    product_image.original.save(PurePosixPath(photo.name).name, ContentFile(data), save=False)
    square, frame = images.standardize(image)
    content, suffix = images.encode(square)
    if design:
        design.template.save(_name(photo, suffix), ContentFile(content), save=True)
        for layer in design.layers.all():
            layer.corners = [[round(min(3, max(-2, v)), 5) for v in frame.point(x, y)] for x, y in layer.corners]
            layer.save(update_fields=["corners"])
        product_image.save(update_fields=["original"])
        _generate(design, saved_values(design))  # ohne sichtbare Ebene: die standardisierte Vorlage
    else:
        product_image.image.save(_name(photo, suffix), ContentFile(content), save=False)
        product_image.save()
    return frame


def _too_small(field_file):
    with field_file.storage.open(field_file.name, "rb") as handle, Image.open(handle) as image:
        return max(image.size) < images.MIN_SIZE


def enlarge_image(product_image):
    """Standardisierte Fassung aus dem Original neu erzeugen (jetzt mit Mindestgröße).

    Gibt False zurück, wenn das Bild schon groß genug ist.
    """
    from designer.models import Design
    from designer.services import _generate, saved_values

    design = Design.objects.filter(image=product_image).first()
    target = design.template if design else product_image.image
    if not _too_small(target):
        return False
    _, original = _read(product_image.original)
    content, suffix = images.encode(images.standardize(original)[0])
    target.save(_name(target, suffix), ContentFile(content), save=False)
    if design:
        design.save()
        _generate(design, saved_values(design))
    else:
        product_image.save()
    return True


class Command(BaseCommand):
    help = "Artikelbilder ohne Originalbild standardisieren (quadratisch, Ränder beschnitten), zu kleine vergrößern."

    def handle(self, *args, **options):
        pending = ProductImage.objects.filter(original="").values_list("product_id", flat=True).distinct()
        products = Product.objects.filter(pk__in=list(pending))
        done = 0
        for product in products:
            try:
                with transaction.atomic():
                    frames = {}
                    for product_image in product.images.filter(original=""):
                        frames[product_image.pk] = standardize_image(product_image)
            except Exception as error:  # ein defektes Bild soll den Start nicht verhindern
                self.stderr.write(f"{product}: Bilder nicht standardisiert ({error}); beim nächsten Lauf erneut.")
                continue
            done += len(frames)
            self.stdout.write(f"{product}: {len(frames)} Bild(er) standardisiert")
        if done:
            self.stdout.write(self.style.SUCCESS(f"{done} Artikelbild(er) standardisiert."))

        enlarged = 0
        for product_image in ProductImage.objects.exclude(original="").select_related("product"):
            try:
                with transaction.atomic():
                    enlarged += enlarge_image(product_image)
            except Exception as error:
                self.stderr.write(f"{product_image.product}: Bild {product_image.pk} nicht vergrößert ({error}).")
        if enlarged:
            self.stdout.write(self.style.SUCCESS(f"{enlarged} Artikelbild(er) auf {images.MIN_SIZE} px vergrößert."))
