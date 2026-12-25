"""Bildverarbeitung: Uploads verkleinern, kleine Fassungen (Renditions) erzeugen und Dateien aufräumen.

Hochgeladene Bilder werden beim Speichern
- nach der EXIF-Ausrichtung gedreht (Handyfotos),
- auf höchstens MAX_SIZE Pixel Kantenlänge verkleinert,
- neu kodiert (JPEG, mit Transparenz PNG), wodurch Metadaten wie GPS-Ort wegfallen.

Artikelbilder werden zusätzlich standardisiert (standardize): gleichfarbige Ränder abschneiden,
dann quadratisch mit festem Rand auffüllen. Die Füllfarbe ist die des Pixels oben links.
Kleinere Bilder werden dabei auf MIN_SIZE vergrößert – wie im Textildesigner, damit darauf
gezeichnete Namen (Personalisierungsvorschau) scharf werden und alle Bilder gleich groß sind.
Das hochgeladene Bild bleibt als ProductImage.original erhalten.

Für Artikelbilder entstehen zusätzlich WebP-Fassungen in den Breiten RENDITION_WIDTHS,
abgelegt neben dem Original: products/abc.jpg -> products/abc.w480.webp.
Fehlende Fassungen (z. B. ältere Bilder) werden beim ersten Abruf erzeugt.
"""

import io
import logging
from dataclasses import dataclass
from pathlib import PurePosixPath

import numpy as np

from django.core.files.base import ContentFile
from django.db import transaction
from PIL import Image, ImageOps

logger = logging.getLogger(__name__)

MAX_SIZE = 2000
MIN_SIZE = 1600  # Mindestkante standardisierter Artikelbilder; gilt auch für den Textildesigner
RENDITION_WIDTHS = (480, 1200)
SMALL, LARGE = RENDITION_WIDTHS
JPEG_QUALITY = 85
WEBP_QUALITY = 80
SQUARE_MARGIN = 0.05  # Rand je Seite, Anteil an der längeren Kante des Inhalts
TRIM_TOLERANCE = 32  # Abweichung je Farbkanal, die noch als Hintergrund gilt (JPEG-Rauschen)
TRIM_MIN_PIXELS = 3  # Zeilen/Spalten mit weniger abweichenden Pixeln gelten als Rauschen (Staub, Sensorfehler)
TRIM_MIN_SHARE = 0.003  # … bzw. mit weniger als diesem Anteil, bei großen Bildern


def _has_alpha(image):
    return image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info)


def encode(image):
    """(bytes, Endung): JPEG, mit Transparenz PNG."""
    output = io.BytesIO()
    if _has_alpha(image):
        image.convert("RGBA").save(output, "PNG", optimize=True)
        return output.getvalue(), ".png"
    image.convert("RGB").save(output, "JPEG", quality=JPEG_QUALITY, optimize=True, progressive=True)
    return output.getvalue(), ".jpg"


def _is_new(field_file):
    return bool(field_file) and not getattr(field_file, "_committed", True)


def _load_upload(field_file, max_size):
    field_file.open("rb")
    field_file.seek(0)
    with Image.open(field_file) as source:
        image = ImageOps.exif_transpose(source)
        image.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)
        image.load()
        return image


def normalize_upload(field_file, max_size=MAX_SIZE):
    """Ersetzt eine frisch hochgeladene (noch nicht gespeicherte) Bilddatei durch die verkleinerte Fassung."""
    if not _is_new(field_file):
        return False
    data, suffix = encode(_load_upload(field_file, max_size))
    field_file.save(PurePosixPath(field_file.name).with_suffix(suffix).name, ContentFile(data), save=False)
    return True


def standardize_product_upload(instance, max_size=MAX_SIZE):
    """Neues Artikelbild: Upload als `original` aufheben, `image` durch die standardisierte Fassung ersetzen."""
    field_file = instance.image
    if not _is_new(field_file):
        return False
    image = _load_upload(field_file, max_size)
    data, suffix = encode(image)
    name = PurePosixPath(field_file.name).with_suffix(suffix).name
    instance.original.save(name, ContentFile(data), save=False)
    data, suffix = encode(standardize(image)[0])
    field_file.save(PurePosixPath(field_file.name).with_suffix(suffix).name, ContentFile(data), save=False)
    return True


# --- Standardisieren: Ränder abschneiden, quadratisch auffüllen --------------------------


