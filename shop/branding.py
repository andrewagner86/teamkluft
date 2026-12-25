"""Icons aus dem Vereinslogo: Favicon für den Browser-Tab und Icon für den Home-Bildschirm (iPhone/iPad)."""

from io import BytesIO

from django.core.files.base import ContentFile
from PIL import Image

FAVICON_SIZE = 192    # Browser verkleinern selbst; 192 genügt auch für Android
TOUCH_ICON_SIZE = 180  # Vorgabe von Apple
TOUCH_ICON_PADDING = 0.14  # iOS rundet die Ecken ab: etwas Rand lassen


def _square(logo, size, background=None, padding=0.0):
    """Logo mittig in ein Quadrat, ohne es zu beschneiden; breite Logos bekommen oben/unten Rand."""
    canvas = Image.new("RGBA", (size, size), background or (0, 0, 0, 0))
    inner = round(size * (1 - 2 * padding))
    copy = logo.copy()
    scale = inner / max(copy.size)
    copy = copy.resize((max(1, round(copy.width * scale)), max(1, round(copy.height * scale))), Image.Resampling.LANCZOS)
    canvas.alpha_composite(copy, ((size - copy.width) // 2, (size - copy.height) // 2))
    return canvas


def _png(image, name):
    buffer = BytesIO()
    image.save(buffer, "PNG", optimize=True)
    return ContentFile(buffer.getvalue(), name=name)


def refresh_icons(settings):
    """Erzeugt die Icons neu, wenn sich Logo oder Kopfzeilenfarbe geändert haben; ohne Logo werden sie gelöscht."""
    source = f"{settings.logo.name}|{settings.header_bg}" if settings.logo else ""
    if source == settings.icons_for and (bool(settings.favicon) == bool(source)):
        return False
    old = [f.name for f in (settings.favicon, settings.touch_icon) if f]
    settings.favicon = settings.touch_icon = None
    if source:
        with settings.logo.open("rb") as file, Image.open(file) as image:
            logo = image.convert("RGBA")
        settings.favicon.save("favicon.png", _png(_square(logo, FAVICON_SIZE), "favicon.png"), save=False)
        settings.touch_icon.save(
            "touch-icon.png",
            _png(_square(logo, TOUCH_ICON_SIZE, settings.header_bg, TOUCH_ICON_PADDING).convert("RGB"), "touch-icon.png"),
            save=False,
        )
    settings.icons_for = source
    settings.save(update_fields=["favicon", "touch_icon", "icons_for"])
    for name in old:
        settings.logo.storage.delete(name)
    return True
