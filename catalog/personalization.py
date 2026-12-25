"""Personalisierung: Text normalisieren und prüfen.

Wie der Text aussieht und wo er steht, legen Textebenen im Textildesigner fest; gezeichnet wird
dort (designer.services). Die Regeln für Schreibweise und erlaubte Zeichen gibt es
gleichlautend im Browser (static/js/personalization.js). Änderungen immer an
beiden Stellen vornehmen; die Tests in test_personalization.py beschreiben das
erwartete Verhalten.
"""

import io
import re
import unicodedata

from django.core.exceptions import ValidationError
from PIL import Image, ImageDraw, ImageFont  # Image/ImageDraw: missing_glyphs

from .models import PersonalizationField

TextCase = PersonalizationField.TextCase
AllowedChars = PersonalizationField.AllowedChars

DIGITS = set("0123456789")


def normalize(text, text_case):
    """Leerraum zusammenfassen und Schreibweise anwenden."""
    text = " ".join((text or "").split())
    if text_case == TextCase.UPPER:
        return text.upper()
    if text_case == TextCase.LOWER:
        return text.lower()
    if text_case == TextCase.TITLE:
        # Großbuchstabe am Wortanfang, auch nach Bindestrich oder Klammer; nicht nach Apostroph (O'neil)
        return re.sub(r"(^|[^\w'])([^\W\d_])", lambda m: m.group(1) + m.group(2).upper(), text.lower())
    return text


def _is_letter(char):
    return unicodedata.category(char).startswith("L")


def char_allowed(char, allowed, extra=""):
    if char in extra or (allowed != AllowedChars.LETTERS and char in DIGITS):
        return True
    return allowed != AllowedChars.DIGITS and (_is_letter(char) or char == " ")


def clean_extra_chars(value):
    """Weitere erlaubte Zeichen: ohne Leerraum, jedes nur einmal, keine Steuerzeichen."""
    chars = "".join(dict.fromkeys(c for c in (value or "") if not c.isspace()))
    invalid = [c for c in chars if unicodedata.category(c).startswith("C")]
    if invalid:
        raise ValidationError("Bitte nur sichtbare Zeichen eintragen.")
    return chars


def allowed_description(field):
    """Hinweis für Besteller, z. B. „Erlaubt: Buchstaben, Leerzeichen und - . '“."""
    parts = {
        AllowedChars.LETTERS: ["Buchstaben", "Leerzeichen"],
        AllowedChars.LETTERS_DIGITS: ["Buchstaben", "Ziffern", "Leerzeichen"],
        AllowedChars.DIGITS: ["Ziffern"],
    }[field.allowed_chars]
    if field.extra_chars:
        parts = parts + [" ".join(field.extra_chars)]
    text = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " und " + parts[-1]
    return f"Erlaubt: {text}."


def missing_glyphs(font, chars):
    """Zeichen, die die Schrift nicht enthält (sie würden als Ersatzzeichen gedruckt)."""
    with font.file.open("rb") as font_file:
        font_bytes = font_file.read()
    face = ImageFont.truetype(io.BytesIO(font_bytes), 40)

    def render(char):
        image = Image.new("L", (100, 100))
        ImageDraw.Draw(image).text((20, 20), char, font=face, fill=255)
        return image.tobytes()

    placeholder = render("\U0010fffd")  # privates Zeichen, das keine normale Schrift enthält
    return [c for c in chars if not c.isspace() and render(c) == placeholder]


def clean_text(field, raw):
    """Normalisierter Text oder ValidationError. Leerer optionaler Wert ergibt ''."""
    text = normalize(raw, field.text_case)
    if not text:
        if field.required:
            raise ValidationError(f"Bitte „{field.label}“ ausfüllen.")
        return ""
    invalid = sorted({c for c in text if not char_allowed(c, field.allowed_chars, field.extra_chars)})
    if invalid:
        raise ValidationError(f"Nicht erlaubte Zeichen: {' '.join(invalid)}. {allowed_description(field)}")
    if len(text) > field.max_length:
        raise ValidationError(f"Höchstens {field.max_length} Zeichen (aktuell {len(text)}).")
    return text


def validate_font_file(file):
    """Prüft, ob sich die Datei als Schrift laden lässt."""
    try:
        position = file.tell()
        ImageFont.truetype(io.BytesIO(file.read()), 20)
        file.seek(position)
    except OSError:
        raise ValidationError("Die Datei ist keine gültige TTF- oder OTF-Schrift.")
