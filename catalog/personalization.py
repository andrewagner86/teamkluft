"""Personalisierung: Text normalisieren, prüfen und als Vorschaubild zeichnen.

Die Regeln für Schreibweise, erlaubte Zeichen und Schriftgröße gibt es
gleichlautend im Browser (static/js/personalization.js). Änderungen immer an
beiden Stellen vornehmen; die Tests in test_personalization.py beschreiben das
erwartete Verhalten.
"""

import io
import re
import unicodedata

from django.core.exceptions import ValidationError
from PIL import Image, ImageDraw, ImageFont

from .models import PersonalizationField

TextCase = PersonalizationField.TextCase
AllowedChars = PersonalizationField.AllowedChars

SPECIAL_CHARS = set(" -.'")
DIGITS = set("0123456789")

# Schriftgröße: Ausgangshöhe des Texts relativ zur Bereichshöhe, maximale Breite
# relativ zur Bereichsbreite und ab welcher Verkleinerung der Hinweis erscheint.
HEIGHT_RATIO = 0.8
WIDTH_RATIO = 0.95
MIN_READABLE_SCALE = 0.5

NEUTRAL_SIZE = (800, 200)
NEUTRAL_AREA = (5.0, 10.0, 90.0, 80.0)
NEUTRAL_BACKGROUND = (232, 232, 236)


def normalize(text, text_case):
    """Leerraum zusammenfassen und Schreibweise anwenden."""
    text = " ".join((text or "").split())
    if text_case == TextCase.UPPER:
        return text.upper()
    if text_case == TextCase.LOWER:
        return text.lower()
    if text_case == TextCase.TITLE:
        return re.sub(r"(^|[\s-])(\S)", lambda m: m.group(1) + m.group(2).upper(), text.lower())
    return text


def _is_letter(char):
    return unicodedata.category(char).startswith("L")


def char_allowed(char, allowed):
    if allowed == AllowedChars.DIGITS:
        return char in DIGITS
    if _is_letter(char) or char in SPECIAL_CHARS:
        return True
    return allowed == AllowedChars.LETTERS_DIGITS and char in DIGITS


def clean_text(field, raw):
    """Normalisierter Text oder ValidationError. Leerer optionaler Wert ergibt ''."""
    text = normalize(raw, field.text_case)
    if not text:
        if field.required:
            raise ValidationError(f"Bitte „{field.label}“ ausfüllen.")
        return ""
    invalid = sorted({c for c in text if not char_allowed(c, field.allowed_chars)})
    if invalid:
        raise ValidationError(f"Nicht erlaubte Zeichen: {' '.join(invalid)}")
    if len(text) > field.max_length:
        raise ValidationError(f"Höchstens {field.max_length} Zeichen (aktuell {len(text)}).")
    return text


def fit_font_size(text_width_per_px, area_width, area_height):
    """Schriftgröße in Pixeln, mit der der Text in den Bereich passt, und ob er gut lesbar ist.

    text_width_per_px: Breite des Texts bei Schriftgröße 1 px.
    """
    size = area_height * HEIGHT_RATIO
    if text_width_per_px > 0:
        size = min(size, area_width * WIDTH_RATIO / text_width_per_px)
    readable = size >= area_height * HEIGHT_RATIO * MIN_READABLE_SCALE
    return size, readable


def render_preview(field, text, color_hex, base_image=None):
    """Zeichnet den Text in den Vorschau-Bereich und gibt ein PNG (bytes) zurück.

    base_image: Pfad oder Datei des Artikelbilds. Ohne Bild oder ohne Bereich
    wird der Text auf neutralem Hintergrund gezeigt.
    """
    area = field.area
    if base_image is not None and area is not None:
        image = Image.open(base_image).convert("RGB")
    else:
        image = Image.new("RGB", NEUTRAL_SIZE, NEUTRAL_BACKGROUND)
        area = NEUTRAL_AREA

    width, height = image.size
    ax, ay, aw, ah = (area[0] / 100 * width, area[1] / 100 * height, area[2] / 100 * width, area[3] / 100 * height)

    if text:
        with field.font.file.open("rb") as font_file:
            font_bytes = font_file.read()
        reference = ImageFont.truetype(io.BytesIO(font_bytes), 100)
        size, _ = fit_font_size(reference.getlength(text) / 100, aw, ah)
        font = ImageFont.truetype(io.BytesIO(font_bytes), max(1, round(size)))
        ImageDraw.Draw(image).text((ax + aw / 2, ay + ah / 2), text, font=font, fill=color_hex, anchor="mm")

    output = io.BytesIO()
    image.save(output, "PNG")
    return output.getvalue()


def validate_font_file(file):
    """Prüft, ob sich die Datei als Schrift laden lässt."""
    try:
        position = file.tell()
        ImageFont.truetype(io.BytesIO(file.read()), 20)
        file.seek(position)
    except OSError:
        raise ValidationError("Die Datei ist keine gültige TTF- oder OTF-Schrift.")
