"""Findet und löscht Dateien in den Upload-Ordnern unter MEDIA_ROOT, auf die kein Datensatz mehr verweist.

Neue Löschungen räumt catalog.signals selbst auf. Der Befehl ist für Altlasten,
abgebrochene Uploads oder nach einer Änderung der Fassungsbreiten gedacht.

    python manage.py cleanup_media            # nur anzeigen
    python manage.py cleanup_media --delete   # löschen
"""

import time
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from catalog.images import rendition_names
from catalog.models import UPLOAD_FOLDERS, FinishingImage, Font, Product, ProductImage
from designer.models import Design, Motif

MIN_AGE_SECONDS = 3600  # gerade hochgeladene Dateien nicht anfassen


def referenced_files():
    names = set()
    product_images = ProductImage._base_manager.exclude(image="").values_list("image", flat=True)
    finishing_images = FinishingImage._base_manager.exclude(image="").values_list("image", flat=True)
    for name in [*product_images, *finishing_images]:
        names.add(name)
        names.update(rendition_names(name))
    names.update(ProductImage._base_manager.exclude(original="").values_list("original", flat=True))
    names.update(Product._base_manager.exclude(size_chart="").values_list("size_chart", flat=True))
    names.update(Font._base_manager.exclude(file="").values_list("file", flat=True))
    for source, image in Motif._base_manager.values_list("source", "image"):
        names.update(name for name in (source, image) if name)
    names.update(Design._base_manager.exclude(template="").values_list("template", flat=True))
    return names


def orphaned_files(root, now=None):
    now = now or time.time()
    referenced = referenced_files()
    result = []
    for folder in UPLOAD_FOLDERS:
        base = Path(root) / folder
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if not path.is_file() or now - path.stat().st_mtime < MIN_AGE_SECONDS:
                continue
            if path.relative_to(root).as_posix() not in referenced:
                result.append(path)
    return result


class Command(BaseCommand):
    help = "Zeigt (und löscht mit --delete) Mediendateien, auf die kein Datensatz mehr verweist."

    def add_arguments(self, parser):
        parser.add_argument("--delete", action="store_true", help="Verwaiste Dateien löschen")

    def handle(self, *args, delete=False, **options):
        root = Path(settings.MEDIA_ROOT)
        orphans = orphaned_files(root)
        size = sum(p.stat().st_size for p in orphans)
        for path in orphans:
            self.stdout.write(str(path.relative_to(root).as_posix()))
            if delete:
                path.unlink()
        verb = "gelöscht" if delete else "gefunden (mit --delete löschen)"
        self.stdout.write(self.style.SUCCESS(f"{len(orphans)} verwaiste Dateien, {size / 1024 / 1024:.1f} MB {verb}."))
