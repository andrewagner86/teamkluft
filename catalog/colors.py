"""CMYK-Farbwerte, wie Textilveredler sie angeben, und ihre Umrechnung für die Bildschirmanzeige.

Die Umrechnung ist eine einfache Näherung ohne Farbprofil: Für den Druck zählt der
CMYK-Wert, die Bildschirmfarbe dient nur der Vorschau. Gleiche Regeln im Browser
in static/js/designer.js.
"""

import re

from django.core.exceptions import ValidationError

CMYK_ERROR = "Bitte vier Werte von 0 bis 100 angeben (Cyan/Magenta/Gelb/Schwarz), z. B. 0/40/100/0."


def parse_cmyk(value):
    """„0/40/100/0“, „0 40 100 0“, „C0 M40 Y100 K0“ oder „0%, 40%, …“ → (0, 40, 100, 0); leer → None."""
    value = (value or "").strip()
    if not value:
        return None
    numbers = re.findall(r"\d+(?:\.\d+)?", value)
    rest = re.sub(r"\d+(?:\.\d+)?|[cmykCMYK%/;,|\s:=]", "", value)
    if len(numbers) != 4 or rest:
        raise ValidationError(CMYK_ERROR)
    result = tuple(round(float(n)) for n in numbers)
    if any(n > 100 for n in result):
        raise ValidationError(CMYK_ERROR)
    return result


def format_cmyk(values):
    return "/".join(str(v) for v in values) if values else ""


def cmyk_label(value):
    """„0/40/100/0“ → „C0 M40 Y100 K0“ für Listen und Anzeige."""
    if not value:
        return ""
    return " ".join(f"{letter}{number}" for letter, number in zip("CMYK", value.split("/")))


def cmyk_to_hex(values):
    c, m, y, k = (v / 100 for v in values)
    rgb = (round(255 * (1 - channel) * (1 - k)) for channel in (c, m, y))
    return "#" + "".join(f"{v:02x}" for v in rgb)