@dataclass(frozen=True)
class Frame:
    """Wie ein Bild der Größe width × height standardisiert wird.

    box: behaltener Ausschnitt (links, oben, rechts, unten) in Pixeln,
    side: Kantenlänge des Quadrats in denselben Pixeln, offset: Lage des Ausschnitts darin.
    Damit lassen sich Positionen auf dem alten Bild (Designer-Ebenen, Personalisierungsbereich)
    auf das neue umrechnen.
    """

    width: int
    height: int
    box: tuple
    side: int
    offset: tuple

    def point(self, x, y):
        """Punkt in Bruchteilen der alten Bildgröße -> Bruchteile des Quadrats."""
        return (
            (x * self.width - self.box[0] + self.offset[0]) / self.side,
            (y * self.height - self.box[1] + self.offset[1]) / self.side,
        )

    def area(self, x, y, w, h):
        """Bereich in Prozent der alten Bildgröße -> Prozent des Quadrats."""
        left, top = self.point(x / 100, y / 100)
        return (left * 100, top * 100, w / 100 * self.width / self.side * 100, h / 100 * self.height / self.side * 100)


def background_color(image):
    """Farbe des Pixels oben links als RGBA."""
    return image.convert("RGBA").getpixel((0, 0))


def content_box(image, background=None):
    """Ausschnitt ohne gleichfarbige Ränder (Farbe des Pixels oben links); ganzes Bild, wenn alles gleich ist."""
    pixels = np.asarray(image.convert("RGBA"), dtype=np.int16)
    background = np.array(background or background_color(image), dtype=np.int16)
    if background[3] < 255 - TRIM_TOLERANCE:  # transparenter Hintergrund: sichtbar ist, was deckt
        mask = pixels[..., 3] > TRIM_TOLERANCE
    else:
        visible = pixels[..., 3] > TRIM_TOLERANCE
        mask = (np.abs(pixels[..., :3] - background[:3]).max(axis=-1) > TRIM_TOLERANCE) & visible
        mask |= ~visible  # durchsichtige Stellen auf deckendem Hintergrund gehören zum Inhalt
    height, width = mask.shape
    rows = np.flatnonzero(mask.sum(axis=1) >= max(TRIM_MIN_PIXELS, round(width * TRIM_MIN_SHARE)))
    cols = np.flatnonzero(mask.sum(axis=0) >= max(TRIM_MIN_PIXELS, round(height * TRIM_MIN_SHARE)))
    if not len(rows) or not len(cols):
        return (0, 0, width, height)
    return (int(cols[0]), int(rows[0]), int(cols[-1]) + 1, int(rows[-1]) + 1)


def square_frame(image, background=None):
    left, top, right, bottom = content_box(image, background)
    content_width, content_height = right - left, bottom - top
    side = round(max(content_width, content_height) * (1 + 2 * SQUARE_MARGIN))
    return Frame(
        image.width, image.height, (left, top, right, bottom), side,
        ((side - content_width) // 2, (side - content_height) // 2),
    )


def apply_frame(image, frame, background):
    """Ausschnitt mittig auf ein Quadrat in der Hintergrundfarbe setzen."""
    crop = image.crop(frame.box)
    if _has_alpha(image) or background[3] < 255:
        canvas = Image.new("RGBA", (frame.side, frame.side), tuple(background))
        canvas.alpha_composite(crop.convert("RGBA"), frame.offset)
    else:
        canvas = Image.new("RGB", (frame.side, frame.side), tuple(background[:3]))
        canvas.paste(crop.convert("RGB"), frame.offset)
    return canvas


def original_frame(product_image):
    """Frame, mit dem das Original eines Artikelbilds standardisiert wurde, oder None (kein Original).

    Damit lassen sich Positionen, die sich auf das hochgeladene Bild beziehen, auf das Artikelbild umrechnen.
    """
    if not product_image.original:
        return None
    with product_image.original.storage.open(product_image.original.name, "rb") as handle, Image.open(handle) as source:
        source.load()
        return square_frame(source)


def standardize(image, max_size=MAX_SIZE, min_size=MIN_SIZE):
    """(quadratisches Bild, Frame): Ränder in der Farbe oben links abschneiden, mit Rand auf Quadrat auffüllen,
    auf eine Kantenlänge zwischen min_size und max_size bringen."""
    background = background_color(image)
    frame = square_frame(image, background)
    result = apply_frame(image, frame, background)
    side = min(max(result.width, min_size), max_size)
    if side != result.width:
        result = result.resize((side, side), Image.Resampling.LANCZOS)
    return result, frame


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
