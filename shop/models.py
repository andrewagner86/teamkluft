import uuid

from django.core.validators import FileExtensionValidator, RegexValidator
from django.db import models

DEFAULT_BRAND = "#1f4e8c"
SYSTEM_FONTS = 'system-ui, -apple-system, "Segoe UI", Roboto, sans-serif'
# Schrift der Oberfläche → CSS font-family (Dateien in static/fonts, @font-face in static/css/fonts.css)
FONT_STACKS = {
    "system": SYSTEM_FONTS,
    "nunito": f'"Nunito", {SYSTEM_FONTS}',
    "open-sans": f'"Open Sans", {SYSTEM_FONTS}',
    "montserrat": f'"Montserrat", {SYSTEM_FONTS}',
    "source-sans-3": f'"Source Sans 3", {SYSTEM_FONTS}',
}
hex_validator = RegexValidator(r"^#[0-9a-fA-F]{6}$", "Bitte als #RRGGBB angeben, z. B. #1f4e8c.")


def logo_upload_to(instance, filename):
    return f"branding/logo-{uuid.uuid4().hex[:12]}.png"  # wird beim Speichern immer als PNG abgelegt


def icon_upload_to(instance, filename):
    return f"branding/{filename.rsplit('.', 1)[0]}-{uuid.uuid4().hex[:12]}.png"  # neuer Name: kein alter Cache


def validate_logo_size(file):
    from django.core.exceptions import ValidationError

    if file.size > 5 * 1024 * 1024:
        raise ValidationError("Das Logo darf höchstens 5 MB groß sein.")


def text_color_on(hex_color):
    """Schwarz oder Weiß – was auf dieser Hintergrundfarbe besser lesbar ist (Kontrast nach WCAG)."""
    def channel(value):
        c = int(value, 16) / 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(hex_color[i:i + 2]) for i in (1, 3, 5))
    luminance = 0.2126 * r + 0.7152 * g + 0.0722 * b
    # Kontrast zu Weiß (1.0) bzw. Schwarz (0.0) vergleichen
    return "#ffffff" if (1.05 / (luminance + 0.05)) >= ((luminance + 0.05) / 0.05) else "#111111"


