"""Erzeugt Artikelbilder aus einer Vorlage und Ebenen (Motive, Texte).

Ablauf je Ebene:
1. Quellbild: Motiv-PNG oder gerenderter Text, optional einfarbig eingefärbt.
2. Auf die spätere Größe bringen und den Veredelungseffekt im Ebenenraum anwenden
   (so folgt z. B. die Stickstruktur der Drehung und Perspektive).
3. Perspektivisch auf die vier Eckpunkte projizieren (Homographie).
4. Stofffalten der Vorlage durchscheinen lassen und auf die Vorlage legen.

Die Effekte sind eine Andeutung, keine Simulation: Druck matt mit Stoffstruktur,
Flex glatt mit leichtem Glanz, Flock samtig mit weichen Kanten, Stick mit
schräger Fadenstruktur, Satinkante und Schatten.
"""

import io
import math
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageColor, ImageDraw, ImageFilter, ImageFont

from catalog import images
from catalog.models import Finishing

Effect = Finishing.Effect
TEXT_SIZE = 400  # Schriftgröße der Text-Quellbilder in Pixeln
SUPERSAMPLE = 2
MIN_SIZE = images.MIN_SIZE  # kleinere Fotos werden vergrößert, damit Logos und Texte scharf gezeichnet werden

# Wie stark die Helligkeit der Vorlage (Falten, Schatten) auf die Ebene durchschlägt
SHADING = {Effect.PRINT: 1.0, Effect.FLEX: 0.55, Effect.FLOCK: 0.6, Effect.EMBROIDERY: 0.4}


@dataclass
class LayerSpec:
    """Alles, was zum Zeichnen einer Ebene nötig ist (aus der Datenbank oder dem Editor)."""

    source: Image.Image  # RGBA, noch nicht eingefärbt
    corners: list  # [[x, y] × 4] in Bruchteilen der Vorlage: oben links, oben rechts, unten rechts, unten links
    color: str = ""  # "#rrggbb" oder leer
    effect: str = Effect.PRINT


# --- Quellbilder -------------------------------------------------------------------


def text_source(text, font_file, line=False):
    """Text als RGBA-Bild (schwarz), knapp zugeschnitten.

    line=True (personalisierbare Texte): waagerecht knapp, senkrecht immer die ganze Zeile von
    Ober- bis Unterlänge der Schrift. So ist jeder Name gleich hoch, egal welche Buchstaben er hat,
    und nur seine Breite hängt vom Text ab (siehe stretch_corners).
    """
    font = ImageFont.truetype(font_file, TEXT_SIZE)
    if line:
        ascent, descent = font.getmetrics()
        left, _, right, _ = font.getbbox(text, anchor="ls")
        image = Image.new("RGBA", (max(1, right - left), max(1, ascent + descent)), (0, 0, 0, 0))
        ImageDraw.Draw(image).text((-left, ascent), text, font=font, fill=(0, 0, 0, 255), anchor="ls")
        return image
    left, top, right, bottom = font.getbbox(text)
    pad = TEXT_SIZE // 10
    image = Image.new("RGBA", (max(1, right - left + 2 * pad), max(1, bottom - top + 2 * pad)), (0, 0, 0, 0))
    ImageDraw.Draw(image).text((pad - left, pad - top), text, font=font, fill=(0, 0, 0, 255))
    bbox = image.getchannel("A").getbbox()
    return image.crop(bbox) if bbox else image


def tint(image, color):
    """Einfarbig in `color`; die Deckkraft (Form) bleibt erhalten."""
    if not color:
        return image
    rgb = ImageColor.getrgb(color)[:3]
    result = Image.new("RGBA", image.size, rgb + (255,))
    result.putalpha(image.getchannel("A"))
    return result


# --- Geometrie -----------------------------------------------------------------------


def _solve(matrix, vector):
    """Lineares Gleichungssystem (Gauß mit Pivotsuche), ohne Abhängigkeit von numpy.linalg-Fehlern."""
    n = len(vector)
    rows = [list(map(float, matrix[i])) + [float(vector[i])] for i in range(n)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(rows[r][col]))
        if abs(rows[pivot][col]) < 1e-12:
            raise ValueError("Die Eckpunkte liegen auf einer Linie.")
        rows[col], rows[pivot] = rows[pivot], rows[col]
        for r in range(n):
            if r != col:
                factor = rows[r][col] / rows[col][col]
                rows[r] = [a - factor * b for a, b in zip(rows[r], rows[col])]
    return [rows[i][n] / rows[i][i] for i in range(n)]


