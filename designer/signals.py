"""Dateien von Motiven und Design-Vorlagen aufräumen, wenn sie ersetzt oder gelöscht werden.

Gelöscht wird erst nach erfolgreichem Abschluss der Transaktion (catalog.images.delete_files).
"""

from django.db.models.signals import post_delete, post_save, pre_save

from catalog.images import delete_files

from .models import Design, Motif

FILE_FIELDS = {Motif: ["source", "image"], Design: ["template"]}


def _before_save(sender, instance, **kwargs):
    previous = {}
    if instance.pk:
        previous = sender._base_manager.filter(pk=instance.pk).values(*FILE_FIELDS[sender]).first() or {}
    instance._previous_files = previous


def _after_save(sender, instance, **kwargs):
    for name in FILE_FIELDS[sender]:
        old = getattr(instance, "_previous_files", {}).get(name) or ""
        field_file = getattr(instance, name)
        if old and old != field_file.name:
            delete_files(field_file.storage, old)


def _after_delete(sender, instance, **kwargs):
    for name in FILE_FIELDS[sender]:
        field_file = getattr(instance, name)
        if field_file:
            delete_files(field_file.storage, field_file.name)


def connect():
    for model in FILE_FIELDS:
        uid = f"designer-files-{model.__name__}"
        pre_save.connect(_before_save, sender=model, dispatch_uid=uid)
        post_save.connect(_after_save, sender=model, dispatch_uid=uid)
        post_delete.connect(_after_delete, sender=model, dispatch_uid=uid)