class ShopSettings(models.Model):
    """Grundeinstellungen des Shops. Es gibt genau einen Datensatz (pk=1), gepflegt unter /manage/settings/."""

    class Font(models.TextChoices):
        SYSTEM = "system", "Systemschrift des Geräts"
        NUNITO = "nunito", "Nunito (rund, freundlich)"
        OPEN_SANS = "open-sans", "Open Sans (neutral)"
        MONTSERRAT = "montserrat", "Montserrat (geometrisch, kräftig)"
        SOURCE_SANS = "source-sans-3", "Source Sans 3 (schmal, sachlich)"

    class LogoSize(models.TextChoices):
        SMALL = "small", "Klein"
        MEDIUM = "medium", "Mittel"
        LARGE = "large", "Groß"

    class Theme(models.TextChoices):
        AUTO = "auto", "Automatisch (wie am Gerät eingestellt)"
        LIGHT = "light", "Hell"
        DARK = "dark", "Dunkel"

    name = models.CharField("Name des Shops", max_length=200, default="Vereinsshop", help_text="z. B. „TSV Musterstadt“")
    contact_email = models.EmailField(
        "Kontakt-E-Mail",
        blank=True,
        help_text="Erhält Hinweise auf neue Registrierungen, solange es keinen Admin gibt, und wird Besuchern genannt.",
    )
    registration_open = models.BooleanField(
        "Selbstregistrierung erlaubt",
        default=True,
        help_text="Wenn aus, ist die Registrierung nur mit Einladungscode möglich.",
    )
    privacy_policy = models.TextField("Datenschutzerklärung", blank=True)
    imprint = models.TextField("Impressum", blank=True)

    # --- Erscheinungsbild
    brand_color = models.CharField(
        "Hauptfarbe", max_length=7, default=DEFAULT_BRAND, validators=[hex_validator],
        help_text="Für Buttons, Links, Preise und Hervorhebungen.",
    )
    header_color = models.CharField(
        "Farbe der Kopfzeile", max_length=7, blank=True, validators=[hex_validator],
        help_text="Leer lassen, um die Hauptfarbe zu verwenden.",
    )
    accent_color = models.CharField(
        "Akzentfarbe", max_length=7, blank=True, validators=[hex_validator],
        help_text="Für Zierlinien: unter der Kopfzeile, unter Überschriften, am aktiven Reiter und über der Fußzeile. "
        "Nie als Schrift auf hellem Grund, daher darf sie auch sehr hell sein. Leer: keine Akzentlinien.",
    )
    footer_color = models.CharField(
        "Farbe der Fußzeile", max_length=7, blank=True, validators=[hex_validator],
        help_text="Leer lassen für eine schlichte Fußzeile ohne eigene Farbe.",
    )
    font = models.CharField(
        "Schrift", max_length=20, choices=Font.choices, default=Font.SYSTEM,
        help_text="Wird vom eigenen Server geladen, nicht von Google.",
    )
    logo = models.ImageField(
        "Vereinslogo", upload_to=logo_upload_to, blank=True,
        validators=[FileExtensionValidator(["png", "jpg", "jpeg", "webp"]), validate_logo_size],
        help_text="Erscheint links in der Kopfzeile. Am besten ein PNG mit transparentem Hintergrund.",
    )
    logo_size = models.CharField("Größe des Logos", max_length=6, choices=LogoSize.choices, default=LogoSize.MEDIUM)
    show_name_with_logo = models.BooleanField(
        "Name neben dem Logo anzeigen", default=True,
        help_text="Aus, wenn der Vereinsname schon im Logo steht.",
    )
    # --- Fußzeile
    address = models.TextField(
        "Anschrift", blank=True, help_text="Straße und Ort, z. B. „Hauptstraße 1, 12345 Musterstadt“. Der Name des Shops steht in der Fußzeile schon darüber."
    )
    show_email_in_footer = models.BooleanField(
        "Kontakt-E-Mail in der Fußzeile zeigen", default=False, help_text="Zeigt die Kontakt-E-Mail aus „Allgemein“."
    )
    website_url = models.URLField("Webseite des Vereins", blank=True)
    instagram_url = models.URLField("Instagram", blank=True, help_text="Vollständiger Link, z. B. https://www.instagram.com/…")
    facebook_url = models.URLField("Facebook", blank=True, help_text="Vollständiger Link, z. B. https://www.facebook.com/…")

    # Aus dem Logo erzeugt (shop.branding.refresh_icons), nicht im Formular
    favicon = models.ImageField(upload_to=icon_upload_to, blank=True, editable=False)
    touch_icon = models.ImageField(upload_to=icon_upload_to, blank=True, editable=False)
    icons_for = models.CharField(max_length=300, blank=True, editable=False)  # Logo + Kopfzeilenfarbe, aus denen sie stammen
    theme = models.CharField(
        "Darstellung", max_length=5, choices=Theme.choices, default=Theme.AUTO,
        help_text="Voreinstellung für alle Besucher. Jeder kann sie unten auf der Seite für sich ändern.",
    )

    class Meta:
        verbose_name = "Shop-Einstellungen"
        verbose_name_plural = "Shop-Einstellungen"

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        settings, _ = cls.objects.get_or_create(pk=1)
        return settings

    # --- Farben für die Vorlage (nur geprüfte #RRGGBB-Werte, daher sicher im <style>)
    @property
    def brand(self):
        color = (self.brand_color or "").lower()
        return color if hex_validator.regex.match(color) else DEFAULT_BRAND

    @property
    def header_bg(self):
        color = (self.header_color or "").lower()
        return color if hex_validator.regex.match(color) else self.brand

    @property
    def on_brand(self):
        return text_color_on(self.brand)

    @property
    def on_header(self):
        return text_color_on(self.header_bg)

    def _valid(self, value):
        color = (value or "").lower()
        return color if hex_validator.regex.match(color) else ""

    @property
    def accent(self):
        return self._valid(self.accent_color)

    @property
    def on_accent(self):
        return text_color_on(self.accent) if self.accent else ""

    @property
    def footer_bg(self):
        return self._valid(self.footer_color)

    @property
    def on_footer(self):
        return text_color_on(self.footer_bg) if self.footer_bg else ""

    @property
    def font_stack(self):
        return FONT_STACKS.get(self.font, SYSTEM_FONTS)

    @property
    def footer_links(self):
        """(Icon, Bezeichnung, URL) der gesetzten Links für die Fußzeile."""
        links = [("web", "Webseite", self.website_url), ("instagram", "Instagram", self.instagram_url),
                 ("facebook", "Facebook", self.facebook_url)]
        return [link for link in links if link[2]]

    @property
    def has_footer_content(self):
        return bool(self.address or (self.show_email_in_footer and self.contact_email) or self.footer_links)