def homography(source, target):
    """Koeffizienten (a…h), die Punkte aus `source` auf `target` abbilden:
    x' = (a·x + b·y + c) / (g·x + h·y + 1), y' = (d·x + e·y + f) / (g·x + h·y + 1)."""
    matrix, vector = [], []
    for (x, y), (u, v) in zip(source, target):
        matrix.append([x, y, 1, 0, 0, 0, -u * x, -u * y])
        vector.append(u)
        matrix.append([0, 0, 0, x, y, 1, -v * x, -v * y])
        vector.append(v)
    return _solve(matrix, vector)


def project(coefficients, point):
    a, b, c, d, e, f, g, h = coefficients
    x, y = point
    w = g * x + h * y + 1
    return [(a * x + b * y + c) / w, (d * x + e * y + f) / w]


UNIT_SQUARE = [(0, 0), (1, 0), (1, 1), (0, 1)]


def stretch_corners(corners, ratio):
    """Eckpunkte einer Textebene für einen Text, der `ratio`-mal so breit ist wie der Platzhalter.

    Gleiche Höhe, um die Mitte der Ebene verbreitert oder verschmälert – auch perspektivisch:
    gerechnet wird im Einheitsquadrat der Ebene und zurück projiziert.
    """
    if abs(ratio - 1) < 1e-9:
        return [list(p) for p in corners]
    coefficients = homography(UNIT_SQUARE, corners)
    left, right = 0.5 - ratio / 2, 0.5 + ratio / 2
    return [project(coefficients, p) for p in ((left, 0), (right, 0), (right, 1), (left, 1))]


def area_corners(area, image_size, font_file, text):
    """Eckpunkte (Bruchteile) einer Textebene aus einem Bereich in Prozent (links, oben, Breite, Höhe).

    Wie die frühere Personalisierungsvorschau: Großbuchstaben füllen die Höhe des Bereichs,
    der Text steht waagerecht und senkrecht mittig. Die Ebene umfasst die ganze Zeile (text_source, line=True).
    """
    width, height = image_size
    x, y, w, h = (area[0] / 100 * width, area[1] / 100 * height, area[2] / 100 * width, area[3] / 100 * height)
    font = ImageFont.truetype(font_file, TEXT_SIZE)
    ascent, descent = font.getmetrics()
    cap = -font.getbbox("H", anchor="ls")[1] or TEXT_SIZE * 0.7
    left, _, right, _ = font.getbbox(text, anchor="ls")
    scale = h / cap  # Bildpixel je Quellpixel
    line_width, line_height = (right - left) * scale, (ascent + descent) * scale
    baseline = y + (h + cap * scale) / 2
    x0, x1 = x + w / 2 - line_width / 2, x + w / 2 + line_width / 2
    y0, y1 = baseline - ascent * scale, baseline - ascent * scale + line_height
    return [[x0 / width, y0 / height], [x1 / width, y0 / height], [x1 / width, y1 / height], [x0 / width, y1 / height]]


def quad_size(points):
    """Mittlere Breite und Höhe eines Vierecks in Pixeln."""
    def dist(a, b):
        return math.hypot(a[0] - b[0], a[1] - b[1])

    p0, p1, p2, p3 = points
    return (dist(p0, p1) + dist(p3, p2)) / 2, (dist(p0, p3) + dist(p1, p2)) / 2


# --- Effekte -------------------------------------------------------------------------


def _arrays(image):
    data = np.asarray(image, dtype=np.float32) / 255.0
    return data[..., :3].copy(), data[..., 3].copy()


def _image(rgb, alpha):
    data = np.dstack([np.clip(rgb, 0, 1), np.clip(alpha, 0, 1)[..., None]])
    return Image.fromarray((data * 255 + 0.5).astype(np.uint8), "RGBA")


