"""Motivdateien in ein PNG mit Transparenz umwandeln.

Unterstützt:
- PNG, WebP: direkt (Transparenz bleibt erhalten)
- JPG: nur mit Freistellen, weil JPG keinen transparenten Hintergrund kennt
- PDF und AI (Illustrator-Dateien sind PDF-kompatibel): mit pdfium
- SVG: mit resvg
- DXF (Plotter- und Schneidedateien): mit ezdxf über SVG
- EPS: mit Ghostscript, falls auf dem Server installiert (im Docker-Image enthalten)

Das Ergebnis wird auf den sichtbaren Inhalt zugeschnitten und auf höchstens MAX_SIZE
Pixel Kantenlänge gebracht. Vektorformate werden dafür in hoher Auflösung gerastert.
"""

import io
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from django.core.exceptions import ValidationError
from PIL import Image, ImageChops, ImageDraw, ImageFilter

MAX_SIZE = 2000
MAX_UPLOAD = 20 * 1024 * 1024
RASTER = {".png", ".webp"}
JPEG = {".jpg", ".jpeg"}
VECTOR = {".pdf", ".ai", ".svg", ".dxf", ".eps", ".ps"}
EXTENSIONS = sorted(ext.lstrip(".") for ext in RASTER | JPEG | VECTOR)
BACKGROUND_TOLERANCE = 40  # Farbabstand (0–441), bis zu dem ein Pixel als Hintergrund gilt


def ghostscript():
    return shutil.which("gs") or shutil.which("gswin64c") or shutil.which("gswin32c")


def convert(data, filename, remove_background=False):
    """Bytes einer Motivdatei → RGBA-Bild, zugeschnitten und verkleinert. ValidationError bei Problemen."""
    if len(data) > MAX_UPLOAD:
        raise ValidationError("Die Datei darf höchstens 20 MB groß sein.")
    suffix = Path(filename).suffix.lower()
    if suffix not in RASTER | JPEG | VECTOR:
        raise ValidationError(f"Dieses Format wird nicht unterstützt. Erlaubt: {', '.join(EXTENSIONS)}.")
    if suffix in JPEG and not remove_background:
        raise ValidationError("JPG-Dateien haben keinen transparenten Hintergrund. Bitte „Hintergrund entfernen“ einschalten.")
    try:
        if suffix in RASTER | JPEG:
            image = _open_raster(data)
        elif suffix in (".pdf", ".ai"):
            image = _from_pdf(data)
        elif suffix == ".svg":
            image = _from_svg(data)
        elif suffix == ".dxf":
            image = _from_dxf(data)
        else:
            image = _from_eps(data)
    except ValidationError:
        raise
    except Exception as error:  # defekte Dateien melden statt abstürzen
        raise ValidationError(f"Die Datei konnte nicht gelesen werden ({type(error).__name__}).") from error

    if remove_background:
        image = remove_uniform_background(image)
    return _finish(image)


def to_png_bytes(image):
    output = io.BytesIO()
    image.save(output, "PNG", optimize=True)
    return output.getvalue()


# --- Formate ---------------------------------------------------------------------


def _open_raster(data):
    with Image.open(io.BytesIO(data)) as source:
        source.load()
        if source.width * source.height > 40_000_000:
            raise ValidationError("Das Bild ist zu groß.")
        return source.convert("RGBA")


def _from_pdf(data):
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(data)
    try:
        if len(pdf) == 0:
            raise ValidationError("Die PDF-Datei ist leer.")
        page = pdf[0]
        width, height = page.get_size()
        scale = min(MAX_SIZE * 2 / max(width, height, 1), 20)
        bitmap = page.render(scale=scale, fill_color=(0, 0, 0, 0), may_draw_forms=True)
        return bitmap.to_pil().convert("RGBA")
    finally:
        pdf.close()


def _from_svg(data, text=None):
    import resvg_py

    svg = text if text is not None else data.decode("utf-8-sig")
    with tempfile.TemporaryDirectory() as empty:
        # Relative Verweise in der Datei zeigen in einen leeren Ordner
        png = resvg_py.svg_to_bytes(svg_string=svg, width=MAX_SIZE * 2, resources_dir=empty)
    return _open_raster(bytes(png))


def _from_dxf(data):
    import ezdxf
    from ezdxf.addons.drawing import Frontend, RenderContext, config, layout
    from ezdxf.addons.drawing.svg import SVGBackend

    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "motiv.dxf"
        path.write_bytes(data)
        doc = ezdxf.readfile(path)
    backend = SVGBackend()
    settings = config.Configuration(background_policy=config.BackgroundPolicy.OFF)
    Frontend(RenderContext(doc), backend, config=settings).draw_layout(doc.modelspace())
    svg = backend.get_string(layout.Page(0, 0, layout.Units.mm, margins=layout.Margins.all(0)))
    # resvg kennt keine Größenangabe in mm: Größe aus dem viewBox in Pixeln setzen
    view_box = re.search(r'viewBox="0 0 ([\d.]+) ([\d.]+)"', svg)
    if view_box:
        svg = re.sub(r'width="[^"]*" height="[^"]*"', f'width="{view_box[1]}" height="{view_box[2]}"', svg, count=1)
    return _from_svg(None, text=svg)


