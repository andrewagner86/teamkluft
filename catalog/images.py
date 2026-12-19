"""Bildverarbeitung: Uploads verkleinern, kleine Fassungen (Renditions) erzeugen und Dateien aufräumen.

Hochgeladene Bilder werden beim Speichern
- nach der EXIF-Ausrichtung gedreht (Handyfotos),
- auf höchstens MAX_SIZE Pixel Kantenlänge verkleinert,
- neu kodiert (JPEG, mit Transparenz PNG), wodurch Metadaten wie GPS-Ort wegfallen.

Für Artikelbilder entstehen zusätzlich WebP-Fassungen in den Breiten RENDITION_WIDTHS,
abgelegt neben dem Original: tenants/1/products/abc.jpg -> tenants/1/products/abc.w480.webp.
Fehlende Fassungen (z. B. ältere Bilder) werden beim ersten Abruf erzeugt.
"""

import io
import logging
from pathlib import PurePosixPath

from django.core.files.base import ContentFile
from django.db import transaction
from PIL import Image, ImageOps

logger = logging.getLogger(__name__)

MAX_SIZE = 2000
RENDITION_WIDTHS = (480, 1200)
SMALL, LARGE = RENDITION_WIDTHS
JPEG_QUALITY = 85
WEBP_QUALITY = 80


def _has_alpha(image):
    return image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info)


def normalize_upload(field_file, max_size=MAX_SIZE):
    """Ersetzt eine frisch hochgeladene (noch nicht gespeicherte) Bilddatei durch die verkleinerte Fassung."""
    if not field_file or getattr(field_file, "_committed", True):
        return False
    field_file.open("rb")
    field_file.seek(0)
    with Image.open(field_file) as source:
        image = ImageOps.exif_transpose(source)
        image.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)
        output = io.BytesIO()
        if _has_alpha(image):
            image.convert("RGBA").save(output, "PNG", optimize=True)
            suffix = ".png"
        else:
            image.convert("RGB").save(output, "JPEG", quality=JPEG_QUALITY, optimize=True, progressive=True)
            suffix = ".jpg"
    name = PurePosixPath(field_file.name).with_suffix(suffix).name
    field_file.save(name, ContentFile(output.getvalue()), save=False)
    return True


def rendition_name(name, width):
    path = PurePosixPath(name)
    return str(path.with_name(f"{path.stem}.w{width}.webp"))


def rendition_names(name):
    return [rendition_name(name, width) for width in RENDITION_WIDTHS]


def create_renditions(field_file, widths=RENDITION_WIDTHS, overwrite=True):
    storage = field_file.storage
    with field_file.storage.open(field_file.name, "rb") as handle, Image.open(handle) as source:
        source.load()
        for width in widths:
            target = rendition_name(field_file.name, width)
            if not overwrite and storage.exists(target):
                continue
            image = source.copy()
            image.thumbnail((width, width * 4), Image.Resampling.LANCZOS)
            output = io.BytesIO()
            image.convert("RGBA" if _has_alpha(image) else "RGB").save(output, "WEBP", quality=WEBP_QUALITY, method=4)
            if storage.exists(target):
                storage.delete(target)
            saved = storage.save(target, ContentFile(output.getvalue()))
            if saved != target:  # darf nicht passieren, sonst fände rendition_url die Datei nie
                logger.warning("Rendition unter anderem Namen gespeichert: %s", saved)


def rendition_url(field_file, width):
    """URL der Fassung in der gewünschten Breite; erzeugt sie bei Bedarf, sonst Original."""
    if not field_file:
        return ""
    name = rendition_name(field_file.name, width)
    storage = field_file.storage
    if not storage.exists(name):
        try:
            create_renditions(field_file, overwrite=False)
        except (OSError, ValueError):
            logger.exception("Rendition für %s konnte nicht erzeugt werden", field_file.name)
            return field_file.url
    return storage.url(name)


def rendition_path(field_file, width):
    """Dateipfad der Fassung (für die serverseitige Personalisierungsvorschau), sonst Original."""
    rendition_url(field_file, width)
    name = rendition_name(field_file.name, width)
    return field_file.storage.path(name) if field_file.storage.exists(name) else field_file.path


def delete_files(storage, name, with_renditions=False):
    """Löscht eine Datei (und ihre Fassungen) nach erfolgreichem Abschluss der Transaktion."""
    if not name:
        return
    names = [name] + (rendition_names(name) if with_renditions else [])

    def remove():
        for item in names:
            try:
                storage.delete(item)
            except OSError:
                logger.exception("Datei %s konnte nicht gelöscht werden", item)

    transaction.on_commit(remove)