def apply_effect(image, effect, scale=1.0):
    """Veredelungseffekt im Ebenenraum. `scale`: Pixel je Pixel des fertigen Bilds (Supersampling)."""
    rgb, alpha = _arrays(image)
    height, width = alpha.shape
    if effect == Effect.FLEX:
        # Glatter Kunststoff: weicher Glanz von oben links
        y, x = np.mgrid[0:height, 0:width].astype(np.float32)
        gloss = 1 - ((x / max(width, 1)) + (y / max(height, 1))) / 2
        rgb = rgb + 0.22 * gloss[..., None] ** 2 * (1 - rgb)
        rgb = rgb * (1 + 0.25 * _bevel(image, 0.8 * scale)[..., None])
    elif effect == Effect.FLOCK:
        # Samtig: leicht dunkler, feines Korn, weiche Kanten
        rng = np.random.default_rng(7)
        grain = rng.normal(0, 0.045, size=alpha.shape).astype(np.float32)
        rgb = rgb * (0.93 + grain[..., None])
        soft = image.getchannel("A").filter(ImageFilter.GaussianBlur(0.9 * scale))
        alpha = np.asarray(soft, dtype=np.float32) / 255.0
    elif effect == Effect.EMBROIDERY:
        # Schräge Fäden: helle Fadenmitte, dunkle Zwischenräume, versetzte Stiche
        y, x = np.mgrid[0:height, 0:width].astype(np.float32)
        period = 3.0 * scale  # Fadenabstand in Pixeln des fertigen Bilds
        across = ((x + y) / period) % 1.0
        along = ((x - y) / (period * 5) + np.floor((x + y) / period) * 0.37) % 1.0
        thread = 0.6 + 0.55 * np.sin(np.pi * across) ** 0.7
        thread = thread * (0.92 + 0.1 * np.sin(np.pi * along))
        rgb = rgb * thread[..., None]
        # Gewölbt: Licht oben links, Schatten unten rechts
        rgb = rgb * (1 + 0.9 * _bevel(image, 2.0 * scale)[..., None])
        # Satinkante: schmaler, dunklerer Rand
        band = max(3, int(round(1.2 * scale)) | 1)
        inner = np.asarray(image.getchannel("A").filter(ImageFilter.MinFilter(band)), dtype=np.float32) / 255.0
        edge = np.clip(alpha - inner, 0, 1)
        rgb = rgb * (1 - 0.28 * edge[..., None])
    else:  # Druck: matt, Farbe zieht minimal in den Stoff
        alpha = alpha * 0.96
    return _image(rgb, alpha)


def _bevel(image, radius):
    """Wölbung aus der Form: >0 an Kanten oben links (Licht), <0 unten rechts (Schatten)."""
    soft = np.asarray(image.getchannel("A").filter(ImageFilter.GaussianBlur(radius)), dtype=np.float32) / 255.0
    dy, dx = np.gradient(soft)
    return np.clip(-(dx + dy) * radius, -0.6, 0.6)


def _shade(layer, base, effect):
    """Helligkeitsverlauf der Vorlage (Falten) auf die Ebene übertragen."""
    strength = SHADING.get(effect, 1.0)
    luminance = np.asarray(base.convert("L"), dtype=np.float32) / 255.0
    radius = max(4.0, min(base.size) / 6)
    mean = np.asarray(base.convert("L").filter(ImageFilter.GaussianBlur(radius)), dtype=np.float32) / 255.0
    shading = np.clip(luminance / np.maximum(mean, 0.05), 0.55, 1.35)
    rgb, alpha = _arrays(layer)
    rgb = rgb * (1 + strength * (shading[..., None] - 1))
    return _image(rgb, alpha)


def _shadow(alpha, offset, blur, opacity):
    shadow = alpha.filter(ImageFilter.GaussianBlur(blur)).point(lambda a: int(a * opacity))
    moved = Image.new("L", alpha.size, 0)
    moved.paste(shadow, (round(offset[0]), round(offset[1])))
    return moved


# --- Zusammensetzen ----------------------------------------------------------------