BOUNDING_BOX = re.compile(rb"%%(?:HiRes)?BoundingBox:\s*(-?[\d.]+)\s+(-?[\d.]+)\s+(-?[\d.]+)\s+(-?[\d.]+)")


def eps_resolution(data):
    """Auflösung in dpi, mit der die längere Seite der BoundingBox etwa doppelt MAX_SIZE Pixel ergibt.

    Feste 600 dpi wären bei einer großen Zeichenfläche (z. B. A3) viel zu groß, bei einem
    kleinen Logo zu grob. Ohne BoundingBox gilt 300 dpi.
    """
    boxes = [tuple(float(v) for v in match.groups()) for match in BOUNDING_BOX.finditer(data)]
    sizes = [max(x2 - x1, y2 - y1) for x1, y1, x2, y2 in boxes if x2 > x1 and y2 > y1]
    if not sizes:
        return 300
    points = sizes[-1]  # HiResBoundingBox steht nach BoundingBox und ist genauer
    return max(36, min(2400, round(MAX_SIZE * 2 * 72 / points)))


def _from_eps(data):
    gs = ghostscript()
    if not gs:
        raise ValidationError(
            "Für EPS-Dateien wird Ghostscript auf dem Server gebraucht. "
            "Alternativ die Datei als PDF oder SVG speichern und diese hochladen."
        )
    with tempfile.TemporaryDirectory() as folder:
        source, target = Path(folder) / "motiv.eps", Path(folder) / "motiv.png"
        source.write_bytes(data)
        command = [gs, "-dSAFER", "-dBATCH", "-dNOPAUSE", "-dQUIET", "-dEPSCrop", "-sDEVICE=pngalpha",
                   f"-r{eps_resolution(data)}", "-dTextAlphaBits=4", "-dGraphicsAlphaBits=4", f"-sOutputFile={target}", str(source)]
        result = subprocess.run(command, capture_output=True, timeout=60, check=False)
        if result.returncode != 0 or not target.exists():
            raise ValidationError("Die EPS-Datei konnte nicht umgewandelt werden.")
        return _open_raster(target.read_bytes())


# --- Freistellen und Zuschnitt ---------------------------------------------------------


def remove_uniform_background(image, tolerance=BACKGROUND_TOLERANCE):
    """Macht den einfarbigen Hintergrund (z. B. Weiß) transparent, der vom Rand aus erreichbar ist.

    Innenflächen in Hintergrundfarbe (etwa das Innere eines „O“) bleiben erhalten,
    solange sie nicht mit dem Rand verbunden sind.
    """
    rgb = image.convert("RGB")
    corners = [rgb.getpixel(p) for p in ((0, 0), (rgb.width - 1, 0), (0, rgb.height - 1), (rgb.width - 1, rgb.height - 1))]
    background = max(set(corners), key=corners.count)
    distance = ImageChops.difference(rgb, Image.new("RGB", rgb.size, background)).convert("L")
    # Pixel nahe der Hintergrundfarbe: 255, sonst 0
    near = distance.point(lambda d: 255 if d * 1.7 <= tolerance else 0)
    # Vom Rand aus erreichbare Flächen markieren (128)
    step = max(1, min(rgb.size) // 50)
    border = [(x, 0) for x in range(0, rgb.width, step)] + [(x, rgb.height - 1) for x in range(0, rgb.width, step)]
    border += [(0, y) for y in range(0, rgb.height, step)] + [(rgb.width - 1, y) for y in range(0, rgb.height, step)]
    for point in border:
        if near.getpixel(point) == 255:
            ImageDraw.floodfill(near, point, 128)
    outside = near.point(lambda v: 255 if v == 128 else 0)
    # Weiche Kante: am Übergang Deckkraft nach Farbabstand
    soft = distance.point(lambda d: min(255, int(d * 1.7 * 255 / max(tolerance * 2, 1))))
    edge = outside.filter(ImageFilter.MaxFilter(3))
    alpha = ImageChops.subtract(Image.new("L", rgb.size, 255), edge)
    alpha = ImageChops.lighter(alpha, ImageChops.multiply(soft, ImageChops.subtract(edge, outside)))
    alpha = ImageChops.multiply(alpha, image.getchannel("A"))
    result = image.copy()
    result.putalpha(alpha)
    return result


def _finish(image):
    bbox = image.getchannel("A").point(lambda a: 255 if a > 8 else 0).getbbox()
    if not bbox:
        raise ValidationError("Die Datei enthält nichts Sichtbares.")
    image = image.crop(bbox)
    image.thumbnail((MAX_SIZE, MAX_SIZE), Image.Resampling.LANCZOS)
    return image
