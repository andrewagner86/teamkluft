"""Dateien von Artikelbildern, Größentabellen und Schriften verarbeiten und aufräumen.

- Vor dem Speichern: neue Bilder verkleinern (catalog.images.normalize_upload),
  neue Artikelbilder außerdem standardisieren (catalog.images.standardize_product_upload).
- Nach dem Speichern: ersetzte oder entfernte Dateien löschen, Fassungen für neue Artikelbilder erzeugen.
- Nach dem Löschen (auch kaskadiert, z. B. Artikel mit allen Bildern): Dateien samt Fassungen löschen.

Gelöscht wird erst nach erfolgreichem Abschluss der Transaktion.
"""

from django.db.models.signals import post_delete, post_save, pre_save

from . import images
from .models import FinishingImage, Font, Product, ProductImage

# Modell -> [(Feld, ist Bild, hat Fassungen)]
FILE_FIELDS = {
    ProductImage: [("image", True, True), ("original", False, False)],
    FinishingImage: [("image", True, True)],
    Product: [("size_chart", True, False)],
    Font: [("file", False, False)],
}


def _before_save(sender, instance, **kwargs):
    fields = FILE_FIELDS[sender]
    if sender is ProductImage:
        images.standardize_product_upload(instance)
    for name, is_image, _ in fields:
        if is_image:
            images.normalize_upload(getattr(instance, name))
    previous = {}
    if instance.pk:
        previous = sender._base_manager.filter(pk=instance.pk).values(*[f[0] for f in fields]).first() or {}
    instance._previous_files = previous


def _after_save(sender, instance, created, raw=False, **kwargs):
    previous = getattr(instance, "_previous_files", {})
    for name, _, renditions in FILE_FIELDS[sender]:
        field_file = getattr(instance, name)
        old = previous.get(name) or ""
        if old and old != field_file.name:
            images.delete_files(field_file.storage, old, with_renditions=renditions)
        # Der Katalog-Import erzeugt Fassungen erst nach dem Speichern (_skip_renditions).
        skip = getattr(instance, "_skip_renditions", False)
        if renditions and field_file and not raw and not skip and (created or old != field_file.name):
            images.create_renditions(field_file)


def _after_delete(sender, instance, **kwargs):
    for name, _, renditions in FILE_FIELDS[sender]:
        field_file = getattr(instance, name)
        if field_file:
            images.delete_files(field_file.storage, field_file.name, with_renditions=renditions)


def connect():
    for model in FILE_FIELDS:
        uid = f"catalog-files-{model.__name__}"
        pre_save.connect(_before_save, sender=model, dispatch_uid=uid)
        post_save.connect(_after_save, sender=model, dispatch_uid=uid)
        post_delete.connect(_after_delete, sender=model, dispatch_uid=uid)