def draw_layer(canvas, spec):
    """Zeichnet eine Ebene auf `canvas` (RGB, wird verändert)."""
    width, height = canvas.size
    points = [(x * width, y * height) for x, y in spec.corners]
    quad_w, quad_h = quad_size(points)
    if quad_w < 1 or quad_h < 1:
        return
    # Bereich, in dem die Ebene liegt, mit Rand für Schatten
    margin = 6
    left = max(0, math.floor(min(p[0] for p in points)) - margin)
    top = max(0, math.floor(min(p[1] for p in points)) - margin)
    right = min(width, math.ceil(max(p[0] for p in points)) + margin)
    bottom = min(height, math.ceil(max(p[1] for p in points)) + margin)
    if right <= left or bottom <= top:
        return

    s = SUPERSAMPLE
    source = tint(spec.source, spec.color)
    size = (max(1, round(quad_w * s)), max(1, round(quad_h * s)))
    source = source.resize(size, Image.Resampling.LANCZOS)
    source = apply_effect(source, spec.effect, scale=s)

    # Projektion in den (vergrößerten) Ausschnitt: Zielpunkte → Quellpunkte
    target = [((x - left) * s, (y - top) * s) for x, y in points]
    rect = [(0, 0), (size[0], 0), (size[0], size[1]), (0, size[1])]
    try:
        coefficients = homography(target, rect)
    except ValueError:
        return
    box = ((right - left) * s, (bottom - top) * s)
    warped = source.transform(box, Image.Transform.PERSPECTIVE, coefficients, Image.Resampling.BICUBIC)
    warped = warped.resize((right - left, bottom - top), Image.Resampling.LANCZOS)

    region = canvas.crop((left, top, right, bottom))
    depth = max(1.0, min(quad_w, quad_h) / 120)
    canvas.paste(composite(region, warped, spec.effect, depth), (left, top))


def composite(base, layer, effect, depth):
    """Legt eine fertige Ebene (RGBA, gleich groß) auf `base` (RGB): mit Schatten bei erhabenen
    Veredelungen und den Falten der Vorlage. `depth`: Höhe des Schattenversatzes in Pixeln."""
    result = base
    if effect in (Effect.EMBROIDERY, Effect.FLOCK):
        # Erhaben: weicher Schatten unter der Ebene
        opacity = 0.45 if effect == Effect.EMBROIDERY else 0.25
        shadow = _shadow(layer.getchannel("A"), (depth * 0.6, depth), depth * 1.2, opacity)
        result = Image.composite(Image.new("RGB", base.size, (0, 0, 0)), base, shadow)
    shaded = _shade(layer, base, effect)
    result = result.convert("RGBA")
    result.alpha_composite(shaded)
    return result.convert("RGB")


def output_size(size, min_size=MIN_SIZE, max_size=None):
    """Größe des fertigen Bilds: längste Seite mindestens min_size, höchstens max_size."""
    longest = max(size)
    target = max(longest, min_size)
    if max_size:
        target = min(target, max_size)
    factor = target / longest
    return max(1, round(size[0] * factor)), max(1, round(size[1] * factor))


def render(template, specs, max_size=None, min_size=MIN_SIZE):
    """Vorlage (PIL) + Ebenen → neues RGB-Bild.

    Die Ebenen werden in der Auflösung des Ergebnisses gezeichnet. Kleine Fotos (etwa aus einem
    PDF-Katalog) werden deshalb vorher auf min_size vergrößert: Der Stoff bleibt so weich wie
    das Foto, Logos und Texte werden aber scharf.
    """
    if template.mode in ("RGBA", "LA", "P"):
        background = Image.new("RGBA", template.size, (255, 255, 255, 255))
        background.alpha_composite(template.convert("RGBA"))
        template = background
    canvas = template.convert("RGB")
    size = output_size(canvas.size, min_size, max_size)
    if size != canvas.size:
        canvas = canvas.resize(size, Image.Resampling.LANCZOS)
    for spec in specs:
        draw_layer(canvas, spec)
    return canvas


def encode(image, fmt="JPEG"):
    output = io.BytesIO()
    if fmt == "JPEG":
        image.convert("RGB").save(output, "JPEG", quality=90, optimize=True, progressive=True)
    else:
        image.save(output, fmt)
    return output.getvalue()
